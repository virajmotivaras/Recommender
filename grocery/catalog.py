"""Read model for browsing the latest offers observed for each store."""
import json
import re
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

from .parser import digest
from . import areas
from .categories import apply_categories


def page_key(image_sha256, config_id):
    return digest([image_sha256, config_id])

COUNTRY_LABELS = {"SVERIGE", "DANMARK", "NORGE", "FINLAND", "SPANIEN", "EGYPTEN", "TYSKLAND",
                  "TURKIET", "ITALIEN", "FRANKRIKE", "NEDERLÄNDERNA", "BELGIEN", "POLEN", "IRLAND", "MAROCKO"}


CATALOG_VERSION = "1.6.0"


def without_expired_offers(document, *, now=None):
    """Keep offers unless their own advertised end date has passed."""
    now = datetime.now(timezone.utc) if now is None else now.astimezone(timezone.utc)
    today = now.astimezone(ZoneInfo("Europe/Stockholm")).date()

    def expired(item):
        end = item.get("valid_until")
        if not isinstance(end, str):
            return False
        try:
            return date.fromisoformat(end) < today
        except ValueError:
            try:
                cutoff = datetime.fromisoformat(end)
            except ValueError:
                return False
        return cutoff.utcoffset() is not None and cutoff < now

    return {**document, "items": [item for item in document["items"] if not expired(item)]}


def image_page_items(page, result, key):
    """Offers read from one page image; prices never come from page text here."""
    items = []
    for index, offer in enumerate(result["offers"]):
        def price_of(p):
            return {k: p[k] for k in ("amount_ore", "quantity", "unit", "membership_required", "deposit_additional")}
        price = None
        if offer["amount_ore"] is not None and offer["quantity"] is not None:
            price = {**price_of(offer), "status": "ai_image_extracted",
                     "alternatives": [price_of(a) for a in offer["alternatives"]
                                      if a["amount_ore"] is not None and a["quantity"] is not None]}
        note = f"Read from the leaflet page image by {result['model']}."
        items.append({"id": digest([key, index, offer["title"]]),
            "title": offer["title"], "description": "", "price": price, "page": page["number"],
            "stores": [], "status": "needs_review", "price_status": "extracted" if price else "unreadable",
            "source_text": f"{note} {offer['uncertainty']}".strip(),
            "page_date_ranges": page["declared_validity_ranges"], "source_ordinal": None, "source_offset": None,
            "image_extraction": {"method": "ai_image", "model": result["model"]}})
    return items


def pending_page_items(page):
    items = extract_page_items(page)
    for item in items:
        item.update(id=digest([item["id"], "image_price_pending"]), price=None, price_status="pending")
    return items


def extract_page_items(page):
    """Pure automatic extraction, also used to evaluate human-labelled examples."""
    result = []
    raw = page["raw_text"]
    previous = 0
    for offer in page["offers"]:
        title = re.sub(r"^(?:KÖP\s+)?FÖR\s+\d+\s+\d{2}\s+", "", offer["title_candidate"])
        start = raw.find(title, offer["offset"])
        if start < 0:
            start = offer["offset"]
        end = start + len(title)
        if title.strip().upper() in COUNTRY_LABELS:
            previous = end
            continue
        candidates = [p for p in page["price_candidates"]
                      if previous <= p["offset"] and p["end_offset"] <= start]
        # A single nearby display expression is a suggestion, not verification.
        candidate = candidates[0] if len(candidates) == 1 and start - candidates[0]["end_offset"] < 160 else None
        price = None
        if candidate and candidate["amount_ore_candidate"] is not None:
            suffix = raw[candidate["end_offset"]:start]
            unit = re.search(r"Per\s+(kg|förp|st)", suffix, re.I)
            price = {"amount_ore": candidate["amount_ore_candidate"],
                     "quantity": candidate["quantity_candidate"],
                     "unit": unit[1].lower() if unit else None, "status": "unverified"}
        following = [p["offset"] for p in page["price_candidates"] if p["offset"] >= end]
        next_titles = [o["offset"] for o in page["offers"] if o["offset"] > end]
        stop = min([end + 300, len(raw), *following[:1], *next_titles[:1]])
        description = re.split(r"Jämförpris|Lägsta |För dig med |SPARA |Priserna gäller|Vår affärsidé|Max \d", raw[end:stop], maxsplit=1)[0].strip(" •")
        key = digest([raw, offer["ordinal"], title])
        result.append({"id": key, "title": title, "description": description,
            "price": price, "page": page["number"], "stores": [], "status": "needs_review",
            "source_text": offer["context"], "page_date_ranges": page["declared_validity_ranges"],
            "source_ordinal": offer["ordinal"], "source_offset": start})
        previous = end
    return result


def campaign_items(doc):
    for offer in doc["offers"]:
        price = offer["price"]
        retailer = doc["retailer"]
        # Identical campaign offers share one display item; each store keeps its own snapshot reference.
        item_id = digest([retailer, {k: v for k, v in offer.items() if k not in {"id", "leaflet_matches"}}])
        matches = offer.get("leaflet_matches", [])
        leaflet_terms = [" · ".join(p for p in (f"ÖoB leaflet p. {match['leaflet_page']}", match["price_label"],
                                                  match["purchase_limit"], match["condition_label"]) if p)
                         for match in matches]
        terms = dict.fromkeys(p for p in (offer["price_label"], offer["condition_label"], offer["purchase_limit"],
                                          *leaflet_terms) if p)
        ai = offer.get("image_extraction")
        leaflet_pages = sorted({match["leaflet_page"] for match in matches}
                               | ({offer["leaflet_page"]} if "leaflet_page" in offer else set()))
        yield {"id": item_id, "retailer": retailer, "status": "needs_review" if ai else "retailer_reported",
               "title": offer["title"],
               "description": " · ".join(p for p in (", ".join(offer["brands"]), offer["volume"],
                                                     offer["description"]) if p),
               "price": {**price, "status": "ai_image_extracted" if ai else "retailer_reported"} if price is not None else None,
               **({"offer_url": offer["offer_url"]} if "offer_url" in offer else {}),
               **({"image_extraction": ai} if ai else {}),
               **({"leaflet_pages": leaflet_pages} if leaflet_pages else {}),
               **{k: offer[k] for k in ("membership_required", "buyable_online", "in_stock_at_store") if k in offer},
               "price_label": offer["price_label"], "page": None, "page_date_ranges": [], "stores": [],
               "valid_from": offer["valid_from"], "valid_until": offer["valid_until"],
               "purchase_limit": offer["purchase_limit"],
               "source_text": " · ".join(terms)}


def store_municipality(store):
    return store.get("municipality") or areas.municipality(
        store.get("city"), areas.postal_code(store.get("formatted_address") or store.get("address")))


def add_stores(items, extracted_items, store, doc, row, page=None):
    leaflet_url = doc["leaflet_url"] if page is None else doc["source_url"] + f"?page={page['number']}"
    for extracted in extracted_items:
        item = items.setdefault(extracted["id"], extracted)
        if any(s["id"] == store["id"] for s in item["stores"]):
            continue
        item["stores"].append({"id": store["id"], "name": store["name"],
            "address": store["formatted_address"], "city": store["city"],
            "municipality": store_municipality(store), "leaflet_url": leaflet_url,
            "observed_at": row["last_seen"], "snapshot_id": doc["id"], "leaflet_title": doc["title"]})


def municipalities(stores):
    counts = {}
    for store in stores:
        if store.get("municipality"):
            counts[store["municipality"]] = counts.get(store["municipality"], 0) + 1
    return [{"name": name, "stores": count} for name, count in sorted(counts.items(), key=lambda p: p[0].casefold())]


def with_municipalities(document):
    """Tag saved-catalog stores created before municipalities were recorded."""
    def tag(store):
        if store.get("municipality"):
            return store
        return {**store, "municipality": areas.municipality(store.get("city"), areas.postal_code(store.get("address")))}
    stores = [tag(s) for s in document["stores"]]
    items = [{**item, "stores": [tag(s) for s in item["stores"]]} for item in document["items"]]
    return {**document, "stores": stores, "items": items, "municipalities": municipalities(stores)}


def for_municipality(document, name):
    """Offers with at least one store in the municipality, listing only those stores."""
    if not any(m["name"] == name for m in document.get("municipalities") or municipalities(document["stores"])):
        raise ValueError(f"Unknown municipality: {name}")
    items = []
    for item in document["items"]:
        local = [s for s in item["stores"] if s.get("municipality") == name]
        if local:
            items.append({**item, "stores": local})
    return {**document, "items": items, "municipality": name,
            "stores": [s for s in document["stores"] if s.get("municipality") == name]}


def catalog(repo):
    with repo.connect() as db:
        rows = db.execute("""
            SELECT document,last_seen FROM (
              SELECT document,last_seen,
                ROW_NUMBER() OVER (PARTITION BY store_id ORDER BY last_seen DESC,rowid DESC) AS rank
              FROM snapshots
            ) WHERE rank=1
        """).fetchall()
        stores = {row["id"]: json.loads(row["document"])
                  for row in db.execute("SELECT id,document FROM stores")}
        last_runs = db.execute("""SELECT document FROM (
            SELECT document, ROW_NUMBER() OVER (PARTITION BY json_extract(document,'$.retailer')
              ORDER BY json_extract(document,'$.started_at') DESC, rowid DESC) AS rank FROM runs
            ) WHERE rank=1 ORDER BY json_extract(document,'$.started_at') DESC""").fetchall()
        reviews = {row["snapshot_id"]: json.loads(row["document"])
                   for row in db.execute("SELECT snapshot_id,document FROM catalog_reviews")}
        latest = {json.loads(row["document"])["id"] for row in rows}
        extractions = {row["snapshot_id"]: json.loads(row["document"])
                       for row in db.execute("SELECT snapshot_id,document FROM image_extractions")
                       if row["snapshot_id"] in latest}
        keys = {page_key(p["image_sha256"], e["config_id"])
                for e in extractions.values() for p in e["pages"]}
        page_results = {}
        for key in keys:
            row = db.execute("SELECT document FROM page_extractions WHERE key=?", (key,)).fetchone()
            if row:
                page_results[key] = json.loads(row[0])
    items = {}
    observations = []
    for row in rows:
        doc = json.loads(row["document"])
        store = stores.get(doc["store_id"])
        if not store:
            continue
        observations.append(row["last_seen"])
        if doc.get("source_type") == "campaigns":
            add_stores(items, campaign_items(doc), store, doc, row)
            continue
        extraction = extractions.get(doc["id"])
        review = None if extraction else reviews.get(doc["id"])
        corrections = {(c["page"], c["ordinal"]): c for c in review["corrections"]} if review else {}
        excluded = {(c["page"], c["ordinal"]) for c in review["exclude"]} if review else set()
        images = {p["page"]: p for p in extraction["pages"]} if extraction else {}
        for page in doc["pages"]:
            if extraction:
                image = images.get(page["number"])
                key = page_key(image["image_sha256"], extraction["config_id"]) if image else None
                result = page_results.get(key)
                extracted_items = (image_page_items(page, result, key)
                                   if result and result["status"] == "complete" else pending_page_items(page))
                add_stores(items, extracted_items, store, doc, row, page)
                continue
            extracted_items = []
            for extracted in extract_page_items(page):
                position = (page["number"], extracted["source_ordinal"])
                if position in excluded:
                    continue
                correction = corrections.get(position)
                if correction:
                    extracted["id"] = digest([extracted["id"], doc["id"], "ai_image_review"])
                    extracted["title"] = correction.get("corrected_title", extracted["title"])
                    extracted["price"] = correction["price"]
                    extracted["image_review"] = {"method": "ai_assisted", "source": review["source"]}
                extracted_items.append(extracted)
            for added in review["add"] if review else []:
                if added["page"] == page["number"]:
                    extracted_items.append({"id": digest([doc["id"], page["number"], added["title"], "ai_image_review"]),
                        "title": added["title"], "description": "", "price": added["price"],
                        "page": page["number"], "stores": [], "status": "needs_review",
                        "source_text": page["raw_text"], "page_date_ranges": page["declared_validity_ranges"],
                        "source_ordinal": None, "source_offset": None,
                        "image_review": {"method": "ai_assisted", "source": review["source"]}})
            add_stores(items, extracted_items, store, doc, row, page)
    store_list = [{"id": s["id"], "name": s["name"], "address": s["formatted_address"], "city": s["city"],
                   "municipality": store_municipality(s)} for s in stores.values()]
    runs = [json.loads(row["document"]) for row in last_runs]
    last_run = {k: runs[0][k] for k in ("status", "finished_at") if k in runs[0]} if runs else None
    if last_run and len(runs) > 1 and any(run["status"] in {"failed", "partial"} for run in runs):
        last_run["status"] = "failed" if all(run["status"] == "failed" for run in runs) else "partial"
    return apply_categories({"items": sorted(items.values(), key=lambda item: item["title"]),
            "stores": sorted(store_list, key=lambda s: s["name"]),
            "municipalities": municipalities(store_list),
            "last_observed_at": max(observations) if observations else None,
            "last_run": last_run})
