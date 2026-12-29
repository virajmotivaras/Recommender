"""Import snapshot-scoped, AI-assisted image corrections into the catalog."""
from .catalog import extract_page_items


def _fields(value, allowed, label):
    unknown = set(value) - allowed
    if unknown:
        raise ValueError(f"Unknown {label} fields: {', '.join(sorted(unknown))}")


def _price(value):
    if not isinstance(value, dict):
        raise ValueError("Price must be an object")
    _fields(value, {"amount_ore", "quantity", "unit", "membership_required",
                    "deposit_additional", "alternatives"}, "price")
    amount, quantity = value.get("amount_ore"), value.get("quantity")
    if type(amount) is not int or amount < 0 or type(quantity) is not int or quantity < 1:
        raise ValueError("Price needs nonnegative integer öre and a positive integer quantity")
    unit, membership = value.get("unit"), value.get("membership_required")
    if unit not in (None, "förp", "kg", "st") or (membership is not None and type(membership) is not bool):
        raise ValueError("Invalid unit or membership condition")
    deposit = value.get("deposit_additional")
    if deposit is not None and type(deposit) is not bool:
        raise ValueError("Invalid deposit condition")
    result = {"amount_ore": amount, "quantity": quantity, "unit": unit,
              "membership_required": membership, "deposit_additional": deposit,
              "status": "ai_image_reviewed"}
    alternatives = value.get("alternatives", [])
    if not isinstance(alternatives, list):
        raise ValueError("Price alternatives must be a list")
    if alternatives:
        result["alternatives"] = [_price_alternative(alt) for alt in alternatives]
    return result


def _price_alternative(value):
    if not isinstance(value, dict) or "alternatives" in value:
        raise ValueError("Invalid price alternative")
    return _price(value)


def import_catalog_review(repo, batch):
    if not isinstance(batch, dict):
        raise ValueError("Review must be an object")
    _fields(batch, {"snapshot_id", "store_id", "source", "corrections", "exclude", "add"}, "review")
    snapshot_id, store_id, source = batch.get("snapshot_id"), batch.get("store_id"), batch.get("source")
    if not all(isinstance(v, str) and v.strip() for v in (snapshot_id, store_id, source)):
        raise ValueError("Review requires snapshot_id, store_id and source")
    snapshot = repo.snapshot(snapshot_id)
    if not snapshot or snapshot["store_id"] != store_id:
        raise ValueError("Review snapshot does not exist for this store")
    if snapshot.get("source_type") == "campaigns":
        raise ValueError("Only leaflet snapshots support catalog image reviews")
    pages = {page["number"]: page for page in snapshot["pages"]}
    candidates = {(page["number"], item["source_ordinal"]): item
                  for page in pages.values() for item in extract_page_items(page)}
    review = {"snapshot_id": snapshot_id, "store_id": store_id, "source": source,
              "corrections": [], "exclude": [], "add": []}
    seen = set()
    for kind in ("corrections", "exclude", "add"):
        entries = batch.get(kind, [])
        if not isinstance(entries, list):
            raise ValueError(f"{kind} must be a list")
        for entry in entries:
            if not isinstance(entry, dict):
                raise ValueError(f"Invalid {kind} entry")
            allowed = {"page", "title", "price"} if kind == "add" else {"page", "ordinal", "title"}
            if kind == "corrections":
                allowed |= {"price", "corrected_title"}
            _fields(entry, allowed, kind)
            page, title = entry.get("page"), entry.get("title")
            if type(page) is not int or page not in pages or not isinstance(title, str) or not title.strip():
                raise ValueError(f"Invalid page or title in {kind}")
            if kind == "add":
                key = (page, "add", title)
                normalized = {"page": page, "title": title, "price": _price(entry.get("price"))}
            else:
                ordinal = entry.get("ordinal")
                key = (page, ordinal)
                candidate = candidates.get(key)
                if type(ordinal) is not int or not candidate or candidate["title"] != title:
                    raise ValueError(f"Candidate does not match snapshot: page {page}, ordinal {ordinal}, {title!r}")
                normalized = {"page": page, "ordinal": ordinal, "title": title}
                if kind == "corrections":
                    normalized["price"] = _price(entry.get("price"))
                    if "corrected_title" in entry:
                        if not isinstance(entry["corrected_title"], str) or not entry["corrected_title"].strip():
                            raise ValueError("Invalid corrected title")
                        normalized["corrected_title"] = entry["corrected_title"]
            if key in seen:
                raise ValueError(f"Duplicate review entry: {key}")
            seen.add(key)
            review[kind].append(normalized)
    if not seen:
        raise ValueError("Review has no entries")
    created = repo.save_catalog_review(snapshot_id, review)
    return {"snapshot_id": snapshot_id, "store_id": store_id, "created": created,
            "corrected": len(review["corrections"]), "excluded": len(review["exclude"]),
            "added": len(review["add"])}
