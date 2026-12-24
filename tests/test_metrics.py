import threading
import time
import urllib.request
from http.server import ThreadingHTTPServer

from prometheus_client import generate_latest

from traffic_oracle.fetch import DURATION
import traffic_oracle.serve as serve
from traffic_oracle.serve import _MetricsHandler


def test_record_travel_duration_exports_sample():
    DURATION.labels("home", "work").set(1234)
    body = generate_latest().decode()
    assert "traffic_oracle_travel_duration_seconds" in body
    assert 'origin="home"' in body
    assert 'destination="work"' in body


def test_metrics_endpoint_is_fast():
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _MetricsHandler)
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    time.sleep(0.05)

    start = time.time()
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/metrics", timeout=1) as resp:
        body = resp.read()
    elapsed = time.time() - start

    httpd.shutdown()
    assert resp.status == 200
    assert elapsed < 0.5
    assert b"traffic_oracle" in body


def test_healthz_endpoint_is_fast():
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _MetricsHandler)
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    time.sleep(0.05)

    with urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=1) as resp:
        assert resp.status == 200
        assert resp.read() == b"ok\n"

    httpd.shutdown()


def test_shutdown_from_background_thread_unblocks_serve_forever():
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _MetricsHandler)
    started = threading.Event()

    def run_server():
        started.set()
        httpd.serve_forever()

    thread = threading.Thread(target=run_server, daemon=True)
    thread.start()
    started.wait(timeout=1)

    start = time.time()
    threading.Thread(target=httpd.shutdown, daemon=True).start()
    thread.join(timeout=2)

    assert not thread.is_alive()
    assert time.time() - start < 1.5


def test_boot_does_not_schedule_immediate_second_refresh(monkeypatch):
    calls = []

    def fake_run(*args, **kwargs):
        calls.append(time.time())
        time.sleep(0.15)

    monkeypatch.setattr(serve, "run", fake_run)
    monkeypatch.setattr(serve, "read_pairs", lambda path: [])
    serve.LAST_FETCH = time.time()
    serve.STOP.clear()
    threading.Thread(target=serve.refresh_loop, daemon=True).start()
    threading.Thread(target=serve.refresh_metrics, daemon=True).start()
    time.sleep(2.5)
    serve.STOP.set()
    assert len(calls) == 1