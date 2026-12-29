# Reviewing Willys prices and improving the parser

The review pack has one row per product currently shown by the application. Every price requires verification: missing prices and suggested prices are both included. Identical page content across stores is reviewed once, with all applicable store URLs retained.

## Your review

Open `price-review.xlsx`. The **Review** sheet puts entries with no price suggestion first, ordered by page. The **Page audit** sheet covers every captured page and records products the parser missed completely. The **Guide** sheet explains the input fields. The accompanying HTML report groups entries by leaflet page and includes the original captured text.

1. Click **Open leaflet** and go to the stated page. Confirm that the leaflet edition matches the one in the review pack. Store URLs are rolling weekly URLs, so they may show a different edition later. Download the original leaflet through the viewer while it is still available if you want to keep its visual layout.
2. Find the product visually. Check the product name, package size, printed price, quantity, unit, membership requirement and dates. A price elsewhere on the page may belong to another product.
3. Fill the yellow input cells. Set **Review status** to `verified` only when the primary price fields and printed expression are filled. Use `not_an_offer` for a fragment/brand/heading falsely extracted as a product, or `unresolved` if the source is still unclear. You may review just a few rows at a time.
4. In **Page audit**, mark a page checked after comparing the whole printed page with the product list. Describe omitted products and all their printed prices in **Missing products and prices**, including units, quantities, membership and dates when present. Those notes are saved for the next parser-development pass; they do not automatically create new product records or passing checks.
5. Save the workbook and give it back in this chat. You can also import it using the command below. Keep the original `review-manifest.json` beside it; that file binds answers to the exact captured source and must not be edited.

The workbook inputs are deliberately blank: the parser's suggestion is separate and is not silently accepted as your answer. Do not edit Review IDs, Page IDs or source columns. Sorting/filtering rows and adding notes is fine. Do not add rows without IDs; use Page audit to record missing products.

## What to enter

| Field | Meaning | Example |
| --- | --- | --- |
| Review status | `pending`, `verified`, `unresolved`, `not_an_offer` | `verified` |
| Correct total SEK | Total printed price for the quantity in the next field, excluding additional deposit | `50.00` |
| Correct qty | Number of units covered by that total | `2` |
| Correct unit | `pack`, `each`, `kg`, `l` | `pack` |
| Correct product name | Fill only if the extracted name is wrong | A corrected product name |
| WillysPlus required | `yes`, `no`, `unknown`, or blank if not assessed | `yes` |
| Valid from / Valid to | Item-specific ISO dates; leave unknown dates blank | `2026-11-16` |
| Extra deposit total SEK | Additional deposit for the stated quantity; blank means unknown, zero means none | `2.00` |
| Purchase limit | Copy the condition; do not infer it | `Max 3 köp/hushåll` |
| Additional qty:SEK tiers | Other tiers under the same conditions, separated with semicolons; omit the primary tier | `1:17.90;3:45.00` |
| Issue type | What went wrong or `correct` if the suggestion was right | `reversed_digits`, `split_digits`, `wrong_product_link`, `multiple_prices`, `wrong_title` |
| Printed price text | Copy what you see in the printed leaflet, including “för”/unit | `2 FÖR 50:00` |
| Your notes | Explain how the product and price are arranged; note differing tier conditions here | `Price is above the image in the left column` |

**Examples:** “69.90 per kg” becomes total `69.90`, qty `1`, unit `kg`. “2 for 50” becomes total `50.00`, qty `2`, unit `pack` (or `each` for individual items). “1 for 17.90 or 3 for 45” can use total `45.00`, qty `3`, unit `pack` and additional tier `1:17.90`. These examples explain the format; they are not verified answers for any row.

Do not enter savings, comparison prices or the historical 30-day price as the offer price. For bundles, enter the bundle total, not the calculated price per item. If a member price and non-member price coexist, describe both and their conditions in Notes instead of using Additional tiers, which shares the primary tier's conditions. Dot or comma decimals are accepted. Dates can be typed as ISO text or normal Excel dates. Formulas in editable fields are rejected.

## Import and check

For the pack generated on 20 November 2026:

```powershell
python -m grocery review-import outputs/willys-price-review-2026-11-20/price-review.xlsx --manifest outputs/willys-price-review-2026-11-20/review-manifest.json
python -m grocery review-check
```

The importer also accepts the edited `price-review.csv`. It validates the complete import before saving anything. A row marked verified must have the total, quantity, unit and printed-price expression. Inputs entered on a pending row produce an error asking you to choose verified or unresolved. Unknown/duplicate IDs, invalid amounts, quantities, dates and missing required columns are rejected. Pending rows do not erase earlier labels. Re-importing unchanged answers creates no duplicate labels.

Answers are stored in `reviews/labels.json`, alongside the frozen original page text, source product entry, snapshot IDs, source URLs, publication title and parser versions. The importer never changes the original database, parsed offers or app prices. It also does not silently add price overrides.

`review-check` reruns the **current automatic parser and catalog price-association logic** on those frozen page texts and compares its products, price totals, quantities, units and all supplied conditions with the reviewed answers. Additional tiers are checked as a complete set. The report lists each failure by Review ID and page. It returns exit code 1 for mismatches or no assessed examples, so zero labels cannot be mistaken for success. Unresolved examples and missing-product page notes are reported separately and do not count as passed price checks.

Only completed labels are assessed. A passing subset does not prove that all products, prices or layouts are supported. Page-audit notes also require manual development and new structured tests before completeness can be claimed.

## How your input improves the parser

If you use CSV instead of the workbook, import `page-audit.csv` separately with the same command and manifest. Importing either CSV preserves previously saved product labels and page notes from the other.

For each returned batch, we can:

1. Group failures by cause, such as reversed digits, split digits, multibuy tiers, product boundaries and reading order.
2. Use your printed text and layout notes to implement a **general parsing rule** in `grocery/parser.py` or `grocery/catalog.py`.
3. Run `python -m grocery review-check` against every prior reviewed batch, then the normal automated tests. A fix must improve the new examples without breaking previously correct ones.
4. Keep the labels and their evidence in version control. Test new weeks and editions as holdout examples, without tuning against them first.
5. Add PDF coordinates or image-based extraction where flattened text cannot uniquely associate products and prices. A text-only regex cannot always recover information that the PDF text order discarded.

Corrections are therefore an accumulating reference dataset and regression suite. They do not train a model or perfect a parser just by being imported. We use them to make and measure code improvements. Start with one or two difficult pages, then broaden across several weeks and layouts.

## Future review exports and Docker

```powershell
python -m grocery review-export --output outputs/another-review-batch
```

The app itself exports a portable HTML report, CSV inputs and a frozen JSON manifest with no new Python dependencies. The formatted XLSX supplied with this task is a presentation of those same fields; future exports can be reviewed directly in CSV. An existing review directory is never overwritten.

Inside Docker, `/data` is the persistent volume:

```powershell
docker compose exec grocery python -m grocery review-export --output /data/review-batch
docker compose cp grocery:/data/review-batch ./review-batch
```

After editing the CSV locally, either import it locally with Python or copy the completed pack back:

```powershell
docker compose cp ./review-batch grocery:/data/completed-review
docker compose exec grocery python -m grocery review-import /data/completed-review/price-review.csv --manifest /data/completed-review/review-manifest.json --labels /data/review-labels.json
docker compose exec grocery python -m grocery review-import /data/completed-review/page-audit.csv --manifest /data/completed-review/review-manifest.json --labels /data/review-labels.json
docker compose exec grocery python -m grocery review-check --labels /data/review-labels.json
```

Keep the label corpus in the volume or copy it into your project for version control. Local default `reviews/labels.json` is intended for the project workflow; it is outside `/data` in the image and therefore should be overridden when importing inside Docker.
