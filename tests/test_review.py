import csv
import json
import tempfile
import unittest
from pathlib import Path

from grocery.ingest import ingest, STORES_URL
from grocery.review import (FIELDS, INPUTS, export_review, import_review,
                            evaluate_labels, parse_answer, read_inputs, _records)
from grocery.storage import Repository

FIXTURES = Path(__file__).parent / "fixtures"


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.repo = Repository(self.root / "source.db")
        stores = (FIXTURES / "stores.json").read_text(encoding="utf8")
        leaflet = (FIXTURES / "leaflet.html").read_text(encoding="utf8")
        ingest(self.repo, "Södertälje", get=lambda url: stores if url == STORES_URL else leaflet)
        self.output = self.root / "pack"
        self.summary = export_review(self.repo, self.output)
        self.manifest_path = self.output / "review-manifest.json"
        self.manifest = json.loads(self.manifest_path.read_text(encoding="utf8"))
        self.csv_path = self.output / "price-review.csv"
        self.labels_path = self.root / "labels.json"

    def edit(self, product="HUSHÅLLSOST ARLA", **values):
        with self.csv_path.open(encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))
        target = next(r for r in rows if r["Product from parser"] == product)
        target.update(values)
        with self.csv_path.open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=[label for _, label in FIELDS])
            writer.writeheader()
            writer.writerows(rows)
        return target

    def verify_cheese(self, **changes):
        values = {"Review status": "verified", "Correct total SEK": "69,90", "Correct qty": "1",
                  "Correct unit": "kg", "Printed price text": "69:90 per kg"}
        values.update(changes)
        self.edit(**values)
        return import_review(self.csv_path, self.manifest_path, self.labels_path)

    def test_pack_counts_sources_and_no_overwrite(self):
        self.assertEqual(self.summary["items"], 125)
        self.assertEqual(self.summary["missing_prices"], 68)
        self.assertEqual(self.summary["pages"], 13)
        self.assertIn("snapshot", (self.output / "price-review.html").read_text(encoding="utf8"))
        self.assertEqual(len(self.manifest["records"][0]["source"]["stores"]), 3)
        self.assertIsNone(self.manifest["records"][0]["source"]["price"])
        with self.assertRaisesRegex(ValueError, "already exists"):
            export_review(self.repo, self.output)

    def test_reference_passes_then_detects_regression_and_conditions(self):
        self.verify_cheese()
        report = evaluate_labels(self.labels_path)
        self.assertEqual((report["checked"], report["passed"], report["failed"]), (1, 1, 0))
        corpus = json.loads(self.labels_path.read_text(encoding="utf8"))
        original_text = corpus["labels"][0]["source"]["page"]["raw_text"]
        self.verify_cheese(**{"Correct total SEK": "70.00", "WillysPlus required": "yes"})
        report = evaluate_labels(self.labels_path)
        self.assertEqual(report["failed"], 1)
        self.assertTrue(any("membership" in s for s in report["results"][0]["reasons"]))
        self.assertTrue(any("Price tiers" in s for s in report["results"][0]["reasons"]))
        self.assertEqual(json.loads(self.labels_path.read_text(encoding="utf8"))["labels"][0]["source"]["page"]["raw_text"], original_text)

    def test_idempotency_pending_preservation_and_source_unchanged(self):
        before = self.repo.documents("snapshots")
        self.assertEqual(self.verify_cheese()["labels_saved_or_changed"], 1)
        self.assertEqual(self.verify_cheese()["labels_saved_or_changed"], 0)
        self.edit(**{label: "" for key, label in FIELDS if key in INPUTS})
        self.edit(**{"Review status": "pending"})
        import_review(self.csv_path, self.manifest_path, self.labels_path)
        self.assertEqual(len(json.loads(self.labels_path.read_text(encoding="utf8"))["labels"]), 1)
        self.assertEqual(before, self.repo.documents("snapshots"))

    def test_invalid_row_is_atomic(self):
        self.verify_cheese()
        before = self.labels_path.read_bytes()
        for fields in [
            {"Correct qty": "0"}, {"Correct qty": "1.5"}, {"Correct total SEK": "NaN"},
            {"Correct total SEK": "69.901"}, {"Correct unit": "unknown"},
            {"Printed price text": ""}, {"Valid from": "2026-11-25", "Valid to": "2026-11-22"},
            {"Review status": "pending", "Correct total SEK": "69.90"},
        ]:
            with self.subTest(fields=fields):
                # Reset to a valid pending-free row, then apply only this case.
                self.edit(**{label: "" for key, label in FIELDS if key in INPUTS})
                self.edit(**{"Review status": "verified", "Correct total SEK": "69.90", "Correct qty": "1", "Correct unit": "kg", "Printed price text": "69:90", **fields})
                with self.assertRaisesRegex(ValueError, "No labels saved"):
                    import_review(self.csv_path, self.manifest_path, self.labels_path)
                self.assertEqual(self.labels_path.read_bytes(), before)

    def test_multibuy_zero_deposit_and_unresolved(self):
        original = next(r for r in self.manifest["records"] if r["source"]["title"] == "HUSHÅLLSOST ARLA")
        row = {"review_status": "verified", "correct_total_sek": "45", "correct_quantity": "3",
               "correct_unit": "pack", "extra_tiers": "1:17.90", "printed_price": "3 för 45",
               "deposit_total_sek": "0", "membership": "no"}
        answer = parse_answer(row, original)
        self.assertEqual(answer["expected"]["prices"][1]["quantity"], 1)
        self.assertEqual(answer["expected"]["prices"][1]["amount_ore"], 1790)
        self.assertEqual(answer["expected"]["deposit_total_ore"], 0)
        self.assertFalse(answer["expected"]["membership_required"])
        self.edit(**{"Review status": "unresolved", "Your notes": "Price below two product images"})
        import_review(self.csv_path, self.manifest_path, self.labels_path)
        result = evaluate_labels(self.labels_path)
        self.assertEqual((result["checked"], result["unresolved"]), (0, 1))

    def test_reject_tampered_manifest_and_unknown_ids(self):
        self.edit(**{"Review ID": "wrong", "Review status": "unresolved"})
        with self.assertRaisesRegex(ValueError, "Unknown or duplicate"):
            import_review(self.csv_path, self.manifest_path, self.labels_path)
        self.manifest["pages"][0]["raw_text"] = "changed"
        self.manifest_path.write_text(json.dumps(self.manifest), encoding="utf8")
        with self.assertRaisesRegex(ValueError, "Manifest was modified"):
            import_review(self.csv_path, self.manifest_path, self.labels_path)

    def test_excel_date_and_formula_handling(self):
        from datetime import datetime
        header = {i: {"value": label, "formula": False} for i, (_, label) in enumerate(FIELDS)}
        row = {i: {"value": "", "formula": False} for i in range(len(FIELDS))}
        row[0]["value"] = "test-id"
        index = next(i for i, (key, _) in enumerate(FIELDS) if key == "valid_from")
        row[index]["value"] = "46342"
        parsed = _records([header, row], FIELDS, "review_id", datetime(1899, 12, 30))
        self.assertRegex(parsed[0]["valid_from"], r"^\d{4}-\d{2}-\d{2}$")
        row[index]["formula"] = True
        with self.assertRaisesRegex(ValueError, "not formulas"):
            _records([header, row], FIELDS, "review_id", datetime(1899, 12, 30))

    def test_page_without_products_is_in_audit(self):
        doc = self.repo.documents("snapshots", 1)[0]
        doc["id"] += "-audit-test"
        doc["pages"].append({"number": 14, "raw_text": "An unrecognized page layout.",
            "price_candidates": [], "declared_validity_ranges": [], "offers": []})
        self.repo.save_snapshot(doc, "2099-01-01T00:00:00+00:00")
        summary = export_review(self.repo, self.root / "second-pack")
        self.assertEqual(summary["pages"], 14)

    def test_page_audit_and_false_product_evaluation(self):
        audit_path = self.output / "page-audit.csv"
        with audit_path.open(encoding="utf-8-sig", newline="") as f:
            audit_rows = list(csv.DictReader(f))
        audit_rows[0].update({"Page checked": "yes", "Missing products and prices": "Product absent; 2 for 25 SEK", "Your notes": "Right column"})
        with audit_path.open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(audit_rows[0]))
            writer.writeheader()
            writer.writerows(audit_rows)
        import_review(audit_path, self.manifest_path, self.labels_path)
        result = evaluate_labels(self.labels_path)
        self.assertEqual(result["pages_with_reported_missing_items"], 1)
        self.edit(**{"Review status": "not_an_offer", "Correct product name": "Renaming must not hide a false positive"})
        import_review(self.csv_path, self.manifest_path, self.labels_path)
        result = evaluate_labels(self.labels_path)
        self.assertEqual(result["failed"], 1)
        self.assertIn("false product", result["results"][0]["reasons"][0])


if __name__ == "__main__":
    unittest.main()
