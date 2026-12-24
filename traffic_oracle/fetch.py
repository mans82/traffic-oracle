import argparse
import json
import os
import time
import urllib.parse
import uuid
from pathlib import Path

from prometheus_client import Gauge

from traffic_oracle.common import (
    ApiError,
    app_version,
    http_json,
    log,
    read_json,
    read_pairs,
    setup,
    write_json,
)

DURATION = Gauge(
    "traffic_oracle_travel_duration_seconds",
    "Neshan travel duration",
    ["origin", "destination"],
)
SNAPP = Gauge("traffic_oracle_snapp_price", "Snapp price", ["origin", "destination"])
TAPSI = Gauge("traffic_oracle_tapsi_price", "Tapsi price", ["origin", "destination"])
COMMUTE = Gauge(
    "traffic_oracle_commute_plus_work_seconds",
    "Commute + 8h work + return",
    ["origin", "destination"],
)

NESHAN_URL = "https://api.neshan.org/v1/distance-matrix"
SNAPP_URL = "https://app.snapp.taxi/api/v3/price"
TAPSI_URL = "https://api.tapsi.cab/api/v2.4/ride/preview"
SNAPP_OAUTH_URL = "https://app.snapp.taxi/api/api-passenger-oauth/v2/auth"
SNAPP_OAUTH_CLIENT_ID = "ios_sadjfhasd9871231hfso234"
SNAPP_OAUTH_CLIENT_SECRET = "23497shjlf982734-=1031nln"
SNAPP_HEADERS = {
    "Origin": "https://app.snapp.taxi",
    "Referer": "https://app.snapp.taxi/pre-ride",
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:153.0) Gecko/20100101 Firefox/153.0",
    "locale": "fa-IR",
    "App-Version": "pwa",
    "x-app-version": "v18.42.0",
    "x-app-name": "passenger-pwa",
}
EIGHT_HOURS = 8 * 60 * 60
TOKEN_PATH = Path("token-state.json")
HISTORY_PATH = Path("runtime/duration-history.json")


def refresh_snapp_token(refresh_token):
    response = http_json(
        SNAPP_OAUTH_URL,
        SNAPP_HEADERS,
        {
            "grant_type": "refresh_token",
            "client_id": SNAPP_OAUTH_CLIENT_ID,
            "client_secret": SNAPP_OAUTH_CLIENT_SECRET,
            "device_id": str(uuid.uuid4()),
            "refresh_token": refresh_token,
        },
    )
    try:
        return response["access_token"], response["refresh_token"]
    except KeyError as exc:
        raise ApiError("Snapp token refresh returned an unsupported response") from exc


def fetch_snapp_price(pair, api_key):
    origin, dest = pair[1], pair[3]
    response = http_json(
        SNAPP_URL,
        {"Authorization": f"Bearer {api_key}", **SNAPP_HEADERS},
        {
            "points": [
                {"lat": str(origin[0]), "lng": str(origin[1])},
                {"lat": str(dest[0]), "lng": str(dest[1])},
            ],
            "price_ride_recom": False,
            "options": {},
            "locale": "fa-IR",
            "os": 6,
            "version": 0,
            "categories": [1],
            "voucher_code": "",
            "flexi_step": 0,
        },
    )
    try:
        service = next(s for s in response["data"]["services"] if s["category_id"] == 1)
        return int(service["price"]["final"]) // 10
    except (KeyError, IndexError, StopIteration, TypeError, ValueError) as exc:
        raise ApiError("Snapp API returned an unsupported response") from exc


def fetch_tapsi_price(pair, api_key):
    origin, dest = pair[1], pair[3]
    response = http_json(
        TAPSI_URL,
        {"Cookie": f"accessToken={api_key}", "x-agent": "v2.2|passenger|WEBAPP|6.8.2||5.0"},
        {
            "origin": {"latitude": origin[0], "longitude": origin[1]},
            "destinations": [{"latitude": dest[0], "longitude": dest[1]}],
        },
    )
    try:
        return int(response["data"]["categories"][0]["services"][0]["prices"][0]["passengerShare"])
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise ApiError("Tapsi API returned an unsupported response") from exc


def fetch_duration(pair, api_key):
    origin = urllib.parse.quote(f"{pair[1][0]},{pair[1][1]}", safe=",")
    dest = urllib.parse.quote(f"{pair[3][0]},{pair[3][1]}", safe=",")
    payload = http_json(f"{NESHAN_URL}?origins={origin}&destinations={dest}", {"Api-Key": api_key})
    try:
        return int(payload["rows"][0]["elements"][0]["duration"]["value"])
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise ApiError("Neshan returned an unsupported response") from exc


def latest_at_or_before(values, target):
    return next((dur for ts, dur in reversed(values) if ts <= target), None)


def commute_plus_work(duration, now, reverse):
    back = latest_at_or_before(reverse, now - EIGHT_HOURS - duration)
    return None if back is None else duration + EIGHT_HOURS + back


def run(pairs, token_path=TOKEN_PATH, history_path=HISTORY_PATH, show=False):
    neshan_key = os.environ["NESHAN_API_KEY"]
    tapsi_key = os.environ["TAPSI_API_KEY"]
    history = {} if show else read_json(history_path)
    state = read_json(token_path)
    snapp_access = state.get("snapp_access") or os.environ["SNAPP_API_KEY"]
    snapp_refresh = state.get("snapp_refresh") or os.environ["SNAPP_API_REFRESH_TOKEN"]

    def snapp_price(pair):
        nonlocal snapp_access, snapp_refresh
        try:
            return fetch_snapp_price(pair, snapp_access)
        except ApiError as exc:
            if exc.status_code != 401:
                raise
            snapp_access, snapp_refresh = refresh_snapp_token(snapp_refresh)
            write_json(token_path, {"snapp_access": snapp_access, "snapp_refresh": snapp_refresh})
            return fetch_snapp_price(pair, snapp_access)

    now = int(time.time())
    for index, pair in enumerate(pairs, 1):
        origin, dest = pair[0], pair[2]
        row = {"origin": origin, "destination": dest, "ts": now}
        errors = []

        try:
            duration = fetch_duration(pair, neshan_key)
            reverse = history.get(dest, {}).get(origin, [])
            eta = commute_plus_work(duration, now, reverse)
            row["duration_value"] = duration
            row["eta_8h_return_value"] = eta if eta is not None else ""
            if not show:
                history.setdefault(origin, {}).setdefault(dest, []).append([now, duration])
                DURATION.labels(origin, dest).set(duration)
                if eta is not None:
                    COMMUTE.labels(origin, dest).set(eta)
        except ApiError as exc:
            errors.append(f"neshan: {exc}")

        try:
            row["snapp_price"] = snapp_price(pair)
            if not show:
                SNAPP.labels(origin, dest).set(row["snapp_price"])
        except ApiError as exc:
            errors.append(f"snapp: {exc}")

        try:
            row["tapsi_price"] = fetch_tapsi_price(pair, tapsi_key)
            if not show:
                TAPSI.labels(origin, dest).set(row["tapsi_price"])
        except ApiError as exc:
            errors.append(f"tapsi: {exc}")

        if errors:
            log.error(
                "route %d (%s -> %s) failed: %s",
                index,
                origin,
                dest,
                "; ".join(errors),
            )
        elif show:
            print(json.dumps(row, ensure_ascii=False))

    if not show:
        Path(history_path).parent.mkdir(parents=True, exist_ok=True)
        write_json(history_path, history)


def main():
    setup()
    parser = argparse.ArgumentParser(description="Fetch travel times and taxi prices for all routes")
    parser.add_argument("yaml_file", nargs="?", default="./origins.yaml")
    parser.add_argument("--version", action="version", version=f"%(prog)s {app_version()}")
    run(read_pairs(parser.parse_args().yaml_file), show=True)
    return 0