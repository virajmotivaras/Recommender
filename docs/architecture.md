# Ingestion architecture and consumer contract

```text
Willys store directory → city filter → store leaflet HTML
                                           ↓
                                 staticSettings JSON
                                           ↓
                                 pageTexts + candidates
                                           ↓
             SQLite transaction: snapshot + ordered change event
                                           ↓
                         read API / JSON Lines export
                                           ↓
                           future aggregation consumer
```

## Storage

The application embeds SQLite in the same process/container. JSON documents hold retailer-specific source content and parsed evidence; relational keys and indexes provide transactional deduplication and consumer cursors. This is a document-oriented schema on SQLite, not a standalone NoSQL server. MongoDB is unnecessary for the initial workload and would require another supervised process or container. The repository boundary in `grocery/storage.py` allows replacement later.

| Table | Purpose |
| --- | --- |
| `stores` | Latest observed store metadata keyed by `retailer:storeId`; original source fields retained |
| `snapshots` | Immutable source/parser documents with first/last observation timestamps |
| `changes` | Monotonic sequence and unique snapshot ID; atomic with snapshot creation |
| `runs` | Fetch attempt, city, ISO week, timestamps, per-store outcomes and errors |
| `leases` | Global ingestion lease preventing overlapping scheduled/manual fetches |
| `catalog_reviews` | Optional, snapshot-scoped AI image-review corrections for the catalog |

For Willys, a source hash includes publication ID/title, page numbers and exact text. It excludes volatile viewer scripts and tracking settings. For Hemköp, a source hash includes the normalized campaigns and leaflet URL, not result order, paging, or search ranking. Lidl hashes the offer region and normalized offers, not category order or repeated product cards. A snapshot ID hashes the store identity, source hash and retailer parser version. A parser version change creates a new document even if source content is unchanged. A schema version describes the output contract independently of parser implementation changes.

Every Willys offer candidate gets an ID derived from its snapshot, page and ordinal. Hemköp offer IDs use the snapshot, campaign code and main product code. Lidl offer IDs use the snapshot and normalized offer, preserving distinct standard and membership prices. These IDs are stable within a snapshot, not cross-week SKUs. Cross-retailer or cross-week product matching belongs to the future consumer.

An unchanged source updates only `last_seen`; its first captured HTML is retained. Identical leaflets across stores remain separate snapshots because offers must retain store provenance. A changed leaflet yields a new snapshot and event. No historical data is silently replaced. Store metadata is refreshed, but disappearance from the directory is not yet represented as a closure event; inspect `last_seen` before treating an old store as active.

## Scheduler and failures

One container runs the local read API and a background fetch thread. The default schedule is Monday 06:00 Europe/Stockholm, using timezone-aware ISO weeks and daylight saving rules. A successful run is persisted per retailer/city/week, so a Willys success cannot suppress a Hemköp fetch. A startup fetch is independently configurable and refreshes by default, even if this week already succeeded.

After the schedule time, a missed current-week run is due immediately. Before Monday 06:00, a startup refresh is not marked as completion of the upcoming scheduled run. There is no backfill of earlier weeks. Partial/failing runs retry after one hour. Manual `fetch` returns a nonzero exit code on partial/failing collection. Successful collection means source ingestion succeeded, not that candidate offers were validated.

One failing store does not discard other stores' successful snapshots. Invalid HTML or missing `pageTexts` fails that store and leaves its prior snapshots available. Store discovery failure fails the whole attempt. An expiring one-hour database lease prevents concurrent collectors; bounded requests keep normal runs well below its duration. After an abrupt process death, the last run can remain `running`, and a retry may wait for lease expiry. Run a single service replica with a local volume; SQLite shared network filesystems and multiple schedulers are outside this initial deployment model.

## Read API

The [backend handler](../grocery/api.py) serves these JSON endpoints in both bundled and API-only mode. The [bundled UI](../frontend/) is a separate HTTP client of `/api/catalog`.

| GET endpoint | Result |
| --- | --- |
| `/health` | `{"status":"ok"}` if SQLite is reachable; not a freshness check |
| `/api/catalog` | `items`, `stores`, `municipalities`, `last_observed_at`, and `last_run`. Start here for a browsing UI. `?municipality=NAME` keeps only offers and stores in that municipality (HTTP 400 for an unknown name); each store carries its `municipality`, derived from the postcode inside Stockholm County. |
| `/api/stores` | Paginated store metadata |
| `/api/snapshots` | Paginated snapshot summaries; filter by `store_id` if needed |
| `/api/snapshots/{id}` | Full snapshot including source evidence and observation timestamps; `404` if unknown |
| `/api/runs` | Paginated collection status and errors |
| `/api/changes?after=0` | Ordered snapshot events as `items`, plus `next_cursor` |

Paginated lists return `items`, `limit`, and `offset` (defaults: 20 and 0; maximum limit: 100). The change feed also accepts `limit`. GET request errors return a non-success HTTP status and a JSON `error` message.

The catalog is a browsing read model over the latest observed snapshot per store. It groups identical page/title occurrences across stores, removes country-only title artifacts, and suggests a price only for a single nearby preceding display-price candidate. Suggested prices retain `status: unverified` and do not change ingestion documents or the consumer change feed. Product cards link to each store's leaflet page; uncertain prices are left blank. The frontend does not assert that every latest-leaflet item is valid today.

`serve --api-only` omits the bundled static routes but still runs scheduled collection. Independent browser clients can use a same-origin reverse proxy for `/api/`; the backend does not send CORS headers. For external clients, put the backend behind a gateway with TLS and appropriate access controls. Expose only the routes clients need: snapshot detail can include raw upstream data, and run records include operational errors.

## Portable catalog for Git

`python -m grocery catalog-export` atomically writes the current catalog read model to
`shared/catalog.json`. The UTF-8 JSON has `saved_catalog_version: 1` and `catalog_version`
alongside the regular `items`, `stores`, `last_observed_at` and `last_run` fields. Offers
retain their original prices, alternative tiers, conditions, uncertainty and provenance.
No new export timestamp is added, so unchanged catalog content produces identical bytes.
If the source catalog has no offers, export stops before touching the destination file.
An export with only expired offers writes an empty `items` array.

Export and `/api/catalog` share an expiry rule. A date-only `valid_until` is inclusive in
`Europe/Stockholm`. An end timestamp with an offset is compared as an instant. Missing
or unparseable offer dates and page-level validity ranges leave an offer visible.
Snapshot history keeps the original offers.

`serve --saved-catalog [FILE]` serves a validated file through `/api/catalog`, adds
`catalog_source: saved_file`, and skips both image-pricer initialization and scheduled
collection. The frontend displays that source alongside the existing collection date.
The file is reloaded on each request so replacing it becomes visible on Refresh view.
Normal service mode uses `shared/catalog.json` only if no local snapshots are available;
it never combines a partially collected local catalog with the shared catalog. Direct
`catalog(repo)` and `export` still read the database alone. Snapshot/history endpoints
and the change feed are not populated from a saved catalog.

This is a portable browsing artifact: it does not include credentials, full upstream
responses, downloaded images, spend records or historical snapshots. Updating it is an
explicit export step after collection, followed by the normal Git commit/push workflow.

## Consumer procedure

Hemköp's [campaign feed](https://www.hemkop.se/search/campaigns/offline?q=4640&type=PERSONAL_GENERAL&page=0&size=100) supplies store-specific promotions. The collector validates the whole paginated response before committing a snapshot. Snapshot detail uses `schema_version: 2` and `source_type: campaigns`, with `offers` and `raw_campaign_pages` instead of Willys' `pages` and `raw_html`. The catalog shows these offers with `page: null` and `price.status: retailer_reported` where the price can be normalized. `validUntil` from the feed supplies the expiry because the display `endDate` may contain an incorrect year. Neither Willys worksheet reviews nor OpenAI image pricing apply to Hemköp.

Lidl's public store pages expose each store's ID and offer region. `grocery/lidl.py` reads the structured product cards on homepage-linked in-store campaign pages once per run, then selects each store's prices via the region's `regionPriceId`. It intersects each price window with the advertised in-store dates, distinguishes standard and Lidl Plus prices, and keeps package comparison prices separate from offer units. Lidl uses `source_type: campaigns` and `schema_version: 2`, with `offers`, `offer_region` and `raw_offer_cards`. Those evidence records include the original card fields used, the selected price data, and source page URLs. The catalog labels supported prices `retailer_reported` and links directly to each product. It does not infer missing prices, stock, or website coverage of the entire leaflet.

ICA reads its [public store directory](https://www.ica.se/butiker/), matches the exact address city, and keys stores by `ica:<storeId>`, not the account number in the public URL. `grocery/ica.py` verifies the store identity on each offer page and decodes the public `weeklyOffers` list without executing the embedded script. `source_type: campaigns` snapshots use `schema_version: 2` and keep both normalized `offers` and `raw_weekly_offers`. The source hash includes the offer page URL and normalized offers sorted by ICA offer ID, not page order or unrelated page state. The catalog links to the branch's offer page and labels supported prices `retailer_reported`. If present, `validTo` supplies the advertised expiry date; the collector does not infer a start date. Other page sections and personalized offers are not retained.

Rusta reads `window.CURRENT_PAGE` data from the public store directory and the weekly and Club listings. It matches the directory's address city and uses `rusta:<storeId>` identities. When products repeat across pages, the collector tries another sort order. It verifies the unique product count against each listing's total before saving store snapshots. The catalog groups identical Rusta offers across stores while preserving a snapshot link for each store. `source_type: campaigns` snapshots use `schema_version: 2` and retain `campaign_urls`, normalized `offers`, and `raw_offer_cards` with their listing page URLs. Offers must be listed as buyable in store. `buyable_online` describes the online sales channel, and `membership_required` also applies to offers with a null numeric price. Validity dates remain null because the listing cards provide no per-offer date window. [Store directory](https://www.rusta.com/sv-se/varuhus), [weekly offers](https://www.rusta.com/sv-se/erbjudanden), and [Club Rusta offers](https://www.rusta.com/sv-se/club-rusta/medlemserbjudanden).

ÖoB requests the storefront's JSON page models using the same AJAX and Accept headers as the public site. It discovers branches by the directory's city field or displayed store name and uses `oob:<storeId>` identities. It selects the homepage product block linked to the official iPaper leaflet and keeps the original card fields in `raw_offer_cards` within `source_type: campaigns`, `schema_version: 2` snapshots. With image extraction enabled, `grocery/oob_leaflet.py` reads every official leaflet page using the shared image cache and budget. It reconciles overlapping offers using product identity, quantity, unit, price, and explicit membership conditions. The combined snapshot retains `leaflet_publication`, `raw_leaflet_offers`, and leaflet evidence on matched featured offers. The catalog exposes the source pages as `leaflet_pages`. A successful combined snapshot requires all image pages. Branch inventory requires a separate check. [Store directory](https://www.xn--ob-eka.se/kundservice/vara-varuhus/), [homepage](https://www.xn--ob-eka.se/), and [weekly leaflet](https://ipaper.ipapercms.dk/oob/).

Jula reads `__NEXT_DATA__` JSON from the store directory and both offer listings. It matches the directory's city field and uses `jula:<storeId>` identities. The `pl-pageSize` URL parameter loads the full listing. The collector checks the total and unique article count before saving. It deduplicates by article ID, price or promotion wording, membership, quantity, dates, and purchase limits. `source_type: campaigns`, `schema_version: 2` snapshots retain `raw_offer_cards` and their listing URLs. Advertised prices and expiry dates come from Jula's `displayPrice` or explicit bundle wording. `in_stock_at_store` records the listing's store availability when known and stays null for variants without branch-level evidence. `fetch --jula-source` accepts browser-saved pages if direct HTTP is challenged. [Store directory](https://www.jula.se/vara-varuhus/), [weekly campaign](https://www.jula.se/erbjudanden/aktuell-kampanj/), and [JulaClub offers](https://www.jula.se/erbjudanden/julaclub-erbjudanden/).

An imported AI image review can correct prices, exclude fragments, and add missed items for one snapshot and store. Reviewed prices have `status: ai_image_reviewed` and are not human-verified; unknown membership and deposit conditions remain null. Reviewed items are separate from other stores' unreviewed catalog entries. Original snapshots, snapshot detail, export, and the change feed remain unchanged; review imports do not emit change events. A new snapshot is not automatically reviewed. The review JSON and report identify the source, but uploaded images themselves are not stored by the importer.

With `PRICE_EXTRACTION=openai`, a newly created snapshot gets an `image_extractions` record in the same transaction that saves it. Ingest then saves the page images and extracts each unique image once (`page_extractions`, keyed by image SHA-256 and prompt/model configuration). Billed cost is recorded in `ai_spend` with the result and enforced per ISO week. Catalog items for these snapshots come only from image results (`price.status: ai_image_extracted`). Imported reviews and text suggestions do not apply to them. Pages without a completed result show text titles with `price_status: pending`. An incomplete, retryable extraction makes the run `partial`, so the hourly retry continues from saved images. Snapshot documents and the change feed are unchanged by extraction.

1. Read `/api/changes?after=<checkpoint>&limit=100`.
2. For each event in ascending sequence, read `/api/snapshots/<snapshot_id>`.
3. Persist or aggregate idempotently by snapshot ID. Treat `needs_review` records as candidate evidence only.
4. Commit the checkpoint only after successfully committing the corresponding result.
5. Continue using `next_cursor`; an empty page means caught up.

The change feed is append-only with no retention deletion implemented. It provides durable polling without introducing a message broker. Consumers maintain their own checkpoints and can replay from sequence zero. New parser versions intentionally emit new snapshots; consumers should select the appropriate version/revision for a store/publication rather than counting every historical candidate as an additional live offer.

Store lists, run lists and snapshot lists use offset pagination. For ingestion/reliable consumption, use the change feed because offset pagination can shift while new snapshots arrive. Backups and retention policies should be added before long-term unattended deployment.

## Extending retailers

`grocery/ingest.py` coordinates store discovery, run tracking, and snapshot writes. `grocery/parser.py` parses Willys iPaper leaflets. The campaign collectors are `grocery/hemkop.py`, `grocery/lidl.py`, `grocery/ica.py`, `grocery/rusta.py`, `grocery/oob.py`, and `grocery/jula.py`. Preserve namespaced identities, source evidence, parser/schema versions, immutable revisions and the consumer event contract when extending these sources. The catalog does not merge equivalent products across retailers.
