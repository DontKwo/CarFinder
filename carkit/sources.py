"""Build an auditable sources log from research/<profile>/*.json records."""

import json
from pathlib import Path
from typing import Any

FIELDS = ("id", "item", "value", "unit", "low", "high", "kind", "confidence", "source_name", "url", "retrieved")


def _cell(field: Any) -> str:
    text = "" if field is None else str(field)
    return text.replace("|", "/").replace("\n", " ")[:220]


def write_sources(research_dir: Path, out_path: Path) -> int:
    """Render all research JSON records into a Markdown evidence table."""
    lines = [
        "# Verified Research & Sources Log",
        "",
        "kind: `quote` = written dealer quote; `listing` = live vehicle listing; `published` = OEM/EPA/government data; `estimate` = derived.",
        "",
    ]
    count = 0
    if research_dir.exists():
        for path in sorted(research_dir.glob("*.json")):
            records = json.loads(path.read_text(encoding="utf-8"))
            lines.append(f"## {path.stem}")
            lines.append("")
            lines.append("| " + " | ".join(FIELDS) + " |")
            lines.append("|" + "---|" * len(FIELDS))
            for rec in records:
                lines.append("| " + " | ".join(_cell(rec.get(key)) for key in FIELDS) + " |")
                count += 1
            lines.append("")
    if count == 0:
        lines.append("No research JSON files found for this profile.")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines), encoding="utf-8")
    return count
