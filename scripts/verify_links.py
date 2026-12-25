"""Verify HTTP 200 status and detect soft-404 / sold markers across listing URLs."""

import argparse
import re
import sys
import tomllib
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0 Safari/537.36"
SOFT_DEAD_PATTERNS = (
    "no longer available",
    "vehicle has been sold",
    "this vehicle is sold",
    "page not found",
    "we couldn't find that vehicle",
    "listing has expired",
    "vehiclestatus=unavailable",
)


def is_soft_dead(body_text: str) -> bool:
    """Return True if HTML body contains known sold or not-found markers."""
    lowered = body_text.lower()
    return any(pat in lowered for pat in SOFT_DEAD_PATTERNS)


def check_url(url: str, timeout: float = 15.0) -> tuple[int, bool, str]:
    """Fetch URL with one transient retry and return (http_status, is_sold_or_dead, final_url)."""
    if not url or not url.startswith(("http://", "https://")):
        return 0, True, url
    for attempt in range(2):
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                status = int(resp.status)
                final_url = resp.geturl()
                body = resp.read(250_000).decode("utf-8", errors="replace")
                is_dead = status != 200 or is_soft_dead(body) or is_soft_dead(final_url)
                effective_status = 410 if (is_dead and status == 200) else status
                return effective_status, is_dead, final_url
        except urllib.error.HTTPError as exc:
            return int(exc.code), True, url
        except (urllib.error.URLError, TimeoutError, OSError, ValueError):
            if attempt == 0:
                continue
            return 0, True, url
    return 0, True, url


def _update_toml_statuses(toml_path: Path, updates: dict[str, tuple[int, bool]]) -> None:
    text = toml_path.read_text(encoding="utf-8")
    blocks = re.split(r"(?=\[\[listings\]\])", text)
    new_blocks: list[str] = []
    for block in blocks:
        id_match = re.search(r'^id\s*=\s*"([^"]+)"', block, re.MULTILINE)
        if id_match and id_match.group(1) in updates:
            status, sold = updates[id_match.group(1)]
            if re.search(r"^url_status\s*=", block, re.MULTILINE):
                block = re.sub(r"^url_status\s*=\s*\d+", f"url_status = {status}", block, flags=re.MULTILINE)
            else:
                block = block.rstrip() + f"\nurl_status = {status}\n"
            if re.search(r"^sold\s*=", block, re.MULTILINE):
                block = re.sub(r"^sold\s*=\s*(?:true|false)", f"sold = {'true' if sold else 'false'}", block, flags=re.MULTILINE)
            elif sold:
                block = block.rstrip() + "\nsold = true\n"
        new_blocks.append(block)
    toml_path.write_text("".join(new_blocks), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    """Verify every listing URL in a listings.toml file."""
    parser = argparse.ArgumentParser(description="Verify HTTP 200 and live availability for listings.toml.")
    parser.add_argument("listings_toml", type=Path, help="Path to data/<profile>/listings.toml")
    parser.add_argument("--update", action="store_true", help="Write verified url_status back into listings.toml")
    args = parser.parse_args(argv)

    with args.listings_toml.open("rb") as fh:
        listings: list[dict[str, Any]] = tomllib.load(fh).get("listings", [])

    updates: dict[str, tuple[int, bool]] = {}
    dead_count = 0
    for item in listings:
        lid = str(item.get("id", "unknown"))
        url = str(item.get("url", ""))
        status, is_dead, final_url = check_url(url)
        updates[lid] = (status, is_dead)
        tag = "DEAD/SOLD" if is_dead else "LIVE"
        if is_dead:
            dead_count += 1
        sys.stdout.write(f"[{tag}] {lid}: HTTP {status} -> {final_url}\n")

    if args.update:
        _update_toml_statuses(args.listings_toml, updates)
        sys.stdout.write(f"Updated {len(updates)} entries in {args.listings_toml}\n")

    return 1 if dead_count and not args.update else 0


if __name__ == "__main__":
    raise SystemExit(main())
