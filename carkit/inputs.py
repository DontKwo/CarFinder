"""Load buyer profile TOML configs and resolve {v, lo, hi} uncertainty ranges."""

import copy
import tomllib
from pathlib import Path
from typing import Any

CASES = ("lo", "v", "hi")


def load_toml(path: Path) -> dict[str, Any]:
    """Load a TOML file into a Python dictionary."""
    with path.open("rb") as fh:
        return tomllib.load(fh)


def resolve(node: Any, case: str) -> Any:
    """Replace every {v, lo, hi} uncertainty table with the scalar for `case`."""
    if isinstance(node, dict):
        if "v" in node and set(node) <= {"v", "lo", "hi"}:
            return float(node.get(case, node["v"]))
        return {key: resolve(child, case) for key, child in node.items()}
    if isinstance(node, list):
        return [resolve(child, case) for child in node]
    return node


def find_research_dir(data_folder: Path) -> Path:
    """Resolve the sibling research/<profile_name> directory for a data folder."""
    profile_name = data_folder.name
    repo_root = data_folder.parent.parent
    candidate = repo_root / "research" / profile_name
    if candidate.exists():
        return candidate
    return data_folder / "research"


def load_profile(folder: Path) -> dict[str, Any]:
    """Load preferences, market rules, trims, listings, optional quotes, and search log."""
    quotes_path = folder / "quotes.toml"
    quotes = load_toml(quotes_path).get("quotes", []) if quotes_path.exists() else []
    search_log_path = folder / "search_log.toml"
    search_log = load_toml(search_log_path) if search_log_path.exists() else {}
    return {
        "preferences": load_toml(folder / "preferences.toml"),
        "market": load_toml(folder / "market.toml"),
        "trims": load_toml(folder / "trims.toml").get("trims", []),
        "listings": load_toml(folder / "listings.toml").get("listings", []),
        "quotes": quotes,
        "search_log": search_log,
        "folder": str(folder),
        "profile_name": folder.name,
        "research_dir": str(find_research_dir(folder)),
    }


def resolved_inputs(raw: dict[str, Any], case: str = "v") -> dict[str, Any]:
    """Return a deep copy of profile inputs with uncertainty ranges resolved."""
    inp = copy.deepcopy(raw)
    for section in ("preferences", "market", "trims", "listings", "quotes", "search_log"):
        inp[section] = resolve(inp.get(section, {}), case)
    inp["case"] = case
    return inp
