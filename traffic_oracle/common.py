import json
import logging
import os
import time
import urllib.error
import urllib.request
from pathlib import Path

import yaml

log = logging.getLogger("traffic_oracle")


class ApiError(RuntimeError):
    def __init__(self, message, status_code=None):
        super().__init__(message)
        self.status_code = status_code


def app_version():
    path = Path(__file__).resolve().parents[1] / "version.yaml"
    return str(yaml.safe_load(path.read_text())["version"])


def load_dotenv(path=".env"):
    env_path = Path(path)
    if not env_path.exists():
        return
    for raw in env_path.read_text().splitlines():
        line = raw.strip()
        if not line or line[0] == "#":
            continue
        if line.startswith("export "):
            line = line[7:]
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


def read_json(path):
    p = Path(path)
    if not p.exists() or p.stat().st_size == 0:
        return {}
    return json.loads(p.read_text())


def write_json(path, data):
    Path(path).write_text(json.dumps(data, indent=2) + "\n")


def setup():
    os.environ.setdefault("TZ", "Asia/Tehran")
    if hasattr(time, "tzset"):
        time.tzset()
    load_dotenv()


def parse_ll(value):
    lat, lon = map(float, str(value).split(","))
    if not -90 <= lat <= 90 or not -180 <= lon <= 180:
        raise ValueError(f"Coordinate out of range: {value!r}")
    return lat, lon


def read_pairs(path):
    pairs = yaml.safe_load(Path(path).read_text())["pairs"]
    return [
        (
            p["origin"]["name"].strip(),
            parse_ll(p["origin"]["location"]),
            p["destination"]["name"].strip(),
            parse_ll(p["destination"]["location"]),
        )
        for p in pairs
    ]


def http_json(url, headers, payload=None):
    data = None if payload is None else json.dumps(payload).encode()
    hdrs = dict(headers)
    if data is not None:
        hdrs.setdefault("Accept", "application/json")
        hdrs.setdefault("Content-Type", "application/json")
    request = urllib.request.Request(
        url, data=data, headers=hdrs, method="POST" if data else "GET"
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read())
    except urllib.error.HTTPError as exc:
        raise ApiError(f"HTTP {exc.code}", exc.code) from exc
    except (urllib.error.URLError, OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ApiError(str(exc)) from exc

