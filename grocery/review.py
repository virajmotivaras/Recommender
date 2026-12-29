"""Export review evidence, import human labels, and measure automatic extraction.

Labels are test expectations, never price overrides or automatic training rules.
"""
import csv
import html
import io
import json
import posixpath
import re
import zipfile
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from xml.etree import ElementTree as ET

from .catalog import CATALOG_VERSION, catalog, extract_page_items
from .parser import PARSER_VERSION, digest, parse_page

FIELDS = [
    ("review_id", "Review ID"), ("page", "Page"), ("product", "Product from parser"),
    ("primary_url", "Open leaflet"), ("suggested_total_sek", "Suggested total SEK"),
    ("suggested_quantity", "Suggested qty"), ("suggested_unit", "Suggested unit"),
    ("review_status", "Review status"), ("correct_total_sek", "Correct total SEK"),
    ("correct_quantity", "Correct qty"), ("correct_unit", "Correct unit"),
    ("correct_product", "Correct product name"), ("membership", "WillysPlus required"),
    ("valid_from", "Valid from"), ("valid_to", "Valid to"),
    ("deposit_total_sek", "Extra deposit total SEK"), ("purchase_limit", "Purchase limit"),
    ("extra_tiers", "Additional qty:SEK tiers"), ("issue", "Issue type"),
    ("printed_price", "Printed price text"), ("notes", "Your notes"),
    ("leaflet_title", "Leaflet edition"), ("stores", "Stores"),
    ("all_urls", "All store leaflet URLs"),
]
INPUTS = {k for k, _ in FIELDS[7:21]}
AUDIT_FIELDS = [("page_id", "Page ID"), ("page", "Page"), ("leaflet_title", "Leaflet edition"),
                ("primary_url", "Open leaflet"), ("page_checked", "Page checked"),
                ("missing_items", "Missing products and prices"), ("notes", "Your notes")]
NS = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


def write_json(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf8")


def unit(value):
    return {"förp": "pack", "st": "each"}.get(str(value or "").strip().lower(), str(value or "").strip().lower())


def export_review(repo, output):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    # A review pack is immutable: do not overwrite a user's in-progress answers.
    if (output / "review-manifest.json").exists():
        raise ValueError("Review pack already exists; choose a new output directory")
    data = catalog(repo)
    pages = {}
    snapshot_cache = {}
    # Include pages with zero detected products so omissions remain reviewable.
    store_lookup = {s["id"]: s for s in data["stores"]}
    with repo.connect() as db:
        latest = db.execute("""SELECT document,last_seen FROM (
            SELECT document,last_seen,ROW_NUMBER() OVER (
              PARTITION BY store_id ORDER BY last_seen DESC,rowid DESC) AS rank FROM snapshots
              WHERE json_extract(document,'$.retailer')='willys'
            ) WHERE rank=1""").fetchall()
    if not latest:
        raise ValueError("No saved leaflets. Fetch leaflets before exporting a review")
    for row in latest:
        snapshot = json.loads(row["document"])
        snapshot_cache[snapshot["id"]] = snapshot
        store = store_lookup.get(snapshot["store_id"])
        if not store:
            continue
        for page in snapshot["pages"]:
            page_id = f"P{page['number']:02}-{digest(page['raw_text'])[:8]}"
            source = {**store, "leaflet_url": snapshot["source_url"] + f"?page={page['number']}",
                "observed_at": row["last_seen"], "snapshot_id": snapshot["id"], "leaflet_title": snapshot["title"]}
            entry = pages.setdefault(page_id, {"page_id": page_id, "page": page["number"],
                "leaflet_title": snapshot["title"], "primary_url": source["leaflet_url"],
                "raw_text": page["raw_text"], "price_candidates": page["price_candidates"],
                "source_ranges": page["declared_validity_ranges"], "stores": []})
            entry["stores"].append(source)
    records = []
    leaflet_items = (item for item in data["items"] if item["page"] is not None)
    for item in sorted(leaflet_items, key=lambda i: (i["price"] is not None, i["page"], i["title"])):
        stores = sorted(item["stores"], key=lambda s: s["id"])
        source = stores[0]
        if source["snapshot_id"] not in snapshot_cache:
            snapshot_cache[source["snapshot_id"]] = repo.snapshot(source["snapshot_id"])
        snapshot = snapshot_cache[source["snapshot_id"]]
        page = next(p for p in snapshot["pages"] if p["number"] == item["page"])
        page_id = f"P{item['page']:02}-{digest(page['raw_text'])[:8]}"
        entry = pages.setdefault(page_id, {"page_id": page_id, "page": item["page"],
            "leaflet_title": source["leaflet_title"], "primary_url": source["leaflet_url"],
            "raw_text": page["raw_text"], "price_candidates": page["price_candidates"],
            "source_ranges": page["declared_validity_ranges"], "stores": stores})
        # Preserve store-specific publication provenance even for identical pages.
        for s in stores:
            if s not in entry["stores"]:
                entry["stores"].append(s)
        p = item["price"]
        review_id = f"R{len(records)+1:03}-{item['id'][:8]}"
        row = {key: "" for key, _ in FIELDS}
        row.update({"review_id": review_id, "page": item["page"], "product": item["title"],
            "primary_url": source["leaflet_url"], "suggested_total_sek": p["amount_ore"] / 100 if p else "",
            "suggested_quantity": p["quantity"] if p else "", "suggested_unit": unit(p["unit"]) if p else "",
            "review_status": "pending", "leaflet_title": source["leaflet_title"],
            "stores": "; ".join(s["name"] for s in stores),
            "all_urls": "\n".join(s["name"] + ": " + s["leaflet_url"] for s in stores)})
        records.append({"review_id": review_id, "item_id": item["id"], "page_id": page_id,
                        "row": row, "source": item})
    manifest = {"schema_version": 1, "created_at": datetime.now(timezone.utc).isoformat(),
        "observed_at": max(row["last_seen"] for row in latest), "parser_version": PARSER_VERSION,
        "catalog_version": CATALOG_VERSION, "records": records, "pages": list(pages.values())}
    manifest["batch_id"] = digest(manifest)
    write_json(output / "review-manifest.json", manifest)
    with (output / "price-review.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow([label for _, label in FIELDS])
        writer.writerows([[record["row"][key] for key, _ in FIELDS] for record in records])
    with (output / "page-audit.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow([label for _, label in AUDIT_FIELDS])
        writer.writerows([[p.get(key, "no" if key == "page_checked" else "") for key, _ in AUDIT_FIELDS]
                          for p in sorted(pages.values(), key=lambda p: p["page"])])
    (output / "price-review.html").write_text(render_report(manifest), encoding="utf8")
    return {"directory": str(output.resolve()), "items": len(records),
            "missing_prices": sum(r["source"]["price"] is None for r in records), "pages": len(pages)}


def render_report(manifest):
    e = html.escape
    parts = ["""<!doctype html><html lang="en"><meta charset="utf-8"><title>Willys price review</title>
<style>body{font:15px/1.6 Arial,sans-serif;max-width:1100px;margin:40px auto;padding:0 25px;color:#213c31}h1,h2{line-height:1.3}h2{margin-top:45px;border-bottom:2px solid #cad9ba;padding-bottom:12px}a{color:#256c4e}article{border:1px solid #d9dfd0;padding:20px;margin:15px 0;border-radius:6px}code{background:#f1f3eb;padding:2px 5px}pre{white-space:pre-wrap;font:13px/1.6 Arial}small{color:#697363}.missing{color:#955d17}.warning{padding:18px;background:#fff5da}details{margin-top:12px}@media print{h2{break-before:page}article{break-inside:avoid}details>pre{display:block}}</style>
<h1>Willys price review</h1>""",
        f"<p>{len(manifest['records'])} product entries across {len(manifest['pages'])} distinct leaflet pages. Collected: {e(manifest['observed_at'] or 'unknown')}.</p>",
        "<p class='warning'>Every price is unverified, including suggestions. Review against the printed product and price. Store leaflet URLs can change each week. The publication title, original text, snapshot IDs and page numbers below identify this captured edition.</p>",
        "<p>Enter answers in <b>price-review.xlsx</b> (Review and Page audit tabs), or the CSV files. Mark a row verified only after entering the correct total price, quantity, unit and printed price text. Additional tiers use <code>1:17.90;3:45.00</code>. Mark false product entries <code>not_an_offer</code>. Leave uncertain cases <code>unresolved</code> with a note. Check each whole page for omitted products.</p>"]
    for page in sorted(manifest["pages"], key=lambda p: p["page"]):
        parts.append(f"<h2>Page {page['page']} — {e(page['leaflet_title'])}</h2><p><b>Page ID:</b> {e(page['page_id'])}</p><ul>")
        for store in page["stores"]:
            parts.append(f"<li><a href='{e(store['leaflet_url'], quote=True)}'>{e(store['name'])} — page {page['page']}</a><br><small>{e(store['address'] or '')}; snapshot {e(store['snapshot_id'])}</small></li>")
        parts.append("</ul>")
        for record in [r for r in manifest["records"] if r["page_id"] == page["page_id"]]:
            s, row = record["source"], record["row"]
            price = s["price"]
            guess = f"{price['quantity']} for {price['amount_ore']/100:.2f} SEK; unit {unit(price['unit']) or 'unknown'}" if price else "No price suggestion"
            parts.append(f"<article id='{e(record['review_id'])}'><small>{e(record['review_id'])}</small><h3>{e(s['title'])}</h3><p class='{'missing' if not price else ''}'>{e(guess)} — needs verification</p><p>{e(s['description'])}</p><details><summary>Captured surrounding text</summary><pre>{e(s['source_text'])}</pre></details></article>")
        parts.append(f"<details><summary>Full captured page text — check for missing items</summary><pre>{e(page['raw_text'])}</pre></details>")
    parts.append("</html>")
    return "".join(parts)


def _xlsx_sheets(path):
    """Read plain cell inputs with stdlib; never execute formulas or macros."""
    with zipfile.ZipFile(path) as z:
        if sum(i.file_size for i in z.infolist()) > 50_000_000:
            raise ValueError("Workbook is too large for a review pack")
        book = ET.fromstring(z.read("xl/workbook.xml"))
        props = book.find("s:workbookPr", NS)
        base = datetime(1904, 1, 1) if props is not None and props.get("date1904") in {"1", "true"} else datetime(1899, 12, 30)
        rels = {r.get("Id"): r.get("Target") for r in ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))}
        shared = []
        if "xl/sharedStrings.xml" in z.namelist():
            shared = ["".join(t.itertext()) for t in ET.fromstring(z.read("xl/sharedStrings.xml")).findall("s:si", NS)]
        result = {}
        for sheet in book.findall("s:sheets/s:sheet", NS):
            if sheet.get("name") not in {"Review", "Page audit"}:
                continue
            target = rels[sheet.get(f"{{{REL_NS}}}id")]
            target = target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join("xl", target))
            rows = []
            for row in ET.fromstring(z.read(target)).findall("s:sheetData/s:row", NS):
                values = {}
                for cell in row.findall("s:c", NS):
                    column = re.match(r"[A-Z]+", cell.get("r", ""))[0]
                    index = 0
                    for ch in column:
                        index = index * 26 + ord(ch) - 64
                    v = cell.find("s:v", NS)
                    value = v.text if v is not None else ""
                    if cell.get("t") == "s":
                        value = shared[int(value)]
                    elif cell.get("t") == "inlineStr":
                        value = "".join(t.text or "" for t in cell.findall("s:is//s:t", NS))
                    values[index - 1] = {"value": value or "", "formula": cell.find("s:f", NS) is not None}
                rows.append(values)
            result[sheet.get("name")] = (rows, base)
        return result


def _records(rows, fields, id_key, date_base=None):
    headers = {label: key for key, label in fields}
    start = None
    mapping = None
    for n, row in enumerate(rows[:20]):
        candidate = {col: headers[v["value"].strip()] for col, v in row.items() if v["value"].strip() in headers}
        if id_key in candidate.values():
            mapping, start = candidate, n + 1
            break
    if start is None:
        raise ValueError(f"Missing {id_key} header")
    if len(set(mapping.values())) != len(mapping):
        raise ValueError("Duplicate review column headers")
    required = INPUTS | {"review_id"} if id_key == "review_id" else {"page_id", "page_checked", "missing_items", "notes"}
    if not required.issubset(mapping.values()):
        raise ValueError("Required review columns are missing")
    records = []
    for row in rows[start:]:
        data = {}
        for col, key in mapping.items():
            cell = row.get(col, {"value": "", "formula": False})
            if cell["formula"] and (key in INPUTS or key in {"page_checked", "missing_items", "notes", id_key}):
                raise ValueError(f"Enter plain values, not formulas, in {key}")
            value = str(cell["value"]).strip()
            if key in {"valid_from", "valid_to"} and date_base and value and re.fullmatch(r"\d+(?:\.\d+)?", value):
                value = (date_base + timedelta(days=float(value))).date().isoformat()
            data[key] = value
        if not data.get(id_key):
            if any(data.values()):
                raise ValueError("A populated review row has no ID")
            continue
        records.append(data)
    return records


def read_inputs(path):
    path = Path(path)
    if path.suffix.lower() == ".xlsx":
        sheets = _xlsx_sheets(path)
        if "Review" not in sheets:
            raise ValueError("Workbook must contain the Review worksheet")
        items = _records(sheets["Review"][0], FIELDS, "review_id", sheets["Review"][1])
        audit = _records(sheets["Page audit"][0], AUDIT_FIELDS, "page_id") if "Page audit" in sheets else []
        return items, audit
    if path.suffix.lower() != ".csv":
        raise ValueError("Use .xlsx or .csv")
    text = path.read_text(encoding="utf-8-sig")
    try:
        dialect = csv.Sniffer().sniff(text[:10000], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    rows = [{i: {"value": v, "formula": False} for i, v in enumerate(row)} for row in csv.reader(io.StringIO(text), dialect)]
    if any(cell["value"] == "Page ID" for row in rows[:20] for cell in row.values()):
        return [], _records(rows, AUDIT_FIELDS, "page_id")
    return _records(rows, FIELDS, "review_id"), []


def money(value, name):
    try:
        amount = Decimal(str(value).strip().replace(",", "."))
        if not amount.is_finite() or amount < 0 or amount * 100 != (amount * 100).to_integral_value():
            raise ValueError()
        return int(amount * 100)
    except (InvalidOperation, ValueError):
        raise ValueError(f"{name} must be a nonnegative SEK amount with at most two decimals") from None


def quantity(value):
    try:
        n = Decimal(value)
        if not n.is_finite() or n <= 0 or n != n.to_integral_value():
            raise ValueError()
        return int(n)
    except (InvalidOperation, ValueError):
        raise ValueError("Correct qty must be a positive whole number") from None


def parse_answer(row, original):
    status = row.get("review_status", "").lower()
    if status not in {"pending", "verified", "unresolved", "not_an_offer"}:
        raise ValueError("Review status must be pending, verified, unresolved or not_an_offer")
    if status == "pending":
        if any(row.get(k) for k in INPUTS - {"review_status"}):
            raise ValueError("Inputs entered on a pending row; choose verified or unresolved")
        return None
    expected = {"product": original["source"]["title"] if status == "not_an_offer" else row.get("correct_product") or original["source"]["title"]}
    if status == "verified":
        if not all(row.get(k) for k in ["correct_total_sek", "correct_quantity", "correct_unit", "printed_price"]):
            raise ValueError("Verified rows need Correct total SEK, Correct qty, Correct unit and Printed price text")
        basis = unit(row["correct_unit"])
        if basis not in {"pack", "each", "kg", "l"}:
            raise ValueError("Correct unit must be pack, each, kg or l")
        tiers = [{"amount_ore": money(row["correct_total_sek"], "Correct total SEK"),
                  "quantity": quantity(row["correct_quantity"]), "unit": basis}]
        for tier in filter(None, row.get("extra_tiers", "").split(";")):
            parts = tier.split(":")
            if len(parts) != 2:
                raise ValueError("Additional tiers use qty:SEK;qty:SEK, e.g. 1:17.90;3:45.00")
            tiers.append({"quantity": quantity(parts[0].strip()), "amount_ore": money(parts[1], "Additional tier"), "unit": basis})
        if len({(p["quantity"], p["amount_ore"], p["unit"]) for p in tiers}) != len(tiers):
            raise ValueError("Duplicate price tiers; do not repeat the primary price in Additional tiers")
        expected["prices"] = tiers
    for key in ["valid_from", "valid_to"]:
        if row.get(key):
            expected[key] = date.fromisoformat(row[key]).isoformat()
    if expected.get("valid_from") and expected.get("valid_to") and expected["valid_from"] > expected["valid_to"]:
        raise ValueError("Valid from must be on or before Valid to")
    membership = row.get("membership", "").lower()
    if membership and membership not in {"yes", "no", "unknown"}:
        raise ValueError("WillysPlus required must be yes, no or unknown")
    if membership in {"yes", "no"}:
        expected["membership_required"] = membership == "yes"
    if row.get("deposit_total_sek"):
        expected["deposit_total_ore"] = money(row["deposit_total_sek"], "Extra deposit total SEK")
    if row.get("purchase_limit"):
        expected["purchase_limit"] = row["purchase_limit"]
    return {"status": status, "expected": expected, "printed_price": row.get("printed_price", ""),
            "issue": row.get("issue", ""), "notes": row.get("notes", "")}


def import_review(input_path, manifest_path, labels_path):
    manifest = json.loads(Path(manifest_path).read_text(encoding="utf8"))
    if manifest.get("schema_version") != 1:
        raise ValueError("Unsupported manifest schema")
    fingerprint = dict(manifest)
    fingerprint.pop("batch_id", None)
    if digest(fingerprint) != manifest["batch_id"]:
        raise ValueError("Manifest was modified; use the original exported manifest")
    records = {r["review_id"]: r for r in manifest["records"]}
    pages = {p["page_id"]: p for p in manifest["pages"]}
    rows, audits = read_inputs(input_path)
    labels_path = Path(labels_path)
    corpus = json.loads(labels_path.read_text(encoding="utf8")) if labels_path.exists() else {"schema_version": 1, "labels": [], "page_audits": []}
    if corpus.get("schema_version") != 1:
        raise ValueError("Unsupported label corpus schema")
    labels = {r["id"]: r for r in corpus["labels"]}
    checks = {r["id"]: r for r in corpus["page_audits"]}
    errors, seen, changed = [], set(), 0
    for row in rows:
        rid = row["review_id"]
        try:
            if rid not in records or rid in seen:
                raise ValueError("Unknown or duplicate Review ID")
            seen.add(rid)
            answer = parse_answer(row, records[rid])
            if answer is None:
                continue
            original = records[rid]
            label = {"id": digest([manifest["batch_id"], rid]), "batch_id": manifest["batch_id"],
                "review_id": rid, "parser_version_at_export": manifest["parser_version"],
                "catalog_version_at_export": manifest["catalog_version"],
                "source": {"page": pages[original["page_id"]], "item": original["source"]}, **answer}
            if labels.get(label["id"]) != label:
                labels[label["id"]] = label
                changed += 1
        except (ValueError, KeyError) as error:
            errors.append(f"{rid}: {error}")
    seen_pages = set()
    for row in audits:
        pid = row["page_id"]
        if pid not in pages or pid in seen_pages or row.get("page_checked", "").lower() not in {"yes", "no"}:
            errors.append(f"{pid}: Unknown/duplicate page or Page checked must be yes/no")
            continue
        seen_pages.add(pid)
        if row.get("page_checked", "").lower() == "yes" or row.get("missing_items") or row.get("notes"):
            key = digest([manifest["batch_id"], pid])
            checks[key] = {"id": key, "batch_id": manifest["batch_id"], "source": pages[pid],
                "checked": row["page_checked"].lower() == "yes", "missing_items": row.get("missing_items", ""), "notes": row.get("notes", "")}
    if errors:
        raise ValueError("No labels saved. Fix these rows:\n" + "\n".join(errors))
    corpus["labels"] = list(labels.values())
    corpus["page_audits"] = list(checks.values())
    labels_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = labels_path.with_suffix(labels_path.suffix + ".tmp")
    write_json(temporary, corpus)
    temporary.replace(labels_path)
    return {"labels_saved_or_changed": changed, "labels_total": len(labels), "page_audits": len(checks), "path": str(labels_path.resolve())}


def evaluate_labels(labels_path):
    corpus = json.loads(Path(labels_path).read_text(encoding="utf8"))
    results, unresolved = [], 0
    for label in corpus["labels"]:
        if label["status"] == "unresolved":
            unresolved += 1
            continue
        source, expected = label["source"], label["expected"]
        parsed = extract_page_items(parse_page(source["page"]["page"], source["page"]["raw_text"]))
        matches = [p for p in parsed if p["title"].casefold().strip() == expected["product"].casefold().strip()]
        reasons = []
        if label["status"] == "not_an_offer":
            if matches or any(p["source_offset"] == source["item"]["source_offset"] for p in parsed):
                reasons.append("Parser still emits this false product entry")
        elif len(matches) != 1:
            reasons.append(f"Expected exactly one matching product, found {len(matches)}")
        else:
            prediction = matches[0]
            prices = prediction.get("prices")
            if prices is None:
                p = prediction.get("price")
                prices = [{"amount_ore": p["amount_ore"], "quantity": p["quantity"], "unit": unit(p["unit"])}] if p else []
            else:
                prices = [{"amount_ore": p["amount_ore"], "quantity": p["quantity"], "unit": unit(p["unit"])} for p in prices]
            order = lambda p: (p["quantity"], p["amount_ore"], p["unit"] or "")
            if sorted(prices, key=order) != sorted(expected["prices"], key=order):
                reasons.append(f"Price tiers differ: expected {expected['prices']}, got {prices}")
            for field in ["membership_required", "valid_from", "valid_to", "deposit_total_ore", "purchase_limit"]:
                if field in expected and prediction.get(field) != expected[field]:
                    reasons.append(f"{field}: expected {expected[field]!r}, got {prediction.get(field)!r}")
        results.append({"review_id": label["review_id"], "product": expected["product"],
                        "page": source["page"]["page"], "passed": not reasons, "reasons": reasons})
    return {"parser_version": PARSER_VERSION, "catalog_version": CATALOG_VERSION,
            "checked": len(results), "passed": sum(r["passed"] for r in results),
            "failed": sum(not r["passed"] for r in results), "unresolved": unresolved,
            "page_audits": len(corpus["page_audits"]),
            "pages_with_reported_missing_items": sum(bool(p["missing_items"]) for p in corpus["page_audits"]),
            "results": results}
