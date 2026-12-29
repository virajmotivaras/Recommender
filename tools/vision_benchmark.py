"""Image-only Ollama or OpenAI benchmark; never modifies the application database."""
import argparse
import base64
import hashlib
import json
import os
import re
import sqlite3
import time
import unicodedata
from contextlib import closing
from difflib import SequenceMatcher
from pathlib import Path

from grocery.parser import extract_settings
from grocery.vision import (  # noqa: F401 - re-exported for tests and callers
    DEFAULT_OPENAI_MODEL, OPENAI_DETAIL, OPENAI_OPTIONS, OPENAI_SCHEMA, PROMPT, SCHEMA,
    USAGE_FIELDS, fetch, load_openai_key, read_openai_response, request_openai,
    validate_output,
)


def title_similarity(left, right):
    def normalize(value):
        value = unicodedata.normalize("NFKD", value.casefold())
        return " ".join(re.findall(r"[a-z0-9]+", "".join(
            c for c in value if not unicodedata.combining(c))))
    left, right = normalize(left), normalize(right)
    a, b = set(left.split()), set(right.split())
    overlap = len(a & b) / max(len(a), len(b), 1)
    return max(overlap, SequenceMatcher(None, left, right).ratio())


def score_page(reference, offers):
    """Conservative title-only matching; prices never influence association."""
    pairs = sorted(((title_similarity(r.get("corrected_title", r["title"]), o["title"]), i, j)
                    for i, r in enumerate(reference) for j, o in enumerate(offers)), reverse=True)
    assigned, used = {}, set()
    for similarity, i, j in pairs:
        if similarity < 0.65 or i in assigned or j in used:
            continue
        assigned[i] = (j, similarity)
        used.add(j)
    results = []
    for i, expected in enumerate(reference):
        result = {"title": expected.get("corrected_title", expected["title"]),
                  "expected": expected["price"], "matched": False}
        if i in assigned:
            j, similarity = assigned[i]
            actual = offers[j]
            mismatches = [k for k, v in expected["price"].items()
                          if k != "alternatives" and actual[k] != v]
            expected_alternatives = expected["price"].get("alternatives", [])
            if expected_alternatives and not all(
                    any(all(a[k] == v for k, v in e.items()) for a in actual["alternatives"])
                    for e in expected_alternatives):
                mismatches.append("alternatives")
            result.update(matched=True, similarity=round(similarity, 3), actual=actual,
                          mismatches=mismatches,
                          amount_quantity_correct=all(actual[k] == expected["price"][k]
                                                      for k in ("amount_ore", "quantity")))
        results.append(result)
    return {"reference": results, "unscored_offers": [o for j, o in enumerate(offers) if j not in used]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=Path("data") / "grocery.db")
    parser.add_argument("--reference", type=Path,
                        default=Path("outputs") / "willys-weda-v52-catalog-review.json")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--provider", choices=["ollama", "openai"], default="ollama")
    parser.add_argument("--model")
    parser.add_argument("--pages", nargs="+", type=int)
    args = parser.parse_args()
    use_openai = args.provider == "openai"
    default_model = (os.environ.get("OPENAI_MODEL") or DEFAULT_OPENAI_MODEL
                     if use_openai else "qwen2.5vl:7b")
    model = args.model or default_model
    output = args.output or Path("outputs") / (
        "weda-vision-openai" if use_openai else "weda-vision-benchmark")
    cache_config = (["openai", model, PROMPT, OPENAI_SCHEMA, OPENAI_DETAIL, OPENAI_OPTIONS]
                    if use_openai else [model, PROMPT, SCHEMA])
    cache_key = json.dumps(cache_config, sort_keys=True).encode()
    reference = json.loads(args.reference.read_text(encoding="utf-8"))
    with closing(sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        row = db.execute("SELECT document FROM snapshots WHERE id=?",
                         (reference["snapshot_id"],)).fetchone()
    if row is None:
        raise ValueError("Reference snapshot is not in this database")
    snapshot = json.loads(row[0])
    if snapshot.get("source_type") == "campaigns":
        raise ValueError("The vision benchmark requires a leaflet snapshot")
    settings = extract_settings(snapshot["raw_html"])
    pages = args.pages if args.pages else settings["pages"]
    if len(set(pages)) != len(pages) or any(p not in settings["pages"] for p in pages):
        raise ValueError("Requested pages must be unique pages in the snapshot")
    images = Path("data") / "leaflet-images" / snapshot["source_hash"]
    images.mkdir(parents=True, exist_ok=True)
    output.mkdir(parents=True, exist_ok=True)
    report = {"snapshot_id": snapshot["id"], "provider": args.provider, "model": model,
              "reference_document": str(args.reference),
              "reference_source": reference["source"],
              "reference_note": "Only explicit AI image-review annotations are scored; "
                                "not human ground truth. Title matches are heuristic and "
                                "require inspection: unmatched does not necessarily mean "
                                "missing. Missing annotations do not imply false conditions. "
                                "Unscored offers are not automatically false positives.",
              "pages": {}}
    for page in pages:
        image = images / f"page-{page:02}.jpg"
        if not image.exists():
            url = f"{settings['aws']['url']}Pages/{page}/Zoom.jpg?{settings['aws']['policy']}"
            data, mime = fetch(url)
            if mime != "image/jpeg" or not data.startswith(b"\xff\xd8"):
                raise ValueError(f"Page {page}: expected JPEG, received {mime}")
            image.write_bytes(data)
        image_bytes = image.read_bytes()
        identity = hashlib.sha256(image_bytes + cache_key).hexdigest()
        saved = output / f"page-{page:02}-{identity[:12]}.json"
        cached = saved.exists()
        if cached:
            response = json.loads(saved.read_text(encoding="utf-8"))
        else:
            print(f"Page {page}: extracting with {model} ({args.provider})...", flush=True)
            started = time.monotonic()
            if use_openai:
                response = request_openai(model, image_bytes)
            else:
                body, _ = fetch("http://127.0.0.1:11434/api/chat", {
                    "model": model, "stream": False, "format": SCHEMA, "keep_alive": "10m",
                    "messages": [{"role": "user", "content": PROMPT,
                                  "images": [base64.b64encode(image_bytes).decode()]}],
                    "options": {"temperature": 0, "num_ctx": 8192, "num_predict": 6500}})
                response = json.loads(body)
            print(f"Page {page}: {time.monotonic() - started:.1f}s", flush=True)
        if use_openai:
            extracted, usage = read_openai_response(response)
            metrics = {"usage": usage, "response_model": response["model"]}
        else:
            if not response.get("done") or response.get("done_reason") == "length":
                raise ValueError(f"Page {page}: incomplete model response")
            extracted = json.loads(response["message"]["content"])
            metrics = {"duration_seconds": round(response["total_duration"] / 1e9, 2)}
        validate_output(extracted)
        if not cached:
            saved.write_text(json.dumps(response, ensure_ascii=False, indent=2), encoding="utf-8")
        expected = [r for r in reference["corrections"] + reference["add"] if r["page"] == page]
        report["pages"][str(page)] = {
            **score_page(expected, extracted["offers"]),
            **metrics,
            "offer_count": len(extracted["offers"]),
            "response": str(saved), "image": str(image),
        }
        cases = [r for p in report["pages"].values() for r in p["reference"]]
        report["summary"] = {
            "pages": len(report["pages"]), "reference_offers": len(cases),
            "title_matched": sum(r["matched"] for r in cases),
            "amount_quantity_correct": sum(r.get("amount_quantity_correct", False) for r in cases),
            "all_annotated_fields_correct": sum(
                r["matched"] and not r["mismatches"] for r in cases),
        }
        if use_openai:
            report["summary"]["usage"] = {
                k: sum(p["usage"][k] for p in report["pages"].values()) for k in USAGE_FIELDS
            }
        (output / "report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(report["summary"]), flush=True)


if __name__ == "__main__":
    main()
