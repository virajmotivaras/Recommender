import tempfile
import unittest
from collections import Counter
from pathlib import Path

from grocery import rusta
from grocery.catalog import catalog
from grocery.ingest import ingest
from grocery.storage import Repository
from tests.fixtures.rusta import listing_url, page, product, rusta_pages


class RustaCollectorTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.repo = Repository(Path(temporary.name) / "offers.db")
        self.pages = rusta_pages()

    def collect(self, get=None):
        return ingest(self.repo, " Södertälje ", get=get or self.pages.__getitem__, retailer="rusta")

    def test_paginated_shared_campaign_preserves_store_provenance_and_price_terms(self):
        requested = Counter()

        def get(url):
            requested[url] += 1
            return self.pages[url]

        run = self.collect(get)
        self.assertEqual(run["status"], "success")
        self.assertEqual(requested, Counter(self.pages.keys()))
        self.assertEqual({(s["store_id"], s["offers"]) for s in run["stores"]}, {("rusta:26", 5), ("rusta:100", 5)})
        snapshots = self.repo.documents("snapshots", 10, 0)
        self.assertEqual(len({s["source_hash"] for s in snapshots}), 1)
        evidence = next(row for row in snapshots[0]["raw_offer_cards"] if row["card"]["code"] == "301")
        self.assertEqual(evidence["source_urls"], [listing_url(rusta.WEEKLY_URL, 1), listing_url(rusta.CLUB_URL, 1)])
        self.assertEqual(len({offer["id"] for s in snapshots for offer in s["offers"]}), 10)

        items = {item["title"]: item for item in catalog(self.repo)["items"]}
        self.assertEqual(set(items), {"Hushållspapper", "Akustikpanel", "Värmeljus", "Godis", "Vinylgolv"})
        for item in items.values():
            self.assertEqual({s["id"] for s in item["stores"]}, {"rusta:100", "rusta:26"})
            self.assertEqual(len({s["snapshot_id"] for s in item["stores"]}), 2)
            self.assertIsNone(item["valid_until"])
        self.assertIsNone(items["Hushållspapper"]["price"]["unit"])
        self.assertFalse(items["Hushållspapper"]["buyable_online"])
        self.assertEqual(items["Akustikpanel"]["price"]["amount_ore"], 19900)
        self.assertTrue(items["Akustikpanel"]["price"]["membership_required"])
        self.assertIsNone(items["Värmeljus"]["price"])
        self.assertEqual(items["Värmeljus"]["price_label"], "Tag 3 betala för 2")
        self.assertTrue(items["Värmeljus"]["membership_required"])
        self.assertEqual(items["Godis"]["price"], {"amount_ore": 6000, "quantity": 2, "unit": None,
                                                  "membership_required": True, "status": "retailer_reported"})
        self.assertEqual(items["Vinylgolv"]["price"]["unit"], "m²")

    def test_bad_second_page_keeps_existing_snapshots_for_both_stores(self):
        first = self.collect()
        repeated = self.collect()
        self.assertTrue(all(not s["created"] for s in repeated["stores"]))
        url = listing_url(rusta.CLUB_URL, 2)
        self.pages[url] = page(url, products=[], totalProductCount=3, countPerPage=2, pageNumber=2,
                               sortOptions={"value": "PRICE_ASCENDING"})
        with self.assertLogs("grocery.ingest", level="ERROR"):
            failed = self.collect()
        self.assertEqual(failed["status"], "failed")
        self.assertRegex(failed["errors"][0]["error"], "Incomplete or changing Rusta listing")
        self.assertEqual({s["id"] for s in self.repo.documents("snapshots", 10, 0)},
                         {s["snapshot_id"] for s in first["stores"]})

    def test_listing_retries_a_different_sort_when_pages_overlap(self):
        weekly = rusta.WEEKLY_URL
        first = product("301", "Akustikpanel")
        recovered = product("302", "Värmeljus")
        pages = {}
        for sort, number, card in [("PRICE_ASCENDING", 1, first), ("PRICE_ASCENDING", 2, first),
                                   ("PRICE_DESCENDING", 1, recovered)]:
            url = listing_url(weekly, number, sort)
            pages[url] = page(url, products=[card], pageNumber=number, totalProductCount=2, countPerPage=1,
                              sortOptions={"value": sort})
        rows = list(rusta.listing_pages(pages.__getitem__, weekly))
        self.assertEqual({card["code"] for _, cards in rows for card in cards}, {"301", "302"})


if __name__ == "__main__":
    unittest.main()
