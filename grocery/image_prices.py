"""Image-only leaflet prices: keep page images at fetch time, extract once per unique image."""
import hashlib
import logging
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from . import vision
from .catalog import page_key
from .parser import digest, extract_settings

log = logging.getLogger(__name__)
MAX_ATTEMPTS = 3
RESERVED_INPUT_TOKENS = 5000


class ImagePricer:
    def __init__(self, repo, model=vision.DEFAULT_OPENAI_MODEL, weekly_budget_usd=3.0,
                 input_usd_per_million=1.0, output_usd_per_million=5.0, image_root=None,
                 get=vision.fetch, request=vision.request_openai, zone="Europe/Stockholm",
                 run_seconds=2400, clock=None):
        self.repo, self.model, self.budget = repo, model, float(weekly_budget_usd)
        self.rates = (float(input_usd_per_million) / 1e6, float(output_usd_per_million) / 1e6)
        self.image_root = Path(image_root or Path(repo.path).parent / "leaflet-images")
        self.get, self.request, self.zone = get, request, ZoneInfo(zone)
        self.run_seconds, self.deadline = run_seconds, None
        self.clock = clock or (lambda: datetime.now(self.zone))
        self.config_id = digest(["openai", model, vision.PROMPT, vision.OPENAI_SCHEMA,
                                 vision.OPENAI_DETAIL, vision.OPENAI_OPTIONS])
        # Worst-case cost of one more request, so the weekly cap is never exceeded.
        self.reserve = RESERVED_INPUT_TOKENS * self.rates[0] + vision.OPENAI_OPTIONS["max_output_tokens"] * self.rates[1]

    def begin(self):
        self.deadline = time.monotonic() + self.run_seconds
        self.attempted = set()

    def marker(self):
        return {"provider": "openai", "model": self.model, "config_id": self.config_id,
                "status": "pending", "pages": []}

    def page_key(self, image_sha256, config_id=None):
        return page_key(image_sha256, config_id or self.config_id)

    def cost(self, usage):
        return usage["input_tokens"] * self.rates[0] + usage["output_tokens"] * self.rates[1]

    def download(self, doc, settings, saved):
        directory = self.image_root / doc["source_hash"]
        directory.mkdir(parents=True, exist_ok=True)
        errors = []
        for page in doc["pages"]:
            number = page["number"]
            path = directory / f"page-{number:02}.jpg"
            try:
                if not (path.is_file() and path.read_bytes()[:2] == b"\xff\xd8"):
                    url = f"{settings['aws']['url']}Pages/{number}/Zoom.jpg?{settings['aws']['policy']}"
                    data, mime = self.get(url)
                    if mime != "image/jpeg" or not data.startswith(b"\xff\xd8"):
                        raise ValueError(f"expected JPEG, received {mime}")
                    temporary = path.with_suffix(".part")
                    temporary.write_bytes(data)
                    temporary.replace(path)
                saved[number] = {"page": number, "image": f"{doc['source_hash']}/{path.name}",
                                 "image_sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
            except Exception as error:
                # Never include the URL: it carries the signed access policy.
                errors.append(f"page {number} image download failed: {type(error).__name__}")
        return errors

    def process(self, doc, html):
        """Continue extraction for an image-priced snapshot; returns None for text-priced ones."""
        record = self.repo.image_extraction(doc["id"])
        if record is None:
            return None

        def checkpoint(state):
            self.repo.save_image_extraction(doc["id"], state)

        settings = extract_settings(html) if len(record["pages"]) < len(doc["pages"]) else None
        summary, _ = self.extract_pages(doc, settings, record, request=self.request,
                                        validate=vision.validate_output, checkpoint=checkpoint)
        return summary

    def extract_pages(self, doc, settings, record, *, request, validate, checkpoint=None):
        """Read all pages using the shared image cache, retry limits and weekly budget."""
        if self.deadline is None:
            self.begin()
        saved = {p["page"]: p for p in record["pages"]}
        errors = []
        if len(saved) < len(doc["pages"]):
            errors += self.download(doc, settings, saved)
            record["pages"] = [saved[n] for n in sorted(saved)]
            if checkpoint:
                checkpoint(record)
        week = "{0}-W{1:02}".format(*self.clock().isocalendar())
        retryable = len(saved) < len(doc["pages"])
        stopped = None
        for info in record["pages"]:
            key = self.page_key(info["image_sha256"], record["config_id"])
            result = self.repo.page_extraction(key) or {"status": "failed", "attempts": 0, "errors": []}
            if result["status"] == "complete" or result["attempts"] >= MAX_ATTEMPTS:
                continue
            if time.monotonic() > self.deadline:
                stopped, retryable = "time limit reached; continuing on retry", True
                break
            if self.repo.ai_spend(week) + self.reserve > self.budget:
                stopped = f"weekly OpenAI budget of ${self.budget:.2f} reached"
                break
            if key in self.attempted:  # stores sharing an image get one attempt per run
                retryable = True
                continue
            self.attempted.add(key)
            image = (self.image_root / info["image"]).read_bytes()
            if hashlib.sha256(image).hexdigest() != info["image_sha256"]:
                raise ValueError(f"Saved image for page {info['page']} changed on disk")
            response, cost = None, 0.0
            try:
                response = request(record["model"], image)
                extracted, usage = vision.read_openai_response(response)
                cost = self.cost(usage)
                validate(extracted)
                result = {"status": "complete", "offers": extracted["offers"], "usage": usage,
                          "cost_usd": cost, "model": response.get("model", record["model"]),
                          "config_id": record["config_id"], "extracted_at": self.clock().isoformat()}
                log.info("Extracted %s page %s: %s offers, $%.4f", doc["store_id"], info["page"],
                         len(extracted["offers"]), cost)
            except Exception as error:
                if response and isinstance(response.get("usage"), dict):
                    try:
                        cost = self.cost(response["usage"])
                    except (KeyError, TypeError):
                        cost = self.reserve
                result = {**result, "attempts": result["attempts"] + 1,
                          "errors": [*result["errors"], f"{type(error).__name__}: {error}"][-MAX_ATTEMPTS:]}
                log.warning("Image extraction failed for %s page %s (attempt %s): %s", doc["store_id"],
                            info["page"], result["attempts"], result["errors"][-1])
                retryable = retryable or result["attempts"] < MAX_ATTEMPTS
            self.repo.save_page_extraction(key, result, (week, cost, self.clock().isoformat()) if cost else None)
        results = [self.repo.page_extraction(self.page_key(p["image_sha256"], record["config_id"]))
                   for p in record["pages"]]
        extracted = sum(bool(r and r["status"] == "complete") for r in results)
        record["status"] = "complete" if extracted == len(doc["pages"]) else "incomplete"
        if stopped:
            errors.append(stopped)
        record["errors"] = errors
        if checkpoint:
            checkpoint(record)
        summary = {"status": record["status"], "pages": len(doc["pages"]), "pages_extracted": extracted,
                   "retryable": retryable and record["status"] != "complete",
                   "week_spend_usd": round(self.repo.ai_spend(week), 6), "errors": errors}
        return summary, dict(zip((p["page"] for p in record["pages"]), results))


def from_settings(repo, setting=vision.setting):
    """Return a pricer only when PRICE_EXTRACTION=openai is configured."""
    mode = (setting("PRICE_EXTRACTION", "text") or "text").lower()
    if mode == "text":
        return None
    if mode != "openai":
        raise ValueError("PRICE_EXTRACTION must be 'text' or 'openai'")
    vision.load_openai_key()
    return ImagePricer(repo, model=setting("OPENAI_MODEL", vision.DEFAULT_OPENAI_MODEL),
                       weekly_budget_usd=setting("OPENAI_WEEKLY_BUDGET_USD", "3"),
                       input_usd_per_million=setting("OPENAI_INPUT_USD_PER_MTOK", "1.00"),
                       output_usd_per_million=setting("OPENAI_OUTPUT_USD_PER_MTOK", "5.00"),
                       zone=setting("SCHEDULE_TIMEZONE", "Europe/Stockholm"))
