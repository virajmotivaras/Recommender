"""Collect weekly store offers embedded in ICA Sweden's public pages."""
import json
import re
from datetime import datetime

from . import areas
from .parser import digest, parse_campaign_price_label

ORIGIN = "https://www.ica.se"
STORES_URL = ORIGIN + "/butiker/"
PARSER_VERSION = "1.0.0"
WEEKLY_OFFERS_LOADED = 2
STORE_URL = re.compile(re.escape(STORES_URL) + r"[a-z0-9-]+/[a-z0-9-]+/([a-z0-9-]+-[0-9]+)/")
STATE_SCRIPT = re.compile(
    r"<script\b[^>]*>\s*window\.__INITIAL_DATA__\s*=\s*(.*?)</script\s*>", re.I | re.S,
)
STATE_TOKENS = re.compile(r'"(?:[^"\\]|\\.)*"|\b(?:undefined\b|new Map\(\[\]\))')
DEPOSIT = re.compile(r"\s*\+\s*pant$", re.I)


def site_state(html):
    match = STATE_SCRIPT.search(html)
    if not match:
        raise ValueError("Missing ICA page state")
    # The script includes JS-only placeholders; decode those outside strings without executing it.
    payload = STATE_TOKENS.sub(lambda m: m[0] if m[0].startswith('"') else "null", match[1])
    state, _ = json.JSONDecoder().raw_decode(payload)
    if not isinstance(state, dict):
        raise ValueError("Expected an ICA page state object")
    return state


def discover(get, city, skipped=None):
    area = areas.area(city)
    directory = site_state(get(STORES_URL)).get("SlimStores")
    entries = directory.get("slimStores") if isinstance(directory, dict) else None
    if not isinstance(entries, list):
        raise ValueError("Missing ICA store directory entries")
    stores = {}
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(address := entry.get("address"), dict):
            raise ValueError("Missing address in ICA store directory entry")
        town = address.get("city")
        if not isinstance(town, str):
            raise ValueError("Missing city in ICA store directory entry")
        if not area.matches(town, areas.postal_code(address.get("postalCode"))):
            continue
        sid, name, profile, url = (entry.get(k) for k in ("storeId", "storeName", "profile", "bhsUrl"))
        street, postal = address.get("street"), address.get("postalCode")
        path = STORE_URL.fullmatch(url) if isinstance(url, str) else None
        if (not isinstance(sid, str) or not sid.isascii() or not sid.isdecimal() or path is None
                or not all(isinstance(s, str) and s.strip() for s in (name, profile, street, postal))):
            areas.reject(skipped, f"ica:{sid}", f"Invalid address, identity, or URL for ICA store {sid!r}")
            continue
        store_id = f"ica:{sid}"
        stores[store_id] = {"id": store_id, "retailer": "ica", "store_id": sid, "name": name, "profile": profile,
                            "formatted_address": f"{street}, {postal} {town}", "city": town,
                            "municipality": areas.municipality(town, areas.postal_code(postal)),
                            "source_url": STORES_URL, "offers_url": f"{ORIGIN}/erbjudanden/{path[1]}/", "raw": entry}
    if not stores:
        raise ValueError(f"No ICA stores matched {city!s}; check city or upstream directory")
    return list(stores.values())


def optional_text(data, field):
    value = data.get(field)
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"Invalid ICA offer text field: {field}")
    return value.strip() or None


def normalize_offer(raw):
    if not isinstance(raw, dict):
        raise ValueError("Expected an ICA offer object")
    code, details, traits = (raw.get(k) for k in ("id", "details", "traits"))
    if (not isinstance(code, str) or not code.strip() or not isinstance(details, dict)
            or not isinstance(traits, list) or not all(isinstance(t, str) for t in traits)):
        raise ValueError(f"Missing identity, details, or traits for ICA offer {code!r}")
    title = optional_text(details, "name")
    label = optional_text(details, "mechanicInfo")
    if not title or not label:
        raise ValueError(f"Missing product name or advertised terms for ICA offer {code}")
    member = "Stammis" in traits
    parsed_price = parse_campaign_price_label(DEPOSIT.sub("", label))
    price = None
    if parsed_price:
        amount, quantity, unit = parsed_price
        price = {"amount_ore": int(amount * 100), "quantity": quantity, "unit": unit,
                 "membership_required": member}
        if DEPOSIT.search(label):
            price["deposit_additional"] = True
    brand = optional_text(details, "brand")
    expiry = optional_text(raw, "validTo")
    return {
        "code": code, "title": title, "brands": [brand] if brand else [],
        "volume": optional_text(details, "packageInformation"),
        "description": " · ".join(p for p in (optional_text(details, "customerInformation"),
                                              optional_text(details, "disclaimer")) if p),
        "price": price, "price_label": label, "membership_required": member,
        "condition_label": " · ".join(p for p in ("Stammis" if member else None,
                                                  optional_text(raw, "condition")) if p) or None,
        "purchase_limit": optional_text(raw, "restriction"), "compare_price": optional_text(raw, "comparisonPrice"),
        "valid_from": None, "valid_until": datetime.fromisoformat(expiry).date().isoformat() if expiry else None,
    }


def collect(store, get):
    url = store["offers_url"]
    state = site_state(get(url))
    try:
        identity = state["epi"]["jsonData"]["storeInfoModel"]["storeId"]
    except (KeyError, TypeError) as error:
        raise ValueError(f"Missing ICA offer page identity for {store['id']}") from error
    if str(identity) != store["store_id"]:
        raise ValueError(f"ICA offer page does not match store {store['id']}")
    feed = state.get("offers")
    if not isinstance(feed, dict) or feed.get("weeklyOffersStatus") != WEEKLY_OFFERS_LOADED:
        raise ValueError(f"ICA weekly offers are not loaded for {store['id']}")
    raw_offers = feed.get("weeklyOffers")
    if not isinstance(raw_offers, list):
        raise ValueError(f"ICA weekly offers are missing for {store['id']}")
    offers = {}
    for raw in raw_offers:
        offer = normalize_offer(raw)
        code = offer["code"]
        if offers.setdefault(code, offer) != offer:
            raise ValueError(f"Conflicting records for ICA offer {code}")
    ordered = [offers[code] for code in sorted(offers)]
    return {"schema_version": 2, "source_type": "campaigns", "parser_version": PARSER_VERSION,
            "source_hash": digest([url, ordered]), "title": "ICA in-store offers", "source_url": url,
            "leaflet_url": url, "offers": [{**offer, "offer_url": url} for offer in ordered],
            "raw_weekly_offers": raw_offers}
