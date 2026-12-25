"""Generate Markdown comparison reports, JSON outputs, diffs, and dealer email drafts."""

import json
from email.message import EmailMessage
from pathlib import Path
from typing import Any


def _diff_summary(prev_path: Path, current: dict[str, Any]) -> list[str]:
    if not prev_path.exists():
        return []
    prev = json.loads(prev_path.read_text(encoding="utf-8"))
    prev_ranks = {item["listing_id"]: item for item in prev.get("kept", [])}
    lines = ["## Changes Since Last Run", ""]
    for item in current.get("kept", [])[:5]:
        lid = item["listing_id"]
        if lid not in prev_ranks:
            lines.append(f"- New entry #{item['rank']}: `{lid}` ({item['label']}, OTD ${item['asking_otd_usd']:,.0f})")
        else:
            old = prev_ranks[lid]
            delta_otd = item["asking_otd_usd"] - old["asking_otd_usd"]
            lines.append(
                f"- #{item['rank']} `{lid}` (was #{old['rank']}): OTD delta {delta_otd:+,.0f} USD"
            )
    lines.append("")
    return lines


def write_outreach_drafts(results: dict[str, Any], inp: dict[str, Any], drafts_dir: Path, top_n: int = 5) -> int:
    """Create itemized OTD quote-request email drafts for top-ranked listings."""
    drafts_dir.mkdir(parents=True, exist_ok=True)
    prior_by_id: dict[str, dict[str, Any]] = {}
    for old_file in drafts_dir.glob("[0-9][0-9]_*"):
        if old_file.suffix == ".json":
            old_payload = json.loads(old_file.read_text(encoding="utf-8"))
            if old_payload.get("listing_id"):
                prior_by_id[str(old_payload["listing_id"])] = old_payload
        if old_file.suffix in (".json", ".txt", ".eml"):
            old_file.unlink()
    buyer = inp["preferences"].get("buyer", {})
    home_city = buyer.get("home_city", "my city")
    home_state = buyer.get("home_state", "WA")
    home_zip = buyer.get("home_zip", "")
    buyer_name = str(buyer.get("buyer_name", "")).strip() or "[Your Name]"
    include_phone = bool(buyer.get("include_phone", True))
    buyer_phone = str(buyer.get("buyer_phone", "")).strip() if include_phone else ""
    signoff_lines = ["Thank you,", buyer_name]
    if buyer_phone:
        signoff_lines.append(buyer_phone)
    signoff = "\n".join(signoff_lines) + "\n"
    written = 0

    for item in results.get("kept", [])[:top_n]:
        lid = item["listing_id"]
        prior = prior_by_id.get(lid, {})
        if prior.get("status") == "sent":
            payload = dict(prior)
            payload["rank"] = item["rank"]
            subject = payload["subject"]
            body = payload["body"]
        else:
            subject = f"OTD Quote Request: {item['label']} (VIN {item['vin'] or item['stock_number']})"
            target_price = item["negotiation"]["target_selling_price_usd"]
            body = (
                f"Hello {item['dealer_name']} Internet Sales Team,\n\n"
                f"I am interested in your {item['label']} "
                f"(VIN: {item['vin'] or 'N/A'}, Stock #: {item['stock_number'] or 'N/A'}) "
                f"listed at {item['url']}.\n\n"
                f"I am located in {home_city}, {home_state} {home_zip} and am comparing itemized Out-The-Door (OTD) "
                f"quotes from several dealers this week. Could you please send a written OTD breakdown including:\n"
                f"1. Selling price before rebates (I am targeting ${target_price:,.0f} before incentives)\n"
                f"2. Applicable manufacturer rebates or promotional APR offers\n"
                f"3. Dealer documentation fee\n"
                f"4. Any dealer-installed accessories or add-ons (please confirm $0 if optional)\n"
                f"5. Exact sales tax and title/registration fees for ZIP {home_zip}\n\n"
                f"If the numbers line up, I am ready to move forward quickly.\n\n"
                f"{signoff}"
            )
            payload = {
                "listing_id": lid,
                "rank": item["rank"],
                "vehicle_label": item["label"],
                "dealer_name": item["dealer_name"],
                "dealer_city": item.get("dealer_city", ""),
                "dealer_state": item.get("dealer_state", ""),
                "distance_miles": item.get("distance_miles", 0.0),
                "drive_hours": item.get("drive_hours", 0.0),
                "vin": item.get("vin", ""),
                "to_email": prior.get("to_email") or item.get("dealer_email", ""),
                "dealer_contact_url": item.get("dealer_contact_url", ""),
                "subject": subject,
                "body": body,
                "listing_url": item["url"],
                "asking_price_usd": item["asking_price_usd"],
                "asking_otd_usd": item["asking_otd_usd"],
                "target_otd_usd": item["target_otd_usd"],
                "approved": bool(prior.get("approved", False)),
                "ai_revision_note": str(prior.get("ai_revision_note", "")),
                "status": prior.get("status", "draft"),
            }
        base_name = f"{item['rank']:02d}_{lid}"
        (drafts_dir / f"{base_name}.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
        (drafts_dir / f"{base_name}.txt").write_text(
            f"To: {payload['to_email'] or '<dealer-internet-sales>'}\nSubject: {subject}\n\n{body}",
            encoding="utf-8",
        )
        eml = EmailMessage()
        eml["To"] = payload["to_email"]
        eml["Subject"] = subject
        eml.set_content(body)
        (drafts_dir / f"{base_name}.eml").write_bytes(bytes(eml))
        written += 1
    return written


def write_report(
    results: dict[str, Any],
    sensitivity: list[dict[str, Any]],
    inp: dict[str, Any],
    out_dir: Path,
) -> None:
    """Write report.md and results.json (rotating prior results.json to results.prev.json)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    results_path = out_dir / "results.json"
    prev_path = out_dir / "results.prev.json"
    if results_path.exists():
        prev_path.write_text(results_path.read_text(encoding="utf-8"), encoding="utf-8")
    full_payload = dict(results)
    full_payload["sensitivity"] = sensitivity
    results_path.write_text(json.dumps(full_payload, indent=2), encoding="utf-8")

    lines = [
        f"# CarFinder Report: `{results['profile_name']}`",
        "",
        f"Evaluated **{results['kept_count']}** eligible listings (**{results['pruned_count']}** pruned).",
        "",
    ]
    lines.extend(_diff_summary(prev_path, results))

    lines.extend(
        [
            "## Ranked Eligible Vehicles",
            "",
            "| Rank | Vehicle | Dealer | Dist (mi / h) | Ask | Rebates | Est. OTD | Target OTD | 5-yr Net TCO | MPG | Cargo (2nd / Max) | Interior | Score | Link |",
            "|---:|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|",
        ]
    )
    for item in results.get("kept", []):
        link = f"[Listing]({item['url']})" if item["url"] else "N/A"
        lines.append(
            f"| {item['rank']} | {item['label']} | {item['dealer_name']} ({item['dealer_city']}) | "
            f"{item['distance_miles']:.0f} mi / {item['drive_hours']:.1f}h | "
            f"${item['asking_price_usd']:,.0f} | ${item['rebates_usd']:,.0f} | "
            f"${item['asking_otd_usd']:,.0f} | ${item['target_otd_usd']:,.0f} | "
            f"${item['tco']['net_tco_usd']:,.0f} | {item['mpg_combined']:.0f} | "
            f"{item['cargo_behind_2nd_cuft']:.1f} / {item['cargo_max_cuft']:.1f} | "
            f"{item['interior_score']:.1f}/10 | {item['composite_score']:.1f} | {link} |"
        )
    lines.append("")

    if results.get("kept"):
        lines.extend(["## Top Deal Breakdown & Negotiation Strategy", ""])
        for item in results["kept"][:5]:
            neg = item["negotiation"]
            fin = item["financing"]
            tco = item["tco"]
            lines.extend(
                [
                    f"### #{item['rank']} {item['label']} ({item['dealer_name']})",
                    f"- **VIN / Stock**: `{item['vin'] or 'N/A'}` / `{item['stock_number'] or 'N/A'}` | Color: {item['exterior_color'] or 'N/A'} / {item['interior_color'] or 'N/A'} | DOM: {item['days_on_market']}d",
                    f"- **Pricing**: MSRP ${item['msrp_usd']:,.0f}, Ask ${item['asking_price_usd']:,.0f}, Extra Rebates Applied ${item['rebates_usd']:,.0f}, Add-ons ${item['addons_usd']:,.0f}, Doc ${item['doc_fee_usd']:,.0f} -> **Asking OTD ${item['asking_otd_usd']:,.0f}**",
                    f"- **Negotiation**: Open at **${neg['aggressive_offer_usd']:,.0f}**, target selling price **${neg['target_selling_price_usd']:,.0f}** (Target OTD **${item['target_otd_usd']:,.0f}**, walk away above ${neg['walk_away_selling_price_usd']:,.0f})",
                    f"- **Financing & TCO**: Best finance path `{fin['best_finance_option']}` (CU ${fin['cu_monthly_usd']:,.0f}/mo). Annual fuel ${tco['annual_fuel_usd']:,.0f}/yr. Net TCO ${tco['net_tco_usd']:,.0f}",
                    f"- **Preferred Features**: matched {', '.join(item['matched_preferred_features']) or 'none'}. Missing {', '.join(item['missing_preferred_features']) or 'none'}",
                    f"- **Verified URL**: {item['url']} (HTTP {item['url_status']})",
                    "",
                ]
            )

    if results.get("pruned"):
        lines.extend(
            [
                "## Pruned Vehicles (Disqualified With Reasons)",
                "",
                "| ID | Vehicle | Dealer | Est. OTD | Prune Reasons |",
                "|---|---|---|---:|---|",
            ]
        )
        for pruned_item in results["pruned"]:
            otd_str = f"${pruned_item['asking_otd_usd']:,.0f}" if "asking_otd_usd" in pruned_item else "N/A"
            lines.append(
                f"| `{pruned_item['listing_id']}` | {pruned_item['label']} | {pruned_item.get('dealer_name', '')} | {otd_str} | {', '.join(pruned_item['reasons'])} |"
            )
        lines.append("")

    if sensitivity:
        lines.extend(["## Sensitivity Analysis", "", "| Scenario | #1 Pick | Flips Winner? | Winner OTD |", "|---|---|---|---:|"])
        for row in sensitivity:
            otd_str = f"${row['winner_otd_usd']:,.0f}" if row["winner_otd_usd"] is not None else "N/A"
            lines.append(
                f"| `{row['scenario']}` | `{row['winner_id']}` | {'YES' if row['changed_from_base'] else 'no'} | {otd_str} |"
            )
        lines.append("")

    (out_dir / "report.md").write_text("\n".join(lines), encoding="utf-8")
