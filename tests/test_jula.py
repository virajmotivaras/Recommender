import tempfile
import unittest
from pathlib import Path

from grocery import jula
from grocery.catalog import catalog
from grocery.ingest import ingest
from grocery.storage import Repository
from tests.fixtures.jula import jula_pages, listing, page, product


class JulaCollectorTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.repo = Repository(Path(temporary.name) / "offers.db")
        self.pages = jula_pages()

    def collect(self):
        return ingest(self.repo, "So\u0308derta\u0308lje", get=self.pages.__getitem__, retailer="jula")

    def test_collects_complete_campaign_and_preserves_distinct_advertised_terms(self):
        run = self.collect()
        self.assertEqual(run["status"], "success")
        self.assertEqual([(s["store_id"], s["offers"]) for s in run["stores"]], [("jula:425", 6)])
        data = catalog(self.repo)
        self.assertEqual(data["stores"][0]["address"], "Klastorpsvägen 18, 152 42 Södertälje")
        items = {i["title"]: i for i in data["items"]}
        self.assertEqual(set(items), {"Burkar", "Extra korg", "Hyllplan", "Korg", "Lampor", "Låda"})
        self.assertEqual(items["Korg"]["price"]["amount_ore"], 2990)
        self.assertEqual(items["Korg"]["purchase_limit"], "Max 2")
        self.assertTrue(items["Korg"]["price"]["membership_required"])
        self.assertTrue(items["Korg"]["in_stock_at_store"])
        self.assertEqual(items["Korg"]["valid_until"], "2027-01-13T23:59:59+01:00")
        self.assertFalse(items["Låda"]["in_stock_at_store"])
        self.assertIsNone(items["Hyllplan"]["in_stock_at_store"])
        self.assertIsNone(items["Hyllplan"]["price"])
        self.assertEqual(items["Hyllplan"]["price_label"], "Från 34,90 kr")
        self.assertEqual(items["Lampor"]["price"]["quantity"], 2)
        self.assertEqual(items["Lampor"]["price"]["amount_ore"], 119900)
        self.assertIsNone(items["Lampor"]["valid_until"])
        self.assertIsNone(items["Burkar"]["price"])
        self.assertEqual(items["Burkar"]["price_label"], "3 för 2")
        snapshot = self.repo.snapshot(run["stores"][0]["snapshot_id"])
        evidence = next(row for row in snapshot["raw_offer_cards"] if row["card"]["id"] == "001234")
        self.assertEqual(evidence["source_urls"], [jula.WEEKLY_URL, jula.CLUB_URL])
        self.assertFalse(self.collect()["stores"][0]["created"])

    def test_incomplete_listing_never_replaces_the_good_snapshot(self):
        self.collect()
        self.pages[jula.WEEKLY_URL + "?pl-pageSize=7"] = page("ProductList", listing([product("001234", "Korg")], 7))
        with self.assertLogs("grocery.ingest", level="ERROR"):
            result = self.collect()
        self.assertEqual(result["status"], "failed")
        self.assertRegex(result["errors"][0]["error"], "Incomplete or changing Jula product listing")
        self.assertEqual(len(self.repo.changes()), 1)
