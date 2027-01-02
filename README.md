# Fyndkollen

Fyndkollen brings together local offers on groceries, household essentials, clothing, tools, and more. It collects Willys leaflets and Hemköp, Lidl, ICA, Rusta, ÖoB and Jula in-store offers across every municipality in **Stockholm County** (or a single town). The web UI has a municipality selector and shows the stores and offers for the chosen municipality. The weekly ingestion pipeline retains source evidence and history for a separate aggregation consumer. The application provides a web frontend, a CLI, a scheduled worker, and a read-only JSON API.

## What it collects

Each retailer's public directory is queried on every fetch, and stores are selected by area. The default `Stockholms län` maps each store's postcode prefix to one of the county's 26 municipalities ([areas.py](grocery/areas.py)). Postcodes are used because town names such as Järna or Bro are ambiguous and some directories use locality names. Any other `CITY` value selects stores by an exact, Unicode-normalized, case-insensitive match on the address town or city. Directory entries that cannot be collected (for example, a missing offer region or a store page outside the retailer's URL scheme) are reported in the run's `skipped_stores` and do not fail the run. No store IDs are hardcoded in production. Willys inspection on **20 November 2026** returned:

| Store ID | Name | Address |
| --- | --- | --- |
| 2138 | Willys Södertälje Hamn | Balticvägen 2-4, 151 38 Södertälje |
| 2284 | Willys Södertälje Vasa | Genetaleden, 151 59 Södertälje |
| 2229 | Willys Södertälje Weda | Wedavägen 2 C, 152 42 Södertälje |

Sources: [store directory](https://www.willys.se/axfood/rest/store?online=false), [Hamn leaflet](https://reklamblad.willys.se/willys/2138/), [Vasa leaflet](https://reklamblad.willys.se/willys/2284/), [Weda leaflet](https://reklamblad.willys.se/willys/2229/).

**Willys parsing limitation:** `pageTexts` is flattened PDF text. This app extracts product-title candidates, display-price candidates, membership/limit/savings evidence, and declared date ranges. It does **not** claim reliable price-to-product associations from that text. All offer candidates have `status: needs_review`, and confirmed `price_ore`, membership and validity fields remain null. See [the observed format and parsing rules](docs/page-texts.md).

**Hemköp:** The collector discovers the matching stores in Hemköp's directory (including **Hemköp Södertälje Ellbe Livs**, `hemkop:4640`, Bragevägen 14) and reads each store's paginated in-store campaign feed. Prices are labeled `retailer_reported`, not independently verified. The collector retains promotion wording, member conditions, purchase limits, dates and the original JSON. The PDF leaflet is linked for reference, not parsed.

**Lidl:** The collector discovers stores and their offer regions through Lidl's public directory, then extracts the structured cards on the in-store campaign pages linked from Lidl Sweden's homepage. Lidl Weda (`lidl:SE00253`) and Blombacka (`lidl:SE00315`) share an offer region. Standard and Lidl Plus prices keep their own dates and conditions. Upcoming offers are shown with their advertised dates; offers exclusive to the leaflet or app may not appear. No image processing is used.

**ICA:** One collector covers Maxi ICA Stormarknad, Kvantum, Supermarket and Nära. It reads each matching branch's public weekly offers, including advertised Stammis deals, and keeps offers separate by branch. Fixed prices, multibuys and deposit conditions are recorded as advertised; percentage discounts and buy-X-pay-Y offers retain their wording without an inferred price. Personalized, app-only and separate combo offers are not collected. No login or image processing is used.

**Rusta:** The collector discovers both Södertälje stores, Moraberg and Vasa, in Rusta's public directory. It reads the paginated weekly and Club Rusta product listings once and shares their in-store offers across both branches. Fixed bundle totals and member conditions are retained as advertised. For promotions such as `3 för 2`, the wording is shown and the numeric price stays empty. The listings describe sales channels. Branch stock and offer dates require confirmation with Rusta. [Weekly offers](https://www.rusta.com/sv-se/erbjudanden) and [Club Rusta offers](https://www.rusta.com/sv-se/club-rusta/medlemserbjudanden).

**ÖoB:** The collector reads the public store directory and the featured cards in **Veckans bästa fynd**. With `PRICE_EXTRACTION=openai`, it also reads every page of the official weekly leaflet and adds the leaflet-only offers. A featured offer that also appears in the leaflet keeps its listing price and gets a link to the matching page. Leaflet-only prices are labeled as AI readings, and general percentage discounts retain their wording. Membership stays unknown when a featured card shows a shared member badge without identifying the tier. Local stock requires confirmation with ÖoB. [Featured offers](https://www.xn--ob-eka.se/) and [weekly leaflet](https://ipaper.ipapercms.dk/oob/).

**Jula:** The collector reads both complete product listings and the public store directory. It links in-store offers to Jula Södertälje in Moraberg, merges the same article and offer terms across the two listings, and preserves distinct member prices and bundles. Where Jula publishes store stock, the catalog records it as observed during collection. The digital leaflet is linked for reference. [Weekly campaign](https://www.jula.se/erbjudanden/aktuell-kampanj/), [JulaClub offers](https://www.jula.se/erbjudanden/julaclub-erbjudanden/), and [Södertälje store](https://www.jula.se/vara-varuhus/sodertalje/).

## Share saved prices through Git

The repository includes [`shared/catalog.json`](shared/catalog.json), a portable copy of the
displayed offers, prices, membership conditions, store/source links and collection dates.
It includes retailer-reported and AI-extracted prices with their existing status labels;
unreadable or pending prices stay null. It is a browsing snapshot, not a backup of source
HTML, page images, extraction caches or the full historical database.

The browse page supports combined search, store, category and inclusive minimum/maximum
price filters. Price bounds use kronor and the displayed main offer amount: a bundle
total for multibuys, or the per-kilogram price for weighed goods. Alternative price tiers
and extra deposit are not used in the filter. Offers with unknown prices remain visible
until a price bound is entered. Clear filters resets all browsing controls.
The category picker accepts several checkboxes at once: matching any selected category
is sufficient. Leave all unchecked or choose Show all categories to remove this restriction.
Category selections remain selected when refreshing the view.
Compact cards are the default. The Cards / List radio buttons above the offers switch
to a compact row layout without changing filters, page or expanded offer details.
Both views show 24 offers per page, with Previous / Next controls above and below the
results. Changing search, category, price, store or sort returns to the first page.
Membership, deposit and purchase-limit notes stay visible next to prices; store links,
source evidence and full conditions are available under Details & stores.

The current saved products were categorized once with AI-assisted review of their titles
and available descriptions. Category IDs are saved on each offer in `shared/catalog.json`;
the reviewed title-to-category assignments and labels are in `shared/categories.json`.
Serving and exporting reuse those assignments without calling AI. Exact titles are
matched ignoring case and surrounding whitespace; new titles appear as Uncategorized
until their assignments are added. Normal database browsing also uses these assignments.
Restart the service after editing the assignment file.

After collection or image extraction finishes, update the file from your local database:

```powershell
python -m grocery catalog-export
```

The default output is `shared/catalog.json`; use `--output FILE` for another destination.
This command runs offline. It exports the same catalog as `/api/catalog`, including saved
image extraction results and imported catalog corrections. It omits offers whose advertised
end date has passed and reports the count as `expired_omitted`. Formatting is deterministic.
A database with no offers leaves the previous file in place. If every collected offer has
expired, the export writes an empty offer list. A failed write leaves the previous file intact.
A partial extraction can still be exported and retains its missing prices.

If the database lives in Docker, export there and copy the result into the checkout:

```powershell
docker compose exec grocery python -m grocery catalog-export --output /data/catalog.json
docker compose cp grocery:/data/catalog.json ./shared/catalog.json
```

Include `shared/catalog.json` with the application changes in your commit and push it.
After pulling, another person can install the Python requirements and view that exact
saved catalog without fetching retailers or providing an OpenAI key:

```powershell
python -m grocery serve --saved-catalog --port 8765
```

Open **[http://localhost:8765](http://localhost:8765)**. `--saved-catalog FILE` selects a different
export; it also works with `--api-only`. In saved-file mode, `/api/catalog` reads the file
on each request, and the scheduler is disabled. SQLite history endpoints still describe
only the local database; the JSON file is not imported as collection history.

Normal `serve` also falls back to the committed file while its local database has no
snapshots; collection continues normally and local snapshots take precedence once present.
The Docker image bundles the committed file too. To browse only the saved catalog in
Docker, set the service command to `["serve", "--host", "0.0.0.0", "--saved-catalog"]`.
The UI identifies the shared saved catalog and retains its collection dates. Each catalog
request filters out expired offers, including offers that expired after the last export.
Date-only offers remain visible through the advertised day in Europe/Stockholm. Offers
without a confirmed end date remain visible for shoppers to check with the retailer.
New collection results reach Git only after another export, commit and push.

## Run with Docker (recommended)

Install Docker Desktop and start its **Linux containers** engine. From this directory:

```powershell
docker compose up --build -d
docker compose logs -f grocery
```

Open **[http://localhost:8765](http://localhost:8765)** to browse advertised products, search by product or brand, filter by store, and open each store's leaflet. The frontend is served by Python and included in the same image; no Node.js or separate frontend container is needed. Identical leaflet entries are grouped across stores, with store addresses listed below the offers.

Willys cards distinguish text suggestions and AI image prices. Hemköp, Lidl, ICA, Rusta, ÖoB and Jula cards show retailer-reported prices and conditions where available. Additional ÖoB leaflet offers are labeled as AI readings. Each store's latest observed offers are shown, including older saved data when a refresh fails. “Refresh view” reloads saved data and collection runs on its own schedule.

The **Python app and SQLite database run in the same container**. SQLite is embedded, so there is no separate database server to supervise. A named Docker volume stores `/data/grocery.db` outside the disposable image. Rebuilding the image preserves data. SQLite with JSON documents was chosen over a separate NoSQL server to meet the single-container requirement with transactional writes and minimal operations.

Compose collects all retailers immediately on startup, then every **Monday at 06:00 Europe/Stockholm**, following daylight saving time. The container must remain running. If it was stopped at the scheduled time, it catches up in the current week when restarted. It cannot recover offers already replaced upstream. Failed or partial scheduled runs retry after one hour per retailer; successful store snapshots are deduplicated on retry.

Read the results:

```powershell
Invoke-RestMethod http://localhost:8765/health
Invoke-RestMethod http://localhost:8765/api/stores
Invoke-RestMethod http://localhost:8765/api/snapshots
Invoke-RestMethod http://localhost:8765/api/runs
Invoke-RestMethod 'http://localhost:8765/api/changes?after=0'
```

Get the full parsed pages and original HTML using an `id` returned by `/api/snapshots`:

```powershell
$snapshotId = (Invoke-RestMethod http://localhost:8765/api/snapshots).items[0].id
Invoke-RestMethod "http://localhost:8765/api/snapshots/$snapshotId"
```

Trigger a fetch without waiting for the schedule:

```powershell
docker compose exec grocery python -m grocery fetch
```

Export stored snapshots as JSON Lines (logs go to stderr):

```powershell
docker compose exec -T grocery python -m grocery export > snapshots.jsonl
```

Stop while preserving the volume:

```powershell
docker compose down
```

Do not add `--volumes` unless you intend to delete the database. For a consistent backup, stop the service and copy the complete volume, or use SQLite's backup API. An active database may also have WAL and SHM sidecar files.

Without Compose:

```powershell
docker build -t grocery-collector .
docker run -d --name grocery-collector -p 127.0.0.1:8765:8080 -v grocery-data:/data grocery-collector
```

## Run Python locally

Requires Python 3.11+ (container uses 3.13). Run these commands from the project root:

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
.\.venv\Scripts\python -m grocery fetch
.\.venv\Scripts\python -m grocery serve --port 8765
.\.venv\Scripts\python -m grocery serve --saved-catalog --host 0.0.0.0 --port 8765
```

The local database defaults to `data/grocery.db`. Global flags come before the command:

```powershell
python -m grocery --city "Stockholms län" --db data/grocery.db fetch
python -m grocery --city Södertälje --db data/grocery.db fetch
python -m grocery export --store-id willys:2138
python -m unittest discover -s tests -v
```

Local `fetch` and `serve` collect all matching stores from all retailers by default. To collect just one retailer, pass `--retailer` before the command:

```powershell
python -m grocery --retailer ica fetch
python -m grocery --retailer rusta fetch
python -m grocery --retailer oob fetch
python -m grocery --retailer jula fetch
python -m grocery --retailer willys serve --port 8765
```

If Jula challenges direct HTTP requests, the CLI can read complete public pages saved from a browser. Save the store directory as `stores.html`. For each offer listing, click **Ladda fler produkter** until all products are visible, reload that URL, and save the HTML as `weekly.html` or `club.html`. Keep the three pages in one directory and run `python -m grocery --retailer jula fetch --jula-source DIRECTORY`.

The only pip dependency is `tzdata` for IANA timezone support on Windows. HTTP, SQLite, API serving, scheduling and parsing use Python's standard library.

## Use the API from another UI

The [frontend](frontend/) is plain HTML, CSS, and JavaScript. It reads offers from `GET /api/catalog`; it does not access the database or collector. The [JSON API](grocery/api.py) works with or without the bundled UI.

To run without serving the bundled UI:

```powershell
.\.venv\Scripts\python -m grocery serve --port 8765 --api-only
```

From another terminal:

```powershell
Invoke-RestMethod http://127.0.0.1:8765/api/catalog
Invoke-RestMethod "http://127.0.0.1:8765/api/catalog?municipality=Nacka"
```

The catalog lists `municipalities` with store counts. `?municipality=NAME` returns only offers with a store in that municipality and lists only those stores. An unknown name returns HTTP 400. The server caches the built catalog until stored data (or the saved catalog file) changes.

The default `serve` and Docker Compose setup still serve both the UI and API. `--api-only` disables `/` and `/assets/*` without changing JSON routes or scheduled collection. To enable it in Compose, set the grocery service's `command` to `["serve", "--host", "0.0.0.0", "--api-only"]` and keep the existing loopback port mapping.

See the [endpoint reference](docs/architecture.md#read-api) for response shapes and client integration. The API has no built-in authentication or cross-origin browser access. Serve a separate browser UI behind the same origin via a reverse proxy or call the API from the UI's server. Do not expose the backend directly to the internet.

## Configuration

Set environment values in `compose.yaml`, then run `docker compose up -d` to recreate the service.

| Variable | Default | Meaning |
| --- | --- | --- |
| `CITY` | Stockholms län | `Stockholms län` for every municipality in Stockholm County (by postcode), or an exact town name |
| `RETAILER` | `all` | Collector selection for `fetch` and `serve`: `willys`, `hemkop`, `lidl`, `ica`, `rusta`, `oob`, `jula`, or `all`; override with `--retailer` |
| `DATABASE_PATH` | `data/grocery.db` locally; `/data/grocery.db` in Docker | SQLite file |
| `SCHEDULE_TIMEZONE` | Europe/Stockholm | IANA timezone |
| `FETCH_WEEKDAY` | 0 | Monday=0 through Sunday=6 |
| `FETCH_HOUR` | 6 | Local hour, 0–23 |
| `FETCH_ON_START` | true | Immediate startup refresh; weekly catch-up still runs if false |
| `LOG_LEVEL` | INFO | Python logging level |
| `PRICE_EXTRACTION` | text | `openai` reads Willys leaflets and adds ÖoB leaflet offers from page images (see below) |
| `OPENAI_API_KEY` | — | Required when `PRICE_EXTRACTION=openai`; keep it in the ignored `.env` |
| `OPENAI_MODEL` | gpt-6.1-terra | Vision model for image prices |
| `OPENAI_WEEKLY_BUDGET_USD` | 3 | Hard weekly spending cap; extraction stops before a request could exceed it |
| `OPENAI_INPUT_USD_PER_MTOK` / `OPENAI_OUTPUT_USD_PER_MTOK` | 1.00 / 5.00 | Rates used to account spend; update if pricing changes |

The `PRICE_EXTRACTION` and `OPENAI_*` values are read from the process environment, then from the ignored `.env` file in the working directory. Docker builds exclude `.env`; the container does not do image extraction unless these values are passed to it.

### Image-only prices

With `PRICE_EXTRACTION=openai`, every **new Willys** snapshot saved by `fetch` or the scheduler is image-priced:

1. Page `Zoom.jpg` images are downloaded during the fetch, because iPaper's signed links expire. They are saved under `data/leaflet-images/<source_hash>/`.
2. Each unique page image is sent once to OpenAI with the same prompt and schema as the benchmark (`store: false`). Results are cached by image hash and configuration, so stores sharing artwork are charged once.
3. `/api/catalog` lists the offers read from the image with `price.status: ai_image_extracted`. Text-derived prices are never used for these snapshots. Pages not yet extracted list their text titles with `price: null` and `price_status: pending`.

A failed page is retried on the hourly retry of a partial run, at most three times. One attempt is made per run even when several stores share the page. Retries use the saved images. Per-store progress and spend are in `/api/runs` (`image_prices`). Snapshots saved before enabling keep their earlier text suggestions or imported reviews. The extracted prices are AI readings, not human-verified; confirm them in the leaflet.

ÖoB uses the same page cache and weekly budget with an ÖoB-specific prompt. It saves the combined snapshot after every leaflet page has completed. An incomplete extraction keeps the previous snapshot available. Use `python -m grocery --retailer oob fetch` to fetch just ÖoB with the configured extraction mode.

The container listens on port 8080 and Compose publishes it to localhost:8765. Set `HOST_PORT` before running Compose to choose a different host port. Local `serve` defaults to port 8080; the example uses `--port 8765` because Windows reserves port 8080 on the development machine. `serve --host` and `serve --port` override the listener. Compose publishes only to localhost. This small API has no authentication and is intended for local or trusted-network use.

HTTP fetches have 30-second timeouts, a 10 MB response cap, and three attempts for network errors, HTTP 429 and 5xx. TLS verification is enabled. If local Python reports certificate errors on a corporate network, configure a valid trusted CA bundle using `SSL_CERT_FILE`; do not disable TLS verification. A certificate-chain compatibility adjustment was needed for the one-time inspection on the development machine and is not built into the application.

## Review uncertain prices and guide parser improvements

The initial review pack is in `outputs/willys-price-review-2026-11-20/`. Open `price-review.xlsx` and fill the yellow cells on **Review** and **Page audit**, or read `price-review.html` for a page-by-page report. It covers 125 product entries: 68 missing price suggestions and 57 unverified suggestions. Each entry includes a leaflet edition, page and links to the applicable stores.

You can return the edited workbook in chat, or import/check it yourself:

```powershell
python -m grocery review-import outputs/willys-price-review-2026-11-20/price-review.xlsx --manifest outputs/willys-price-review-2026-11-20/review-manifest.json
python -m grocery review-check
```

Answers become source-bound reference labels in `reviews/labels.json`. They do not silently override app prices or train a model. The checker reruns automatic extraction and lists the cases still needing parser code changes. See [the review guide](docs/parser-review.md) for fields, examples, missing-product audits, future exports and Docker commands.

## Import AI-assisted image corrections

The Weda week-52 comparison is in `outputs/willys-weda-v52-image-review.md`, with its snapshot-bound import data in `outputs/willys-weda-v52-catalog-review.json`. To import it into a database containing that exact Weda snapshot:

```powershell
python -m grocery catalog-review-import outputs/willys-weda-v52-catalog-review.json
```

The import validates the snapshot, store, candidate titles and ordinals before saving and is idempotent. A different review for the same snapshot is rejected rather than overwritten. Corrections, missing items and excluded fragments affect `/api/catalog` only for that store and snapshot. Prices are marked `ai_image_reviewed`, not human-verified; confirm all prices, dates and conditions in the leaflet. Uploaded images are not stored by this import. Existing snapshots, exports, change events and human reference labels are not changed. Restart a running service after updating the application code.

### Benchmark image-only extraction

With Ollama running locally and `qwen2.5vl:7b` installed, run this from the project root:

```powershell
python -m tools.vision_benchmark --pages 1 7 17 --reference outputs\weda-vision-pilot-reference.json --output outputs\weda-vision-pilot-v2
```

To compare with OpenAI, set `OPENAI_API_KEY` in the process environment or in the ignored local `.env` file (`OPENAI_API_KEY=<your key>`). Do not commit it or pass it on the command line. Run:

```powershell
python -m tools.vision_benchmark --provider openai --pages 1 7 17 --reference outputs\weda-vision-pilot-reference.json
```

The OpenAI run defaults to `gpt-6.1-terra`. Set the process environment variable `OPENAI_MODEL` or pass `--model` to override it. This command sends one public leaflet JPEG and the extraction prompt per page to OpenAI's Responses API, incurs API charges, and reports input, cached input and output token counts. Request storage is disabled (`store: false`).

Both modes read the reference snapshot without writing to SQLite and cache JPEGs in `data/leaflet-images/<source_hash>/`. The default Ollama mode sends images and the prompt only to `127.0.0.1:11434`. Neither mode sends reference answers. Both save raw responses and a JSON comparison report in the output directory; reruns reuse responses for unchanged images and request settings. Use a new output directory after replacing a model under the same name.

The three-page pilot reference is an AI-assisted visual inventory, not human ground truth or an import file. Automatic title matching is heuristic: inspect unmatched titles and extra offers before interpreting its scores as accuracy. Missing reference fields are not treated as false conditions. The original correction batch is only a partial offer reference, so it cannot measure full-leaflet precision or recall.

The benchmark itself does not change API prices; scheduled image prices are configured separately (see [Image-only prices](#image-only-prices)). On Weda pages 1, 7 and 17, [Ollama's visually audited run](outputs/weda-vision-pilot-audit.json) matched 24 of 26 prices and quantities and 5 of 26 offers on all audited fields. [OpenAI Terra](outputs/weda-vision-openai/report.json) matched all 26 on audited fields with no missing or extra offers. The pilot reference was corrected where the Carlsberg offer does not print `+pant`. Terra used 8,745 input tokens and 1,423 output tokens: about $0.016 at standard rates, or roughly $0.10 per 18-page leaflet at the same usage per page.

On a separate [six-page Willys Hemma leaflet](outputs/willys-hemma-v52-vision-openai/report.json), Terra matched all 44 offers to the [visual reference](outputs/willys-hemma-v52-vision-reference.json), including the price, quantity, unit, WillysPlus, deposit marking and alternative tiers. No offers were missed or added. The run used 17,412 input tokens and 2,270 output tokens (about $0.029 at standard rates). Both benchmarks are from the same holiday campaign; validate a later edition without publishing its results before enabling unattended publication.

## Data and future consumers

See [architecture and consumer contract](docs/architecture.md). The essentials:

- Stores have namespaced identities such as `willys:2138`.
- Willys snapshots retain original HTML, exact page text, and candidate evidence. Hemköp snapshots retain campaign JSON, Lidl, Rusta, ÖoB and Jula snapshots retain source card fields, and ICA snapshots retain public weekly offer records. All have source hashes and parser/schema versions, so reprocessing does not require a fresh fetch.
- New source content or a new parser version creates a new snapshot. Repeated unchanged fetches update `last_seen` without creating duplicate change events. `first_seen` and `last_seen` are returned by the snapshot-detail endpoint.
- `/api/changes?after=0&limit=100` is a durable ordered feed. Process each referenced snapshot, then checkpoint its sequence. Delivery is at least once when the consumer retries; use snapshot IDs for idempotency. Advance only after successful processing.
- History is retained, including expired offers. A latest snapshot is not evidence that every candidate remains valid today. Product-specific dates and long-running campaigns coexist in the same leaflet.
- `/api/stores`, `/api/snapshots`, and `/api/runs` support `limit` (1–100) and `offset`. Snapshots also support `store_id=willys:2138` and return newest first. A snapshot list excludes bulky pages and HTML; the detail route includes them.

## Verification status

Automated tests use frozen Willys fixtures and simulated Hemköp, Lidl and ICA responses, including paginated collection, regional and member prices, deduplication, and preserving the last successful snapshot after an incomplete refresh. In the original Willys inspection, all three downloaded leaflets were parsed successfully: each had 13 pages, 129 title candidates and 114 display-price candidates. These counts describe extraction, not validated offers.

The local workspace also contains `data/grocery.db`, seeded from the three downloaded responses, and the original downloads under `data/inspection/`. Re-ingestion created zero duplicate snapshots. These local data files are ignored by Git and excluded from the Docker build; a new Docker volume starts empty and fetches fresh data.

The Docker image was built and smoke-tested in both bundled and API-only modes without live retailer requests.
