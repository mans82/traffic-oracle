import logging
import os
import signal
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from traffic_oracle.common import app_version, read_pairs, setup
from traffic_oracle.fetch import HISTORY_PATH, TOKEN_PATH, run

log = logging.getLogger("traffic_oracle")
REFRESH_LOCK = threading.Lock()
LAST_FETCH = 0.0
ROOT = Path(__file__).resolve().parents[1]
STOP = threading.Event()


def min_fetch_interval_seconds():
    seconds = int(os.environ.get("METRICS_UPDATE_INTERVAL_SECONDS", "60"))
    if seconds <= 0:
        raise ValueError("METRICS_UPDATE_INTERVAL_SECONDS must be positive")
    return seconds


def refresh_metrics():
    global LAST_FETCH
    with REFRESH_LOCK:
        LAST_FETCH = time.time()
        log.info("refreshing metrics from external APIs")
        try:
            run(read_pairs(ROOT / "origins.yaml"), ROOT / TOKEN_PATH, ROOT / HISTORY_PATH)
        except Exception:
            log.exception("metrics refresh failed")


def refresh_loop():
    while not STOP.wait(1):
        if time.time() - LAST_FETCH >= min_fetch_interval_seconds():
            refresh_metrics()


class _MetricsHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/healthz":
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"ok\n")
            return
        if self.path != "/metrics":
            self.send_error(404)
            return
        payload = generate_latest()
        self.send_response(200)
        self.send_header("Content-Type", CONTENT_TYPE_LATEST)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, format, *args):
        log.debug("%s - %s", self.address_string(), format % args)


def main():
    global LAST_FETCH
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    setup()
    interval = min_fetch_interval_seconds()
    port = int(os.environ.get("METRICS_PORT", "8080"))
    LAST_FETCH = time.time()
    refresher = threading.Thread(target=refresh_loop, name="metrics-refresh", daemon=True)
    refresher.start()
    threading.Thread(target=refresh_metrics, name="metrics-refresh-initial", daemon=True).start()

    server = ThreadingHTTPServer(("0.0.0.0", port), _MetricsHandler)

    def stop(*_):
        log.info("shutting down")
        STOP.set()
        threading.Thread(target=server.shutdown, name="metrics-shutdown", daemon=True).start()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    log.info(
        "Traffic Oracle fetcher version %s on :%d (/metrics, /healthz); update interval %d seconds",
        app_version(),
        port,
        interval,
    )
    server.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())