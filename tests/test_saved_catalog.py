import json
import tempfile
import threading
import unittest
import urllib.request
from contextlib import redirect_stdout
from datetime import datetime
from http.server import ThreadingHTTPServer
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from grocery.__main__ import main
from grocery.catalog import catalog, page_key, without_expired_offers
from grocery.parser import parse_page
from grocery.saved_catalog import export_catalog, load_catalog
from grocery.service import make_handler, serve
from grocery.storage import Repository


class SavedCatalogTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.repo = Repository(self.root / "source.db")
        self.path = self.root / "shared" / "catalog.json"
        self.empty = Repository(self.root / "fresh-checkout.db")

    def seed_image_prices(self):
        self.repo.save_store({"id": "willys:1", "name": "Willys Test", "city": "Södertälje",
                              "formatted_address": "Testvägen 1"})
        document = {"id": "snapshot-1", "store_id": "willys:1", "source_hash": "source-1",
                    "title": "Test leaflet", "source_url": "https://reklamblad.willys.se/willys/1/",
                    "pages": [parse_page(1, "TESTVARA GARANT • 500g")]}
        self.repo.save_snapshot(document, "2026-11-30T06:00:00+00:00", {
            "config_id": "vision-test", "pages": [{"page": 1, "image_sha256": "image-1"}]})
        price = {"amount_ore": 4990, "quantity": 1, "unit": "förp",
                 "membership_required": True, "deposit_additional": False}
        self.repo.save_page_extraction(page_key("image-1", "vision-test"), {
            "status": "complete", "model": "vision-test", "offers": [
                {**price, "title": "Skivad ost", "uncertainty": "",
                 "alternatives": [{**price, "amount_ore": 9000, "quantity": 2}]},
                {**price, "title": "Oläsligt pris", "amount_ore": None,
                 "uncertainty": "Price unreadable", "alternatives": []}]})

    def start_server(self, **options):
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.empty, **options))
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_port}"

    def test_export_is_portable_and_deterministic_with_price_evidence(self):
        self.seed_image_prices()
        expected = catalog(self.repo)
        result = export_catalog(self.repo, self.path)
        self.assertEqual((result["items"], result["priced_items"], result["stores"]), (2, 1, 1))
        saved = self.path.read_bytes()
        export_catalog(self.repo, self.path)
        self.assertEqual(saved, self.path.read_bytes())
        self.assertIn("Oläsligt".encode("utf-8"), saved)
        loaded = load_catalog(self.path)
        for field in ("items", "stores", "last_observed_at", "last_run"):
            self.assertEqual(loaded[field], expected[field])
        base = self.start_server(saved_catalog=self.path)
        with urllib.request.urlopen(base + "/api/catalog") as response:
            self.assertEqual(json.load(response), loaded)
        self.assertEqual(self.empty.documents("snapshots"), [])

    def test_empty_database_falls_back_but_live_data_takes_precedence(self):
        self.seed_image_prices()
        export_catalog(self.repo, self.path)
        base = self.start_server(catalog_fallback=self.path)
        with urllib.request.urlopen(base + "/api/catalog") as response:
            self.assertEqual(json.load(response)["catalog_source"], "saved_file")
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.repo, catalog_fallback=self.path))
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        with urllib.request.urlopen(f"http://127.0.0.1:{server.server_port}/api/catalog") as response:
            self.assertEqual(json.load(response), catalog(self.repo))

    def test_empty_export_and_failed_replace_preserve_previous_file(self):
        self.seed_image_prices()
        export_catalog(self.repo, self.path)
        original = self.path.read_bytes()
        with self.assertRaisesRegex(ValueError, "No offers"):
            export_catalog(self.empty, self.path)
        with patch("grocery.saved_catalog.os.replace", side_effect=OSError("disk error")):
            with self.assertRaises(OSError):
                export_catalog(self.repo, self.path)
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(list(self.path.parent.glob(".catalog-*.tmp")), [])

    def test_expiry_uses_stockholm_day_and_respects_timestamp_offsets(self):
        items = [
            {"id": "yesterday", "valid_until": "2027-01-03"},
            {"id": "today", "valid_until": "2027-01-04"},
            {"id": "ended", "valid_until": "2027-01-03T23:59:59+01:00"},
            {"id": "still valid", "valid_until": "2027-01-03T23:00:00Z"},
            {"id": "page date only", "page_date_ranges": [{"to": "2027-01-03"}]},
            {"id": "unknown", "valid_until": None},
            {"id": "invalid", "valid_until": "unavailable"},
        ]
        result = without_expired_offers({"items": items},
                                       now=datetime.fromisoformat("2027-01-03T23:00:00Z"))
        self.assertEqual([item["id"] for item in result["items"]],
                         ["today", "still valid", "page date only", "unknown", "invalid"])

    def test_export_omits_expired_offers_even_when_none_remain(self):
        self.seed_image_prices()
        document = catalog(self.repo)
        document["items"][0]["valid_until"] = "2000-01-01"
        with patch("grocery.saved_catalog.catalog", return_value=document):
            result = export_catalog(self.repo, self.path)
            self.assertEqual((result["items"], result["expired_omitted"]), (1, 1))
            self.assertEqual(json.loads(self.path.read_text(encoding="utf-8"))["items"], document["items"][1:])
            document["items"][1]["valid_until"] = "2000-01-01T23:59:59+01:00"
            result = export_catalog(self.repo, self.path)
        self.assertEqual((result["items"], result["expired_omitted"]), (0, 2))
        self.assertEqual(load_catalog(self.path)["items"], [])
        self.assertIsNotNone(self.repo.snapshot("snapshot-1"))

    def test_existing_saved_and_live_catalogs_hide_expired_offers_on_read(self):
        self.seed_image_prices()
        export_catalog(self.repo, self.path)
        saved = json.loads(self.path.read_text(encoding="utf-8"))
        saved["items"][0]["valid_until"] = "2000-01-01"
        self.path.write_text(json.dumps(saved), encoding="utf-8")
        for options in ({"saved_catalog": self.path}, {"catalog_fallback": self.path}, {}):
            with self.subTest(options=options):
                document = saved if not options else {**saved, "last_observed_at": None}
                with patch("grocery.api.catalog", return_value=document):
                    base = self.start_server(**options)
                    with urllib.request.urlopen(base + "/api/catalog") as response:
                        self.assertEqual(json.load(response)["items"], saved["items"][1:])
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8")), saved)

    def test_saved_mode_skips_credentials_and_scheduler(self):
        self.seed_image_prices()
        with patch("sys.argv", ["grocery", "--db", self.repo.path, "catalog-export", "--output", str(self.path)]):
            with redirect_stdout(StringIO()):
                self.assertEqual(main(), 0)
        with (patch("sys.argv", ["grocery", "--db", self.empty.path, "serve", "--saved-catalog", str(self.path)]),
              patch("grocery.__main__.image_prices.from_settings", side_effect=AssertionError("credentials requested")),
              patch("grocery.__main__.serve") as start):
            self.assertEqual(main(), 0)
            self.assertEqual(start.call_args.kwargs["saved_catalog"], str(self.path))
        with (patch("grocery.service.ThreadingHTTPServer") as server,
              patch("grocery.service.signal.signal"),
              patch("grocery.service.threading.Thread", side_effect=AssertionError("scheduler started"))):
            server.return_value.handle_request.side_effect = KeyboardInterrupt
            with self.assertRaises(KeyboardInterrupt):
                serve(self.empty, "Södertälje", "127.0.0.1", 0, saved_catalog=self.path)
            server.return_value.server_close.assert_called_once()

    def test_older_saved_file_gains_municipalities_and_api_filters_by_them(self):
        self.seed_image_prices()
        self.repo.save_store({"id": "willys:2", "name": "Willys Nacka", "city": "Nacka",
                              "formatted_address": "Forumvägen 1, 131 53 Nacka"})
        self.repo.save_snapshot({"id": "snapshot-2", "store_id": "willys:2", "source_hash": "source-1",
                                 "title": "Test leaflet", "source_url": "https://reklamblad.willys.se/willys/1/",
                                 "pages": [parse_page(1, "TESTVARA GARANT • 500g")]}, "2026-11-30T06:00:00+00:00")
        export_catalog(self.repo, self.path)
        saved = json.loads(self.path.read_text(encoding="utf-8"))
        for store in saved["stores"] + [s for item in saved["items"] for s in item["stores"]]:
            store.pop("municipality")
        saved.pop("municipalities")
        self.path.write_text(json.dumps(saved), encoding="utf-8")

        base = self.start_server(saved_catalog=self.path)
        with urllib.request.urlopen(base + "/api/catalog") as response:
            self.assertEqual(json.load(response)["municipalities"],
                             [{"name": "Nacka", "stores": 1}, {"name": "Södertälje", "stores": 1}])
        with urllib.request.urlopen(base + "/api/catalog?municipality=Nacka") as response:
            local = json.load(response)
        self.assertEqual([s["id"] for s in local["stores"]], ["willys:2"])
        self.assertTrue(local["items"])
        self.assertTrue(all([s["id"] for s in item["stores"]] == ["willys:2"] for item in local["items"]))
        with self.assertRaises(urllib.error.HTTPError) as failure:
            urllib.request.urlopen(base + "/api/catalog?municipality=Narnia").close()
        self.assertEqual(failure.exception.code, 400)
        failure.exception.close()

    def test_live_catalog_is_cached_until_stored_data_changes(self):
        self.seed_image_prices()
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.repo))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        url = f"http://127.0.0.1:{server.server_port}/api/catalog"
        with patch("grocery.api.catalog", wraps=catalog) as build:
            for _ in range(2):
                urllib.request.urlopen(url).close()
            self.assertEqual(build.call_count, 1)
            self.repo.save_store({"id": "willys:1", "name": "Willys Test", "city": "Södertälje",
                                  "formatted_address": "Testvägen 1, 151 38 Södertälje"})
            urllib.request.urlopen(url).close()
            self.assertEqual(build.call_count, 2)

    def test_invalid_saved_file_is_rejected(self):
        self.path.parent.mkdir()
        for document in ({"items": [], "stores": []},
                         {"saved_catalog_version": 1, "items": [], "stores": []},
                         {"saved_catalog_version": 1, "items": ["invalid"], "stores": [],
                          "last_observed_at": None, "last_run": None}):
            self.path.write_text(json.dumps(document), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_catalog(self.path)
