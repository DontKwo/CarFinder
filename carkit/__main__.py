"""CLI entry point for carkit: python -m carkit data/<profile>."""

import argparse
import sys
from pathlib import Path

from carkit.inputs import load_profile, resolved_inputs
from carkit.model import score_listings
from carkit.report import write_outreach_drafts, write_report
from carkit.sensitivity import run_sensitivity
from carkit.sources import write_sources


def main(argv: list[str] | None = None) -> int:
    """Run car evaluation, sensitivity checks, sources audit, and draft generation."""
    parser = argparse.ArgumentParser(description="Analyze car listings, OTD costs, TCO, and deals.")
    parser.add_argument("profile_dir", type=Path, help="Path to data/<profile> folder")
    parser.add_argument("--no-sensitivity", action="store_true", help="Skip sensitivity sweeps")
    parser.add_argument("--require-verified", action="store_true", help="Prune listings whose url_status != 200")
    parser.add_argument("--draft-emails", action="store_true", help="Generate dealer quote email drafts")
    parser.add_argument("--top", type=int, default=5, help="Number of top listings to draft emails for")
    parser.add_argument("--all-drafts", action="store_true", help="Generate email drafts for all kept listings")
    parser.add_argument(
        "--conquest",
        action="store_true",
        help="Include leading higher-priced competing brands framed with competitive benchmark anchors",
    )
    parser.add_argument("--out", type=Path, default=None, help="Output directory (defaults to out/<profile>)")
    args = parser.parse_args(argv)

    raw = load_profile(args.profile_dir)
    inp = resolved_inputs(raw, "v")
    results = score_listings(inp, require_verified_urls=args.require_verified)
    sens = [] if args.no_sensitivity else run_sensitivity(raw, require_verified_urls=args.require_verified)

    repo_root = Path.cwd()
    out_dir = args.out or (repo_root / "out" / raw["profile_name"])
    write_report(results, sens, inp, out_dir)
    write_sources(Path(raw["research_dir"]), out_dir / "sources.md")
    if args.draft_emails:
        draft_limit = results["kept_count"] if args.all_drafts else args.top
        write_outreach_drafts(
            results,
            inp,
            out_dir / "outreach_drafts",
            top_n=draft_limit,
            include_conquest=args.conquest,
        )

    cov = results.get("coverage") or {}
    sys.stdout.write(
        f"Checked {cov.get('dealers_checked', 0)} dealers ({cov.get('total_vehicles_scanned', results['kept_count'] + results['pruned_count'])} vehicles scanned): "
        f"Kept {results['kept_count']} eligible, discarded {cov.get('discarded_total', results['pruned_count'])} ({results['pruned_count']} pruned). Report: {out_dir / 'report.md'}\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
