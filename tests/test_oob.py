import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from grocery import oob, oob_leaflet
from grocery.catalog import catalog
from grocery.image_prices import ImagePricer
from grocery.ingest import ingest
from grocery.storage import Repository
from tests.fixtures.oob import oob_pages, page


class OobCollectorTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.repo = Repository(Path(temporary.name) / "offers.db")
        self.pages = oob_pages()

    def collect(self):
        return ingest(self.repo, "So\u0308derta\u0308lje", get=self.pages.__getitem__, retailer="oob")

    def test_featured_offers_keep_explicit_prices_and_ambiguous_club_terms(self):
        result = self.collect()
        self.assertEqual(result["status"], "success")
        self.assertEqual([(s["store_id"], s["offers"]) for s in result["stores"]], [("oob:34620", 5)])
        data = catalog(self.repo)
        self.assertEqual(data["stores"][0]["address"], "Morabergsvägen 27, 152 42 Södertälje")
        offers = {item["price_label"]: item for item in data["items"]}
        self.assertEqual(set(offers), {"19,90:-", "8 för 119:- +pant", "8 för 149:-", "Lösgodis 79.90kr/kg max 4", "3 för 2"})
        self.assertEqual(offers["19,90:-"]["price"]["amount_ore"], 1990)
        cheap = offers["8 för 119:- +pant"]["price"]
        self.assertEqual((cheap["amount_ore"], cheap["quantity"], cheap["deposit_additional"]), (11900, 8, True))
        self.assertTrue(all(offers[label]["price"]["membership_required"] is None
                            for label in ("8 för 119:- +pant", "8 för 149:-")))
        weighed = offers["Lösgodis 79.90kr/kg max 4"]
        self.assertEqual((weighed["price"]["unit"], weighed["purchase_limit"]), ("kg", "max 4"))
        self.assertIsNone(offers["3 för 2"]["price"])
        self.assertTrue(all(i["valid_until"] is None and i["stores"][0]["leaflet_url"] == oob.LEAFLET_URL
                            for i in offers.values()))
        evidence = self.repo.snapshot(result["stores"][0]["snapshot_id"])["raw_offer_cards"]
        self.assertEqual(len(evidence), 6)

    def test_missing_featured_block_preserves_last_good_snapshot(self):
        self.assertEqual(self.collect()["status"], "success")
        self.assertFalse(self.collect()["stores"][0]["created"])
        self.pages[oob.HOME_URL] = page("HomePageModel", mainContentArea={"items": []})
        with self.assertLogs("grocery.ingest", level="ERROR"):
            result = self.collect()
        self.assertEqual(result["status"], "failed")
        self.assertEqual(len(self.repo.changes()), 1)
        self.assertEqual(len(catalog(self.repo)["items"]), 5)

    def test_full_leaflet_is_cached_and_merges_equivalent_prices_without_hiding_other_offers(self):
        self.collect()
        before = {i["price_label"]: i["id"] for i in catalog(self.repo)["items"]}
        settings = {"url": "/oob/", "paperId": 1234, "pages": [1, 2],
                    "pageTexts": ["Alla erbjudanden i bladet gäller v.53 (28 dec–3 jan) 2026-27", "Flera fynd"],
                    "aws": {"url": "https://cdn.ipaper.io/oob/", "policy": "test"}}
        self.pages[oob.LEAFLET_URL] = "window.staticSettings = " + json.dumps(settings)

        def image_get(url):
            return b"\xff\xd8" + url.encode(), "image/jpeg"

        def image_offer(title, amount, label, *, qty=1, unit=None, limit=None):
            return {"title": title, "price_label": label, "amount_ore": amount, "quantity": qty, "unit": unit,
                    "purchase_limit": limit, "brands": [], "details": None, "membership_required": False,
                    "deposit_additional": None, "valid_from": None, "valid_until": None}

        def response(*offers):
            return {"status": "completed", "model": "test", "output": [{"type": "message", "content": [
                {"type": "output_text", "text": json.dumps({"offers": offers})}]}],
                "usage": {"input_tokens": 30, "input_tokens_details": {"cached_tokens": 0}, "output_tokens": 40}}

        price_pages = ImagePricer(self.repo, get=image_get)
        first = response(image_offer("Lösviktsgodis Hultén", 799, "7,99/hg", unit="hg", limit="max 4 kg/kund"),
                         image_offer("Diskmedel", 1990, "19,90/st", unit="st"))
        second = response(image_offer("Diskmedel", 2990, "29,90/st", unit="st"),
                          image_offer("Diskborstar", 1990, "19,90/st", unit="st"),
                          image_offer("Juldekoration", None, "40% rabatt", qty=None))

        def run():
            return ingest(self.repo, "Södertälje", get=self.pages.__getitem__, prices=price_pages, retailer="oob")

        with patch("grocery.vision.request_openai", side_effect=[first, RuntimeError("network"), second]) as request:
            with self.assertLogs("grocery.ingest", level="ERROR"):
                failed = run()
            self.assertEqual(failed["status"], "failed")
            self.assertEqual(len(self.repo.changes()), 1)
            self.assertEqual(len(catalog(self.repo)["items"]), 5)
            result = run()
            self.assertEqual(result["status"], "success")
            self.assertEqual(result["image_prices"]["pages_extracted"], 2)
            self.assertFalse(run()["stores"][0]["created"])
            self.assertEqual(request.call_count, 3)

        offers = {item["price_label"]: item for item in catalog(self.repo)["items"] if item["title"] != "Diskborstar"}
        self.assertEqual(len(catalog(self.repo)["items"]), 8)
        self.assertNotIn("7,99/hg", offers)
        for label in ("19,90:-", "Lösgodis 79.90kr/kg max 4"):
            self.assertEqual(offers[label]["id"], before[label])
            self.assertEqual(offers[label]["leaflet_pages"], [1])
            self.assertEqual(offers[label]["price"]["status"], "retailer_reported")
        self.assertEqual(offers["29,90/st"]["price"]["status"], "ai_image_extracted")
        self.assertEqual(offers["29,90/st"]["valid_from"], "2026-12-28")
        self.assertEqual(offers["29,90/st"]["valid_until"], "2027-01-03")
        self.assertIsNone(offers["40% rabatt"]["price"])

    def test_rounding_match_requires_same_variant_dimensions(self):
        website = {"title": "Matta Home Madrid", "volume": "220 cm, 160 cm, grå", "brands": ["Home"],
                   "price": {"amount_ore": 59950, "quantity": 1, "unit": None, "membership_required": False}}
        flyer = {"title": "Matta Madrid", "description": "160x220 cm.", "brands": ["I love my carpet"],
                 "price": {**website["price"], "amount_ore": 59900}}
        self.assertTrue(oob_leaflet.same_offer(website, flyer))
        self.assertFalse(oob_leaflet.same_offer(website, {**flyer, "description": "200x290 cm."}))
