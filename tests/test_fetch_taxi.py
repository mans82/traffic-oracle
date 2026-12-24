import json
import urllib.error

import pytest

import traffic_oracle.common as common
import traffic_oracle.fetch as fetch


def _pair():
    return ("origin", (35.7, 51.4), "destination", (35.8, 51.5))


def _http_error(status, body):
    import io

    return urllib.error.HTTPError(
        url="https://example.test",
        code=status,
        msg="error",
        hdrs=None,
        fp=io.BytesIO(json.dumps(body).encode()),
    )


class FakeResponse:
    def __init__(self, payload):
        self._payload = payload

    def read(self):
        return json.dumps(self._payload).encode()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def test_refresh_snapp_token_parses_response(monkeypatch):
    captured = {}

    def fake_urlopen(request, timeout=30):
        captured["url"] = request.full_url
        captured["body"] = json.loads(request.data.decode())
        return FakeResponse({"access_token": "new-access", "refresh_token": "new-refresh"})

    monkeypatch.setattr(common.urllib.request, "urlopen", fake_urlopen)
    access, refresh = fetch.refresh_snapp_token("old-refresh")
    assert access == "new-access"
    assert refresh == "new-refresh"
    assert captured["url"] == fetch.SNAPP_OAUTH_URL
    assert captured["body"]["grant_type"] == "refresh_token"
    assert captured["body"]["refresh_token"] == "old-refresh"
    assert captured["body"]["client_id"] == fetch.SNAPP_OAUTH_CLIENT_ID


def test_refresh_snapp_token_raises_on_bad_response(monkeypatch):
    monkeypatch.setattr(
        common.urllib.request, "urlopen", lambda request, timeout=30: FakeResponse({"unexpected": "shape"})
    )
    with pytest.raises(common.ApiError):
        fetch.refresh_snapp_token("old-refresh")


def test_snapp_price_refreshes_once_on_401_then_succeeds(monkeypatch, tmp_path):
    (tmp_path / ".env").write_text(
        'NESHAN_API_KEY="neshan"\n'
        'SNAPP_API_KEY="stale-access"\nSNAPP_API_REFRESH_TOKEN="old-refresh"\nTAPSI_API_KEY="tapsi"\n'
    )
    origins = tmp_path / "origins.yaml"
    origins.write_text(
        "pairs:\n"
        "  - origin: {name: A, location: '35.7,51.4'}\n"
        "    destination: {name: B, location: '35.8,51.5'}\n"
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("NESHAN_API_KEY", "neshan")
    monkeypatch.setenv("SNAPP_API_KEY", "stale-access")
    monkeypatch.setenv("SNAPP_API_REFRESH_TOKEN", "old-refresh")
    monkeypatch.setenv("TAPSI_API_KEY", "tapsi")
    token_path = tmp_path / "token-state.json"
    price_payload = {"data": {"services": [{"category_id": 1, "price": {"final": 1234000}}]}}
    tapsi_payload = {
        "data": {"categories": [{"services": [{"prices": [{"passengerShare": 90000}]}]}]}
    }
    calls = {"price": 0, "oauth": 0}

    def fake_urlopen(request, timeout=30):
        if request.full_url.startswith(fetch.NESHAN_URL):
            return FakeResponse({"rows": [{"elements": [{"duration": {"value": 600}}]}]})
        if request.full_url == fetch.SNAPP_URL:
            calls["price"] += 1
            auth = request.headers.get("Authorization")
            if calls["price"] == 1:
                assert auth == "Bearer stale-access"
                raise _http_error(401, {"error": "unauthorized"})
            assert auth == "Bearer fresh-access"
            return FakeResponse(price_payload)
        if request.full_url == fetch.SNAPP_OAUTH_URL:
            calls["oauth"] += 1
            return FakeResponse({"access_token": "fresh-access", "refresh_token": "fresh-refresh"})
        if request.full_url == fetch.TAPSI_URL:
            return FakeResponse(tapsi_payload)
        raise AssertionError(f"unexpected URL {request.full_url}")

    monkeypatch.setattr(common.urllib.request, "urlopen", fake_urlopen)
    from traffic_oracle.common import read_pairs

    fetch.run(
        read_pairs(origins),
        token_path=token_path,
        history_path=tmp_path / "runtime" / "duration-history.json",
        show=False,
    )
    assert calls == {"price": 2, "oauth": 1}
    assert common.read_json(token_path) == {"snapp_access": "fresh-access", "snapp_refresh": "fresh-refresh"}
    body = __import__("prometheus_client").generate_latest().decode()
    assert 'traffic_oracle_snapp_price{destination="B",origin="A"} 123400.0' in body


def test_neshan_failure_still_fetches_taxi(monkeypatch, tmp_path):
    (tmp_path / ".env").write_text(
        'NESHAN_API_KEY="neshan"\n'
        'SNAPP_API_KEY="access"\nSNAPP_API_REFRESH_TOKEN="refresh"\nTAPSI_API_KEY="tapsi"\n'
    )
    origins = tmp_path / "origins.yaml"
    origins.write_text(
        "pairs:\n"
        "  - origin: {name: A, location: '35.7,51.4'}\n"
        "    destination: {name: B, location: '35.8,51.5'}\n"
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("NESHAN_API_KEY", "neshan")
    monkeypatch.setenv("SNAPP_API_KEY", "access")
    monkeypatch.setenv("SNAPP_API_REFRESH_TOKEN", "refresh")
    monkeypatch.setenv("TAPSI_API_KEY", "tapsi")
    calls = {"neshan": 0, "snapp": 0, "tapsi": 0}
    price_payload = {"data": {"services": [{"category_id": 1, "price": {"final": 1000000}}]}}
    tapsi_payload = {
        "data": {"categories": [{"services": [{"prices": [{"passengerShare": 90000}]}]}]}
    }

    def fake_urlopen(request, timeout=30):
        if request.full_url.startswith(fetch.NESHAN_URL):
            calls["neshan"] += 1
            raise _http_error(500, {"error": "boom"})
        if request.full_url == fetch.SNAPP_URL:
            calls["snapp"] += 1
            return FakeResponse(price_payload)
        if request.full_url == fetch.TAPSI_URL:
            calls["tapsi"] += 1
            return FakeResponse(tapsi_payload)
        raise AssertionError(f"unexpected URL {request.full_url}")

    monkeypatch.setattr(common.urllib.request, "urlopen", fake_urlopen)
    from traffic_oracle.common import read_pairs

    fetch.run(
        read_pairs(origins),
        token_path=tmp_path / "token-state.json",
        history_path=tmp_path / "runtime" / "duration-history.json",
        show=False,
    )
    assert calls == {"neshan": 1, "snapp": 1, "tapsi": 1}
    body = __import__("prometheus_client").generate_latest().decode()
    assert 'traffic_oracle_snapp_price{destination="B",origin="A"}' in body
    assert 'traffic_oracle_tapsi_price{destination="B",origin="A"}' in body


def test_main_attempts_both_services_and_drops_row_on_single_failure(monkeypatch, tmp_path, capsys):
    (tmp_path / ".env").write_text(
        'NESHAN_API_KEY="neshan"\n'
        'SNAPP_API_KEY="access"\nSNAPP_API_REFRESH_TOKEN="refresh"\nTAPSI_API_KEY="tapsi-access"\n'
    )
    origins = tmp_path / "origins.yaml"
    origins.write_text(
        "pairs:\n"
        "  - origin: {name: A, location: '35.7,51.4'}\n"
        "    destination: {name: B, location: '35.8,51.5'}\n"
    )
    monkeypatch.chdir(tmp_path)
    snapp_calls = {"count": 0}
    tapsi_calls = {"count": 0}

    def fake_urlopen(request, timeout=30):
        if request.full_url.startswith(fetch.NESHAN_URL):
            return FakeResponse({"rows": [{"elements": [{"duration": {"value": 600}}]}]})
        if request.full_url == fetch.SNAPP_URL:
            snapp_calls["count"] += 1
            return FakeResponse({"data": {"services": [{"category_id": 1, "price": {"final": 1000000}}]}})
        if request.full_url == fetch.TAPSI_URL:
            tapsi_calls["count"] += 1
            raise _http_error(500, {"error": "boom"})
        raise AssertionError(f"unexpected URL {request.full_url}")

    monkeypatch.setattr(common.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr("sys.argv", ["fetch.py", str(origins)])
    fetch.main()
    assert snapp_calls["count"] == 1
    assert tapsi_calls["count"] == 1
    assert capsys.readouterr().out.strip() == ""
