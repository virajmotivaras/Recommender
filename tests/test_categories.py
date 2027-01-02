import json
import unittest

from grocery.categories import apply_categories, category_definitions
from grocery.saved_catalog import DEFAULT_CATALOG_PATH, load_catalog


class CategoryTests(unittest.TestCase):
    def test_reviewed_titles_do_not_use_substring_guesses(self):
        cases = {"Fläskfilé": "meat", "Chips, Ostbågar": "snacks", "Brödrost": "home",
                 "Blackout": "leisure", "Sarek": "bakery", "Kallrökt lax NY VARA": "uncategorized",
                 "Vegansk gyros": "vegetarian", "Potatisgratäng": "meals", "Ikaffe": "dairy"}
        document = apply_categories({"items": [{"title": title} for title in cases]})
        self.assertEqual({i["title"]: i["category"] for i in document["items"]}, cases)

    def test_saved_assignments_cover_every_current_offer_and_preserve_prices(self):
        raw = json.loads(DEFAULT_CATALOG_PATH.read_text(encoding="utf-8"))
        loaded = load_catalog(DEFAULT_CATALOG_PATH)
        labels, assignments = category_definitions()
        self.assertTrue(all(i["category"] in labels and i["category"] != "uncategorized" for i in raw["items"]))
        self.assertTrue(all(i["title"].casefold().strip() in assignments for i in raw["items"]))
        prices = {i["id"]: i["price"] for i in raw["items"]}
        self.assertTrue(all(i["price"] == prices[i["id"]] for i in loaded["items"]))
        self.assertEqual(raw["categories"], loaded["categories"])

    def test_existing_explicit_category_survives_without_a_title_assignment(self):
        document = apply_categories({"items": [{"title": "New reviewed product", "category": "produce"},
                                                {"title": "Unreviewed product", "category": "invalid"}]})
        self.assertEqual([i["category"] for i in document["items"]], ["produce", "uncategorized"])
