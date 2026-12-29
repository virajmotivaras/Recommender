"""Lossless iPaper extraction and deliberately conservative offer candidates."""
import hashlib
import json
import re
import unicodedata
from datetime import date
from decimal import Decimal

PARSER_VERSION = "1.0.0"
CAPS = r"A-ZÅÄÖÉÜÀÈÆØ"
TITLE = re.compile(rf"(?<![\w])([{CAPS}][{CAPS}0-9 ,&!'’()/+.\-]*[{CAPS}0-9!])\s*•")
PRICE = re.compile(r"(?<![\w:.,/\-])(?:(\d+)\s+FÖR\s+)?(\d{1,4})\s+(\d{2})(?![\w:.,/\-])", re.I)
CAMPAIGN_PRICE_LABEL = re.compile(
    r"(?:(?P<quantity>[1-9][0-9]*)\s+f\u00f6r\s+)?"
    r"(?P<amount>[0-9]+(?:[,.][0-9]{1,2})?)\s*kr(?:\s*/\s*(?P<unit>st|kg|l|f\u00f6rp))?",
    re.IGNORECASE,
)


def parse_campaign_price_label(label: str) -> tuple[Decimal, int, str | None] | None:
    match = CAMPAIGN_PRICE_LABEL.fullmatch(label)
    if match:
        return (Decimal(match["amount"].replace(",", ".")), int(match["quantity"] or 1),
                match["unit"].lower() if match["unit"] else None)
    return None


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def extract_settings(html):
    marker = re.search(r"\bwindow\.staticSettings\s*=\s*", html)
    if not marker:
        raise ValueError("Missing window.staticSettings; upstream format may have changed")
    settings, _ = json.JSONDecoder().raw_decode(html[marker.end():])
    texts, pages = settings.get("pageTexts"), settings.get("pages")
    if not isinstance(texts, list) or not texts or not all(isinstance(t, str) and t.strip() for t in texts):
        raise ValueError("pageTexts must be a nonempty array of nonempty strings")
    if not isinstance(pages, list) or len(pages) != len(texts) or not all(type(p) is int for p in pages) or len(set(pages)) != len(pages):
        raise ValueError("pages and pageTexts must have unique matching page numbers")
    return settings


def validity(text):
    """Extract declared ranges as evidence, never apply a page range to each offer."""
    found = []
    for m in re.finditer(r"Priserna gäller från \w+ (\d{1,2})/(\d{1,2}) t o m \w+ (\d{1,2})/(\d{1,2}) (\d{4})", text):
        d1, m1, d2, m2, year = map(int, m.groups())
        try:
            start_year = year - (m1 > m2)
            found.append({"from": date(start_year, m1, d1).isoformat(), "to": date(year, m2, d2).isoformat(), "raw": m.group(), "offset": m.start()})
        except ValueError:
            pass
    for m in re.finditer(r"Priserna gäller (\d{2}-\d{2}-\d{2}) t\s*om (\d{2}-\d{2}-\d{2})", text):
        try:
            found.append({"from": date.fromisoformat("20" + m[1]).isoformat(), "to": date.fromisoformat("20" + m[2]).isoformat(), "raw": m.group(), "offset": m.start()})
        except ValueError:
            pass
    return found


def parse_page(number, raw):
    prices = []
    for m in PRICE.finditer(raw):
        # These are display-price candidates only. 30-day, savings and comparison
        # prices use colon notation and must never be interpreted as sale prices.
        quantity, major, minor = m.groups()
        warnings = ["unverified_product_association"]
        amount = int(major) * 100 + int(minor)
        if major == "00":
            amount = None
            warnings.append("reversed_digits")
        prices.append({"offset": m.start(), "end_offset": m.end(), "raw": m.group(),
                       "amount_ore_candidate": amount, "quantity_candidate": int(quantity or 1),
                       "currency": "SEK", "warnings": warnings})
    titles = []
    for m in TITLE.finditer(raw):
        title = m[1].strip()
        # Remove display decorations sometimes contiguous with the product title.
        title = re.sub(r"^.*(?:PER KG |PARTI! |BILLIGT! )", "", title).strip()
        if len(title) < 4 or title in {"SVERIGE", "GARANT EKO", "COCA-COLA"}:
            continue
        titles.append((m, title))
    offers = []
    for index, (m, title) in enumerate(titles):
        stop = titles[index + 1][0].start() if index + 1 < len(titles) else len(raw)
        # Context is evidence, not a guaranteed product boundary.
        offers.append({"ordinal": index + 1, "title_candidate": title, "offset": m.start(),
                       "context": raw[max(0, m.start() - 180):min(stop, m.end() + 500)],
                       "price_ore": None, "membership_required": None,
                       "valid_from": None, "valid_to": None, "status": "needs_review",
                       "warnings": ["flattened_pdf_layout", "price_product_link_unverified"]})
    evidence_patterns = {
        "membership": r"För dig med WillysPlus",
        "savings": r"SPARA \d+[:.,]\d{2}(?:-\d+[:.,]\d{2})?(?: PER KG)?",
        "comparison_price": r"Jämförpris [^•]*?(?:kr/(?:kg|l|st))",
        "historical_price": r"Lägsta 30-dgrspris \d+[:.,]\d{2}(?:-\d+[:.,]\d{2})? kr(?:/(?:kg|l|st))?",
        "purchase_limit": r"Max \d+ (?:köp|förp)/hushåll",
        "deposit": r"\+pant",
        "restricted_dates": r"Gäller endast \d{1,2}(?:-\d{1,2})? \w+",
    }
    evidence = [{"kind": kind, "raw": match.group(), "offset": match.start(), "end_offset": match.end()}
                for kind, pattern in evidence_patterns.items() for match in re.finditer(pattern, raw, re.I)]
    return {"number": number, "raw_text": raw,
            "search_text": " ".join("".join(" " if unicodedata.category(c) == "Co" else c for c in raw).split()),
            "declared_validity_ranges": validity(raw), "evidence": sorted(evidence, key=lambda e: e["offset"]),
            "price_candidates": prices, "offers": offers}


def parse_leaflet(html):
    settings = extract_settings(html)
    pages = [parse_page(n, t) for n, t in zip(settings["pages"], settings["pageTexts"])]
    # Stable source identity ignores volatile HTML/analytics configuration.
    source = {"paper_id": settings.get("paperId"), "title": settings.get("name"),
              "pages": settings["pages"], "page_texts": settings["pageTexts"]}
    return {"schema_version": 1, "parser_version": PARSER_VERSION,
            "source_hash": digest(source), "paper_id": settings.get("paperId"),
            "title": settings.get("name"), "pages": pages,
            "warnings": ["Offer candidates require validation against leaflet layout; extraction is not exhaustive."]}
