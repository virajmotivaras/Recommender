"""Portable browsing catalogs, suitable for sharing in Git without a database."""
import json
import os
import tempfile
from pathlib import Path

from .catalog import CATALOG_VERSION, catalog, with_municipalities, without_expired_offers
from .categories import apply_categories

DEFAULT_CATALOG_PATH = Path(__file__).resolve().parents[1] / "shared" / "catalog.json"
SAVED_CATALOG_VERSION = 1


def load_catalog(path):
    document = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(document, dict) or document.get("saved_catalog_version") != SAVED_CATALOG_VERSION:
        raise ValueError("Unsupported saved catalog; create it with catalog-export")
    if not isinstance(document.get("items"), list) or not isinstance(document.get("stores"), list):
        raise ValueError("Saved catalog must contain items and stores arrays")
    if not {"last_observed_at", "last_run"}.issubset(document):
        raise ValueError("Saved catalog is missing observation metadata")
    if any(not isinstance(item, dict) or not isinstance(item.get("title"), str)
           or "price" not in item or not isinstance(item.get("stores"), list)
           for item in document["items"]):
        raise ValueError("Saved catalog contains an invalid offer")
    if any(not isinstance(store, dict) or not {"id", "name", "address", "city"}.issubset(store)
           for store in document["stores"]):
        raise ValueError("Saved catalog contains an invalid store")
    return apply_categories(without_expired_offers(with_municipalities({**document, "catalog_source": "saved_file"})))


def export_catalog(repo, path=DEFAULT_CATALOG_PATH):
    document = catalog(repo)
    total = len(document["items"])
    if not total:
        raise ValueError("No offers to export; the existing saved catalog was not changed")
    document = without_expired_offers(document)
    document.update(saved_catalog_version=SAVED_CATALOG_VERSION, catalog_version=CATALOG_VERSION)
    # Stable formatting avoids changing the file when the catalog is unchanged.
    body = json.dumps(document, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n",
                                         dir=path.parent, prefix=".catalog-", suffix=".tmp",
                                         delete=False) as file:
            temporary = Path(file.name)
            file.write(body)
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return {"file": str(path), "items": len(document["items"]),
            "priced_items": sum(item.get("price") is not None for item in document["items"]),
            "expired_omitted": total - len(document["items"]),
            "stores": len(document["stores"]), "last_observed_at": document["last_observed_at"]}
