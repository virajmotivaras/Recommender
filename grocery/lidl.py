"""Collect regional in-store offers embedded in Lidl Sweden's public website."""
import json
import re
from datetime import datetime
from decimal import Decimal
from html.parser import HTMLParser
from zoneinfo import ZoneInfo

from . import areas
from .parser import digest

ORIGIN = "https://www.lidl.se"
HOME_URL = ORIGIN + "/"
STORES_PATH = "/s/sv-SE/butiker/"
STORES_URL = ORIGIN + STORES_PATH
LEAFLETS_URL = ORIGIN + "/c/reklamblad/s10018018"
PARSER_VERSION = "1.0.0"
CAMPAIGN_PATH = re.compile(r"/c/store/[a-z0-9-]+/a[0-9]+")
STORE_PATH = re.compile(re.escape(STORES_PATH) + r"[a-z0-9-]+/(?:[a-z0-9-]+/)?")
PRODUCT_PATH = re.compile(r"/p/[a-z0-9-]+/p[0-9]+")
OFFER_FIELDS = ("itemId", "productId", "title", "canonicalPath", "brand", "keyfacts", "storeStartDate",
                "storeEndDate", "multipack", "disclaimers")


class SitePage(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.links = {}
        self.cards = []
        self.payload = None
        self.anchor = None
        self.label = []
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "a":
            href = (attrs.get("href") or "").split("?", 1)[0]
            self.anchor = href if STORE_PATH.fullmatch(href) or CAMPAIGN_PATH.fullmatch(href) else None
            self.label = []
        if tag == "script" and attrs.get("id") == "__NUXT_DATA__":
            self.payload = attrs.get("data-src")
        if tag == "div" and "data-grid-data" in attrs:
            self.cards.append(json.loads(attrs["data-grid-data"]))

    def handle_data(self, data):
        if self.anchor:
            self.label.append(data)

    def handle_endtag(self, tag):
        if tag == "a":
            if self.anchor and not self.links.get(self.anchor):
                self.links[self.anchor] = "".join(self.label).strip()
            self.anchor = None


class OfferText(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.parts = []
        self.feed(html)
        self.close()

    def handle_data(self, data):
        if data.strip():
            self.parts.append(data.strip())


def value(payload, record, field):
    index = record[field]
    if type(index) is not int or not 0 <= index < len(payload):
        raise ValueError(f"Invalid Lidl store payload reference: {field}")
    return payload[index]


def store_details(path, get):
    url = ORIGIN + path
    payload_url = SitePage(get(url)).payload
    if not payload_url or payload_url.split("?", 1)[0] != path + "_payload.json":
        raise ValueError(f"No Lidl store payload at {url}")
    payload = json.loads(get(ORIGIN + payload_url))
    if not isinstance(payload, list):
        raise ValueError(f"Unexpected Lidl store payload at {url}")
    records = [p for p in payload if isinstance(p, dict) and
               {"objectNumber", "storeName", "address", "marketingData", "nearbyStores"} <= p.keys()]
    if len(records) != 1:
        raise ValueError(f"Expected one primary Lidl store record at {url}")
    record = records[0]
    def field(name):
        return value(payload, record, name)

    address, marketing = field("address"), field("marketingData")
    town, street, number, postal = (value(payload, address, f) for f in ("city", "streetName", "streetNumber", "zip"))
    store_id, name, region = field("objectNumber"), field("storeName"), value(payload, marketing, "offerRegion")
    # Shopping-centre branches such as Kista Galleria have no street number.
    if (not all(isinstance(s, str) and s.strip() for s in (town, street, postal, store_id, name))
            or not isinstance(number, str) or not re.fullmatch(r"SE[0-9]+", store_id)
            or type(region) is not int or region <= 0):
        raise ValueError(f"Invalid Lidl store address, identity, or region at {url}")
    return {"id": f"lidl:{store_id}", "retailer": "lidl", "store_id": store_id, "name": f"Lidl {name}",
            "formatted_address": f"{' '.join(p for p in (street, number.strip()) if p)}, {postal} {town}",
            "city": town, "municipality": areas.municipality(town, areas.postal_code(postal)), "source_url": url,
            "offer_region": str(region)}


def discover(get, city, skipped=None):
    area = areas.area(city)
    entries = SitePage(get(STORES_URL)).links
    matches = {path for path, label in entries.items() if path.startswith(STORES_PATH)
               and area.may_include_town(label)}
    if not matches:
        raise ValueError(f"No Lidl stores matched {city!s}; check city or upstream directory")
    paths = set()
    for path in matches:
        if "/" in path.removeprefix(STORES_PATH).strip("/"):
            paths.add(path)
        else:
            paths.update(p for p in SitePage(get(ORIGIN + path)).links if p.startswith(path)
                         and "/" in p.removeprefix(STORES_PATH).strip("/"))
    stores = {}
    for path in sorted(paths):
        try:
            store = store_details(path, get)
        except (ValueError, KeyError, TypeError) as error:
            areas.reject(skipped, ORIGIN + path, str(error))
            continue
        if area.matches(store["city"], areas.postal_code(store["formatted_address"])):
            stores[store["id"]] = store
    if not stores:
        raise ValueError(f"No Lidl stores matched {city!s} in the linked store pages")
    return list(stores.values())


def campaigns(get):
    paths = sorted(p for p in SitePage(get(HOME_URL)).links if CAMPAIGN_PATH.fullmatch(p))
    if not paths:
        raise ValueError("No Lidl in-store campaign links on the homepage")
    pages = []
    for path in paths:
        url = ORIGIN + path
        cards = SitePage(get(url)).cards
        if not cards or not all(isinstance(c, dict) and "regionsV2" in c for c in cards):
            raise ValueError(f"No readable Lidl offer cards at {url}")
        pages.append((url, cards))
    return pages


def price_details(data, member, multipack):
    amount = data["price"]
    if type(amount) not in (int, float) or data["currencyCode"] != "SEK":
        raise ValueError("Invalid Lidl price amount or currency")
    money = Decimal(str(amount))
    if not money.is_finite() or money < 0 or money * 100 != (money * 100).to_integral_value():
        raise ValueError("Lidl price must be a nonnegative amount in whole öre")
    base_price = (data.get("basePrice") or {}).get("text") or ""
    # A comparison price like 53,80 kr/kg does not make a packaged item's price per kg.
    unit_match = re.match(r"^/(kg|st|l)\b", base_price)
    unit = unit_match[1] if unit_match else None
    from_price = (data.get("discount") or {}).get("showFrom") or data.get("variantsHaveDifferentPrices")
    label = f"{'Från ' if from_price else ''}{money:.2f} kr".replace(".", ",") + (f"/{unit}" if unit else "")
    price = None if from_price or multipack else {"amount_ore": int(money * 100), "quantity": 1, "unit": unit,
                                                   "membership_required": member}
    return price, label, (data.get("packaging") or {}).get("text")


def price_time(value, zone):
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError("Lidl price dates must specify a time zone")
    return parsed.astimezone(zone)


def offers_for_card(card, prices, zone):
    start, end = card["storeStartDate"], card["storeEndDate"]
    if type(start) is not int or type(end) is not int or start > end:
        raise ValueError("Invalid Lidl in-store offer window")
    start, end = datetime.fromtimestamp(start, zone), datetime.fromtimestamp(end, zone)
    item, product, title, path = (card[k] for k in ("itemId", "productId", "title", "canonicalPath"))
    if (type(item) is not int or type(product) is not int or not isinstance(title, str) or not title.strip()
            or not isinstance(path, str) or not PRODUCT_PATH.fullmatch(path)):
        raise ValueError("Invalid Lidl product identity or URL")
    notes = OfferText((card.get("keyfacts") or {}).get("description") or "").parts
    brand = (card.get("brand") or {}).get("name")
    common = {"item_id": item, "product_id": product, "title": title.strip(), "offer_url": ORIGIN + path,
              "brands": [brand] if brand else [], "description": " · ".join(notes),
              "purchase_limit": next((part for part in notes if part.lower().startswith("max ")), None)}
    tiers = []
    if "currentPrice" in prices:
        tiers.append((False, prices["currentPrice"]))
    if "currentLidlPlusPrice" in prices:
        tiers.append((True, prices["currentLidlPlusPrice"]["price"]))
    tiers.extend((True, tier["price"]["price"]) for tier in prices.get("futureLidlPlusPrices", []))
    offers = []
    for member, data in tiers:
        valid_from = max(start, price_time(data["startDate"], zone))
        valid_until = min(end, price_time(data["endDate"], zone))
        if valid_from > valid_until:
            continue
        price, label, volume = price_details(data, member, card.get("multipack"))
        offers.append({**common, "price": price, "price_label": label, "volume": volume,
                       "condition_label": "Med Lidl Plus" if member else None,
                       "valid_from": valid_from.date().isoformat(), "valid_until": valid_until.isoformat()})
    return offers or [{**common, "price": None, "price_label": None, "volume": None, "condition_label": None,
                       "valid_from": start.date().isoformat(), "valid_until": end.isoformat()}]


def collect(store, pages):
    evidence, offers = {}, {}
    zone = ZoneInfo("Europe/Stockholm")
    region = store["offer_region"]
    for url, cards in pages:
        for card in cards:
            region_info = card["regionsV2"].get(region)
            if not region_info or region_info["status"] != "ONLINE":
                continue
            regional_prices = card.get("regionsPrices") or {}
            price_id = region_info.get("regionPriceId")
            if price_id is None and regional_prices:
                raise ValueError(f"Lidl price region is missing from product {card['itemId']}")
            prices = regional_prices.get(str(price_id), {})
            raw = {k: card[k] for k in OFFER_FIELDS if k in card}
            raw.update(region=region, region_info=region_info, prices=prices)
            evidence_key = digest(raw)
            if evidence_key not in evidence:
                evidence[evidence_key] = {**raw, "source_urls": []}
                for offer in offers_for_card(card, prices, zone):
                    offers[digest(offer)] = offer
            evidence[evidence_key]["source_urls"].append(url)
    if not evidence:
        raise ValueError(f"No campaign cards for Lidl offer region {region}")
    ordered = [offers[key] for key in sorted(offers)]
    return {"schema_version": 2, "source_type": "campaigns", "parser_version": PARSER_VERSION,
            "source_hash": digest([region, ordered]), "title": "Lidl in-store offers",
            "source_url": HOME_URL, "leaflet_url": LEAFLETS_URL, "offer_region": region,
            "offers": ordered, "raw_offer_cards": [evidence[k] for k in sorted(evidence)]}
