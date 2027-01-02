"""Collect ÖoB's featured in-store offers from its public storefront data."""
import json
import re
from decimal import Decimal

from . import areas
from .parser import digest

ORIGIN = "https://www.xn--ob-eka.se"
HOME_URL = ORIGIN + "/"
STORES_URL = ORIGIN + "/kundservice/vara-varuhus/"
LEAFLET_URL = "https://ipaper.ipapercms.dk/oob/"
PAGE_HEADERS = {"Accept": "application/json", "X-Requested-With": "XMLHttpRequest"}
PARSER_VERSION = "1.1.0"
STORE_PATH = re.compile(r"/kundservice/vara-varuhus/[a-z0-9-]+/")
PRODUCT_PATH = re.compile(r"/(?:[a-z0-9-]+/)+[a-z0-9-]+-[0-9]+/")
PRICE_LABEL = re.compile(
    r"(?:(?:lösgodis|medlemspris)\s+)?(?:(?P<quantity>[1-9][0-9]*)\s+för\s+)?"
    r"(?P<amount>[0-9]+(?:[,.][0-9]{1,2})?)\s*(?:kr|:-)(?:\s*/\s*(?P<unit>kg|hg|l|st|förp))?"
    r"(?:\s*(?P<deposit>\+\s*pant))?(?:\s+(?P<limit>max\s+.+))?", re.I,
)
MEMBER = re.compile(r"\b(?:medlemspris|medlemsrabatt|för medlemmar|klubbpris)\b", re.I)
PROMOTION = re.compile(r"\b\d+\s+för\b|\bbetala\s+\d+|\b(?:spara|rabatt)\b.*\d|\d+\s*%", re.I)
CARD_FIELDS = ("skuCode", "name", "url", "brand", "shortDescription", "formattedStockStatus",
               "isClickAndCollectEnabled", "hasPrice", "formattedSavings", "isPriceForMembersOnly",
               "formattedSalesInfo")


def page_content(get, url, expected_type):
    data = json.loads(get(url))["components"]["content"]
    if data["type"] != expected_type or not isinstance(data["value"], dict):
        raise ValueError(f"Unexpected ÖoB page data at {url}")
    return data["value"]


def discover(get, city, skipped=None):
    area = areas.area(city)
    page = page_content(get, STORES_URL, "StoreListPageModel")
    entries = page["storeListSearchResult"]["stores"]
    if not isinstance(entries, list):
        raise ValueError("Invalid ÖoB store directory")
    stores = {}
    for entry in entries:
        name = entry["name"]
        # ÖoB leaves city blank for most branches and displays the locality as the store name.
        town = entry.get("city") or name
        if (not area.matches(town, areas.postal_code(entry.get("postalCode")))
                or entry.get("permanentlyClosed") is True):
            continue
        sid, path, street, postal = (entry[key] for key in ("storeId", "contentUrl", "street", "postalCode"))
        if (not isinstance(sid, str) or not sid.isdigit() or not STORE_PATH.fullmatch(path)
                or not all(isinstance(s, str) and s.strip() for s in (name, street, postal))):
            areas.reject(skipped, f"oob:{sid}", f"Invalid ÖoB store record for {town}")
            continue
        stores[sid] = {"id": f"oob:{sid}", "store_id": sid, "retailer": "oob", "name": f"ÖoB {name}",
                       "formatted_address": f"{street}, {postal} {town}", "city": town,
                       "municipality": areas.municipality(town, areas.postal_code(postal)),
                       "source_url": ORIGIN + path}
    if not stores:
        raise ValueError(f"No ÖoB stores matched {city!s}")
    return list(stores.values())


def parse_price(label, membership):
    match = PRICE_LABEL.fullmatch(label)
    if not match:
        return None, None
    ore = int(Decimal(match["amount"].replace(",", ".")) * 100)
    if ore <= 0:
        return None, match["limit"]
    price = {"amount_ore": ore, "quantity": int(match["quantity"] or 1),
             "unit": match["unit"].lower() if match["unit"] else None,
             "membership_required": membership}
    if match["deposit"]:
        price["deposit_additional"] = True
    return price, match["limit"]


def card_offers(card):
    availability = card.get("formattedStockStatus") or ""
    if "varuhus" not in availability.casefold() and card.get("isClickAndCollectEnabled") is not True:
        return []
    sku, title, path = (card[key] for key in ("skuCode", "name", "url"))
    if (not isinstance(sku, str) or not sku.isdigit() or not isinstance(title, str) or not title.strip()
            or not isinstance(path, str) or not PRODUCT_PATH.fullmatch(path) or not path.endswith(f"-{sku}/")):
        raise ValueError(f"Invalid ÖoB offer identity for {sku!r}")
    sales = card["formattedSalesInfo"]
    if sales["currencyCode"] != "SEK":
        raise ValueError(f"Unexpected ÖoB offer currency for {sku}")
    member_only = card["isPriceForMembersOnly"]
    if type(member_only) is not bool:
        raise ValueError(f"Invalid ÖoB membership badge for {sku}")
    brand = (card.get("brand") or "").strip()
    common = {"product_code": sku, "title": title.strip(), "offer_url": ORIGIN + path,
              "brands": [brand] if brand else [], "volume": card.get("shortDescription"),
              "description": availability, "valid_from": None, "valid_until": None}
    result = []

    def add(label, price, limit, membership):
        condition = "Medlemspris" if membership else "Medlemsvillkor anges för varan" if member_only else None
        result.append({**common, "price": price, "price_label": label, "condition_label": condition,
                       "membership_required": membership, "purchase_limit": limit})

    # Cards can mark a product as having member pricing without identifying which badge is the club tier.
    for entry in sales["labels"]:
        if entry["type"] != 2:
            continue
        label = entry["name"].strip()
        membership = True if MEMBER.search(label) else None if member_only else False
        price, limit = parse_price(label, membership)
        if price or PROMOTION.search(label) or MEMBER.search(label):
            add(label, price, limit, membership)

    current_label = (sales.get("formattedSale") or "").strip()
    current, _ = parse_price(current_label, member_only)
    previous, _ = parse_price((sales.get("formattedOriginal") or "").strip(), False)
    discounted = current is not None and previous is not None and current["amount_ore"] < previous["amount_ore"]
    if card["hasPrice"] and current_label and (discounted or card.get("formattedSavings") or (member_only and not result)):
        # When a card carries promo badges, use those as the evidence for membership on the badges only.
        membership = None if member_only and result else member_only
        current, limit = parse_price(current_label, membership)
        add(current_label, current, limit, membership)
    return result


def collect(get):
    page = page_content(get, HOME_URL, "HomePageModel")
    blocks = [b["content"] for b in page["mainContentArea"]["items"] if b["contentType"] == "ExtendedListBlock"
              and ((b["content"].get("bottomLink") or {}).get("href") or "").rstrip("/") == LEAFLET_URL.rstrip("/")]
    if len(blocks) != 1:
        raise ValueError("Expected one ÖoB featured product block linking to the weekly leaflet")
    block = blocks[0]
    cards = block["mainContentArea"]["items"]
    if not isinstance(cards, list) or not cards or any(c["contentType"] != "ItemEntry" for c in cards):
        raise ValueError("Invalid ÖoB featured product block")
    offers, evidence = {}, {}
    for entry in cards:
        card = entry["content"]
        raw = {key: card[key] for key in CARD_FIELDS if key in card}
        evidence[digest(raw)] = raw
        for offer in card_offers(card):
            offers[digest(offer)] = offer
    if not offers:
        raise ValueError("No readable in-store promotions in ÖoB's featured product block")
    ordered = [offers[key] for key in sorted(offers)]
    return {"schema_version": 2, "source_type": "campaigns", "parser_version": PARSER_VERSION,
            "source_hash": digest(ordered), "title": f"ÖoB · {block['title']}", "source_url": HOME_URL,
            "leaflet_url": LEAFLET_URL, "offers": ordered, "raw_offer_cards": [evidence[k] for k in sorted(evidence)]}
