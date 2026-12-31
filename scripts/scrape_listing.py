"""Scrape structured vehicle listing metadata (JSON-LD + HTML) from a URL or local HTML file."""

import argparse
import html
import importlib
import json
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0 Safari/537.36"
VIN_RE = re.compile(r"\b([A-HJ-NPR-Z0-9]{17})\b")
JSON_LD_RE = re.compile(r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', re.DOTALL | re.IGNORECASE)
TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.DOTALL | re.IGNORECASE)
PRICE_RE = re.compile(r"\$\s?([1-9][0-9]{1,2}(?:,[0-9]{3})+)")


def _fetch_html(target: str, timeout: float = 20.0) -> tuple[int, str, str]:
    path = Path(target)
    if path.exists():
        return 200, target, path.read_text(encoding="utf-8", errors="replace")

    try:
        scrapling_mod = importlib.import_module("scrapling.fetchers")
        fetcher = scrapling_mod.Fetcher(auto_match=False)
        resp = fetcher.get(target, timeout=timeout)
        return int(resp.status), str(getattr(resp, "url", target)), str(resp.html_content)
    except (ImportError, OSError, TimeoutError, urllib.error.URLError):
        req = urllib.request.Request(target, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return int(resp.status), resp.geturl(), raw


def _parse_int(raw_val: Any) -> int | None:
    try:
        return int(float(str(raw_val).replace(",", "")))
    except ValueError:
        return None


def _parse_float(raw_val: Any) -> float | None:
    try:
        return float(str(raw_val).replace(",", "").replace("$", ""))
    except ValueError:
        return None


def _flatten_json_ld(node: Any) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    if isinstance(node, list):
        for child in node:
            items.extend(_flatten_json_ld(child))
    elif isinstance(node, dict):
        items.append(node)
        if "@graph" in node and isinstance(node["@graph"], list):
            items.extend(_flatten_json_ld(node["@graph"]))
    return items


def extract_listing_fields(html_text: str, final_url: str, status: int) -> dict[str, Any]:
    """Parse JSON-LD Vehicle/Car/Product blocks and fallback HTML price/VIN patterns."""
    title_match = TITLE_RE.search(html_text)
    page_title = html.unescape(re.sub(r"\s+", " ", title_match.group(1))).strip() if title_match else ""

    vin = ""
    price_usd: float | None = None
    mileage: int | None = None
    dealer_name = ""
    vehicle_name = page_title

    for block in JSON_LD_RE.findall(html_text):
        try:
            parsed = json.loads(block.strip())
        except json.JSONDecodeError:
            continue
        for obj in _flatten_json_ld(parsed):
            raw_type = obj.get("@type", "")
            types = {str(item_type).lower() for item_type in (raw_type if isinstance(raw_type, list) else [raw_type])}
            if types & {"vehicle", "car", "product"}:
                vehicle_name = str(obj.get("name") or vehicle_name)
                vin = str(obj.get("vehicleIdentificationNumber") or obj.get("vin") or vin)
                mileage_obj = obj.get("mileageFromOdometer")
                if isinstance(mileage_obj, dict) and mileage_obj.get("value") is not None:
                    mileage = _parse_int(mileage_obj["value"]) or mileage
                offers = obj.get("offers")
                offer = offers[0] if isinstance(offers, list) and offers else offers
                if isinstance(offer, dict):
                    raw_price = offer.get("price") or offer.get("lowPrice")
                    if raw_price is not None:
                        parsed_price = _parse_float(raw_price)
                        if parsed_price is not None:
                            price_usd = parsed_price
                    seller = offer.get("seller")
                    if isinstance(seller, dict) and seller.get("name"):
                        dealer_name = str(seller["name"])

    if not vin:
        vin_match = VIN_RE.search(html_text)
        if vin_match:
            vin = vin_match.group(1)

    if price_usd is None:
        prices = [float(match_price.replace(",", "")) for match_price in PRICE_RE.findall(html_text) if 10000 <= float(match_price.replace(",", "")) <= 200000]
        if prices:
            price_usd = min(prices)

    lowered = html_text.lower()
    after_incentives = any(
        marker in lowered
        for marker in ("after incentives", "showpriceafterrebates = 'true'", "showconditionalrebates = 'true'")
    )

    return {
        "url": final_url,
        "http_status": status,
        "title": page_title,
        "vehicle_name": vehicle_name,
        "vin": vin,
        "price_usd": price_usd,
        "after_incentives_detected": after_incentives,
        "mileage": mileage,
        "dealer_name": dealer_name,
    }


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for scraping a listing URL or HTML dump."""
    parser = argparse.ArgumentParser(description="Extract structured vehicle fields from a listing URL or HTML file.")
    parser.add_argument("target", help="HTTP/HTTPS listing URL or local HTML file path")
    args = parser.parse_args(argv)
    try:
        status, final_url, body = _fetch_html(args.target)
    except (OSError, TimeoutError, urllib.error.URLError, ValueError) as exc:
        sys.stdout.write(json.dumps({"url": args.target, "http_status": 0, "error": str(exc)}, indent=2) + "\n")
        return 1
    data = extract_listing_fields(body, final_url, status)
    sys.stdout.write(json.dumps(data, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
