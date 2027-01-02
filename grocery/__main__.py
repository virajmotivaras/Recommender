import argparse
import json
import logging
import os
from datetime import datetime
from zoneinfo import ZoneInfo

from . import image_prices, jula
from .ingest import STORE_URLS, ingest
from .service import due_week, serve
from .storage import Repository
from .review import export_review, import_review, evaluate_labels
from .catalog_review import import_catalog_review
from .saved_catalog import DEFAULT_CATALOG_PATH, export_catalog, load_catalog


def main():
    parser = argparse.ArgumentParser(description="Fyndkollen local offer collector")
    parser.add_argument("--db", default=os.getenv("DATABASE_PATH", "data/grocery.db"))
    parser.add_argument("--city", default=os.getenv("CITY", "Stockholms län"),
                        help="Exact town name, or 'Stockholms län' for every municipality in Stockholm County")
    retailer_choices = [*STORE_URLS, "all"]
    parser.add_argument("--retailer", choices=retailer_choices, default=os.getenv("RETAILER", "all"),
                        help="Retailer to collect in fetch or serve (default: all)")
    commands = parser.add_subparsers(dest="command", required=True)
    fetch = commands.add_parser("fetch", help="Fetch all matching stores now")
    fetch.add_argument("--jula-source", metavar="PATH", help="Use complete public Jula pages saved from a browser")
    api = commands.add_parser("serve", help="Run read API and weekly scheduler")
    api.add_argument("--host", default="127.0.0.1")
    api.add_argument("--port", type=int, default=8080)
    api.add_argument("--api-only", action="store_true", help="Serve the JSON API without the bundled UI")
    api.add_argument("--saved-catalog", nargs="?", const=str(DEFAULT_CATALOG_PATH), metavar="FILE",
                     help="Browse a saved catalog without collection or API credentials (default: shared/catalog.json)")
    catalog_export = commands.add_parser("catalog-export", help="Save offers and prices for sharing in Git, omitting expired offers")
    catalog_export.add_argument("--output", default=str(DEFAULT_CATALOG_PATH), help="Destination JSON file (default: shared/catalog.json)")
    export = commands.add_parser("export", help="Export snapshot documents as JSON Lines")
    export.add_argument("--store-id", help="Namespaced ID, e.g. willys:2138")
    review = commands.add_parser("review-export", help="Create a human price-review pack from saved leaflets")
    review.add_argument("--output", required=True, help="New output directory; existing packs are never overwritten")
    review_import = commands.add_parser("review-import", help="Import completed review XLSX or CSV as reference labels")
    review_import.add_argument("file")
    review_import.add_argument("--manifest", required=True)
    review_import.add_argument("--labels", default="reviews/labels.json")
    check = commands.add_parser("review-check", help="Compare automatic extraction against human reference labels")
    check.add_argument("--labels", default="reviews/labels.json")
    catalog_import = commands.add_parser("catalog-review-import", help="Import snapshot-scoped AI image corrections")
    catalog_import.add_argument("file", help="JSON image review bound to one snapshot and store")
    args = parser.parse_args()
    retailers = tuple(STORE_URLS) if args.retailer == "all" else (args.retailer,)
    if args.command in {"fetch", "serve"} and any(r not in STORE_URLS for r in retailers):
        parser.error("RETAILER must be one of: " + ", ".join(retailer_choices))
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(name)s %(message)s")
    if args.command == "serve" and args.saved_catalog is not None:
        try:
            load_catalog(args.saved_catalog)
        except (ValueError, OSError) as error:
            parser.exit(2, str(error) + "\n")
    # Import/check work offline from their frozen source evidence, without a DB.
    if args.command in {"review-import", "review-check"}:
        try:
            result = (import_review(args.file, args.manifest, args.labels) if args.command == "review-import"
                      else evaluate_labels(args.labels))
        except (ValueError, OSError) as error:
            parser.exit(2, str(error) + "\n")
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 1 if args.command == "review-check" and (result["failed"] or not result["checked"]) else 0
    repo = Repository(args.db)
    if args.command == "catalog-export":
        try:
            result = export_catalog(repo, args.output)
        except (ValueError, OSError) as error:
            parser.exit(2, str(error) + "\n")
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    if args.command == "catalog-review-import":
        try:
            with open(args.file, encoding="utf-8") as file:
                result = import_catalog_review(repo, json.load(file))
        except (ValueError, OSError) as error:
            parser.exit(2, str(error) + "\n")
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    if args.command == "review-export":
        try:
            print(json.dumps(export_review(repo, args.output), ensure_ascii=False, indent=2))
        except ValueError as error:
            parser.exit(2, str(error) + "\n")
        return 0
    if args.command == "fetch":
        if args.jula_source and "jula" not in retailers:
            fetch.error("--jula-source requires selecting Jula")
        try:
            jula_source = jula.load_capture(args.jula_source) if args.jula_source else None
        except (ValueError, OSError) as error:
            parser.exit(2, str(error) + "\n")
        week = due_week(datetime.now(ZoneInfo(os.getenv("SCHEDULE_TIMEZONE", "Europe/Stockholm"))),
                        int(os.getenv("FETCH_WEEKDAY", "0")), int(os.getenv("FETCH_HOUR", "6")))
        prices = image_prices.from_settings(repo) if {"willys", "oob"}.intersection(retailers) else None
        runs = []
        for retailer in retailers:
            options = {"get": jula_source} if retailer == "jula" and jula_source is not None else {}
            runs.append(ingest(repo, args.city, week, prices=prices, retailer=retailer, **options))
        if len(runs) == 1:
            result = runs[0]
        else:
            status = ("success" if all(run["status"] == "success" for run in runs)
                      else "partial" if any(run["stores"] for run in runs) else "failed")
            result = {"status": status, "runs": runs}
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result["status"] == "success" else 1
    if args.command == "serve":
        prices = (image_prices.from_settings(repo)
                  if {"willys", "oob"}.intersection(retailers) and args.saved_catalog is None else None)
        serve(repo, args.city, args.host, args.port, prices, retailers=retailers, api_only=args.api_only,
              saved_catalog=args.saved_catalog)
        return 0
    offset = 0
    while rows := repo.documents("snapshots", 100, offset, args.store_id):
        for row in rows:
            print(json.dumps(row, ensure_ascii=False))
        offset += len(rows)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
