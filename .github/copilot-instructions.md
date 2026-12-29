# Copilot instructions

## Project commands

Run commands from the repository root. Python 3.11+ is required; on Windows, install the sole pip dependency with `python -m pip install -r requirements.txt`.

- Run all tests: `python -m unittest discover -s tests -v`
- Run one test: `python -m unittest discover -s tests -p test_collector.py -k scheduler_local_time_and_year -v`
- Check parser regressions against a [reviewed label corpus](../docs/parser-review.md#import-and-check): `python -m grocery review-check` (use `--labels` for a nondefault corpus). This replays the current parser and text catalog logic on frozen page text and exits nonzero on mismatches or no assessed examples.
- Run the service locally: `python -m grocery serve --port 8765`
- Fetch once: `python -m grocery fetch`. Both `fetch` and `serve` default to all collectors for the selected town. To collect only Hemköp, use `python -m grocery --retailer hemkop fetch`.
- Build and start the container: `docker compose up --build -d`
- Check the browser UI with the workspace [Playwright MCP configuration](../.mcp.json) (Node.js 20+).

There is no separate lint or build-tool configuration in the repository. The frontend is served from `frontend/`; it has no separate Node build.

`serve` fetches on startup by default. The scheduler catches up only the current ISO week after Monday 06:00 Europe/Stockholm by default; `FETCH_ON_START=false` skips the immediate refresh, not scheduled catch-up. For local smoke checks, put `--db` before the subcommand to use a scratch SQLite file and set `PRICE_EXTRACTION=text` in the process environment to override any OpenAI mode in `.env`.

## Architecture

The application is a standard-library Python service with a small browser UI and SQLite persistence:

1. `grocery/ingest.py` discovers stores from each live directory with an exact normalized town match and delegates collection. Willys uses iPaper; `grocery/hemkop.py` validates paginated in-store campaigns and uses `validUntil` rather than the unreliable display `endDate`. `grocery/lidl.py` resolves public product-card prices by store offer region and advertised date window. Hemköp and Lidl retain source data with normalized offers in `source_type: campaigns` snapshots; neither uses image processing.
2. `grocery/parser.py` extracts `pageTexts` from the leaflet's `window.staticSettings` JSON and retains raw page text alongside title, price, date, and condition evidence. Candidate offers are not verified prices.
3. `grocery/storage.py` persists store and snapshot documents in SQLite. Snapshots are immutable revisions keyed by source content and parser version; inserting a snapshot and its ordered change-feed event is one transaction. The original HTML and page evidence allow later reprocessing without fetching again.
4. `grocery/catalog.py` builds `/api/catalog` as a browsing read model from the latest observed snapshot for each store. Nearby-price suggestions are `unverified`; optional snapshot-scoped AI image corrections are `ai_image_reviewed`, not human-verified. Neither rewrites snapshots or the consumer change feed.
5. `grocery/api.py` handles the JSON endpoints. `grocery/service.py` runs the weekly scheduler and optionally serves the bundled frontend (use `serve --api-only` to omit it). `grocery/__main__.py` provides the `fetch`, `serve`, `export`, and review CLI commands.
6. `grocery/review.py` exports source-bound review packs and imports human labels for parser evaluation. Labels are regression evidence only, not price overrides or training data.
7. With `PRICE_EXTRACTION=openai`, only newly inserted snapshots are marked image-priced, in the same transaction as the snapshot and change event. `grocery/image_prices.py` saves page images before signed URLs expire and caches results by image hash and model/prompt configuration. The catalog ignores text price suggestions and imported corrections for marked snapshots: pending pages show text titles with `price: null` and `price_status: pending`; successful pages use image-derived offers (`ai_image_extracted`). `grocery/vision.py` shares the prompt, schema, and validation with `tools/vision_benchmark.py`. Spend is capped weekly. Tests must inject fake `get`/`request` callables and never call OpenAI.

The supported deployment is one service replica with a local SQLite volume. Consumers should poll `/api/changes` in sequence, fetch each referenced snapshot, process idempotently by snapshot ID, and checkpoint only after processing succeeds.

## Repository-specific conventions

- Treat flattened leaflet text as ambiguous: title and price candidates are independent, and conditions/date evidence are page-level unless visually confirmed. Keep all candidate statuses conservative (`needs_review`); never claim a candidate price or association is verified.
- Offsets refer to the original `raw_text`, not cleaned `search_text`. Preserve the source text, HTML, page numbers, and evidence when changing parsing.
- `source_hash` represents stable Willys publication/page text, normalized Hemköp offers and the leaflet URL, or normalized Lidl offers and their region. Exclude volatile viewer settings, search ranking, and campaign ordering. A parser behavior change should update the retailer's `PARSER_VERSION`; keep `schema_version` for output-contract changes. Snapshot IDs include the parser version so reprocessing creates a new revision and change event.
- Preserve namespaced store IDs such as `willys:2138` and `hemkop:4640`, and retain separate snapshots for identical offers from different stores so store provenance is not lost.
- Keep catalog extraction and snapshot-scoped image-review corrections separate from ingestion documents. `CATALOG_VERSION` tracks the browsing projection independently; suggestions and AI image reviews must not silently become verified snapshot facts or apply to other stores or revisions.
- Review imports must remain bound to the generated manifest/source evidence and validate the whole import before saving. Do not overwrite an existing review pack or use labels to mutate collected data.
- Follow the existing `unittest` structure under `tests/`; fixture-based parser/collector tests should not depend on current upstream promotions.
