"""Collect store-specific offers from Hemköp's structured campaign feed."""
import json
import logging
from datetime import datetime
from decimal import Decimal
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from .parser import digest, parse_campaign_price_label

STORES_URL = "https://www.hemkop.se/axfood/rest/store?online=false"
CAMPAIGNS_URL = "https://www.hemkop.se/search/campaigns/offline"
PARSER_VERSION = "1.0.0"
PAGE_SIZE = 100
log = logging.getLogger(__name__)


def campaign_url(store_id, page):
    return f"{CAMPAIGNS_URL}?{urlencode(dict(q=store_id, type='PERSONAL_GENERAL', page=page, size=PAGE_SIZE))}"


def campaign_price(promotion, label):
    parsed_price = parse_campaign_price_label(label)
    if parsed_price:
        amount, quantity, unit = parsed_price
        reported_amount = promotion.get("price")
        reported_quantity = promotion.get("qualifyingCount")
        if ((reported_amount is None or (type(reported_amount) in (int, float)
                                         and Decimal(str(reported_amount)) == amount))
                and (reported_quantity is None or (type(reported_quantity) is int
                                                   and reported_quantity == quantity))):
            return {"amount_ore": int(amount * 100), "quantity": quantity,
                    "unit": unit,
                    "membership_required": {"LOYALTY": True, "GENERAL": False}.get(promotion.get("campaignType"))}
    log.warning("Unrecognized or inconsistent Hemköp price for campaign %s: %r", promotion["code"], label)
    return None


def normalize_offer(promotion, zone):
    if not isinstance(promotion, dict):
        raise ValueError("Expected a Hemköp promotion object")
    code, product, title = (promotion.get(k) for k in ("code", "mainProductCode", "name"))
    if not all(isinstance(value, str) and value.strip() for value in (code, product, title)):
        raise ValueError("Hemköp promotion is missing its code, product code, or name")
    products = promotion.get("productCodes")
    brands = promotion.get("brands")
    if products is not None and (not isinstance(products, list) or not all(isinstance(p, str) for p in products)):
        raise ValueError(f"Invalid product codes for Hemköp campaign {code}")
    if brands is not None and (not isinstance(brands, list) or not all(isinstance(b, str) for b in brands)):
        raise ValueError(f"Invalid brands for Hemköp campaign {code}")
    text_fields = ("cartLabel", "description", "weightVolume", "campaignType", "promotionType",
                   "conditionLabel", "redeemLimitLabel", "comparePrice", "savePrice", "startDate")
    if any(promotion.get(k) is not None and not isinstance(promotion[k], str) for k in text_fields):
        raise ValueError(f"Invalid text fields for Hemköp campaign {code}")
    label = promotion.get("cartLabel")
    start, until = promotion.get("startDate"), promotion.get("validUntil")
    if until is not None and type(until) is not int:
        raise ValueError(f"Invalid expiry for Hemköp campaign {code}")
    valid_from = datetime.strptime(start, "%d/%m-%Y").date().isoformat() if start else None
    # The feed's display endDate can have the wrong year.
    valid_until = datetime.fromtimestamp(until / 1000, zone).isoformat() if until is not None else None
    return {
        "code": code, "main_product_code": product, "product_codes": sorted(set(products or [])),
        "title": title.strip(), "brands": sorted(set(brands or [])),
        "description": promotion.get("description"), "volume": promotion.get("weightVolume"),
        "price": campaign_price(promotion, (label or "").strip()), "price_label": label,
        "campaign_type": promotion.get("campaignType"), "promotion_type": promotion.get("promotionType"),
        "condition_label": promotion.get("conditionLabel"), "purchase_limit": promotion.get("redeemLimitLabel"),
        "redeem_limit": promotion.get("redeemLimit"), "threshold": promotion.get("threshold"),
        "mix_and_match": promotion.get("realMixAndMatch"), "compare_price": promotion.get("comparePrice"),
        "save_price": promotion.get("savePrice"), "valid_from": valid_from, "valid_until": valid_until,
    }


def collect(store, get):
    responses, offers = [], {}
    expected = None
    zone = ZoneInfo("Europe/Stockholm")
    page = 0
    while True:
        response = json.loads(get(campaign_url(store["store_id"], page)))
        if not isinstance(response, dict):
            raise ValueError("Expected a Hemköp campaign response object")
        pagination, results = response.get("pagination"), response.get("results")
        if not isinstance(pagination, dict) or not isinstance(results, list):
            raise ValueError("Missing pagination or results in Hemköp campaign response")
        current, size, pages, total = (pagination.get(k) for k in
                                      ("currentPage", "pageSize", "numberOfPages", "totalNumberOfResults"))
        if (any(type(n) is not int for n in (current, size, pages, total))
                or current != page or size <= 0 or total < 0
                or pages not in ({0, 1} if not total else {(total + size - 1) // size})
                or len(results) != min(size, max(0, total - page * size))
                or (expected is not None and expected != (size, pages, total))):
            raise ValueError(f"Inconsistent Hemköp campaign pagination on page {page}")
        expected = (size, pages, total)
        responses.append(response)
        for result in results:
            promotions = result.get("potentialPromotions") if isinstance(result, dict) else None
            if not isinstance(promotions, list) or not promotions:
                raise ValueError(f"Missing Hemköp promotions on page {page}")
            for promotion in promotions:
                offer = normalize_offer(promotion, zone)
                key = (offer["code"], offer["main_product_code"])
                if offers.setdefault(key, offer) != offer:
                    raise ValueError(f"Conflicting records for Hemköp campaign {key}")
        page += 1
        if page >= pages:
            break
    ordered = [offers[key] for key in sorted(offers)]
    leaflet = store["raw"].get("flyerURL")
    return {"schema_version": 2, "source_type": "campaigns", "parser_version": PARSER_VERSION,
            "source_hash": digest([leaflet, ordered]), "title": "Hemköp in-store offers",
            "source_url": campaign_url(store["store_id"], 0), "leaflet_url": leaflet,
            "offers": ordered, "raw_campaign_pages": responses}
