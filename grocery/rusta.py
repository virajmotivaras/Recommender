"""Collect in-store offers from Rusta Sweden's public weekly and Club listings."""
import json
import re
from decimal import Decimal
from itertools import count

from . import areas
from .parser import digest, parse_campaign_price_label

ORIGIN = "https://www.rusta.com"
STORES_URL = ORIGIN + "/sv-se/varuhus"
WEEKLY_URL = ORIGIN + "/sv-se/erbjudanden"
CLUB_URL = ORIGIN + "/sv-se/club-rusta/medlemserbjudanden"
LEAFLET_URL = ORIGIN + "/sv-se/bladet"
PARSER_VERSION = "1.0.0"
PAGE_STATE = re.compile(r"\bwindow\.CURRENT_PAGE\s*=\s*")
STORE_PATH = re.compile(r"/sv-se/varuhus/[a-z0-9-]+")
PRODUCT_PATH = re.compile(r"/sv-se/(?:[^/?#\s\\]+/)+[^/?#\s\\]+-[0-9]+/?")
BUNDLE_QUANTITY = re.compile(r"([2-9]|[1-9][0-9]+)\s+för", re.I)
SORT_ORDERS = ("PRICE_ASCENDING", "PRICE_DESCENDING", "DISCOUNT")
OFFER_FIELDS = ("code", "variationCode", "displayName", "subTitle", "url", "price", "memberPrice",
                "buyableInStore", "buyableOnline", "promotionName", "promotionDescription", "campaignLabel",
                "hasMemberMultiComboPromotion", "isSale", "isOutlet", "saveLabelPercent", "saveLabelPrice")


def page_state(get, url):
    html = get(url)
    marker = PAGE_STATE.search(html)
    if marker is None:
        raise ValueError(f"Missing Rusta page data at {url}")
    data, _ = json.JSONDecoder().raw_decode(html, marker.end())
    if not isinstance(data, dict) or data.get("url") != url.removeprefix(ORIGIN):
        raise ValueError(f"Unexpected Rusta page data at {url}")
    return data


def discover(get, city, skipped=None):
    area = areas.area(city)
    entries = page_state(get, STORES_URL)["stores"]
    if not isinstance(entries, list):
        raise ValueError("Invalid Rusta store directory")
    stores = {}
    for entry in entries:
        content = entry["content"]
        town = content["city"]["$c"]
        postal_text = content.get("postalCode", {}).get("$c")
        if not town or not area.matches(town, areas.postal_code(postal_text)):
            continue
        sid, name, street, postal = (content[key]["$c"] for key in ("storeId", "name", "street", "postalCode"))
        path = entry["url"]
        if (type(sid) is not int or sid <= 0 or not STORE_PATH.fullmatch(path)
                or not all(isinstance(s, str) and s.strip() for s in (name, street, postal))):
            areas.reject(skipped, f"rusta:{sid}", f"Invalid Rusta store record for {town}")
            continue
        stores[sid] = {"id": f"rusta:{sid}", "store_id": str(sid), "retailer": "rusta", "name": f"Rusta {name}",
                       "formatted_address": f"{street}, {postal} {town}", "city": town,
                       "municipality": areas.municipality(town, areas.postal_code(postal)),
                       "source_url": ORIGIN + path}
    if not stores:
        raise ValueError(f"No Rusta stores matched {city!s}")
    return list(stores.values())


def listing_pages(get, listing_url):
    total = page_size = None
    seen_codes = set()
    # Ties can move across page boundaries. Try another public sort if a pass repeats products.
    for sort in SORT_ORDERS:
        sorted_url = f"{listing_url}?sortBy={sort}"
        for number in count(1):
            url = sorted_url if number == 1 else f"{sorted_url}&page={number}"
            data = page_state(get, url)
            if total is None:
                total, page_size = data["totalProductCount"], data["countPerPage"]
                if type(total) is not int or not 0 <= total <= 10_000 or type(page_size) is not int or page_size < 1:
                    raise ValueError(f"Invalid Rusta listing size at {url}")
            cards = data["products"]
            expected = min(page_size, total - (number - 1) * page_size)
            if (data["pageNumber"] != number or data["countPerPage"] != page_size
                    or data["totalProductCount"] != total or data["sortOptions"]["value"] != sort
                    or not isinstance(cards, list) or len(cards) != expected):
                raise ValueError(f"Incomplete or changing Rusta listing at {url}")
            seen_codes.update(card["code"] for card in cards)
            if len(seen_codes) > total:
                raise ValueError(f"Rusta listing changed during pagination at {url}")
            yield url, cards
            if len(seen_codes) == total:
                return
            if number * page_size >= total:
                break
    raise ValueError(f"Incomplete Rusta listing at {listing_url}: saw {len(seen_codes)} of {total} products")


def amount_ore(amount):
    if type(amount) not in (int, float):
        return None
    ore = Decimal(str(amount)) * 100
    return int(ore) if ore.is_finite() and ore > 0 and ore == ore.to_integral_value() else None


def kr_label(ore):
    whole, cents = divmod(ore, 100)
    return f"{whole},{cents:02d} kr" if cents else f"{whole} kr"


def bundle_price(price_data, promotion, badge):
    ore = amount_ore(price_data.get("multiPrice"))
    if ore is None:
        return None
    advertised = parse_campaign_price_label(re.sub(r":\s*-\s*$", " kr", promotion))
    if advertised:
        amount, quantity, unit = advertised
        if quantity > 1 and amount * 100 == ore:
            return ore, quantity, unit
        return None
    quantity = BUNDLE_QUANTITY.fullmatch(badge)
    return (ore, int(quantity[1]), None) if quantity else None


def product_offers(card, club_listing):
    if type(card["buyableInStore"]) is not bool or type(card["buyableOnline"]) is not bool:
        raise ValueError("Invalid Rusta product sales channels")
    if not card["buyableInStore"]:
        return []
    code, title, path = card["code"], card["displayName"], card["url"]
    if not isinstance(code, str) or not code.isdigit() or not title.strip() or not PRODUCT_PATH.fullmatch(path):
        raise ValueError(f"Invalid Rusta product identity for {code!r} at {path!r}")
    price_data = card["price"]
    badge = ((card.get("campaignLabel") or {}).get("text") or "").strip()
    promotion = (card.get("promotionName") or "").strip()
    description = (card.get("promotionDescription") or "").strip()
    member = club_listing or card.get("memberPrice") is True or badge == "Club"
    member_combo = card.get("hasMemberMultiComboPromotion") is True
    member_price = amount_ore((price_data.get("memberCurrent") or {}).get("inclVat"))
    current = amount_ore((price_data.get("current") or {}).get("inclVat"))
    original = amount_ore((price_data.get("original") or {}).get("inclVat"))
    discounted = (current is not None and original is not None and current < original
                  or card.get("isSale") is True or card.get("isOutlet") is True)
    common = {"product_code": code, "title": title.strip(), "offer_url": ORIGIN + path,
              "brands": [], "volume": card.get("subTitle"), "description": description,
              "buyable_online": card["buyableOnline"], "valid_from": None, "valid_until": None,
              "purchase_limit": None}
    offers = []

    def add(ore, member, terms=None, quantity=1, unit=None):
        price = label = None
        if ore is not None:
            price = {"amount_ore": ore, "quantity": quantity, "unit": unit, "membership_required": member}
            label = (f"{quantity} för " if quantity > 1 else "") + kr_label(ore) + (f"/{unit}" if unit else "")
        condition = " · ".join(part for part in ("Club Rusta" if member else None, terms) if part)
        offers.append({**common, "price": price, "price_label": label or terms,
                       "condition_label": condition or None, "membership_required": member})

    unit = "m²" if amount_ore(price_data.get("boxPrice")) is not None else None
    if member_combo or promotion or price_data.get("multiPrice") is not None:
        ore, quantity, bundle_unit = bundle_price(price_data, promotion, badge) or (None, 1, None)
        terms = promotion or badge or None
        add(ore, member or member_combo, terms if ore is None else None, quantity=quantity, unit=bundle_unit)
    elif not club_listing and discounted:
        public_badge = badge if badge != "Club" else None
        add(current, False, "Outlet" if card.get("isOutlet") else public_badge, unit=unit)
    if member_price is not None or (not offers and member):
        add(member_price, True, unit=unit)
    elif not offers and badge:
        add(None, False, badge)
    return offers


def collect(get):
    offers, evidence = {}, {}
    for listing in (WEEKLY_URL, CLUB_URL):
        by_code = {}
        for url, cards in listing_pages(get, listing):
            for card in cards:
                candidates = product_offers(card, club_listing=listing == CLUB_URL)
                if by_code.setdefault(card["code"], candidates) != candidates:
                    raise ValueError(f"Rusta product {card['code']} changed during pagination at {url}")
                if not candidates:
                    continue
                raw = {field: card[field] for field in OFFER_FIELDS if field in card}
                evidence.setdefault(digest(raw), {"card": raw, "source_urls": []})["source_urls"].append(url)
                for offer in candidates:
                    offers[digest(offer)] = offer
    if not offers:
        raise ValueError("No Rusta in-store offers in the weekly or Club listings")
    ordered = [offers[key] for key in sorted(offers)]
    return {"schema_version": 2, "source_type": "campaigns", "parser_version": PARSER_VERSION,
            "source_hash": digest(ordered), "title": "Rusta weekly and Club Rusta offers",
            "source_url": WEEKLY_URL, "leaflet_url": LEAFLET_URL, "campaign_urls": [WEEKLY_URL, CLUB_URL],
            "offers": ordered, "raw_offer_cards": [evidence[key] for key in sorted(evidence)]}
