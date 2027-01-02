import json
import logging
import time
import unicodedata
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone
from functools import partial

from . import areas, hemkop, ica, jula, lidl, oob, oob_leaflet, rusta
from .parser import digest, parse_leaflet

STORES_URL = "https://www.willys.se/axfood/rest/store?online=false"
LEAFLET_URL = "https://reklamblad.willys.se/willys/{store_id}/"
STORE_URLS = {"willys": STORES_URL, "hemkop": hemkop.STORES_URL, "lidl": lidl.STORES_URL, "ica": ica.STORES_URL,
              "rusta": rusta.STORES_URL, "oob": oob.STORES_URL, "jula": jula.STORES_URL}
log = logging.getLogger(__name__)


def utcnow():
    return datetime.now(timezone.utc).isoformat()


def normalize(text):
    return unicodedata.normalize("NFC", text).strip().casefold()


def discover(raw, city, *, retailer="willys", skipped=None):
    if not isinstance(raw, list):
        raise ValueError("Store endpoint must return an array")
    area = areas.area(city)
    stores = []
    seen = set()
    for item in raw:
        address = item.get("address") or {}
        town = address.get("town") or ""
        formatted = address.get("formattedAddress") or item.get("formattedAddress")
        postal = areas.postal_code(address.get("postalCode"), formatted)
        if not area.matches(town, postal):
            continue
        sid = str(item["storeId"])
        if not sid.isdigit() or not town or not formatted:
            areas.reject(skipped, f"{retailer}:{sid}", f"Unexpected {retailer} store ID or address for {sid!r}")
            continue
        if sid in seen:
            continue
        seen.add(sid)
        stores.append({"id": f"{retailer}:{sid}", "retailer": retailer, "store_id": sid,
                       "name": item["name"], "formatted_address": formatted, "city": town,
                       "municipality": areas.municipality(town, postal),
                       "source_url": STORE_URLS[retailer], "raw": item, "last_seen": utcnow()})
    if not stores:
        raise ValueError(f"No stores matched {city!s}; check city or upstream schema")
    return stores


def fetch(url, *, headers=None):
    request_headers = {"User-Agent": "GroceryLeafletCollector/0.1", "Accept": "application/json,text/html"}
    request_headers.update(headers or {})
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers=request_headers)
            with urllib.request.urlopen(req, timeout=30) as response:
                data = response.read(10_000_001)
                if len(data) > 10_000_000:
                    raise ValueError("Response exceeded 10 MB limit")
                return data.decode("utf-8-sig")
        except (urllib.error.URLError, TimeoutError) as error:
            if isinstance(error, urllib.error.HTTPError) and error.code != 429 and error.code < 500:
                raise
            if attempt == 2:
                raise
            time.sleep(2 ** attempt)


def ingest(repo, city, week=None, get=None, prices=None, *, retailer="willys"):
    """Collect one retailer, with optional image pricing for Willys and ÖoB."""
    stores_url = STORE_URLS[retailer]
    if get is None:
        get = partial(fetch, headers=oob.PAGE_HEADERS) if retailer == "oob" else fetch
    if retailer not in {"willys", "oob"}:
        prices = None
    willys_prices = prices if retailer == "willys" else None
    if not repo.acquire(time.time()):
        raise RuntimeError("Another fetch is running (lease expires after one hour)")
    run = {"id": str(uuid.uuid4()), "retailer": retailer, "city": str(city), "week": week,
           "started_at": utcnow(), "status": "running", "stores": [], "errors": []}
    area = areas.area(city)
    skipped = []
    try:
        repo.save_run(run)
        if prices:
            prices.begin()
        if retailer == "lidl":
            stores = lidl.discover(get, area, skipped)
            campaign_pages = lidl.campaigns(get)
        elif retailer == "ica":
            stores = ica.discover(get, area, skipped)
        elif retailer == "jula":
            stores = jula.discover(get, area, skipped)
            campaign_pages = jula.collect(get)
        elif retailer == "rusta":
            stores = rusta.discover(get, area, skipped)
            shared_campaign = rusta.collect(get)
        elif retailer == "oob":
            stores = oob.discover(get, area, skipped)
            shared_campaign = oob.collect(get)
            if prices:
                publication, image_summary, results = oob_leaflet.read_leaflet(get(oob.LEAFLET_URL), prices)
                run["image_prices"] = image_summary
                if image_summary["status"] != "complete":
                    raise ValueError(f"Incomplete ÖoB leaflet extraction ({image_summary['pages_extracted']}/"
                                     f"{image_summary['pages']} pages)")
                shared_campaign = oob_leaflet.merge(shared_campaign, publication, results)
        else:
            stores = discover(json.loads(get(stores_url)), area, retailer=retailer, skipped=skipped)
        if skipped:
            run["skipped_stores"] = skipped
            for entry in skipped:
                log.warning("Skipped %s directory entry %s: %s", retailer, entry["store"], entry["error"])
        for store in stores:
            try:
                repo.save_store(store)
                if retailer == "hemkop":
                    doc = hemkop.collect(store, get)
                elif retailer == "lidl":
                    doc = lidl.collect(store, campaign_pages)
                elif retailer == "ica":
                    doc = ica.collect(store, get)
                elif retailer == "jula":
                    doc = jula.for_store(store, campaign_pages)
                elif retailer in {"rusta", "oob"}:
                    doc = dict(shared_campaign)
                else:
                    url = LEAFLET_URL.format(store_id=store["store_id"])
                    html = get(url)
                    doc = parse_leaflet(html)
                    doc.update(source_url=url, raw_html=html)
                doc.update({"id": digest([store["id"], doc["source_hash"], doc["parser_version"]]),
                            "store_id": store["id"], "retailer": retailer, "city": store["city"],
                            "fetched_at": utcnow()})
                if doc.get("source_type") == "campaigns":
                    identified_offers = []
                    for offer in doc["offers"]:
                        key = [offer["code"], offer["main_product_code"]] if retailer == "hemkop" else [digest(offer)]
                        identified_offers.append({**offer, "id": digest([doc["id"], *key])})
                    doc["offers"] = identified_offers
                    counts = {"offers": len(doc["offers"])}
                else:
                    for page in doc["pages"]:
                        for offer in page["offers"]:
                            offer["id"] = digest([doc["id"], page["number"], offer["ordinal"]])
                    counts = {"pages": len(doc["pages"]), "offers": sum(len(p["offers"]) for p in doc["pages"])}
                created = repo.save_snapshot(doc, utcnow(), willys_prices.marker() if willys_prices else None)
                run["stores"].append({"store_id": store["id"], "snapshot_id": doc["id"], "created": created,
                                      **counts})
                log.info("Fetched %s: %s", store["name"], run["stores"][-1])
                image = willys_prices.process(doc, doc["raw_html"]) if willys_prices else None
                if image:
                    run["stores"][-1]["image_prices"] = {k: v for k, v in image.items() if k != "retryable"}
                    if image["retryable"]:
                        run["errors"].append({"store_id": store["id"], "error": "Image price extraction incomplete; will retry"})
            except Exception as error:
                log.exception("Store fetch failed: %s", store["id"])
                run["errors"].append({"store_id": store["id"], "error": str(error)})
        run["status"] = "success" if not run["errors"] else ("partial" if run["stores"] else "failed")
    except Exception as error:
        log.exception("Discovery failed")
        run["status"] = "failed"
        message = str(error)
        if (retailer == "jula" and isinstance(error, urllib.error.HTTPError) and error.code == 403
                and error.headers is not None and error.headers.get("Cf-Mitigated") == "challenge"):
            message = "Jula challenged the HTTP request. Fetch with --jula-source using the public browser pages."
        run["errors"].append({"error": message})
    finally:
        run["finished_at"] = utcnow()
        try:
            repo.save_run(run)
        finally:
            repo.release()
    return run
