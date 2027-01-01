import logging
import os
import signal
import threading
import time
from datetime import datetime
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from .api import make_api_handler
from .ingest import ingest
from .saved_catalog import DEFAULT_CATALOG_PATH

log = logging.getLogger(__name__)
FRONTEND_DIR = Path(__file__).resolve().parents[1] / "frontend"
FRONTEND_ASSETS = {
    "": ("index.html", "text/html; charset=utf-8"),
    "/assets/app.css": ("assets/app.css", "text/css; charset=utf-8"),
    "/assets/views.css": ("assets/views.css", "text/css; charset=utf-8"),
    "/assets/app.js": ("assets/app.js", "text/javascript; charset=utf-8"),
    "/assets/filters.js": ("assets/filters.js", "text/javascript; charset=utf-8"),
}


def due_week(now, weekday=0, hour=6):
    """Catch up once in the current ISO week after its configured local time."""
    if now.weekday() < weekday or (now.weekday() == weekday and now.hour < hour):
        return None
    iso = now.isocalendar()
    return f"{iso.year}-W{iso.week:02}"


def make_handler(repo, *, api_only=False, saved_catalog=None, catalog_fallback=None):
    api_handler = make_api_handler(repo, saved_catalog=saved_catalog, catalog_fallback=catalog_fallback)
    if api_only:
        return api_handler

    class BundledHandler(api_handler):
        def do_GET(self):
            asset = FRONTEND_ASSETS.get(urlparse(self.path).path.rstrip("/"))
            if asset is None:
                return super().do_GET()
            filename, mime = asset
            try:
                body = (FRONTEND_DIR / filename).read_bytes()
            except OSError:
                log.exception("Could not read bundled frontend asset: %s", filename)
                return self.send_json({"error": "Internal server error"}, 500)
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

    return BundledHandler


def serve(repo, city, host, port, prices=None, *, retailers=("willys",), api_only=False,
          saved_catalog=None):
    zone = ZoneInfo(os.getenv("SCHEDULE_TIMEZONE", "Europe/Stockholm"))
    weekday, hour = int(os.getenv("FETCH_WEEKDAY", "0")), int(os.getenv("FETCH_HOUR", "6"))
    if not 0 <= weekday <= 6 or not 0 <= hour <= 23:
        raise ValueError("FETCH_WEEKDAY must be 0..6 and FETCH_HOUR 0..23")
    stop = threading.Event()

    def scheduler():
        initial = set(retailers) if os.getenv("FETCH_ON_START", "true").lower() == "true" else set()
        retry_at = dict.fromkeys(retailers, 0.0)
        while not stop.is_set():
            week = due_week(datetime.now(zone), weekday, hour)
            for retailer in retailers:
                if stop.is_set():
                    break
                try:
                    if time.monotonic() < retry_at[retailer]:
                        continue
                    if retailer in initial or (week and not repo.successful_week(week, city, retailer=retailer)):
                        result = ingest(repo, city, week, prices=prices, retailer=retailer)
                        if result["status"] == "success":
                            initial.discard(retailer)
                        else:
                            initial.add(retailer)
                            retry_at[retailer] = time.monotonic() + 3600
                except Exception:
                    log.exception("Scheduled %s fetch failed; retry in one hour", retailer)
                    retry_at[retailer] = time.monotonic() + 3600
            stop.wait(30)

    server = ThreadingHTTPServer((host, port), make_handler(
        repo, api_only=api_only, saved_catalog=saved_catalog, catalog_fallback=DEFAULT_CATALOG_PATH))
    server.timeout = 1
    def shutdown(*_):
        stop.set()
    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)
    worker = None
    if saved_catalog is None:
        worker = threading.Thread(target=scheduler, name="weekly-fetcher", daemon=True)
        worker.start()
        log.info("API listening at %s:%s; weekly fetch for %s, weekday=%s hour=%s %s",
                 host, port, ", ".join(retailers), weekday, hour, zone)
    else:
        log.info("API listening at %s:%s; saved catalog %s; collection disabled", host, port, saved_catalog)
    if saved_catalog is None and "willys" in retailers:
        log.info("Willys prices from %s", f"leaflet images ({prices.model}, ${prices.budget:.2f}/week cap)"
                 if prices else "page text suggestions")
    try:
        while not stop.is_set():
            server.handle_request()
    finally:
        server.server_close()
        if worker is not None:
            worker.join(timeout=10)
