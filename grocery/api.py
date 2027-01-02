import json
import logging
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlparse

from .catalog import catalog, without_expired_offers
from .saved_catalog import load_catalog

log = logging.getLogger(__name__)


def make_api_handler(repo, *, saved_catalog=None, catalog_fallback=None):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            parsed = urlparse(self.path)
            query = parse_qs(parsed.query)
            try:
                limit = max(1, min(100, int(query.get("limit", ["20"])[0])))
                offset = max(0, int(query.get("offset", ["0"])[0]))
                path = parsed.path.rstrip("/")
                if path == "/api/catalog":
                    if saved_catalog is not None:
                        return self.send_json(load_catalog(saved_catalog))
                    document = catalog(repo)
                    if (document["last_observed_at"] is None and catalog_fallback is not None
                            and catalog_fallback.is_file()):
                        return self.send_json(load_catalog(catalog_fallback))
                    return self.send_json(without_expired_offers(document))
                if path == "/health":
                    with repo.connect() as db:
                        db.execute("SELECT 1").fetchone()
                    return self.send_json({"status": "ok"})
                if path == "/api/changes":
                    rows = repo.changes(max(0, int(query.get("after", ["0"])[0])), limit)
                    return self.send_json({"items": rows, "next_cursor": rows[-1]["sequence"] if rows else int(query.get("after", ["0"])[0])})
                if path.startswith("/api/snapshots/"):
                    doc = repo.snapshot(path.rsplit("/", 1)[1])
                    return self.send_json(doc or {"error": "Snapshot not found"}, 200 if doc else 404)
                kind = path.removeprefix("/api/")
                if path.startswith("/api/") and kind in {"stores", "snapshots", "runs"}:
                    rows = repo.documents(kind, limit, offset, query.get("store_id", [None])[0])
                    if kind == "snapshots":
                        rows = [{k: v for k, v in row.items()
                                 if k not in {"pages", "raw_html", "offers", "raw_campaign_pages",
                                              "raw_offer_cards"}} for row in rows]
                    return self.send_json({"items": rows, "limit": limit, "offset": offset})
                return self.send_json({"error": "Not found", "routes": ["/health", "/api/stores", "/api/snapshots", "/api/snapshots/{id}", "/api/runs", "/api/changes?after=0"]}, 404)
            except ValueError as error:
                self.send_json({"error": str(error)}, 400)
            except Exception:
                log.exception("Request failed")
                self.send_json({"error": "Internal server error"}, 500)

        def send_json(self, data, status=200):
            body = json.dumps(data, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    return Handler
