import json
import tempfile
import threading
import unittest
import urllib.request
from contextlib import redirect_stdout
from datetime import datetime
from functools import partial
from html import escape
from http.server import ThreadingHTTPServer
from io import StringIO
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

from grocery.__main__ import main
from grocery.ingest import STORES_URL, discover, ingest
from grocery.catalog import catalog, for_municipality
from grocery.catalog_review import import_catalog_review
from grocery.hemkop import STORES_URL as HEMKOP_STORES_URL
from grocery.ica import STORES_URL as ICA_STORES_URL
from grocery.image_prices import ImagePricer
from grocery.lidl import ORIGIN as LIDL_ORIGIN, STORES_URL as LIDL_STORES_URL
from grocery.parser import extract_settings, parse_leaflet, parse_page
from grocery.review import export_review
from grocery.service import due_week, make_handler
from grocery.storage import Repository
from tests.fixtures.jula import jula_pages
from tests.fixtures.oob import oob_pages
from tests.fixtures.rusta import rusta_pages

FIXTURES = Path(__file__).parent / "fixtures"


class CollectorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = Repository(Path(self.temp.name) / "test.db")
        self.stores = (FIXTURES / "stores.json").read_text(encoding="utf8")
        self.html = (FIXTURES / "leaflet.html").read_text(encoding="utf8")

    def get(self, url):
        return self.stores if url == STORES_URL else self.html

    def start_http_server(self, *, api_only=False):
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.repo, api_only=api_only))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_port}"

    def test_real_source_structure_and_discovery(self):
        stores = discover(json.loads(self.stores), "So\u0308derta\u0308lje")
        self.assertEqual({s["store_id"] for s in stores}, {"2138", "2284", "2229"})
        self.assertTrue(all(s["formatted_address"] for s in stores))
        doc = parse_leaflet(self.html)
        self.assertEqual(len(doc["pages"]), 13)
        first = doc["pages"][0]
        self.assertEqual(first["offers"][0]["title_candidate"], "HUSHÅLLSOST ARLA")
        self.assertEqual(first["price_candidates"][0]["amount_ore_candidate"], 6990)
        self.assertEqual(first["declared_validity_ranges"][0]["from"], "2026-11-16")
        self.assertTrue(all(o["price_ore"] is None for p in doc["pages"] for o in p["offers"]))
        self.assertIn("Sveriges billigaste matkasse", first["search_text"])

    def test_price_traps_and_evidence(self):
        p = parse_page(1, "2 FÖR 50 00 VARA GARANT • 500g Jämförpris 50:00 kr/kg Lägsta 30-dgrspris 39:90 kr SPARA 29:80 Max 3 köp/hushåll +pant")
        self.assertEqual(len(p["price_candidates"]), 1)
        self.assertEqual(p["price_candidates"][0]["quantity_candidate"], 2)
        self.assertEqual({e["kind"] for e in p["evidence"]}, {"comparison_price", "historical_price", "savings", "purchase_limit", "deposit"})
        reversed_price = parse_page(1, "2 FÖR 00 25 DADLAR LYNA • 200g")
        self.assertIsNone(reversed_price["price_candidates"][0]["amount_ore_candidate"])

    def test_schema_drift_is_failure(self):
        for html in ["<html>blocked</html>", 'window.staticSettings={"pageTexts":[]}', 'window.staticSettings={"pageTexts":["abc"],"pages":[]}']:
            with self.assertRaises(ValueError):
                extract_settings(html)

    def test_idempotency_changes_and_revision(self):
        a = ingest(self.repo, "Södertälje", "2026-W47", get=self.get)
        b = ingest(self.repo, "Södertälje", "2026-W47", get=self.get)
        self.assertEqual(a["status"], "success")
        self.assertTrue(all(not s["created"] for s in b["stores"]))
        self.assertEqual(len(self.repo.changes()), 3)
        self.assertTrue(self.repo.successful_week("2026-W47", "Södertälje"))
        self.assertFalse(self.repo.successful_week("2026-W47", "Stockholm"))
        self.html = self.html.replace("HUSHÅLLSOST", "ANNAN OST")
        c = ingest(self.repo, "Södertälje", get=self.get)
        self.assertTrue(all(s["created"] for s in c["stores"]))
        self.assertEqual(len(self.repo.changes(after=3)), 3)

    def test_partial_failure_preserves_good_stores(self):
        def get(url):
            if "/2284/" in url:
                raise ValueError("test upstream failure")
            return self.get(url)
        result = ingest(self.repo, "Södertälje", get=get)
        self.assertEqual(result["status"], "partial")
        self.assertEqual(len(self.repo.changes()), 2)
        self.assertEqual(len(result["errors"]), 1)

    def test_no_stores_and_lock(self):
        result = ingest(self.repo, "Unknown", get=self.get)
        self.assertEqual(result["status"], "failed")
        self.assertTrue(self.repo.acquire(100))
        self.assertFalse(self.repo.acquire(101))
        self.assertTrue(self.repo.acquire(3701))
        self.repo.release()

    def test_scheduler_local_time_and_year(self):
        zone = ZoneInfo("Europe/Stockholm")
        self.assertIsNone(due_week(datetime(2026, 11, 16, 5, tzinfo=zone)))
        self.assertEqual(due_week(datetime(2026, 11, 16, 6, tzinfo=zone)), "2026-W47")
        self.assertEqual(due_week(datetime(2027, 1, 1, 12, tzinfo=zone)), "2026-W53")

    def test_read_api(self):
        result = ingest(self.repo, "Södertälje", get=self.get)
        base_url = self.start_http_server()
        def get(path):
            with urllib.request.urlopen(base_url + path) as r:
                return json.load(r)
        self.assertEqual(get("/health")["status"], "ok")
        self.assertEqual(len(get("/api/stores")["items"]), 3)
        self.assertEqual(get("/api/changes?after=1")["next_cursor"], 3)
        self.assertNotIn("raw_html", get("/api/snapshots")["items"][0])
        snapshot = get("/api/snapshots/" + result["stores"][0]["snapshot_id"])
        self.assertEqual(len(snapshot["pages"]), 13)
        self.assertIn("last_seen", snapshot)
        listing = get("/api/catalog")
        self.assertEqual(len(listing["stores"]), 3)
        with urllib.request.urlopen(base_url + "/") as response:
            self.assertIn("text/html", response.headers["Content-Type"])
            self.assertIn(b'id="products"', response.read())
        for path, content_type in [("/assets/app.css", "text/css"), ("/assets/app.js", "text/javascript")]:
            with urllib.request.urlopen(base_url + path) as response:
                self.assertIn(content_type, response.headers["Content-Type"])

    def test_api_only_omits_ui_and_preserves_api_responses(self):
        result = ingest(self.repo, "Södertälje", get=self.get)
        bundled_url = self.start_http_server()
        api_only_url = self.start_http_server(api_only=True)
        for path in ("/", "/assets/app.css", "/assets/app.js"):
            with self.subTest(path=path):
                with self.assertRaises(HTTPError) as failure:
                    urllib.request.urlopen(api_only_url + path).close()
                with failure.exception as response:
                    self.assertEqual(response.code, 404)
                    self.assertEqual(response.headers.get_content_type(), "application/json")
                    self.assertEqual(json.load(response)["error"], "Not found")

        snapshot_path = "/api/snapshots/" + result["stores"][0]["snapshot_id"]
        for path in ("/health", "/api/catalog", "/api/stores?limit=1&offset=1", "/api/runs",
                     "/api/snapshots", snapshot_path, "/api/changes?after=1&limit=1"):
            with self.subTest(path=path):
                with (urllib.request.urlopen(bundled_url + path) as bundled,
                      urllib.request.urlopen(api_only_url + path) as api_only):
                    self.assertEqual(api_only.headers.get_content_type(), "application/json")
                    self.assertEqual(json.load(api_only), json.load(bundled))

    def test_catalog_groups_stores_and_keeps_price_uncertainty(self):
        ingest(self.repo, "Södertälje", get=self.get)
        data = catalog(self.repo)
        self.assertEqual(len(data["items"]), 125)
        self.assertFalse(any(item["title"].startswith("FÖR ") for item in data["items"]))
        self.assertFalse(any(item["title"] in {"EGYPTEN", "SPANIEN", "TYSKLAND"} for item in data["items"]))
        cheese = next(item for item in data["items"] if item["title"] == "HUSHÅLLSOST ARLA")
        self.assertEqual(len(cheese["stores"]), 3)
        self.assertEqual(cheese["price"]["amount_ore"], 6990)
        self.assertEqual(cheese["price"]["unit"], "kg")
        self.assertEqual(cheese["price"]["status"], "unverified")
        self.assertTrue(all("?page=1" in s["leaflet_url"] for s in cheese["stores"]))
        self.assertTrue(any(item["price"] is None for item in data["items"]))
        self.html = self.html.replace("HUSHÅLLSOST", "ANNAN OST")
        ingest(self.repo, "Södertälje", get=self.get)
        latest = catalog(self.repo)
        self.assertEqual(len(latest["items"]), 125)
        self.assertFalse(any(item["title"] == "HUSHÅLLSOST ARLA" for item in latest["items"]))

    def test_empty_catalog(self):
        result = catalog(self.repo)
        self.assertEqual(result["items"], [])
        self.assertIsNone(result["last_observed_at"])

    def hemkop_get(self, rows, page_size=1):
        stores = [
            {"storeId": "4640", "name": "Hemköp Södertälje Ellbe Livs",
             "address": {"town": "Södertälje", "formattedAddress": "Bragevägen 14, 152 49 Södertälje"},
             "flyerURL": "https://hemkop.eo.se/hkp/4640.pdf"},
            {"storeId": "4605", "name": "Hemköp Huddinge Centrum", "address": {"town": "Huddinge"}},
        ]

        def get(url):
            if url == HEMKOP_STORES_URL:
                return json.dumps(stores)
            parts = urlsplit(url)
            self.assertEqual((parts.netloc, parts.path), ("www.hemkop.se", "/search/campaigns/offline"))
            params = parse_qs(parts.query)
            page = int(params.pop("page")[0])
            self.assertEqual(params, {"q": ["4640"], "type": ["PERSONAL_GENERAL"], "size": ["100"]})
            return json.dumps({
                "pagination": {"currentPage": page, "pageSize": page_size,
                               "numberOfPages": (len(rows) + page_size - 1) // page_size,
                               "totalNumberOfResults": len(rows)},
                "results": rows[page * page_size:(page + 1) * page_size],
            })
        return get

    def hemkop_product(self, code, title, label, **fields):
        return {"price": "999 kr", "ranking": 123.4, "potentialPromotions": [{
            "code": code, "name": title, "mainProductCode": code + "_ST",
            "productCodes": None, "brands": None, "campaignType": "GENERAL", "cartLabel": label,
            "startDate": "21/12-2026", "endDate": "27/12-2027", "validUntil": 1798412399000,
            **fields,
        }]}

    def lidl_pages(self):
        city = "/s/sv-SE/butiker/soedertaelje/"
        first = "/c/store/veckans-frukt-groent/a123"
        second = "/c/store/lidl-plus-erbjudanden/a456"
        category_links = f'<a href="{first}">Frukt</a><a href="{second}">Lidl Plus</a>'
        pages = {LIDL_STORES_URL: f'<a href="{city}">Södertälje</a>',
                 LIDL_ORIGIN + "/": category_links + category_links}
        detail_links = []
        for store, street, number, postal, name in [
            ("SE00253", "Bergaholmsvägen", "7", "152 42", "Weda"),
            ("SE00315", "Brolundavägen", "21", "151 60", "Blombacka"),
        ]:
            path = f"{city}{store.lower()}/"
            detail_links.append(f'<a href="{path}">{name}</a>')
            payload = [
                {"objectNumber": 1, "storeName": 2, "address": 3, "marketingData": 4, "nearbyStores": 10},
                store, f"Södertälje {name}", {"city": 5, "streetName": 6, "streetNumber": 7, "zip": 8},
                {"offerRegion": 9}, "Södertälje", street, number, postal, 7, [],
            ]
            pages[LIDL_ORIGIN + path] = f'<script id="__NUXT_DATA__" data-src="{path}_payload.json"></script>'
            pages[LIDL_ORIGIN + path + "_payload.json"] = json.dumps(payload)
        pages[LIDL_ORIGIN + city] = "".join(detail_links)
        price = {"currencyCode": "SEK", "price": 13.90, "startDate": "2026-12-07T15:00:00Z",
                 "endDate": "2026-12-27T22:59:59Z", "basePrice": {"text": "/kg"}}
        member = {**price, "price": 9.90, "basePrice": {"text": "19,80 kr/kg"}, "packaging": {"text": "500 g"}}
        card = {"itemId": 123, "productId": 123, "title": "Apelsiner", "storeStartDate": 1797807600,
                "storeEndDate": 1798412399, "canonicalPath": "/p/apelsiner/p123",
                "keyfacts": {"description": "<li>Max 2 f&ouml;rp.</li>"},
                "regionsV2": {"7": {"status": "ONLINE", "regionPriceId": "2"}},
                "regionsPrices": {"1": {"currentPrice": {**price, "price": 100}},
                                  "2": {"currentPrice": price, "currentLidlPlusPrice": {"price": member},
                                        "futureLidlPlusPrices": [{"price": {"price": {
                                            **member, "startDate": "2027-01-01T00:00:00Z",
                                            "endDate": "2027-01-07T00:00:00Z"}}}]}},
                }
        unpriced = {**card, "itemId": 456, "productId": 456, "title": "Angus Striploin",
                    "canonicalPath": "/p/angus-striploin/p456", "regionsV2": {"7": {"status": "ONLINE"}},
                    "regionsPrices": None}
        markup = [f'<div data-grid-data="{escape(json.dumps(c), quote=True)}"></div>' for c in (card, unpriced)]
        pages[LIDL_ORIGIN + first] = "".join(markup)
        pages[LIDL_ORIGIN + second] = markup[0]
        return pages

    def ica_offer_page(self, sid, offers, *, status=2):
        state = {"products": {"values": None}, "unused": None,
                 "epi": {"jsonData": {"storeInfoModel": {"storeId": sid}}},
                 "offers": {"weeklyOffersStatus": status, "weeklyOffers": offers,
                            "personalOffers": [{"id": "private"}]}}
        payload = json.dumps(state).replace('"values": null', '"values": new Map([])')
        payload = payload.replace('"unused": null', '"unused": undefined')
        return f"<script>window.__INITIAL_DATA__ = {payload};</script>"

    def ica_pages(self, offers):
        rows = []
        pages = {}
        for sid, slug, town, profile, format_path in [
            (16034, "maxi-moraberg-1003735", "Södertälje", "Maxi", "maxi"),
            (1356, "ica-nara-orren-1004351", "Södertälje", "Nära", "nara"),
            (991, "ica-supermarket-jarna-1234567", "Järna", "Supermarket", "supermarket"),
        ]:
            rows.append({"storeId": str(sid), "storeName": slug, "profile": profile,
                         "address": {"street": "Storgatan 1", "city": town, "postalCode": "15242"},
                         "bhsUrl": f"https://www.ica.se/butiker/{format_path}/sodertalje/{slug}/"})
            if town == "Södertälje":
                pages[f"https://www.ica.se/erbjudanden/{slug}/"] = self.ica_offer_page(sid, offers)
        state = {"SlimStores": {"slimStores": rows}}
        pages[ICA_STORES_URL] = f"<script>window.__INITIAL_DATA__ = {json.dumps(state)};</script>"
        return pages

    def ica_offers(self):
        return [
            {"id": "1", "details": {"name": "Apelsiner", "mechanicInfo": "14,90 kr/kg",
                                     "customerInformation": "undefined"},
             "traits": ["Butiksunikt"], "validTo": "2027-01-03T00:00:00", "comparisonPrice": "19:90/kg"},
            {"id": "2", "details": {"name": "Läsk", "mechanicInfo": "3 för 45 kr +pant",
                                     "packageInformation": "330 ml"},
             "traits": ["Stammis", "Butiksunikt"], "validTo": "2027-01-03T00:00:00",
             "restriction": "Max 1 köp/hushåll"},
            {"id": "3", "details": {"name": "Ris", "mechanicInfo": "25% rabatt"}, "traits": ["Stammis"]},
        ]

    def test_ica_collects_by_branch_and_preserves_advertised_terms(self):
        offers = self.ica_offers()
        pages = self.ica_pages(offers)
        result = ingest(self.repo, "So\u0308derta\u0308lje", get=pages.__getitem__, retailer="ica")
        self.assertEqual(result["status"], "success")
        self.assertEqual({(s["store_id"], s["offers"]) for s in result["stores"]}, {("ica:16034", 3), ("ica:1356", 3)})
        self.assertEqual({s["profile"] for s in self.repo.documents("stores")}, {"Maxi", "Nära"})
        snapshot = self.repo.snapshot(result["stores"][0]["snapshot_id"])
        self.assertEqual(snapshot["raw_weekly_offers"], offers)
        self.assertFalse(self.repo.image_extraction(snapshot["id"]))
        latest = catalog(self.repo)["items"]
        self.assertEqual(len(latest), 6)
        oranges = [i for i in latest if i["title"] == "Apelsiner"]
        self.assertEqual({i["stores"][0]["id"] for i in oranges}, {"ica:16034", "ica:1356"})
        orange = oranges[0]
        self.assertEqual(orange["price"], {"amount_ore": 1490, "quantity": 1, "unit": "kg",
                                           "membership_required": False, "status": "retailer_reported"})
        self.assertEqual(orange["description"], "undefined")
        soda = next(i for i in latest if i["title"] == "Läsk")
        self.assertEqual(soda["price"], {"amount_ore": 4500, "quantity": 3, "unit": None,
                                         "membership_required": True, "deposit_additional": True,
                                         "status": "retailer_reported"})
        self.assertIsNone(soda["valid_from"])
        self.assertEqual(soda["valid_until"], "2027-01-03")
        self.assertEqual(soda["purchase_limit"], "Max 1 köp/hushåll")
        self.assertIn(soda["offer_url"], pages)
        rice = next(i for i in latest if i["title"] == "Ris")
        self.assertIsNone(rice["price"])
        self.assertEqual(rice["source_text"], "25% rabatt · Stammis")

        second = ingest(self.repo, "Södertälje", get=self.ica_pages(list(reversed(offers))).__getitem__, retailer="ica")
        self.assertEqual(second["status"], "success")
        self.assertTrue(all(not s["created"] for s in second["stores"]))
        self.assertEqual(len(self.repo.changes()), 2)

    def test_county_collection_groups_stores_by_postcode_municipality(self):
        offers = self.ica_offers()[:1]
        rows, pages = [], {}
        for sid, slug, town, postal in [
            (16034, "maxi-moraberg-1003735", "Södertälje", "152 42"),
            (991, "ica-supermarket-jarna-1234567", "Järna", "15331"),
            (500, "ica-nacka-forum-1000500", "Nacka", "131 34"),
            (700, "ica-goteborg-1000700", "Göteborg", "41101"),
        ]:
            rows.append({"storeId": str(sid), "storeName": slug, "profile": "Maxi",
                         "address": {"street": "Storgatan 1", "city": town, "postalCode": postal},
                         "bhsUrl": f"https://www.ica.se/butiker/maxi/ort/{slug}/"})
            pages[f"https://www.ica.se/erbjudanden/{slug}/"] = self.ica_offer_page(sid, offers)
        rows.append({"storeId": "13418", "storeName": "ica-kvantum-liljeholmen", "profile": "Kvantum",
                     "address": {"street": "Liljeholmen", "city": "Stockholm", "postalCode": "11761"},
                     "bhsUrl": "https://icaliljeholmen.se/"})
        pages[ICA_STORES_URL] = ("<script>window.__INITIAL_DATA__ = "
                                 f"{json.dumps({'SlimStores': {'slimStores': rows}})};</script>")

        with self.assertLogs("grocery.ingest", level="WARNING"):
            result = ingest(self.repo, "Stockholms län", get=pages.__getitem__, retailer="ica")
        self.assertEqual(result["status"], "success")
        self.assertEqual([s["store"] for s in result["skipped_stores"]], ["ica:13418"])
        self.assertEqual({s["id"]: s["municipality"] for s in self.repo.documents("stores")},
                         {"ica:16034": "Södertälje", "ica:991": "Södertälje", "ica:500": "Nacka"})

        document = catalog(self.repo)
        self.assertEqual({m["name"]: m["stores"] for m in document["municipalities"]}, {"Nacka": 1, "Södertälje": 2})
        local = for_municipality(document, "Södertälje")
        self.assertEqual({s["id"] for s in local["stores"]}, {"ica:16034", "ica:991"})
        self.assertTrue(local["items"])
        self.assertTrue(all(s["municipality"] == "Södertälje" for i in local["items"] for s in i["stores"]))
        with self.assertRaises(ValueError):
            for_municipality(document, "Göteborg")

    def test_ica_incomplete_or_wrong_branch_page_preserves_previous_snapshots(self):
        pages = self.ica_pages(self.ica_offers())
        self.assertEqual(ingest(self.repo, "Södertälje", get=pages.__getitem__, retailer="ica")["status"], "success")
        pages["https://www.ica.se/erbjudanden/maxi-moraberg-1003735/"] = self.ica_offer_page(16034, [], status=1)
        pages["https://www.ica.se/erbjudanden/ica-nara-orren-1004351/"] = self.ica_offer_page(16034, [])
        with self.assertLogs("grocery.ingest", level="ERROR"):
            result = ingest(self.repo, "Södertälje", get=pages.__getitem__, retailer="ica")
        self.assertEqual(result["status"], "failed")
        errors = {item["store_id"]: item["error"] for item in result["errors"]}
        self.assertIn("not loaded", errors["ica:16034"])
        self.assertIn("does not match store", errors["ica:1356"])
        self.assertEqual(len(catalog(self.repo)["items"]), 6)
        self.assertEqual(len(self.repo.changes()), 2)

    def test_fetch_command_collects_all_matching_stores_by_default(self):
        hemkop_get = self.hemkop_get([self.hemkop_product("42", "Risgröt", "2 för 25 kr")])
        pages = {**self.lidl_pages(), **self.ica_pages(self.ica_offers()), **rusta_pages(), **oob_pages(), **jula_pages()}

        def get(url):
            if url in pages:
                return pages[url]
            return hemkop_get(url) if urlsplit(url).hostname == "www.hemkop.se" else self.get(url)

        output = StringIO()
        with (patch("sys.argv", ["grocery", "--db", self.repo.path, "--city", "Södertälje", "fetch"]),
              patch.dict("os.environ", {"PRICE_EXTRACTION": "text"}, clear=True),
              patch("grocery.__main__.ingest", partial(ingest, get=get)),
              redirect_stdout(output)):
            self.assertEqual(main(), 0)

        self.assertEqual({store["id"] for store in self.repo.documents("stores")},
                         {"willys:2138", "willys:2229", "willys:2284", "hemkop:4640", "lidl:SE00253", "lidl:SE00315",
                            "ica:16034", "ica:1356", "rusta:26", "rusta:100", "oob:34620", "jula:425"})
        self.assertEqual({run["retailer"] for run in json.loads(output.getvalue())["runs"]},
                           {"willys", "hemkop", "lidl", "ica", "rusta", "oob", "jula"})

    def test_lidl_collects_regional_prices_and_keeps_unpriced_items(self):
        pages = self.lidl_pages()
        fetched = []

        def get(url):
            fetched.append(url)
            return pages[url]

        result = ingest(self.repo, "So\u0308derta\u0308lje", get=get, retailer="lidl")
        self.assertEqual(result["status"], "success")
        self.assertEqual(len(set(fetched)), len(fetched))
        self.assertEqual({(s["store_id"], s["offers"]) for s in result["stores"]},
                         {("lidl:SE00253", 3), ("lidl:SE00315", 3)})
        snapshot = self.repo.snapshot(result["stores"][0]["snapshot_id"])
        self.assertEqual(snapshot["offer_region"], "7")
        self.assertEqual(len(snapshot["raw_offer_cards"]), 2)
        self.assertEqual(len(self.repo.changes()), 2)
        self.assertTrue(all(not s["created"] for s in ingest(
            self.repo, "Södertälje", get=pages.__getitem__, retailer="lidl")["stores"]))
        latest = catalog(self.repo)["items"]
        oranges = [i for i in latest if i["title"] == "Apelsiner"]
        self.assertEqual(len(oranges), 2)
        self.assertTrue(all({s["id"] for s in i["stores"]} == {"lidl:SE00253", "lidl:SE00315"} for i in oranges))
        self.assertEqual({(i["price"]["amount_ore"], i["price"]["unit"], i["price"]["membership_required"])
                          for i in oranges}, {(1390, "kg", False), (990, None, True)})
        self.assertTrue(all(i["valid_from"] == "2026-12-21" and i["offer_url"].endswith("/p123")
                            and i["purchase_limit"] == "Max 2 förp." for i in oranges))
        self.assertTrue(all(i["price"] is None for i in latest if i["title"] == "Angus Striploin"))

    def test_lidl_missing_category_cards_does_not_replace_saved_snapshots(self):
        pages = self.lidl_pages()
        result = ingest(self.repo, "Södertälje", get=pages.__getitem__, retailer="lidl")
        self.assertEqual(result["status"], "success")
        pages[LIDL_ORIGIN + "/c/store/lidl-plus-erbjudanden/a456"] = "<main>Unavailable</main>"
        with self.assertLogs("grocery.ingest", level="ERROR"):
            result = ingest(self.repo, "Södertälje", get=pages.__getitem__, retailer="lidl")
        self.assertEqual(result["status"], "failed")
        self.assertIn("No readable Lidl offer cards", result["errors"][0]["error"])
        self.assertEqual(len(self.repo.changes()), 2)

    def test_hemkop_paginated_offers_coexist_with_willys_and_its_review_pack(self):
        week, city = "2026-W52", "So\u0308derta\u0308lje"
        ingest(self.repo, city, week, get=self.get)
        self.assertFalse(self.repo.successful_week(week, city, retailer="hemkop"))
        rows = [self.hemkop_product("42", "Risgröt", "2 för 25 kr", price=25, qualifyingCount=2,
                                    campaignType="LOYALTY", redeemLimitLabel="Max 2 köp"),
                self.hemkop_product("43", "Naturgodis", "149,50 kr/kg", promotionType="SubtotalOrderPromotion")]
        run = ingest(self.repo, city, week, get=self.hemkop_get(rows), retailer="hemkop")
        self.assertEqual(run["status"], "success")
        self.assertTrue(self.repo.successful_week(week, city, retailer="hemkop"))
        saved, = run["stores"]
        self.assertEqual((saved["store_id"], saved["offers"]), ("hemkop:4640", 2))
        self.assertEqual(self.repo.changes()[-1]["snapshot_id"], saved["snapshot_id"])
        doc = self.repo.snapshot(saved["snapshot_id"])
        self.assertEqual(doc["source_type"], "campaigns")
        self.assertEqual([p["results"][0] for p in doc["raw_campaign_pages"]], rows)
        self.assertNotIn("pages", doc)
        self.assertIsNone(self.repo.image_extraction(saved["snapshot_id"]))
        data = catalog(self.repo)
        self.assertEqual(len(data["stores"]), 4)
        self.assertEqual(len(data["items"]), 127)
        rice = next(i for i in data["items"] if i["title"] == "Risgröt")
        candy = next(i for i in data["items"] if i["title"] == "Naturgodis")
        self.assertEqual(rice["price"], {"amount_ore": 2500, "quantity": 2, "unit": None,
                                         "membership_required": True, "status": "retailer_reported"})
        self.assertEqual(rice["purchase_limit"], "Max 2 köp")
        self.assertEqual(rice["valid_until"], "2026-12-27T23:59:59+01:00")
        self.assertEqual((candy["price"]["amount_ore"], candy["price"]["unit"]), (14950, "kg"))
        self.assertIsNone(candy["page"])
        self.assertEqual(candy["stores"][0]["leaflet_url"], "https://hemkop.eo.se/hkp/4640.pdf")
        self.assertEqual(export_review(self.repo, Path(self.temp.name) / "review")["items"], 125)

    def test_hemkop_dedup_uses_offer_contents_not_result_order_or_ranking(self):
        rows = [self.hemkop_product("42", "Risgröt", "2 för 25 kr"),
                self.hemkop_product("43", "Naturgodis", "149,50 kr/kg")]

        def run():
            result = ingest(self.repo, "Södertälje", get=self.hemkop_get(rows), retailer="hemkop")
            self.assertEqual(result["status"], "success")
            return result["stores"][0]

        first = run()
        rows.reverse()
        rows[0]["ranking"] = 9
        self.assertEqual(run()["snapshot_id"], first["snapshot_id"])
        self.assertEqual(len(self.repo.changes()), 1)
        rows[0]["potentialPromotions"][0]["cartLabel"] = "139,50 kr/kg"
        self.assertNotEqual(run()["snapshot_id"], first["snapshot_id"])
        self.assertEqual(len(self.repo.changes()), 2)

    def test_hemkop_incomplete_pagination_preserves_previous_snapshot(self):
        rows = [self.hemkop_product("42", "Risgröt", "2 för 25 kr"),
                self.hemkop_product("43", "Naturgodis", "149,50 kr/kg")]
        get = self.hemkop_get(rows)
        first = ingest(self.repo, "Södertälje", get=get, retailer="hemkop")
        self.assertEqual(first["status"], "success")

        def incomplete(url):
            if parse_qs(urlsplit(url).query).get("page") == ["1"]:
                data = json.loads(get(url))
                data["results"].clear()
                return json.dumps(data)
            return get(url)

        with self.assertLogs("grocery.ingest", level="ERROR"):
            result = ingest(self.repo, "Södertälje", get=incomplete, retailer="hemkop")
        self.assertEqual(result["status"], "failed")
        self.assertIn("pagination on page 1", result["errors"][0]["error"])
        self.assertEqual(len(self.repo.changes()), 1)
        self.assertEqual(len(catalog(self.repo)["items"]), 2)

    def test_hemkop_unknown_price_does_not_use_regular_or_numeric_price(self):
        rows = [self.hemkop_product("42", "Risgröt", "Spara 10 kr", price=10)]
        with self.assertLogs("grocery.hemkop", level="WARNING"):
            result = ingest(self.repo, "Södertälje", get=self.hemkop_get(rows), retailer="hemkop")
        self.assertEqual(result["status"], "success")
        item, = catalog(self.repo)["items"]
        self.assertIsNone(item["price"])
        self.assertEqual(item["price_label"], "Spara 10 kr")

    def test_image_review_is_snapshot_scoped_and_exposed_by_api(self):
        run = ingest(self.repo, "Södertälje", get=self.get)
        snapshot_id = next(s["snapshot_id"] for s in run["stores"] if s["store_id"] == "willys:2229")
        original = self.repo.snapshot(snapshot_id)
        cheese = next(i for i in catalog(self.repo)["items"] if i["title"] == "HUSHÅLLSOST ARLA")
        review = {"snapshot_id": snapshot_id, "store_id": "willys:2229", "source": "uploaded images",
                  "corrections": [{"page": cheese["page"], "ordinal": cheese["source_ordinal"],
                                   "title": cheese["title"], "price": {"amount_ore": 5000,
                                   "quantity": 2, "unit": None, "membership_required": True,
                                   "alternatives": [{"amount_ore": 3000, "quantity": 1}]}}],
                  "add": [{"page": 1, "title": "MISSED OFFER",
                           "price": {"amount_ore": 990, "quantity": 1, "unit": "kg"}}]}
        self.assertTrue(import_catalog_review(self.repo, review)["created"])
        self.assertFalse(import_catalog_review(self.repo, review)["created"])
        self.assertEqual(self.repo.snapshot(snapshot_id), original)
        self.assertEqual(len(self.repo.changes()), 3)
        base_url = self.start_http_server()
        with urllib.request.urlopen(base_url + "/api/catalog") as response:
            data = json.load(response)
        cheeses = [i for i in data["items"] if i["title"] == cheese["title"]]
        self.assertEqual(len(cheeses), 2)
        corrected = next(i for i in cheeses if i["price"]["status"] == "ai_image_reviewed")
        self.assertEqual([s["id"] for s in corrected["stores"]], ["willys:2229"])
        self.assertEqual((corrected["price"]["amount_ore"], corrected["price"]["quantity"]), (5000, 2))
        self.assertTrue(corrected["price"]["membership_required"])
        self.assertEqual(corrected["price"]["alternatives"][0]["amount_ore"], 3000)
        self.assertEqual(len(next(i for i in cheeses if i is not corrected)["stores"]), 2)
        self.assertEqual(next(i for i in data["items"] if i["title"] == "MISSED OFFER")["stores"][0]["id"], "willys:2229")
        self.html = self.html.replace("HUSHÅLLSOST", "ANNAN OST")
        ingest(self.repo, "Södertälje", get=self.get)
        self.assertFalse(any(i["title"] == "MISSED OFFER" for i in catalog(self.repo)["items"]))

    def test_invalid_image_review_is_atomic_and_exclusions_are_scoped(self):
        run = ingest(self.repo, "Södertälje", get=self.get)
        snapshot_id = next(s["snapshot_id"] for s in run["stores"] if s["store_id"] == "willys:2229")
        item = catalog(self.repo)["items"][0]
        entry = {"page": item["page"], "ordinal": item["source_ordinal"], "title": item["title"]}
        review = {"snapshot_id": snapshot_id, "store_id": "willys:2229", "source": "uploaded images",
                  "exclude": [entry], "corrections": [{**entry, "title": "wrong", "price": {"amount_ore": 1, "quantity": 1}}]}
        with self.assertRaisesRegex(ValueError, "does not match"):
            import_catalog_review(self.repo, review)
        with self.repo.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM catalog_reviews").fetchone()[0], 0)
        review["corrections"] = [{**entry, "price": {"amount_ore": 1, "quantity": 1, "memberhip_required": True}}]
        review["exclude"] = []
        with self.assertRaisesRegex(ValueError, "Unknown price fields"):
            import_catalog_review(self.repo, review)
        review["corrections"] = []
        review["exclude"] = [entry]
        import_catalog_review(self.repo, review)
        remaining = next(i for i in catalog(self.repo)["items"] if i["id"] == item["id"])
        self.assertEqual({s["id"] for s in remaining["stores"]}, {"willys:2138", "willys:2284"})
        review["source"] = "different review"
        with self.assertRaisesRegex(ValueError, "already exists"):
            import_catalog_review(self.repo, review)

    def pricer(self, request, **options):
        self.image_downloads = []
        def get_image(url):
            self.assertIn("/Zoom.jpg?", url)
            self.image_downloads.append(url)
            return b"\xff\xd8" + url.split("/Pages/")[1].split("/")[0].encode(), "image/jpeg"
        return ImagePricer(self.repo, model="test-vision", get=get_image, request=request, **options)

    def vision_response(self, model, image):
        offer = {"title": f"OFFER {image[2:].decode()}", "amount_ore": 1990, "quantity": 1, "unit": "förp",
                 "membership_required": False, "deposit_additional": False, "uncertainty": "",
                 "alternatives": [{"amount_ore": 3500, "quantity": 2, "unit": None,
                                   "membership_required": False, "deposit_additional": False},
                                  {"amount_ore": None, "quantity": 3, "unit": None,
                                   "membership_required": None, "deposit_additional": None}]}
        return {"status": "completed", "model": model, "usage": {
                    "input_tokens": 1000, "input_tokens_details": {"cached_tokens": 0}, "output_tokens": 200},
                "output": [{"type": "message", "content": [
                    {"type": "output_text", "text": json.dumps({"offers": [offer]})}]}]}

    def test_new_snapshots_get_image_only_prices_extracted_once_per_unique_page(self):
        calls = []
        pricer = self.pricer(lambda model, image: calls.append(image) or self.vision_response(model, image))
        ingest(self.repo, "Södertälje", get=self.get)
        ingest(self.repo, "Södertälje", get=self.get, prices=pricer)
        self.assertEqual(calls, [])  # snapshots saved before enabling keep text suggestions
        cheese = next(i for i in catalog(self.repo)["items"] if i["title"] == "HUSHÅLLSOST ARLA")
        self.assertEqual(cheese["price"]["status"], "unverified")
        self.html = self.html.replace("HUSHÅLLSOST", "ANNAN OST")
        run = ingest(self.repo, "Södertälje", get=self.get, prices=pricer)
        self.assertEqual(run["status"], "success")
        self.assertEqual((len(calls), len(self.image_downloads)), (13, 13))
        self.assertTrue(all(s["image_prices"]["status"] == "complete" for s in run["stores"]))
        items = catalog(self.repo)["items"]
        self.assertEqual(len(items), 13)
        self.assertTrue(all(i["price"]["status"] == "ai_image_extracted" and len(i["stores"]) == 3 for i in items))
        self.assertEqual(items[0]["price"]["alternatives"], [{"amount_ore": 3500, "quantity": 2, "unit": None,
                         "membership_required": False, "deposit_additional": False}])
        week = "{0}-W{1:02}".format(*pricer.clock().isocalendar())
        self.assertAlmostEqual(self.repo.ai_spend(week), 13 * 0.002)

    def test_failed_extraction_is_pending_and_retried_from_saved_images(self):
        def broken(model, image):
            raise RuntimeError("OpenAI Responses API returned HTTP 500")
        pricer = self.pricer(broken)
        run = ingest(self.repo, "Södertälje", get=self.get, prices=pricer)
        self.assertEqual(run["status"], "partial")
        with self.repo.connect() as db:
            attempts = {json.loads(r[0])["attempts"] for r in db.execute("SELECT document FROM page_extractions")}
        self.assertEqual(attempts, {1})  # three stores share pages: one attempt per run
        items = catalog(self.repo)["items"]
        self.assertTrue(items and all(i["price"] is None and i["price_status"] == "pending" for i in items))
        pricer.request = self.vision_response
        pricer.get = lambda url: self.fail("saved images must be reused")
        run = ingest(self.repo, "Södertälje", get=self.get, prices=pricer)
        self.assertEqual(run["status"], "success")
        self.assertTrue(all(i["price"]["status"] == "ai_image_extracted" for i in catalog(self.repo)["items"]))

    def test_weekly_budget_stops_requests_before_spending(self):
        pricer = self.pricer(lambda model, image: self.fail("budget must block requests"), weekly_budget_usd=0.01)
        run = ingest(self.repo, "Södertälje", get=self.get, prices=pricer)
        self.assertEqual(run["status"], "success")
        self.assertIn("budget", run["stores"][0]["image_prices"]["errors"][-1])
        self.assertTrue(all(i["price_status"] == "pending" for i in catalog(self.repo)["items"]))


if __name__ == "__main__":
    unittest.main()
