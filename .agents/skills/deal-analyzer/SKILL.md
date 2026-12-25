---
name: deal-analyzer
description: Run carkit to prune non-compliant listings, calculate exact OTD and TCO, score value and features, run sensitivity checks, and compute negotiation targets.
---

# Deal Analyzer

Evaluate every verified listing mathematically and present a concise summary in chat while saving full detail to files.

## Workflow

1. Verify links first (`python scripts/verify_links.py data/<profile>/listings.toml`).
2. Run the scoring engine (`--all-drafts` or `--top N` when more emails are requested):
   ```bash
   python -m carkit data/<profile> --require-verified --draft-emails
   ```
3. Save full detail in `out/<profile>/report.md`, `out/<profile>/results.json`, and `out/<profile>/sources.md`.
4. Keep chat responses concise by default:
   - Show search coverage stats first (total dealerships checked, radius covered, total vehicles examined, eligible matches, and discarded count/reasons).
   - Show top 3 to 5 ranked picks (model, dealer, distance, OTD price, target offer, MPG, link) plus any conquest/competing brand contenders.
   - Add 2 to 3 crisp bullets covering standout trade-offs or eliminated models.
   - Link to `out/<profile>/report.md` and ask whether the user wants deeper detail or wants to inspect/send the quote emails.
