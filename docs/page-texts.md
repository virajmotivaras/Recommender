# Willys `pageTexts`: observed format and parsing

Inspected 20 November 2026 using the three Södertälje store URLs. This is an observed private web-viewer format, not a published API contract.

## Store directory

`GET https://www.willys.se/axfood/rest/store?online=false` returns a JSON array. Relevant fields:

```json
{
  "storeId": "2138",
  "name": "Willys Södertälje Hamn",
  "address": {
    "town": "Södertälje",
    "formattedAddress": "Balticvägen 2-4, 151 38 Södertälje"
  }
}
```

`formattedAddress` is nested in `address` in the inspected response. The collector also supports a top-level formatted address as a fallback. City filtering uses `address.town`, not a substring of the entire object. This avoids matching unrelated metadata. No matches is a failed run, not an empty successful collection.

## Leaflet response

`GET https://reklamblad.willys.se/willys/{storeId}/` returns HTML containing an iPaper viewer. No browser execution or OCR is required to get its text:

```javascript
window.staticSettings = {
  "paperId": 3078688,
  "name": "ED1_0001-0013_WIL V47.pdf",
  "pages": [1, 2, 3],
  "pageTexts": ["page one text ...", "page two text ...", "page three text ..."]
};
```

The excerpt abbreviates the 13 observed pages and omits unrelated viewer configuration. Extract the marker with a regex, then use `json.JSONDecoder().raw_decode` starting immediately after `=`. The JSON decoder handles escaped quotes, braces and Unicode inside strings; a greedy regex over `{...}` or splitting on `</script>` is unsafe. Never execute the JavaScript with `eval`. Fail on missing/empty text, non-string entries, page-count mismatches or duplicate page numbers. Such errors often indicate schema drift or an upstream error page.

`pageTexts[i]` belongs to `pages[i]`. Keep page numbers as provided instead of assuming every booklet starts at 1. The title and `paperId` describe the publication, not an individual product. The three inspected leaflets had identical page text, but store provenance is retained independently.

## What the text means

Each page is one continuous text string extracted from PDF drawing order. It has no product objects, bounding boxes, stable product IDs or reliable line breaks. Relevant conventions observed:

| Text pattern | Interpretation |
| --- | --- |
| `69 90 Per kg` | Display-price candidate: 69.90 SEK/kg |
| `2 FÖR 50 00` | Bundle candidate: two for 50 SEK total, not 50 SEK each |
| `2 FÖR 00 25` | Reversed PDF digits; do not interpret as 0.25 SEK |
| `159 0 Per 0 kg` | Split digits; simple display-price parser cannot safely recover this |
| `SPARA 37:00 PER KG` | Advertised savings, not the price |
| `Jämförpris 69:90 kr/kg` | Comparison/unit price; may differ from package price |
| `Lägsta 30-dgrspris 106:90 kr/kg` | Historical reference price, not today's price |
| `För dig med WillysPlus` | Membership condition somewhere in the page layout |
| `Max 2 förp/hushåll` | Purchase limit |
| `+pant` | Deposit is additional |
| `Gäller endast 16-18 november` | Restricted product dates may override booklet dates |
| `•` | Separates product/brand and descriptive details; not a product-record delimiter |

Some Swedish-origin icons appear as private-use Unicode characters. Raw text keeps these exactly. `search_text` replaces them with spaces and collapses whitespace; offsets always refer to `raw_text`, never the cleaned copy.

## Why sequential splitting is insufficient

On page 1, two displayed prices precede two product descriptions (candles and Christmas ham). On page 10, several displayed prices occur before several product titles. Other pages put a product title before its displayed price. These patterns prevent a universal rule such as “attach each price to the next title.” Membership markers have the same problem. One product can also have different single-item and multibuy prices.

The parser therefore extracts two independent candidate sets per page:

1. **Title candidates:** uppercase text immediately before `•`, with limited removal of contiguous promotional headings. This heuristic can miss products or include brands/headings. Keep the candidate title, ordinal, original offset and surrounding text for review.
2. **Display-price candidates:** whitespace-separated major/minor digit pairs, optionally preceded by `N FÖR`. Store integer öre, quantity, raw expression and offsets. Colon-form savings, unit prices and historical prices are excluded from this price pattern. A leading `00` gets a `reversed_digits` warning and null amount. Other malformed or misplaced values may still be candidates and must be validated.

Additional page-level evidence includes membership text, savings, comparison prices, historical prices, purchase limits, deposits and restricted-date phrases. These have raw text and offsets but are not automatically assigned to products. Date ranges are parsed from both the weekly Swedish date sentence and `YY-MM-DD t om YY-MM-DD` campaign text. Multiple ranges can coexist and are not propagated to every product.

All offer records use `needs_review`. Confirmed price, membership and validity remain unknown. Price candidates are **not** verified prices. Raw HTML and text ensure that unmatched products and unsupported patterns are retained for future parsing improvements. No claim of complete product extraction is made.

## Next normalization stage

Before using this dataset to compare product prices, add a layout-aware stage (PDF coordinates or page images), validate price/title/condition associations, and measure extraction accuracy on several weeks and editions. Preserve alternative bundle tiers, per-kg versus per-package units, deposits, membership conditions, stock limits and item-specific validity. Emit normalized offers separately with their evidence and validation status. Do not overwrite the ingestion snapshots.

Regression fixture: `tests/fixtures/leaflet.html` is the inspected Hamn response; `stores.json` contains the relevant store-directory fields. Fixture tests do not depend on current weekly promotions.
