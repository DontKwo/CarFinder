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


def _dealer_group_key(item: dict[str, Any]) -> str:
    """Build a normalized dealership key so multi-vehicle outreach consolidates into one email."""
    email_addr = str(item.get("dealer_email", "")).strip().lower()
    if email_addr:
        return f"email:{email_addr}"
    name = " ".join(str(item.get("dealer_name", "")).lower().split())
    city = " ".join(str(item.get("dealer_city", "")).lower().split())
    state = str(item.get("dealer_state", "")).strip().upper()
    return f"dealer:{name}|{city}|{state}"


def _compose_dealer_outreach(
    group: list[dict[str, Any]],
    home_city: str,
    home_state: str,
    home_zip: str,
    signoff: str,
    include_target: bool = False,
    benchmark_item: dict[str, Any] | None = None,
) -> tuple[str, str, str, str]:
    """Compose a single- or multi-vehicle OTD quote email, using conquest framing when priced well above benchmark."""
    lead = group[0]
    lead_otd = float(lead.get("asking_otd_usd", 0.0))
    bench_otd = float(benchmark_item.get("asking_otd_usd", 0.0)) if benchmark_item else 0.0
    bench_label = str(benchmark_item.get("label", "")) if benchmark_item else ""
    is_conquest = (
        benchmark_item is not None
        and bench_otd > 0.0
        and lead_otd - bench_otd >= 2500.0
        and str(lead.get("label", "")).split()[1:3] != bench_label.split()[1:3]
    )
    strategy = "conquest_anchor" if is_conquest else "round1_initial"
    conquest_sentence = (
        f"I am actively comparing written Out-The-Door quotes across hybrid SUVs this week and am currently "
        f"seeing competitive {bench_label} options around ${bench_otd:,.0f} OTD. Your vehicle remains on my "
        f"shortlist for its MPG and long-term value, so I would need an aggressive selling price and $0 optional "
        f"add-ons to close that gap. "
        if is_conquest
        else ""
    )

    if len(group) == 1:
        subject = f"OTD Quote Request: {lead['label']} (VIN {lead['vin'] or lead['stock_number']})"
        target_price = lead["negotiation"]["target_selling_price_usd"]
        selling_line = (
            f"1. Best selling price before rebates (fair market target around ${target_price:,.0f} before incentives)\n"
            if include_target
            else "1. Best selling price before rebates\n"
        )
        intro_tail = (
            f"{conquest_sentence}Could you please send your best written OTD breakdown including:"
            if is_conquest
            else "Could you please send your best written OTD breakdown including:"
        )
        body = (
            f"Hello {lead['dealer_name']} Internet Sales Team,\n\n"
            f"I am interested in your {lead['label']} "
            f"(VIN: {lead['vin'] or 'N/A'}, Stock #: {lead['stock_number'] or 'N/A'}) "
            f"listed at {lead['url']}.\n\n"
            f"I am located in {home_city}, {home_state} {home_zip} and am comparing upfront itemized Out-The-Door (OTD) "
            f"quotes from several dealers this week. {intro_tail}\n"
            f"{selling_line}"
            f"2. Applicable manufacturer rebates or promotional APR offers\n"
            f"3. Dealer documentation fee\n"
            f"4. Any dealer-installed accessories or add-ons (please confirm $0 if optional)\n"
            f"5. Exact sales tax and title/registration fees for ZIP {home_zip}\n\n"
            f"If the total OTD numbers look right, I am ready to move forward quickly.\n\n"
            f"{signoff}"
        )
        return subject, body, lead["label"], strategy

    identifiers = [str(item.get("vin") or item.get("stock_number") or item["listing_id"]) for item in group]
    subject = f"OTD Quote Request: {len(group)} Vehicles ({', '.join(identifiers)})"
    vehicle_lines: list[str] = []
    for idx, item in enumerate(group, start=1):
        vehicle_lines.extend(
            [
                f"{idx}. {item['label']} (VIN: {item['vin'] or 'N/A'}, Stock #: {item['stock_number'] or 'N/A'})",
                f"   Listing: {item['url']}",
            ]
        )
        if include_target:
            target_price = item["negotiation"]["target_selling_price_usd"]
            vehicle_lines.append(f"   Fair market target before incentives: ${target_price:,.0f}")
    vehicles_block = "\n".join(vehicle_lines)
    body = (
        f"Hello {lead['dealer_name']} Internet Sales Team,\n\n"
        f"I am interested in {len(group)} vehicles in your inventory and would like your best upfront itemized "
        f"Out-The-Door (OTD) quotes on each one:\n\n"
        f"{vehicles_block}\n\n"
        f"I am located in {home_city}, {home_state} {home_zip} and am comparing written OTD quotes across dealers "
        f"this week. {conquest_sentence}For each vehicle listed above, could you please send a written OTD breakdown including:\n"
        f"1. Best selling price before rebates\n"
        f"2. Applicable manufacturer rebates or promotional APR offers (by VIN)\n"
        f"3. Dealer documentation fee\n"
        f"4. Any dealer-installed accessories or add-ons (please confirm $0 if optional)\n"
        f"5. Exact sales tax and title/registration fees for ZIP {home_zip}\n\n"
        f"If the total OTD numbers look right on one of these vehicles, I am ready to move forward quickly.\n\n"
        f"{signoff}"
    )
    summary_label = f"{len(group)} vehicles: {lead['label']} + {len(group) - 1} more"
    return subject, body, summary_label, strategy


def write_outreach_drafts(
    results: dict[str, Any],
    inp: dict[str, Any],
    drafts_dir: Path,
    top_n: int = 5,
    include_conquest: bool = False,
) -> int:
    """Create itemized OTD quote-request email drafts consolidated by dealership."""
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
    outreach_cfg = inp["preferences"].get("outreach", {})
    include_target = bool(outreach_cfg.get("include_target_in_first_email", False))
    home_city = buyer.get("home_city", "my city")
    home_state = buyer.get("home_state", "WA")
    home_zip = buyer.get("home_zip", "")
    buyer_name = str(buyer.get("buyer_name", "")).strip() or "[Your Name]"
    include_phone = bool(buyer.get("include_phone", True))
    buyer_phone = str(buyer.get("buyer_phone", "")).strip() if include_phone else ""
    signoff_lines = ["Best,", buyer_name]
    if buyer_phone:
        signoff_lines.append(buyer_phone)
    signoff = "\n".join(signoff_lines) + "\n"
    kept = results.get("kept", [])
    selected = list(kept[:top_n])
    if include_conquest and kept:
        selected_ids = {item["listing_id"] for item in selected}
        by_make: dict[str, list[dict[str, Any]]] = {}
        for item in kept:
            make_key = str(item.get("label", "")).split()[1] if len(str(item.get("label", "")).split()) > 1 else "other"
            by_make.setdefault(make_key, []).append(item)
        for make_items in by_make.values():
            best_for_make = make_items[0]
            if best_for_make["listing_id"] not in selected_ids:
                dealer_k = _dealer_group_key(best_for_make)
                for cand in make_items:
                    if _dealer_group_key(cand) == dealer_k and cand["listing_id"] not in selected_ids:
                        selected.append(cand)
                        selected_ids.add(cand["listing_id"])

    grouped: dict[str, list[dict[str, Any]]] = {}
    for item in selected:
        grouped.setdefault(_dealer_group_key(item), []).append(item)

    written = 0
    for group in grouped.values():
        lead = group[0]
        lid = lead["listing_id"]
        same_cond = [x for x in kept if x.get("condition", "new") == lead.get("condition", "new")]
        benchmark_pool = same_cond or kept
        benchmark_item = min(benchmark_pool, key=lambda x: float(x.get("asking_otd_usd", 1e9))) if benchmark_pool else None
        prior = next((prior_by_id[item["listing_id"]] for item in group if item["listing_id"] in prior_by_id), {})
        if prior.get("status") == "sent":
            payload = dict(prior)
            payload["rank"] = lead["rank"]
            subject = payload["subject"]
            body = payload["body"]
        else:
            subject, body, vehicle_label, strategy = _compose_dealer_outreach(
                group,
                home_city,
                home_state,
                home_zip,
                signoff,
                include_target=include_target,
                benchmark_item=benchmark_item,
            )
            dealer_email = next((str(x.get("dealer_email", "")).strip() for x in group if str(x.get("dealer_email", "")).strip()), "")
            contact_url = next((str(x.get("dealer_contact_url", "")).strip() for x in group if str(x.get("dealer_contact_url", "")).strip()), "")
            payload = {
                "listing_id": lid,
                "listing_ids": [x["listing_id"] for x in group],
                "vins": [str(x.get("vin", "")) for x in group if x.get("vin")],
                "rank": lead["rank"],
                "vehicle_label": vehicle_label,
                "dealer_name": lead["dealer_name"],
                "dealer_city": lead.get("dealer_city", ""),
                "dealer_state": lead.get("dealer_state", ""),
                "distance_miles": lead.get("distance_miles", 0.0),
                "drive_hours": lead.get("drive_hours", 0.0),
                "vin": ", ".join(str(x.get("vin", "")) for x in group if x.get("vin")) or lead.get("vin", ""),
                "to_email": prior.get("to_email") or dealer_email,
                "dealer_contact_url": contact_url,
                "subject": subject,
                "body": body,
                "listing_url": lead["url"],
                "asking_price_usd": lead["asking_price_usd"],
                "asking_otd_usd": lead["asking_otd_usd"],
                "target_otd_usd": lead["target_otd_usd"],
                "strategy": strategy,
                "benchmark_otd_usd": benchmark_item.get("asking_otd_usd") if benchmark_item else None,
                "reply_history": prior.get("reply_history", []),
                "last_reply": prior.get("last_reply"),
                "approved": bool(prior.get("approved", False)),
                "ai_revision_note": str(prior.get("ai_revision_note", "")),
                "status": prior.get("status", "draft"),
            }
        base_name = f"{lead['rank']:02d}_{lid}"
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
    cov = results.get("coverage") or {}
    if cov:
        lines.extend(
            [
                "## Search Coverage & Funnel Audit",
                "",
                f"- **Radius covered**: {cov.get('radius_miles', 0):.0f} miles / {cov.get('radius_hours', 0):.1f} hours"
                + (f" ({cov['region_covered']})" if cov.get("region_covered") else ""),
                f"- **Dealerships checked**: {cov.get('dealers_checked', 0)}",
                f"- **Total vehicles examined**: {cov.get('total_vehicles_scanned', 0)} -> **{cov.get('eligible_kept', 0)} eligible kept**, **{cov.get('discarded_total', 0)} discarded** ({cov.get('pruned_count', results['pruned_count'])} after listing verification)",
                "",
            ]
        )
        if cov.get("dealer_rows"):
            lines.extend(
                [
                    "| Dealership | Brand | Location | Dist | Vehicles Checked | Matched | Discarded | Why Discarded / Notes |",
                    "|---|---|---|---:|---:|---:|---:|---|",
                ]
            )
            for row in cov["dealer_rows"]:
                loc = f"{row['city']}, {row['state']}".strip(", ")
                lines.append(
                    f"| {row['dealer_name']} | {row['brand'] or '-'} | {loc or '-'} | "
                    f"{row['distance_miles']:.0f} mi | {row['vehicles_scanned']} | {row['vehicles_kept']} | "
                    f"{row['vehicles_discarded']} | {row['discard_reasons'] or row['notes'] or '-'} |"
                )
            lines.append("")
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
