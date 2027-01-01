"""Reuse the reviewed category assignments without runtime AI calls."""
import json
from functools import lru_cache
from pathlib import Path

CATEGORY_PATH = Path(__file__).resolve().parents[1] / "shared" / "categories.json"


@lru_cache(maxsize=1)
def category_definitions():
    document = json.loads(CATEGORY_PATH.read_text(encoding="utf-8"))
    return document["categories"], document["assignments"]


def apply_categories(document):
    labels, assignments = category_definitions()
    document["categories"] = labels
    for item in document["items"]:
        category = item.get("category") or assignments.get(item["title"].casefold().strip())
        item["category"] = category if category in labels else "uncategorized"
    return document
