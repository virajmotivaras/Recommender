"""Collect Jula's public weekly and JulaClub offers."""
import json
import re
from datetime import datetime
from decimal import Decimal
from html.parser import HTMLParser
from pathlib import Path
from zoneinfo import ZoneInfo

from . import areas
from .parser import digest, parse_campaign_price_label

ORIGIN = "https://www.jula.se"
STORES_URL = ORIGIN + "/vara-varuhus/"
WEEKLY_URL = ORIGIN + "/erbjudanden/aktuell-kampanj/"
CLUB_URL = ORIGIN + "/erbjudanden/julaclub-erbjudanden/"
LEAFLET_URL = ORIGIN + "/erbjudanden/kampanjblad/"
PARSER_VERSION = "1.0.0"
STORE_PATH = re.compile(r"/vara-varuhus/[a-z0-9-]+/")
PRODUCT_PATH = re.compile(r"/catalog/(?:[a-z0-9-]+/)+[a-z0-9-]+-[0-9]+/")
SALE_TYPES = {"Campaign", "JulaClub", "Sale"}
CARD_FIELDS = ("id", "productId", "title", "subTitle", "variantText", "url", "brand", "displayPrice",
               "basePrice", "productTags", "isSellableInStore", "isSellableOnWeb", "expired",
               "hasMultipleVariants", "productInStockAtStores", "productInStockAtStoresCount")


class NextData(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.reading = False
        self.parts = []
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attrs):
        if tag == "script" and dict(attrs).get("id") == "__NEXT_DATA__":
            self.reading = True

    def handle_data(self, data):
        if self.reading:
            self.parts.append(data)

    def handle_endtag(self, tag):
        if tag == "script":
            self.reading = False


def page_fields(get, url, component):
    response = get(url)
    if isinstance(response, dict):
        components = [response]
    else:
        payload = NextData(response).parts
        if not payload:
            raise ValueError(f"Missing Jula page data at {url}")
        data = json.loads("".join(payload))
        components = data["props"]["pageProps"]["layoutData"]["sitecore"]["route"]["placeholders"]["jula-main"]
    matches = [c["fields"] for c in components if c.get("componentName") == component]
    if len(matches) != 1 or not isinstance(matches[0], dict):
        raise ValueError(f"Expected one Jula {component} component at {url}")
    return matches[0]


def load_capture(path):
    """Use complete public browser pages when the direct HTTP client is challenged."""
    path = Path(path)
    if path.is_dir():
        pages = {url: (path / filename).read_text(encoding="utf-8-sig") for url, filename in (
            (STORES_URL, "stores.html"), (WEEKLY_URL, "weekly.html"), (CLUB_URL, "club.html"))}
    else:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("pages"), dict):
            raise ValueError("Invalid Jula browser capture")
        pages = {}
        for url, component in data["pages"].items():
            source = url.split("?", 1)[0]
            if source not in {STORES_URL, WEEKLY_URL, CLUB_URL} or source in pages or not isinstance(component, dict):
                raise ValueError(f"Unexpected or duplicate Jula capture page: {url}")
            pages[source] = component
        if set(pages) != {STORES_URL, WEEKLY_URL, CLUB_URL}:
            raise ValueError("Jula capture needs the store directory, weekly listing and JulaClub listing")
    for url in (WEEKLY_URL, CLUB_URL):
        fields = page_fields(pages.__getitem__, url, "ProductList")
        if fields.get("hasNextPage") is not False:
            raise ValueError(f"Jula capture needs a fully loaded listing at {url}")
    return pages.__getitem__


def discover(get, city, skipped=None):
    area = areas.area(city)
    entries = page_fields(get, STORES_URL, "StoreList")["stores"]
    if not isinstance(entries, list):
        raise ValueError("Invalid Jula store directory")
    stores = {}
    for entry in entries:
        town = entry.get("city") or ""
        if (not area.matches(town, areas.postal_code(entry.get("postalCode")))
                or entry.get("isActive") is not True):
            continue
        sid, name, street, postal, path = (entry[key] for key in ("id", "name", "streetAddress", "postalCode", "url"))
        if (not isinstance(sid, str) or not sid.isdigit() or not STORE_PATH.fullmatch(path)
                or not all(isinstance(s, str) and s.strip() for s in (name, street, postal))):
            areas.reject(skipped, f"jula:{sid}", f"Invalid Jula store record for {town}")
            continue
        stores[sid] = {"id": f"jula:{sid}", "store_id": sid, "retailer": "jula", "name": f"Jula {name}",
                       "formatted_address": f"{street}, {postal} {town}", "city": town,
                       "municipality": areas.municipality(town, areas.postal_code(postal)),
                       "source_url": ORIGIN + path}
    if not stores:
        raise ValueError(f"No Jula stores matched {city!s}")
    return list(stores.values())


def listing(get, url):
    fields = page_fields(get, url, "ProductList")
    total = fields["total"]
    if type(total) is not int or not 0 <= total <= 2_000:
        raise ValueError(f"Invalid Jula product count at {url}")
    if fields["hasNextPage"] is True:
        url += f"?pl-pageSize={total}"
        fields = page_fields(get, url, "ProductList")
    products = fields["products"]
    if (fields["total"] != total or fields["hasNextPage"] is not False or fields["itemsShown"] != total
            or not isinstance(products, list) or len(products) != total
            or len({p["id"] for p in products}) != total):
        raise ValueError(f"Incomplete or changing Jula product listing at {url}")
    return products


def amount_ore(amount):
    if type(amount) not in (int, float):
        raise ValueError("Invalid Jula offer price")
    ore = Decimal(str(amount)) * 100
    if not ore.is_finite() or ore <= 0 or ore != ore.to_integral_value():
        raise ValueError("Invalid Jula price in öre")
    return int(ore)


def fixed_label(ore):
    return f"{Decimal(ore) / 100:.2f} kr".replace(".00 kr", " kr").replace(".", ",")


def local_expiry(value):
    if value is None:
        return None
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError("Jula offer expiry is missing its time zone")
    return parsed.astimezone(ZoneInfo("Europe/Stockholm")).isoformat()


def bundle_price(label):
    # A tag like '3 för 2' has no fixed amount. Julas numeric labels use .- or decimal öre.
    label = re.sub(r"^julaclub\s+", "", " ".join(label.split()), flags=re.I)
    label = re.sub(r"[.:]-$", " kr", label)
    if re.search(r"[,.][0-9]{2}$", label):
        label += " kr"
    label = re.sub(r"(?<=\d) (?=\d)", "", label)
    parsed = parse_campaign_price_label(label)
    return parsed if parsed and parsed[0] > 0 and parsed[1] > 1 else None


def card_offers(card):
    if card["expired"] or not card["isSellableInStore"]:
        return []
    article, title, path = (card[k] for k in ("id", "title", "url"))
    if (not isinstance(article, str) or not article.isdigit() or not title.strip()
            or not PRODUCT_PATH.fullmatch(path) or not path.endswith(f"-{article}/")):
        raise ValueError(f"Invalid Jula product identity for {article!r}")
    sale = card["displayPrice"]
    price_type = sale["priceType"]
    tags = card.get("productTags") or []
    bundles = [t["text"].strip() for t in tags if t["type"] == "QtyBasedOffer"]
    low_price = next((t["text"].strip() for t in tags if t["type"] == "JulaHero"), None)
    brand = ((card.get("brand") or {}).get("title") or "").strip()
    common = {"product_code": article, "offer_url": ORIGIN + path, "title": title.strip(),
              "brands": [brand] if brand else [], "volume": card.get("variantText") or None,
              "description": card.get("subTitle") or card.get("shortText") or "",
              "buyable_online": card["isSellableOnWeb"], "valid_from": None}
    offers = []
    if price_type in SALE_TYPES or (price_type == "Base" and low_price and not bundles):
        ore = amount_ore(sale["priceIncVat"]["value"])
        member = price_type == "JulaClub"
        from_price = sale["fromPrice"]
        limit = sale.get("maxPurchaseQuantity")
        offers.append({**common, "membership_required": member,
            "price": None if from_price else {"amount_ore": ore, "quantity": 1, "unit": None,
                                              "membership_required": member},
            "price_label": ("Från " if from_price else "") + fixed_label(ore),
            "condition_label": "JulaClub" if member else low_price,
            "purchase_limit": f"Max {limit}" if limit else None,
            "valid_until": local_expiry(sale.get("validTo")) if price_type != "Base" else None})
    for label in bundles:
        parsed = bundle_price(label)
        member = True if "julaclub" in label.casefold() else None if price_type == "JulaClub" else False
        price = None
        if parsed:
            amount, quantity, unit = parsed
            price = {"amount_ore": int(amount * 100), "quantity": quantity, "unit": unit,
                     "membership_required": member}
        offers.append({**common, "price": price, "price_label": label, "membership_required": member,
                       "condition_label": "JulaClub" if member else None, "purchase_limit": None, "valid_until": None})
    return offers


def collect(get):
    offers, evidence = {}, {}
    for url in (WEEKLY_URL, CLUB_URL):
        for card in listing(get, url):
            candidates = card_offers(card)
            if not candidates:
                continue
            raw = {k: card[k] for k in CARD_FIELDS if k in card}
            evidence.setdefault(digest(raw), {"card": raw, "source_urls": []})["source_urls"].append(url)
            for offer in candidates:
                price = offer["price"]
                terms = [price["amount_ore"], price["quantity"], price["unit"]] if price else [offer["price_label"].casefold()]
                key = digest([offer["product_code"], terms, offer["membership_required"], offer["valid_until"],
                              offer["purchase_limit"]])
                offers.setdefault(key, offer)
    if not offers:
        raise ValueError("No readable Jula in-store offers in the weekly or JulaClub listings")
    return [offers[key] for key in sorted(offers)], [evidence[key] for key in sorted(evidence)]


def for_store(store, campaign):
    offers, evidence = campaign
    available = set()
    known = set()
    for row in evidence:
        card = row["card"]
        locations = card.get("productInStockAtStores")
        if isinstance(locations, list):
            if any(s["id"] == store["store_id"] for s in locations):
                available.add(card["id"])
            elif not card.get("hasMultipleVariants") and card.get("productInStockAtStoresCount") == len(locations):
                known.add(card["id"])
    local = [{**o, "in_stock_at_store": True if o["product_code"] in available else
              False if o["product_code"] in known else None} for o in offers]
    return {"schema_version": 2, "source_type": "campaigns", "parser_version": PARSER_VERSION,
            "source_hash": digest(local), "title": "Jula weekly and JulaClub offers", "source_url": WEEKLY_URL,
            "leaflet_url": LEAFLET_URL, "campaign_urls": [WEEKLY_URL, CLUB_URL],
            "offers": local, "raw_offer_cards": evidence}
