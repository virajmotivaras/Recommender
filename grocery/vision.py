"""Shared leaflet-image prompt, schema, validation and OpenAI Responses client."""
import base64
import json
import os
import urllib.error
import urllib.request
from pathlib import Path


PRICE_PROPERTIES = {
    "amount_ore": {"type": ["integer", "null"], "minimum": 1},
    "quantity": {"type": ["integer", "null"], "minimum": 1},
    "unit": {"enum": ["kg", "st", "förp", None]},
    "membership_required": {"type": ["boolean", "null"]},
    "deposit_additional": {"type": ["boolean", "null"]},
}


def object_schema(properties):
    return {"type": "object", "properties": properties, "required": list(properties),
            "additionalProperties": False}


def offer_schema(price_properties):
    return object_schema({
        "title": {"type": "string"},
        **price_properties,
        "alternatives": {"type": "array", "items": object_schema(price_properties)},
        "uncertainty": {"type": "string"},
    })


OLLAMA_OFFER = offer_schema(PRICE_PROPERTIES)
SCHEMA = object_schema({"offers": {"type": "array", "items": OLLAMA_OFFER}})
OPENAI_SCHEMA = object_schema({"offers": {"type": "array", "items": offer_schema({
    **PRICE_PROPERTIES, "unit": {"type": ["string", "null"], **PRICE_PROPERTIES["unit"]},
})}})
OPENAI_DETAIL = "high"
OPENAI_OPTIONS = {"store": False, "service_tier": "default", "max_output_tokens": 4096,
                  "reasoning": {"effort": "low"}}
DEFAULT_OPENAI_MODEL = "gpt-6.1-terra"
USAGE_FIELDS = ("input_tokens", "cached_input_tokens", "output_tokens")

PROMPT = """Read this single Swedish Willys leaflet page. Extract EVERY advertised
offer from the IMAGE ONLY. title MUST use the printed product heading and brand
from the caption below the product, NOT the text on its packaging. Keep Swedish
spelling. A price shared by several brands/variants is ONE offer, not separate
offers. Ignore slogans and country labels.
amount_ore is the displayed total sale price in integer Swedish ore:
49:90 => 4990; 2 FOR 24:- => amount_ore 2400, quantity 2.
Read large crowns and smaller raised ore digits together. quantity is 1 unless
the price label explicitly says N FOR. A 6-pack sold for 99 is quantity 1, not 6.
NEVER output Jamforpris (comparison), SPARA (savings), or Lagsta 30-dgrspris
(historical) numbers ANYWHERE, including alternatives. NEVER compute a price.
unit must copy the PRICE LABEL: 'Per forp' means the JSON enum forp (package),
NOT st; 'Per kg' means kg; 'Per st' means st. Use null for multi-buy or unclear.
membership_required is true ONLY when WillysPlus applies to that price.
deposit_additional is true if +pant appears by the price OR in its caption.
Use false when absent and null only if genuinely unreadable.
alternatives MUST be [] unless a SECOND ACTUAL SALE PRICE is printed for the
same product (e.g. single price and '3 FOR'). Historical prices, comparison
prices, savings, and calculated single-item amounts are NEVER alternatives.
If a price cannot be read, use null and explain in uncertainty. Otherwise leave
uncertainty empty. Return only the specified JSON object."""


def fetch(url, payload=None, *, api_key=None):
    headers = {"User-Agent": "GroceryLeafletCollector/0.1"}
    if payload is not None:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(
        url, data=json.dumps(payload).encode() if payload is not None else None,
        headers=headers)
    if api_key is not None:
        request.add_unredirected_header("Authorization", f"Bearer {api_key}")
    with urllib.request.urlopen(request, timeout=600 if payload else 30) as response:
        data = response.read(20_000_001)
        if len(data) > 20_000_000:
            raise ValueError("Response exceeds 20 MB")
        return data, response.headers.get_content_type()


def setting(name, default=None, dotenv=Path(".env")):
    """Process environment first, then the local ignored .env file."""
    value = os.environ.get(name, "").strip()
    if not value and dotenv.is_file():
        for line in dotenv.read_text(encoding="utf-8-sig").splitlines():
            key, separator, raw = line.partition("=")
            if separator and key.strip() == name:
                value = raw.strip()
                if len(value) > 1 and value[0] == value[-1] and value[0] in "\"'":
                    value = value[1:-1]
                break
    return value or default


def load_openai_key(dotenv=Path(".env")):
    key = setting("OPENAI_API_KEY", "", dotenv)
    if not key or any(not 33 <= ord(c) <= 126 for c in key):
        raise ValueError("Set a valid OPENAI_API_KEY in the process environment or local .env")
    return key


def request_openai(model, image_bytes, *, prompt=PROMPT, schema=OPENAI_SCHEMA):
    payload = {
        **OPENAI_OPTIONS,
        "model": model,
        "input": [{"role": "user", "content": [
            {"type": "input_text", "text": prompt},
            {"type": "input_image", "detail": OPENAI_DETAIL,
             "image_url": "data:image/jpeg;base64," + base64.b64encode(image_bytes).decode()},
        ]}],
        "text": {"format": {"type": "json_schema", "name": "leaflet_offers",
                            "strict": True, "schema": schema}},
    }
    try:
        body, _ = fetch("https://api.openai.com/v1/responses", payload, api_key=load_openai_key())
    except urllib.error.HTTPError as error:
        error.close()
        raise RuntimeError(f"OpenAI Responses API returned HTTP {error.code}") from None
    return json.loads(body)


def read_openai_response(response):
    if response.get("status") != "completed":
        raise ValueError("OpenAI response did not complete")
    parts = [part for item in response["output"] if item["type"] == "message"
             for part in item["content"]]
    if any(part["type"] == "refusal" for part in parts):
        raise ValueError("OpenAI refused to extract this page")
    text = "".join(part["text"] for part in parts if part["type"] == "output_text")
    if not text:
        raise ValueError("OpenAI response did not contain structured output")
    usage = response["usage"]
    return json.loads(text), {
        "input_tokens": usage["input_tokens"],
        "cached_input_tokens": usage["input_tokens_details"]["cached_tokens"],
        "output_tokens": usage["output_tokens"],
    }


def validate_output(document):
    if not isinstance(document, dict) or set(document) != {"offers"}:
        raise ValueError("Model output must contain only offers")
    if not isinstance(document["offers"], list):
        raise ValueError("Model offers must be an array")
    for offer in document["offers"]:
        if not isinstance(offer, dict) or set(offer) != set(OLLAMA_OFFER["properties"]):
            raise ValueError("Invalid offer fields")
        if not isinstance(offer["title"], str) or not offer["title"].strip():
            raise ValueError("Offer title must be nonempty")
        if not isinstance(offer["uncertainty"], str) or not isinstance(offer["alternatives"], list):
            raise ValueError("Invalid uncertainty or alternatives")
        for alternative in offer["alternatives"]:
            if not isinstance(alternative, dict) or set(alternative) != set(PRICE_PROPERTIES):
                raise ValueError("Invalid alternative price fields")
        for price in [offer, *offer["alternatives"]]:
            if not isinstance(price, dict) or not set(PRICE_PROPERTIES).issubset(price):
                raise ValueError("Missing price fields")
            for key in ("amount_ore", "quantity"):
                if price[key] is not None and (type(price[key]) is not int or price[key] <= 0):
                    raise ValueError(f"{key} must be a positive integer or null")
            if price["unit"] not in ("kg", "st", "förp", None):
                raise ValueError("Invalid unit")
            for key in ("membership_required", "deposit_additional"):
                if price[key] is not None and type(price[key]) is not bool:
                    raise ValueError(f"{key} must be a boolean or null")
