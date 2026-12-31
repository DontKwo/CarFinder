"""Inspect dealer web contact forms and pre-fill visible fields in a browser window."""

from __future__ import annotations

import base64
import contextlib
import hashlib
import http.client
import importlib
import json
import os
import re
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

HONEYPOT_TOKENS = (
    "fax",
    "address_line3",
    "ui_state",
    "honeypot",
    "g-recaptcha",
    "localization",
    "language",
    "locale",
    "hp_",
    "botcheck",
    "do_not_fill",
)
CONTACT_HREF_RE = re.compile(r'href=["\']([^"\']*(?:contact-us|contactus)[^"\']*)["\']', re.IGNORECASE)
CAPTCHA_RE = re.compile(r"g-recaptcha|recaptcha|hcaptcha|cf-turnstile|turnstile", re.IGNORECASE)
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"


def _parse_max_length(attr_map: dict[str, str]) -> int:
    for key in ("maxlength", "data-val-length-max", "ng-maxlength"):
        raw = str(attr_map.get(key, "")).strip()
        if raw.isdigit():
            limit_chars = int(raw)
            if 0 < limit_chars < 100000:
                return limit_chars
    return 0


class _FormExtractor(HTMLParser):
    """Extract visible <form> controls and associated <label> text from HTML."""

    def __init__(self) -> None:
        super().__init__()
        self.in_form = False
        self.form_index = -1
        self.forms: list[dict[str, Any]] = []
        self.loose_fields: list[dict[str, Any]] = []
        self.labels_by_for: dict[str, str] = {}
        self.cross_origin_iframes = 0
        self._active_label_for: str | None = None
        self._active_label_chunks: list[str] = []
        self._active_select: dict[str, Any] | None = None
        self._active_option_value: str | None = None
        self._active_option_chunks: list[str] = []

    def _build_field_record(self, tag_lower: str, attr_map: dict[str, str]) -> dict[str, Any]:
        placeholder = attr_map.get("placeholder", "").strip()
        style_lower = attr_map.get("style", "").replace(" ", "").lower()
        class_tokens = attr_map.get("class", "").lower().split()
        hidden_style = (
            "display:none" in style_lower
            or "visibility:hidden" in style_lower
            or "opacity:0" in style_lower
            or "-9999" in style_lower
            or "honeypot" in attr_map.get("class", "").lower()
        )
        rec: dict[str, Any] = {
            "tag": tag_lower,
            "type": attr_map.get("type", "textarea" if tag_lower == "textarea" else "select" if tag_lower == "select" else "text").lower(),
            "name": attr_map.get("name", "").strip(),
            "id": attr_map.get("id", "").strip(),
            "placeholder": placeholder,
            "aria_label": attr_map.get("aria-label", "").strip(),
            "autocomplete": attr_map.get("autocomplete", "").strip().lower(),
            "required": (
                "required" in attr_map
                or attr_map.get("aria-required", "").lower() == "true"
                or "*" in placeholder
                or "*" in attr_map.get("aria-label", "")
                or "req" in class_tokens
            ),
            "max_length": _parse_max_length(attr_map),
            "hidden_style": hidden_style,
            "not_editable": "disabled" in attr_map or "readonly" in attr_map,
        }
        if tag_lower == "select":
            rec["options"] = []
        return rec

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = {attr_key.lower(): (attr_val or "") for attr_key, attr_val in attrs}
        tag_lower = tag.lower()
        if tag_lower == "label":
            self._active_label_for = attr_map.get("for", "").strip()
            self._active_label_chunks = []
        elif tag_lower == "option" and self._active_select is not None:
            self._active_option_value = attr_map.get("value", "").strip()
            self._active_option_chunks = []
        elif tag_lower == "iframe":
            src_lower = attr_map.get("src", "").strip().lower()
            if src_lower.startswith("http") and not any(tok in src_lower for tok in ("recaptcha", "hcaptcha", "turnstile", "googletagmanager", "doubleclick", "youtube")):
                self.cross_origin_iframes += 1
        elif tag_lower == "form":
            self.in_form = True
            self.form_index += 1
            self.forms.append({"action": attr_map.get("action", ""), "fields": []})
        elif tag_lower in ("input", "textarea", "select"):
            rec = self._build_field_record(tag_lower, attr_map)
            if self.in_form:
                self.forms[self.form_index]["fields"].append(rec)
            else:
                self.loose_fields.append(rec)
            if tag_lower == "select":
                self._active_select = rec

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t == "label" and self._active_label_for is not None:
            label_text = " ".join("".join(self._active_label_chunks).split())
            if self._active_label_for and label_text:
                self.labels_by_for[self._active_label_for] = label_text
            self._active_label_for = None
            self._active_label_chunks = []
        elif t == "option" and self._active_select is not None and self._active_option_value is not None:
            opt_text = " ".join("".join(self._active_option_chunks).split())
            self._active_select["options"].append({"value": self._active_option_value, "text": opt_text})
            self._active_option_value = None
            self._active_option_chunks = []
        elif t == "select":
            self._active_select = None
            self._active_option_value = None
            self._active_option_chunks = []
        elif t == "form":
            self.in_form = False

    def handle_data(self, data: str) -> None:
        if self._active_label_for is not None:
            self._active_label_chunks.append(data)
        if self._active_option_value is not None:
            self._active_option_chunks.append(data)


def _is_honeypot_or_ignored(field: dict[str, Any]) -> bool:
    if field.get("hidden_style"):
        return True
    ftype = field.get("type", "text")
    if ftype in ("hidden", "submit", "button", "reset", "image", "file"):
        return True
    ident = f"{field.get('name', '')} {field.get('id', '')} {field.get('placeholder', '')} {field.get('aria_label', '')}".lower()
    if any(tok in ident for tok in HONEYPOT_TOKENS):
        return True
    if field.get("id", "").lower() == "contactname" and not field.get("name"):
        return True
    return "friend" in ident or "search" in ident


AUTOCOMPLETE_ROLE_MAP: dict[str, tuple[str, str]] = {
    "given-name": ("first_name", "First Name"),
    "fname": ("first_name", "First Name"),
    "family-name": ("last_name", "Last Name"),
    "lname": ("last_name", "Last Name"),
    "email": ("email", "Email"),
    "postal-code": ("zip", "ZIP Code"),
    "tel": ("phone", "Phone"),
    "tel-national": ("phone", "Phone"),
    "name": ("full_name", "Full Name"),
}


KNOWN_VEHICLE_MAKES = (
    "Kia",
    "Hyundai",
    "Toyota",
    "Mazda",
    "Honda",
    "Subaru",
    "Ford",
    "Chevrolet",
    "Nissan",
    "Lexus",
    "Acura",
    "Volvo",
    "Volkswagen",
)
KNOWN_MODEL_PATTERNS = (
    "Sportage Hybrid",
    "Sportage",
    "Tucson Hybrid",
    "Tucson",
    "RAV4 Hybrid",
    "RAV4",
    "CX-50 Hybrid",
    "CX-50",
    "CR-V Hybrid",
    "CR-V",
    "Sorento Hybrid",
    "Sorento",
    "Santa Fe Hybrid",
    "Santa Fe",
    "Highlander Hybrid",
    "Highlander",
    "Corolla Cross Hybrid",
    "Corolla Cross",
    "Forester Hybrid",
    "Forester",
)


def _extract_vehicle_parts(draft: dict[str, Any]) -> dict[str, Any]:
    """Extract make, ordered model candidates, year, and PHEV flag from draft metadata."""
    hay = " ".join(
        str(draft.get(key, "") or "")
        for key in ("brand", "vehicle_label", "subject", "dealer_name")
    )
    make = ""
    for candidate in KNOWN_VEHICLE_MAKES:
        if re.search(rf"\b{re.escape(candidate)}\b", hay, re.IGNORECASE):
            make = candidate
            break
    models: list[str] = []
    for model_name in KNOWN_MODEL_PATTERNS:
        if re.search(rf"\b{re.escape(model_name)}\b", hay, re.IGNORECASE):
            models.append(model_name)
    years = re.findall(r"\b(202[4-9])\b", f"{draft.get('vehicle_label', '')} {draft.get('subject', '')}")
    unique_years = list(dict.fromkeys(years))
    year = unique_years[0] if len(unique_years) == 1 else ""
    is_phev = bool(re.search(r"\b(?:plug-?in|phev|prime)\b", hay, re.IGNORECASE))
    return {"make": make, "models": models, "year": year, "is_phev": is_phev}


def _map_field_role(
    field: dict[str, Any],
    label_text: str,
    draft: dict[str, Any] | None = None,
) -> tuple[str, str]:
    """Return `(role, friendly_label)` for an HTML form field."""
    combined = f"{field.get('name', '')} {field.get('id', '')} {field.get('placeholder', '')} {field.get('aria_label', '')} {label_text}".lower()
    autocomplete = str(field.get("autocomplete", "")).strip().lower()
    ftype = field.get("type", "text")
    tag = field.get("tag", "input")
    if tag == "textarea" or (ftype in ("text", "search") and any(tok in combined for tok in ("comment", "message", "question", "note", "inquiry"))):
        return "message", label_text or field.get("placeholder") or "Comments / Message"
    if ftype == "checkbox":
        return "checkbox", label_text or field.get("name") or "Consent / Check"
    if tag == "select":
        options = field.get("options") or []
        opt_texts = [str(opt.get("text", "") or opt.get("value", "")).strip() for opt in options]
        first_opt = opt_texts[0].lower() if opt_texts else ""
        select_hay = f"{combined} {first_opt}"
        if "preferred" in select_hay and "contact" in select_hay:
            return "preferred_contact", label_text or "Preferred Contact"
        if (
            "department" in select_hay
            or "formtype" in select_hay
            or "inquiry type" in select_hay
            or any(re.fullmatch(r"(?:new\s+car\s+|internet\s+)?sales", t, re.IGNORECASE) for t in opt_texts)
        ):
            return "department", label_text or "Department"
        make_matches = sum(
            1 for m in KNOWN_VEHICLE_MAKES if any(re.fullmatch(re.escape(m), t, re.IGNORECASE) for t in opt_texts)
        )
        if (("make" in select_hay or "brand" in select_hay) and "model" not in select_hay) or make_matches >= 2:
            return "make", label_text or "Make / Brand"
        veh = _extract_vehicle_parts(draft or {})
        has_model_opt = any(
            re.search(rf"\b{re.escape(m)}\b", t, re.IGNORECASE)
            for m in veh["models"]
            for t in opt_texts
        )
        if "model" in select_hay or has_model_opt:
            return "model", label_text or "Model"
        if "year" in select_hay and any(t in ("2026", "2027") for t in opt_texts):
            return "year", label_text or "Year"
        return "other", label_text or field.get("name") or "Select Option"
    for auto_tok in autocomplete.split():
        if auto_tok in AUTOCOMPLETE_ROLE_MAP:
            mapped_role, mapped_label = AUTOCOMPLETE_ROLE_MAP[auto_tok]
            return mapped_role, label_text or mapped_label
    if "first" in combined:
        return "first_name", label_text or "First Name"
    if "last" in combined:
        return "last_name", label_text or "Last Name"
    if (ftype == "email" or "email" in combined) and "name" not in combined:
        return "email", label_text or "Email"
    if any(tok in combined for tok in ("zip", "postal")):
        return "zip", label_text or "ZIP Code"
    if ftype == "tel" or any(tok in combined for tok in ("phone", "mobile", "cell")):
        return "phone", label_text or "Phone"
    if any(tok in combined for tok in ("full name", "your name", "contact name", "customer name", "name")) and "user" not in combined:
        return "full_name", label_text or field.get("placeholder") or "Full Name"
    if "vin" in combined:
        return "vin", label_text or "VIN"
    if "stock" in combined:
        return "stock_number", label_text or "Stock #"
    if "subject" in combined:
        return "subject", label_text or "Subject"
    return "other", label_text or field.get("placeholder") or field.get("name") or "Optional Field"


def compact_message_for_limit(
    body: str,
    draft: dict[str, Any],
    max_chars: int,
    contact: dict[str, str] | None = None,
) -> tuple[str, bool]:
    """Condense consolidated OTD text cleanly when a dealer comment box enforces max_chars."""
    text = body.strip()
    if max_chars <= 0 or len(text) <= max_chars:
        return text, False

    c = contact or {}
    buyer = f"{str(c.get('first_name', '')).strip()} {str(c.get('last_name', '')).strip()}".strip() or str(
        draft.get("buyer_name", "")
    ).strip()
    home_zip = str(c.get("home_zip", "")).strip() or str(draft.get("buyer_zip", "")).strip()
    dealer = str(draft.get("dealer_name", "")).strip() or "Sales Team"
    vins = [str(v).strip() for v in draft.get("vins", []) if str(v).strip()]
    if not vins and draft.get("vin"):
        vins = [part.strip() for part in str(draft.get("vin", "")).split(",") if part.strip()]

    # Try keeping custom edits while trimming verbose URL sub-lines first.
    no_urls = re.sub(r"\n\s*Listing:\s*https?://\S+", "", text)
    if len(no_urls) <= max_chars:
        return no_urls, True

    signoff = f"Best,\n{buyer}" if buyer else "Thank you!"
    zip_tag = f" for ZIP {home_zip}" if home_zip else ""

    # Parse explicit multi-vehicle VIN/Stock lines from draft body ("1. 2027 Kia ... (VIN: X, Stock #: Y)").
    veh_lines = re.findall(r"^\d+\.\s+(.+?)$", no_urls, flags=re.MULTILINE)
    veh_lines = [ln for ln in veh_lines if "VIN:" in ln or "Stock #:" in ln]

    if veh_lines:
        header = f"Hello {dealer} Sales,\nBest upfront written OTD quote{zip_tag} (price, rebates/APR, doc fee, $0 add-ons, tax/reg):"
        candidate = "\n".join([header, *[f"{idx}. {ln}" for idx, ln in enumerate(veh_lines, 1)], signoff])
        if len(candidate) <= max_chars:
            return candidate, True

    # Preserve the buyer's actual GUI message & anchor numbers by trimming verbose phrasing first.
    condensed = no_urls
    for pattern, repl in (
        (r"\bInternet Sales Team\b", "Sales"),
        (r"\bout-the-door\b", "OTD"),
        (r"\b360-degree\s+Panoramic\s+View\s+Monitor\b", "360 camera"),
        (r"\bPanoramic\s+View\s+Monitor\b", "360 camera"),
        (r"\b2026\s+or\s+2027\b", "2026/2027"),
        (r"\bXSE\s+or\s+Limited\b", "XSE/Limited"),
        (r"\bavailable\s+or\s+incoming\b", "available/incoming"),
        (r"\s*\([^)\n]*Issaquah,\s*WA[^)\n]*\)", ""),
        (r"I see a large selection of [^\n.]+? listed on your site and ", ""),
        (r"Please send all quotes and updates by email only\.\s*No calls or texts\.", "Email only; no calls/texts."),
        (r"\s*I'm ready to move quickly if the numbers are right\.", ""),
        (r"\s*I'm ready to move quickly if you can beat those numbers\.", ""),
        (r"showing selling price before rebates,[^.\n]+?handled\.", "(price before rebates, grad rebate/APR, fees, $0 add-ons, WA tax/reg)."),
        (r"\n{3,}", "\n\n"),
    ):
        condensed = re.sub(pattern, repl, condensed, flags=re.I).strip()
        if len(condensed) <= max_chars:
            return condensed, True
    single_spaced = re.sub(r"\n{2,}", "\n", condensed).strip()
    if len(single_spaced) <= max_chars:
        return single_spaced, True

    if not veh_lines and draft.get("vehicle_label"):
        vin_label = f" (VIN: {', '.join(vins)})" if vins else ""
        veh_lines = [f"{draft.get('vehicle_label')}{vin_label}"]

    if vins:
        short_header = f"Hello {dealer},\nWritten OTD quote{zip_tag} (price, rebates, doc fee, $0 add-ons, tax/reg) for VINs: {', '.join(vins)}."
        candidate = f"{short_header}\n{signoff}"
        if len(candidate) <= max_chars:
            return candidate, True

    # Trim from body while keeping signoff intact before falling back to generic vehicle summary.
    if len(signoff) + 40 < max_chars:
        body_core = single_spaced
        if body_core.endswith(signoff):
            body_core = body_core[: -len(signoff)].rstrip()
        budget = max_chars - len(signoff) - 4
        if budget > 40:
            clipped = body_core[:budget].rsplit(" ", 1)[0].rstrip(" ,;:-")
            if clipped:
                return f"{clipped}...\n{signoff}"[:max_chars], True

    if veh_lines:
        header = f"Hello {dealer} Sales,\nBest upfront written OTD quote{zip_tag} (price, rebates/APR, doc fee, $0 add-ons, tax/reg):"
        candidate = "\n".join([header, *[f"{idx}. {ln}" for idx, ln in enumerate(veh_lines, 1)], signoff])
        if len(candidate) <= max_chars:
            return candidate, True

    # Final hard boundary cap preserving signoff if possible.
    if len(signoff) + 20 < max_chars:
        budget = max_chars - len(signoff) - 5
        clipped = no_urls[:budget].rsplit(" ", 1)[0].rstrip()
        return f"{clipped}...\n{signoff}"[:max_chars], True
    return no_urls[:max_chars], True


EMAIL_ONLY_FORM_NOTICE = "Please send all quotes and updates by email only. No calls or texts."
SHORT_EMAIL_ONLY_FORM_NOTICE = "Quotes by email only. No calls or texts."


def _email_only_form_message(
    draft: dict[str, Any], contact: dict[str, str], max_length: int = 0,
) -> tuple[str, bool]:
    body = str(draft.get("body", "")).strip().removeprefix(EMAIL_ONLY_FORM_NOTICE).removeprefix(SHORT_EMAIL_ONLY_FORM_NOTICE).lstrip()
    notice = EMAIL_ONLY_FORM_NOTICE
    if max_length and max_length < len(notice) + len("\n\nOTD quote?"):
        notice = SHORT_EMAIL_ONLY_FORM_NOTICE
    available = max_length - len(notice) - 2
    if max_length and available < len("OTD quote?"):
        return (notice if max_length >= len(notice) else ""), True
    fitted, adjusted = compact_message_for_limit(body, draft, available if max_length else 0, contact)
    return f"{notice}\n\n{fitted or 'OTD quote?'}", adjusted


def _fit_role_value(
    role: str,
    raw_value: str,
    max_length: int,
    draft: dict[str, Any],
    contact: dict[str, str],
) -> tuple[str, bool]:
    if not raw_value or max_length <= 0 or len(raw_value) <= max_length:
        return raw_value, False
    if role == "message":
        return compact_message_for_limit(raw_value, draft, max_length, contact)
    return raw_value[:max_length], True


def _effective_phone_for_field(contact: dict[str, Any], is_required: bool) -> str:
    """Return phone only when provided and permitted by optional-phone preference."""
    raw_phone = str(contact.get("phone", "")).strip()
    if not raw_phone:
        return ""
    if bool(contact.get("phone_only_if_required", False)) and not is_required:
        return ""
    return raw_phone


def _raw_value_for_role(
    role: str,
    draft: dict[str, Any],
    contact: dict[str, Any],
    is_required: bool = False,
) -> str:
    first = str(contact.get("first_name", "")).strip()
    last = str(contact.get("last_name", "")).strip()
    full_name = f"{first} {last}".strip()
    veh = _extract_vehicle_parts(draft)
    mapping = {
        "first_name": first,
        "last_name": last,
        "full_name": full_name,
        "email": str(contact.get("email", "")).strip(),
        "phone": _effective_phone_for_field(contact, is_required),
        "zip": str(contact.get("home_zip", "")).strip(),
        "vin": str(draft.get("vin", "")).strip(),
        "stock_number": str(draft.get("stock_number", "")).strip(),
        "subject": str(draft.get("subject", "")).strip(),
        "message": str(draft.get("body", "")).strip(),
        "preferred_contact": "Email",
        "department": "Sales",
        "make": veh["make"],
        "model": veh["models"][0] if veh["models"] else "",
        "year": veh["year"],
        "checkbox": "",
        "other": "",
    }
    return mapping.get(role, "")


def _value_for_role(
    role: str,
    draft: dict[str, Any],
    contact: dict[str, Any],
    is_required: bool = False,
) -> str:
    raw = _raw_value_for_role(role, draft, contact, is_required=is_required)
    if raw:
        return raw
    placeholders = {
        "first_name": "[Add First Name above]",
        "last_name": "[Add Last Name above]",
        "full_name": "[Add Name above]",
        "email": "[Add your contact email above]",
        "zip": "(Left blank)",
        "vin": "(Optional)",
        "stock_number": "(Optional)",
        "checkbox": "(Leave unchecked unless required consent)",
        "other": "(Skipped unless needed)",
    }
    return placeholders.get(role, "")


def _make_box_hint(field: dict[str, Any], label_text: str, role: str) -> str:
    ident = field.get("id") or field.get("name") or role
    lbl = label_text or field.get("placeholder") or ident
    if ident and ident.lower() != lbl.lower():
        return f"{lbl} (#{ident})"
    return lbl


def _build_inspect_summary(
    rows: list[dict[str, Any]],
    has_captcha: bool,
    form_url: str,
    dynamic: bool = False,
    cross_origin_frames: int = 0,
    access_denied: bool = False,
) -> dict[str, Any]:
    missing_req = [row["label"].replace("*", "").strip() for row in rows if row.get("missing_required")]
    adjusted_notes = [
        f"{row['label'].replace('*', '').strip()} ({row['raw_char_count']} -> {row['char_count']} / {row['max_length']} chars)"
        for row in rows
        if row.get("adjusted_for_limit")
    ]
    over_limit = [row["label"].replace("*", "").strip() for row in rows if row.get("over_limit")]
    required_checkboxes = [
        {"box_name": row["box_name"], "label": row["label"]}
        for row in rows
        if row.get("role") == "checkbox" and row.get("required")
    ]
    if access_denied:
        badge = "Security Block (Background)"
        note = "This dealer site blocks automated background checks (Access Denied). Open the contact link in your normal browser or skip this dealer."
    elif dynamic:
        badge = "Embedded Frame Form" if cross_origin_frames > 0 else "Form Detected (Browser Page)"
        if has_captcha:
            note = "Human verification check detected: automatic background send is blocked. Use Fill Only (Review in Browser) to complete the check and submit."
        elif cross_origin_frames > 0:
            note = "This dealer embeds a protected third-party widget frame. Click Fill Only (Review in Browser) to open it in Chrome and finish filling."
        else:
            note = "This dealer loads its form in your browser. Adjust Contact Info if needed before opening."
    else:
        badge = f"Form Detected ({len(rows)} boxes)"
        if missing_req:
            note = f"Check the required fields: {', '.join(missing_req)}."
            if any(row.get("role") == "message" and row.get("adjusted_for_limit") and row.get("missing_required") for row in rows):
                note = "This form requires a phone number but the message is too short for an email-only request. Email the dealer directly or skip it."
        elif has_captcha:
            note = "Human verification check detected: automatic background send is blocked. Use Fill Only (Review in Browser) to pre-fill, complete the check, and submit."
        elif adjusted_notes:
            note = f"Auto-condensed to fit dealer character limit: {'; '.join(adjusted_notes)}."
        else:
            note = "All mapped boxes above fit site limits. Choose Fill Only to review in Chrome, or Fill & Submit to submit silently in background."

    auto_block_reason = ""
    if access_denied:
        auto_block_reason = (
            "Automatic send is disabled because this dealer's security firewall returned Access Denied to background requests. "
            "Use Fill Only (Review in Browser) or Open Form Page in your normal browser, then click Submit (or Mark as Sent Manually)."
        )
    elif has_captcha:
        auto_block_reason = (
            "Automatic send is disabled because this dealer requires a human-verification check (Cloudflare/CAPTCHA), "
            "which automated tools cannot bypass. Use Fill Only (Review in Browser), focus Chrome, wait ~10 seconds, complete any check, and click Submit."
        )
    elif missing_req:
        auto_block_reason = f"Automatic send is disabled until required fields are filled: {', '.join(missing_req)}."
    elif over_limit:
        auto_block_reason = f"Automatic send is disabled because field(s) exceed site limits: {', '.join(over_limit)}."

    return {
        "status": "dynamic_form" if dynamic else "form_detected",
        "badge": badge,
        "form_url": form_url,
        "has_captcha": has_captcha,
        "access_denied": access_denied,
        "cross_origin_frames": cross_origin_frames,
        "note": note,
        "auto_submit_block_reason": auto_block_reason,
        "fields": rows,
        "missing_required_fields": missing_req,
        "required_checkboxes": required_checkboxes,
        "adjusted_fields": adjusted_notes,
        "over_limit_fields": over_limit,
        "ready_to_fill": bool(rows and not missing_req and not over_limit and not access_denied),
    }


def parse_html_form_fields(html_text: str, page_url: str, draft: dict[str, Any], contact: dict[str, str]) -> dict[str, Any]:
    """Parse HTML to detect contact forms, CAPTCHA gates, and mapped field values."""
    parser = _FormExtractor()
    parser.feed(html_text)
    has_captcha = bool(CAPTCHA_RE.search(html_text))
    best_fields: list[dict[str, Any]] = []
    for form in parser.forms:
        visible = [f for f in form["fields"] if not _is_honeypot_or_ignored(f)]
        roles = {_map_field_role(f, parser.labels_by_for.get(f["id"], ""), draft)[0] for f in visible}
        if roles & {"email", "first_name", "full_name", "message"} and len(visible) >= len(best_fields):
            best_fields = visible

    if not best_fields and parser.loose_fields:
        visible_loose = [f for f in parser.loose_fields if not _is_honeypot_or_ignored(f)]
        loose_roles = {_map_field_role(f, parser.labels_by_for.get(f["id"], ""), draft)[0] for f in visible_loose}
        if (loose_roles & {"email", "message"}) and len(visible_loose) >= 2:
            best_fields = visible_loose

    discovered_contact = ""
    if not best_fields:
        match = CONTACT_HREF_RE.search(html_text)
        if match:
            discovered_contact = urllib.parse.urljoin(page_url, match.group(1))

    if not best_fields:
        standard_roles = [
            ("first_name", "First Name", True),
            ("last_name", "Last Name", True),
            ("email", "Email", True),
            ("phone", "Phone", False),
            ("zip", "ZIP Code", False),
            ("message", "Comments / Message", False),
        ]
        preview_rows = []
        for role, label, req in standard_roles:
            raw_val = _raw_value_for_role(role, draft, contact, is_required=req)
            preview_rows.append(
                {
                    "role": role,
                    "label": label,
                    "box_name": label,
                    "name": role,
                    "value": _value_for_role(role, draft, contact, is_required=req),
                    "raw_char_count": len(raw_val),
                    "char_count": len(raw_val),
                    "max_length": 0,
                    "adjusted_for_limit": False,
                    "required": req,
                    "missing_required": bool(req and not raw_val),
                    "over_limit": False,
                }
            )
        return _build_inspect_summary(
            preview_rows,
            has_captcha,
            discovered_contact or page_url,
            dynamic=True,
            cross_origin_frames=parser.cross_origin_iframes,
        )

    rows = _build_role_rows_from_raw(
        [{**f, "label": parser.labels_by_for.get(f["id"], "")} for f in best_fields],
        draft,
        contact,
    )
    return _build_inspect_summary(rows, has_captcha, page_url, dynamic=False)


@lru_cache(maxsize=1)
def ssl_context() -> ssl.SSLContext:
    """Build a verified SSL context even on Python builds without a populated default cafile."""
    paths = ssl.get_default_verify_paths()
    if paths.cafile and Path(paths.cafile).exists():
        return ssl.create_default_context()
    if paths.openssl_cafile and Path(paths.openssl_cafile).exists():
        return ssl.create_default_context()
    with contextlib.suppress(ImportError):
        certifi = importlib.import_module("certifi")
        ca_bundle = Path(str(certifi.where()))
        if ca_bundle.exists():
            return ssl.create_default_context(cafile=str(ca_bundle))
    prefix = Path(sys.prefix).resolve()
    for base in (prefix, prefix.parent):
        ca_file = base / "usr" / "ssl" / "cert.pem"
        if ca_file.exists():
            return ssl.create_default_context(cafile=str(ca_file))
    return ssl.create_default_context()


def _browser_subprocess_env() -> dict[str, str] | None:
    """Restore real Windows USERPROFILE when launcher sandboxes override it away from LOCALAPPDATA."""
    if sys.platform != "win32":
        return None
    current_profile = os.environ.get("USERPROFILE", "").strip()
    local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
    if not local_app_data:
        return None
    local_path = Path(local_app_data)
    if current_profile and local_path.is_relative_to(Path(current_profile)):
        return None
    real_profile: Path | None = None
    home_drive = os.environ.get("HOMEDRIVE", "").strip()
    home_path = os.environ.get("HOMEPATH", "").strip()
    if home_drive and home_path:
        home_candidate = Path(f"{home_drive}{home_path}")
        if home_candidate.exists() and local_path.is_relative_to(home_candidate):
            real_profile = home_candidate
    if real_profile is None and len(local_path.parents) >= 2 and local_path.parent.parent.exists():
        real_profile = local_path.parent.parent
    if real_profile is None or str(real_profile).lower() == current_profile.lower():
        return None
    return {**os.environ, "USERPROFILE": str(real_profile), "HOME": str(real_profile)}


_FETCH_SERVER_HEADERS: dict[str, str] = {}


@lru_cache(maxsize=64)
def _fetch_html_cached(url: str, timeout_s: float = 8.0) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout_s, context=ssl_context()) as resp:
        _FETCH_SERVER_HEADERS[url] = str(resp.headers.get("Server") or "").strip().lower()
        return resp.read().decode("utf-8", "ignore")


def resolve_form_url(draft: dict[str, Any]) -> str:
    """Choose the best contact page URL (preferring dealer_contact_url over listing_url)."""
    return str(draft.get("dealer_contact_url") or draft.get("listing_url") or "").strip()


def _build_role_rows_from_raw(
    raw_fields: list[dict[str, Any]],
    draft: dict[str, Any],
    contact: dict[str, str],
) -> list[dict[str, Any]]:
    preview_rows: list[dict[str, Any]] = []
    seen_roles: set[str] = set()
    mapped: list[tuple[dict[str, Any], str, str, str]] = []
    for field in raw_fields:
        if _is_honeypot_or_ignored(field) or field.get("not_editable"):
            continue
        label_text = str(field.get("label", "")).strip()
        role, friendly = _map_field_role(field, label_text, draft)
        mapped.append((field, label_text, role, friendly))

    detected_roles = {item[2] for item in mapped}
    split_phone_parts = [f for f, _, r, _ in mapped if r == "phone" and int(f.get("max_length") or 0) in (3, 4)]
    split_phone_cap = sum(int(f.get("max_length") or 0) for f in split_phone_parts) if len(split_phone_parts) >= 2 else 0
    phone_required = any(
        role == "phone" and (field.get("required") or "*" in friendly or "*" in str(field.get("placeholder", "")))
        for field, _, role, friendly in mapped
    )
    for field, label_text, role, friendly in mapped:
        if role == "full_name" and {"first_name", "last_name"}.issubset(detected_roles):
            continue
        if role == "checkbox" and not field.get("required"):
            continue
        if role == "other" and not field.get("required"):
            continue
        if role in seen_roles and role != "other":
            continue
        seen_roles.add(role)
        max_len = split_phone_cap if (role == "phone" and split_phone_cap) else int(field.get("max_length") or 0)
        is_req = bool(field.get("required") or "*" in friendly or "*" in str(field.get("placeholder", "")))
        raw_val = _raw_value_for_role(role, draft, contact, is_required=is_req)
        privacy_blocked = False
        if role == "message" and phone_required:
            raw_val, _ = _email_only_form_message(draft, contact)
            fitted_val, adjusted = _email_only_form_message(draft, contact, max_len)
            privacy_blocked = not fitted_val
        else:
            fitted_val, adjusted = _fit_role_value(role, raw_val, max_len, draft, contact)
        missing_req = privacy_blocked or bool(is_req and role in ("first_name", "last_name", "full_name", "email", "phone", "zip", "message") and not raw_val)
        if privacy_blocked:
            display_val = "[Too short for an email-only quote request. Email the dealer directly or skip this form.]"
        elif missing_req:
            display_val = f"[Required by dealer: add {friendly.replace('*', '').strip()} above]"
        elif fitted_val:
            display_val = fitted_val
        else:
            display_val = _value_for_role(role, draft, contact, is_required=is_req)
        preview_rows.append(
            {
                "role": role,
                "label": friendly,
                "box_name": _make_box_hint(field, label_text, role),
                "name": field.get("name") or field.get("id") or role,
                "value": fitted_val if role == "phone" and not missing_req else display_val,
                "value_note": "No text goes in this optional box." if role == "phone" and not is_req and not fitted_val else "",
                "raw_char_count": len(raw_val),
                "char_count": len(fitted_val) if fitted_val else 0,
                "max_length": max_len,
                "adjusted_for_limit": adjusted,
                "required": is_req,
                "missing_required": missing_req,
                "over_limit": bool(max_len > 0 and len(fitted_val) > max_len),
            }
        )
    if phone_required and "message" not in detected_roles:
        preview_rows.append({
            "role": "message", "label": "Email-only request", "box_name": "No message box", "name": "message",
            "value": "[No place to ask for email-only contact. Email the dealer directly or skip this form.]",
            "raw_char_count": 0, "char_count": 0, "max_length": 0, "adjusted_for_limit": False,
            "required": True, "missing_required": True, "over_limit": False,
        })
    return preview_rows


class _CdpConnection:
    """Minimal raw RFC 6455 WebSocket client for Chromium DevTools Protocol."""

    def __init__(self, ws_url: str, timeout_s: float = 5.0) -> None:
        parsed = urllib.parse.urlparse(ws_url)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or 80
        path = parsed.path or "/"
        ws_key = base64.b64encode(os.urandom(16)).decode("ascii")
        req = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {ws_key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        ).encode("ascii")
        self.sock = socket.create_connection((host, port), timeout=timeout_s)
        self.sock.sendall(req)
        resp_buf = b""
        while b"\r\n\r\n" not in resp_buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise RuntimeError("WebSocket handshake closed unexpectedly.")
            resp_buf += chunk
        accept_expected = base64.b64encode(
            hashlib.sha1((ws_key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode("ascii")).digest()
        ).decode("ascii")
        if accept_expected not in resp_buf.decode("latin1", "ignore"):
            raise RuntimeError("Browser WebSocket upgrade was rejected.")
        self._seq = 0
        self.dialog_messages: list[str] = []

    def close(self) -> None:
        self.sock.close()

    def _recv_exact(self, size: int) -> bytes:
        out = bytearray()
        while len(out) < size:
            part = self.sock.recv(size - len(out))
            if not part:
                raise RuntimeError("WebSocket closed while reading response.")
            out.extend(part)
        return bytes(out)

    def _send_ws_frame(self, opcode: int, payload: bytes) -> None:
        mask = os.urandom(4)
        header = bytearray([0x80 | (opcode & 0x0F)])
        length = len(payload)
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header.extend(length.to_bytes(2, "big"))
        else:
            header.append(0x80 | 127)
            header.extend(length.to_bytes(8, "big"))
        header.extend(mask)
        masked = bytes(byte ^ mask[idx % 4] for idx, byte in enumerate(payload))
        self.sock.sendall(bytes(header) + masked)

    def _send_command_async(self, method: str, params: dict[str, Any] | None = None) -> int:
        self._seq += 1
        call_id = self._seq
        payload = json.dumps({"id": call_id, "method": method, "params": params or {}}).encode("utf-8")
        self._send_ws_frame(0x1, payload)
        return call_id

    def _handle_async_event(self, msg: dict[str, Any]) -> None:
        if msg.get("method") == "Page.javascriptDialogOpening":
            params = msg.get("params") or {}
            dialog_text = str(params.get("message", "")).strip()
            if dialog_text and dialog_text not in self.dialog_messages:
                self.dialog_messages.append(dialog_text)
            # Dismiss alert/confirm/beforeunload immediately so Chrome's renderer never stalls dead.
            self._send_command_async("Page.handleJavaScriptDialog", {"accept": True})

    def call(self, method: str, params: dict[str, Any] | None = None) -> Any:
        call_id = self._send_command_async(method, params)
        while True:
            b1, b2 = self._recv_exact(2)
            opcode = b1 & 0x0F
            plen = b2 & 0x7F
            if plen == 126:
                plen = int.from_bytes(self._recv_exact(2), "big")
            elif plen == 127:
                plen = int.from_bytes(self._recv_exact(8), "big")
            if b2 & 0x80:
                rmask = self._recv_exact(4)
                frame = bytes(byte ^ rmask[idx % 4] for idx, byte in enumerate(self._recv_exact(plen)))
            else:
                frame = self._recv_exact(plen)
            if opcode == 0x8:
                raise RuntimeError("Browser closed debugging socket.")
            if opcode == 0x9:
                self._send_ws_frame(0xA, frame)
                continue
            if opcode == 0xA:
                continue
            msg = json.loads(frame.decode("utf-8"))
            if "method" in msg and "id" not in msg:
                self._handle_async_event(msg)
                continue
            if msg.get("id") == call_id:
                return msg.get("result")

    def eval(self, expr: str) -> Any:
        result = self.call("Runtime.evaluate", {"expression": expr, "returnByValue": True})
        return (result or {}).get("result", {}).get("value")

    def click_point(self, x_pos: int, y_pos: int) -> None:
        self.call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x_pos, "y": y_pos})
        self.call(
            "Input.dispatchMouseEvent",
            {"type": "mousePressed", "x": x_pos, "y": y_pos, "button": "left", "clickCount": 1},
        )
        self.call(
            "Input.dispatchMouseEvent",
            {"type": "mouseReleased", "x": x_pos, "y": y_pos, "button": "left", "clickCount": 1},
        )


def _deny_browser_permissions(cdp: _CdpConnection) -> None:
    """Block geolocation and notification browser prompts via DevTools before page scripts trigger them."""
    for perm_name in ("geolocation", "notifications"):
        try:
            cdp.call("Browser.setPermission", {"permission": {"name": perm_name}, "setting": "denied"})
        except (OSError, RuntimeError, ValueError):
            continue


def _reveal_dealer_form_modals(cdp: _CdpConnection, *, background_tab: bool = False) -> None:
    """Click progressive CTA, tab, and department modal buttons so hidden contact inputs render visibly."""
    for regex_src in (
        "^(send us a message|confirm availability|check availability|get quote|get e-?price|e-?price|message us|email us|inquire|request info|contact sales)$",
        "^(sales|internet sales|new car sales|general inquiry)$",
    ):
        probe = cdp.eval(_collect_inputs_script())
        if isinstance(probe, dict) and probe.get("hasFormInputs"):
            return
        coords = cdp.eval(f"""(() => {{
  const rx = new RegExp({json.dumps(regex_src)}, "i");
  const candidates = Array.from(document.querySelectorAll("button, [role='tab'], [role='button'], a"));
  const target = candidates.find(el => {{
    if (el.closest("header, nav, footer")) return false;
    const href = (el.getAttribute("href") || "").trim();
    if (el.tagName === "A" && href && href !== "#" && !href.startsWith("#") && !href.startsWith("javascript:") && href === location.pathname) return false;
    const text = (el.textContent || "").replace(/\\s+/g, " ").trim();
    const cs = window.getComputedStyle(el);
    const rect = el.getBoundingClientRect();
    return rect.width > 12 && rect.height > 12 && cs.visibility !== "hidden" && cs.display !== "none" && rx.test(text);
  }});
  if (!target) return null;
  target.scrollIntoView({{ block: "center" }});
  if ({'true' if background_tab else 'false'}) {{
    target.click();
    return {{ clicked: true }};
  }}
  const box = target.getBoundingClientRect();
  return {{ x: Math.round(box.left + box.width / 2), y: Math.round(box.top + box.height / 2) }};
}})()""")
        if isinstance(coords, dict) and coords.get("clicked"):
            time.sleep(1.5)
        elif isinstance(coords, dict) and coords.get("x") and coords.get("y"):
            cdp.click_point(int(coords["x"]), int(coords["y"]))
            time.sleep(1.5)


def _collect_inputs_script() -> str:
    return f"""(() => {{
  const honeypots = {json.dumps(list(HONEYPOT_TOKENS))};
  const out = [];
  let crossOriginFrames = 0;
  const resolveLabel = (el, root) => {{
    if (el.id) {{
      const lbl = root.querySelector(`label[for="${{CSS.escape(el.id)}}"]`) || document.querySelector(`label[for="${{CSS.escape(el.id)}}"]`);
      if (lbl) return (lbl.textContent || "").replace(/\\s+/g, " ").trim();
    }}
    if (el.labels?.[0]) return (el.labels[0].textContent || "").replace(/\\s+/g, " ").trim();
    let cur = el.parentElement;
    for (let depth = 0; cur && depth < 3; depth += 1, cur = cur.parentElement) {{
      const nearby = cur.querySelector("label:not([for])");
      if (nearby && cur.querySelectorAll("input:not([type=hidden]), textarea, select").length <= (el.tagName === "SELECT" ? 2 : 1)) {{
        return (nearby.textContent || "").replace(/\\s+/g, " ").trim();
      }}
    }}
    return "";
  }};
  const walk = (root) => {{
    for (const el of root.querySelectorAll("input, textarea, select")) {{
      const ftype = (el.type || (el.tagName === "TEXTAREA" ? "textarea" : el.tagName === "SELECT" ? "select" : "text")).toLowerCase();
      if (["hidden", "submit", "button", "reset", "image", "file"].includes(ftype)) continue;
      const rect = el.getBoundingClientRect();
      const cs = window.getComputedStyle(el);
      if (rect.width < 4 || rect.height < 4 || rect.right <= 2 || rect.left < -50) continue;
      if (cs.opacity === "0" || cs.visibility === "hidden" || cs.display === "none") continue;
      const hay = `${{el.name || ""}} ${{el.id || ""}} ${{el.placeholder || ""}} ${{el.getAttribute("aria-label") || ""}}`.toLowerCase();
      if (honeypots.some(tok => hay.includes(tok)) || hay.includes("friend") || hay.includes("search")) continue;
      const labelText = resolveLabel(el, root);
      const attrMax = parseInt(el.getAttribute("data-val-length-max") || el.getAttribute("ng-maxlength") || "0", 10) || 0;
      const rawMax = el.maxLength && el.maxLength > 0 && el.maxLength < 100000 ? el.maxLength : attrMax;
      const options = el.tagName === "SELECT"
        ? Array.from(el.options || []).slice(0, 60).map(o => ({{ value: o.value || "", text: (o.textContent || "").replace(/\\s+/g, " ").trim() }}))
        : undefined;
      out.push({{
        tag: el.tagName.toLowerCase(),
        type: ftype,
        name: el.name || "",
        id: el.id || "",
        placeholder: el.placeholder || "",
        aria_label: el.getAttribute("aria-label") || "",
        autocomplete: (el.getAttribute("autocomplete") || "").toLowerCase(),
        label: labelText,
        max_length: rawMax,
        options,
        required: Boolean(el.required || el.getAttribute("aria-required") === "true" || (el.placeholder || "").includes("*") || labelText.includes("*")),
      }});
    }}
    for (const host of root.querySelectorAll("*")) {{
      if (host.shadowRoot) walk(host.shadowRoot);
    }}
    for (const frame of root.querySelectorAll("iframe")) {{
      try {{
        if (frame.contentDocument) walk(frame.contentDocument);
      }} catch (_err) {{
        const fsrc = (frame.getAttribute("src") || "").toLowerCase();
        if (fsrc.startsWith("http") && !/recaptcha|hcaptcha|turnstile|googletagmanager|doubleclick|youtube/i.test(fsrc)) {{
          crossOriginFrames += 1;
        }}
      }}
    }}
  }};
  walk(document);
  const hasCaptcha = Boolean(document.querySelector("iframe[src*='recaptcha'], iframe[src*='hcaptcha'], iframe[src*='turnstile'], .g-recaptcha, .cf-turnstile"));
  const hasFormInputs = out.some(item => {{
    const text = `${{item.name}} ${{item.id}} ${{item.placeholder}} ${{item.aria_label}} ${{item.autocomplete}} ${{item.label}}`.toLowerCase();
    return item.type === "email" || item.tag === "textarea" || text.includes("first") || text.includes("comment") || text.includes("message") || text.includes("given-name");
  }});
  return {{ fields: out, hasCaptcha, hasFormInputs, crossOriginFrames }};
}})()"""


def find_chromium_executable() -> str | None:
    """Locate Chrome, Edge, or Chromium executable across Windows and POSIX hosts."""
    if sys.platform == "win32":
        for env_key in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
            root = os.environ.get(env_key, "")
            if not root:
                continue
            for rel in (
                "Google\\Chrome\\Application\\chrome.exe",
                "Microsoft\\Edge\\Application\\msedge.exe",
            ):
                candidate = Path(root) / rel
                if candidate.exists():
                    return str(candidate)
    return shutil.which("msedge") or shutil.which("google-chrome") or shutil.which("chromium")


def _wait_for_cdp_ws_url(
    port: int,
    attempts: int = 25,
    cancel_event: threading.Event | None = None,
    proc: subprocess.Popen[bytes] | None = None,
) -> str:
    """Poll Chrome's local debugging JSON endpoint until a page WebSocket URL is available."""
    for _ in range(attempts):
        if cancel_event is not None and cancel_event.is_set():
            return ""
        exited = proc is not None and proc.poll() is not None
        try:
            with contextlib.closing(http.client.HTTPConnection("127.0.0.1", port, timeout=0.35)) as conn:
                conn.request("GET", "/json")
                res = conn.getresponse()
                if res.status == 200:
                    tabs = json.loads(res.read().decode("utf-8"))
                    page_tab = next((tab for tab in tabs if tab.get("type") == "page" and tab.get("webSocketDebuggerUrl")), None)
                    if page_tab:
                        return str(page_tab["webSocketDebuggerUrl"])
        except (OSError, http.client.HTTPException, ValueError):
            if exited:
                return ""
            time.sleep(0.2)
            continue
        if exited:
            return ""
        time.sleep(0.2)
    return ""


def _open_tab_on_debug_port(port: int, target_url: str) -> str:
    """Open a new tab inside an already-running Chrome debugging session."""
    try:
        with contextlib.closing(http.client.HTTPConnection("127.0.0.1", port, timeout=1.5)) as conn:
            conn.request("PUT", f"/json/new?{urllib.parse.quote(target_url, safe='')}")
            res = conn.getresponse()
            if res.status == 200:
                created = json.loads(res.read().decode("utf-8"))
                return str(created.get("webSocketDebuggerUrl", ""))
    except (OSError, http.client.HTTPException, ValueError):
        return ""
    return ""


def _close_single_cdp_target(ws_url: str, host: str, port: int, target_id: str) -> bool:
    """Clear beforeunload guards and close one Chrome tab target via CDP or /json/close."""
    closed = False
    with contextlib.suppress(OSError, RuntimeError, ValueError):
        cdp = _CdpConnection(ws_url, timeout_s=0.6)
        try:
            with contextlib.suppress(AttributeError, OSError, RuntimeError, ValueError):
                cdp.eval("window.onbeforeunload = null; undefined")
            resp = cdp.call("Target.closeTarget", {"targetId": target_id})
            closed = bool(isinstance(resp, dict) and resp.get("success", True))
        finally:
            cdp.close()
    if closed:
        return True
    try:
        with contextlib.closing(http.client.HTTPConnection(host, port, timeout=0.6)) as conn:
            conn.request("GET", f"/json/close/{urllib.parse.quote(target_id, safe='')}")
            res = conn.getresponse()
            return 200 <= res.status < 300
    except (OSError, http.client.HTTPException, ValueError):
        return False


def close_browser_tabs(ws_urls: Iterable[str]) -> int:
    """Close tracked CarFinder dealer-form Chrome tabs cleanly without touching unrelated browser windows."""
    by_endpoint: dict[tuple[str, int], list[tuple[str, str]]] = {}
    seen_urls: set[str] = set()
    for raw_url in ws_urls:
        ws_url = str(raw_url or "").strip()
        if not ws_url or ws_url in seen_urls:
            continue
        seen_urls.add(ws_url)
        parsed = urllib.parse.urlparse(ws_url)
        port = parsed.port
        if not port or "/devtools/page/" not in parsed.path:
            continue
        host = parsed.hostname or "127.0.0.1"
        target_id = parsed.path.rstrip("/").rsplit("/", 1)[-1]
        if target_id:
            by_endpoint.setdefault((host, port), []).append((ws_url, target_id))

    closed_count = 0
    prof_dir = Path(tempfile.gettempdir()) / "carfinder_form_browser"
    port_marker = prof_dir / "carfinder_debug_port.txt"
    active_port_file = prof_dir / "DevToolsActivePort"

    for (host, port), targets in by_endpoint.items():
        open_ids: set[str] | None = None
        try:
            with contextlib.closing(http.client.HTTPConnection(host, port, timeout=0.6)) as conn:
                conn.request("GET", "/json/list")
                res = conn.getresponse()
                if res.status != 200:
                    continue
                tabs = json.loads(res.read().decode("utf-8"))
                open_ids = {str(tab.get("id") or "") for tab in tabs if isinstance(tab, dict)}
        except (OSError, http.client.HTTPException, ValueError):
            continue

        for ws_url, target_id in targets:
            if open_ids is not None and target_id not in open_ids:
                continue
            if _close_single_cdp_target(ws_url, host, port, target_id):
                closed_count += 1

        remaining_pages = True
        try:
            with contextlib.closing(http.client.HTTPConnection(host, port, timeout=0.5)) as conn:
                conn.request("GET", "/json/list")
                res = conn.getresponse()
                if res.status == 200:
                    rem = json.loads(res.read().decode("utf-8"))
                    remaining_pages = any(isinstance(t, dict) and t.get("type") == "page" for t in rem)
                else:
                    remaining_pages = False
        except (OSError, http.client.HTTPException, ValueError):
            remaining_pages = False
        if not remaining_pages and port_marker.exists():
            with contextlib.suppress(OSError, ValueError):
                if int(port_marker.read_text(encoding="utf-8").splitlines()[0].strip()) == port:
                    port_marker.unlink(missing_ok=True)
                    active_port_file.unlink(missing_ok=True)
    return closed_count


def _detect_page_gate_script() -> str:
    """Detect full-page anti-bot verification or WAF Access Denied interstitials without form inputs."""
    return """(() => {
  const title = (document.title || "").trim();
  const text = (document.body ? document.body.innerText : "").replace(/\\s+/g, " ").trim();
  const hasInputs = Boolean(document.querySelector(
    "form input:not([type=hidden]), form textarea, .dealerOnform input:not([type=hidden]), .dealerOnform textarea"
  ));
  const accessDenied = !hasInputs && (
    /^access denied$/i.test(title) ||
    /you don't have permission to access|errors\\.edgesuite\\.net/i.test(text)
  );
  const verification = !hasInputs && (
    /^just a moment\\.{0,3}$/i.test(title) ||
    /performing security verification|verify you are human|checking your browser before accessing/i.test(text) ||
    Boolean(document.querySelector("#challenge-running, #challenge-form, iframe[src*='turnstile'], .cf-turnstile"))
  );
  return { accessDenied, verification };
})()"""


@lru_cache(maxsize=64)
def _probe_dynamic_form_via_browser(target_url: str) -> tuple[tuple[tuple[str, Any], ...], bool, int, bool]:
    """Use headless Chromium briefly to detect JS/modal-rendered contact form fields or WAF gates."""
    browser_exe = find_chromium_executable()
    if not browser_exe or not target_url.startswith("https://"):
        return (), False, 0, False
    port = _reserve_free_port()
    prof_dir = Path(tempfile.mkdtemp(prefix="carfinder_probe_"))
    browser_env = _browser_subprocess_env()
    proc = subprocess.Popen(
        [
            browser_exe,
            "--headless=new",
            "--deny-permission-prompts",
            "--disable-notifications",
            "--disable-geolocation",
            "--use-fake-ui-for-media-stream",
            "--window-size=1280,900",
            "--remote-allow-origins=*",
            f"--remote-debugging-port={port}",
            f"--user-data-dir={prof_dir}",
            "--no-first-run",
            target_url,
        ],
        env=browser_env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
    )
    try:
        ws_url = _wait_for_cdp_ws_url(port, attempts=25, proc=proc)
        if not ws_url:
            return (), False, 0, False
        cdp = _CdpConnection(ws_url)
        _deny_browser_permissions(cdp)
        try:
            cdp.eval(_dismiss_cookie_banners_script())
            cta_probe = (
                "Boolean(Array.from(document.querySelectorAll('a,button,[role=tab],[role=button]')).find(el => "
                "!el.closest('header,nav,footer') && "
                "/^(send us a message|confirm availability|check availability|get quote|get e-?price|e-?price|message us|email us|inquire|request info|contact sales)$/i"
                ".test((el.textContent||'').replace(/\\s+/g,' ').trim()) && el.getBoundingClientRect().width > 12))"
            )
            loaded_steps = 0
            for _ in range(36):
                page_meta = cdp.eval("({href: location.href, rs: document.readyState})")
                if isinstance(page_meta, dict) and page_meta.get("href") == "about:blank":
                    time.sleep(0.25)
                    continue
                if isinstance(page_meta, dict) and page_meta.get("rs") == "loading":
                    time.sleep(0.25)
                    continue
                gate = cdp.eval(_detect_page_gate_script())
                if isinstance(gate, dict):
                    if gate.get("accessDenied"):
                        return (), False, 0, True
                    if gate.get("verification") and loaded_steps >= 4:
                        return (), True, 0, False
                if loaded_steps in (2, 8, 16):
                    cdp.eval(_dismiss_cookie_banners_script())
                probe = cdp.eval(_collect_inputs_script())
                if isinstance(probe, dict) and probe.get("hasFormInputs"):
                    break
                if cdp.eval(cta_probe):
                    break
                loaded_steps += 1
                time.sleep(0.25)
            cdp.eval(_dismiss_cookie_banners_script())
            _reveal_dealer_form_modals(cdp)
            end_gate = cdp.eval(_detect_page_gate_script())
            if isinstance(end_gate, dict):
                if end_gate.get("accessDenied"):
                    return (), False, 0, True
                if end_gate.get("verification"):
                    return (), True, 0, False
            final_probe = cdp.eval(_collect_inputs_script())
            if isinstance(final_probe, dict):
                frozen_list = []
                for field in final_probe.get("fields", []):
                    norm = {}
                    for field_key, field_val in field.items():
                        if field_key == "options" and isinstance(field_val, list):
                            norm[field_key] = tuple(
                                (str(opt.get("value", "")), str(opt.get("text", "")))
                                for opt in field_val
                                if isinstance(opt, dict)
                            )
                        else:
                            norm[field_key] = field_val
                    frozen_list.append(tuple(sorted(norm.items())))
                return tuple(frozen_list), bool(final_probe.get("hasCaptcha", False)), int(final_probe.get("crossOriginFrames", 0)), False
        finally:
            cdp.close()
    except (OSError, RuntimeError, ValueError):
        return (), False, 0, False
    finally:
        proc.kill()
        shutil.rmtree(prof_dir, ignore_errors=True)
    return (), False, 0, False


def inspect_contact_form(draft: dict[str, Any], contact: dict[str, str]) -> dict[str, Any]:
    """Fetch and inspect a dealer's contact form, returning mapped box-by-box preview data."""
    target_url = resolve_form_url(draft)
    if not target_url.startswith("https://"):
        return {
            "status": "no_url",
            "badge": "No Contact URL",
            "form_url": "",
            "has_captcha": False,
            "access_denied": False,
            "note": "No dealer listing or contact page link was found for this draft.",
            "fields": [],
        }
    try:
        html_text = _fetch_html_cached(target_url)
    except (OSError, urllib.error.URLError):
        html_text = ""

    parsed = parse_html_form_fields(html_text, target_url, draft, contact)
    if parsed["status"] == "dynamic_form" and parsed["form_url"] != target_url:
        try:
            sub_html = _fetch_html_cached(parsed["form_url"])
            parsed = parse_html_form_fields(sub_html, parsed["form_url"], draft, contact)
        except (OSError, urllib.error.URLError):
            return parsed

    prior_block = str(draft.get("form_block_reason") or "").strip().lower()
    is_cloudflare = "cloudflare" in _FETCH_SERVER_HEADERS.get(parsed["form_url"], "")
    if parsed["status"] == "dynamic_form" or (is_cloudflare and not parsed["has_captcha"] and not prior_block):
        frozen_fields, dyn_captcha, cross_frames, dyn_denied = _probe_dynamic_form_via_browser(parsed["form_url"])
        if parsed["status"] == "dynamic_form" and frozen_fields:
            raw_fields = []
            for pairs in frozen_fields:
                item = dict(pairs)
                if isinstance(item.get("options"), tuple):
                    item["options"] = [{"value": v, "text": t} for v, t in item["options"]]
                raw_fields.append(item)
            rows = _build_role_rows_from_raw(raw_fields, draft, contact)
            if rows:
                return _build_inspect_summary(
                    rows,
                    bool(parsed["has_captcha"] or dyn_captcha or prior_block == "captcha"),
                    parsed["form_url"],
                    dynamic=False,
                    cross_origin_frames=cross_frames,
                    access_denied=bool(dyn_denied or prior_block == "access_denied"),
                )
        if dyn_denied or dyn_captcha or cross_frames > int(parsed.get("cross_origin_frames", 0)):
            return _build_inspect_summary(
                parsed["fields"],
                bool(parsed["has_captcha"] or dyn_captcha or prior_block == "captcha"),
                parsed["form_url"],
                dynamic=parsed["status"] == "dynamic_form",
                cross_origin_frames=cross_frames,
                access_denied=bool(dyn_denied or prior_block == "access_denied"),
            )
    if prior_block in ("captcha", "access_denied"):
        return _build_inspect_summary(
            parsed["fields"],
            bool(parsed["has_captcha"] or prior_block == "captcha"),
            parsed["form_url"],
            dynamic=parsed["status"] == "dynamic_form",
            cross_origin_frames=int(parsed.get("cross_origin_frames", 0)),
            access_denied=bool(parsed.get("access_denied") or prior_block == "access_denied"),
        )
    return parsed


def inspect_all_contact_forms(drafts: list[dict[str, Any]], contact: dict[str, str]) -> dict[str, Any]:
    """Inspect all form-only drafts in parallel and summarize readiness and limits."""
    targets = [d for d in drafts if not str(d.get("to_email", "")).strip() and d.get("status") != "sent"]
    results: dict[str, dict[str, Any]] = {}
    if targets:
        with ThreadPoolExecutor(max_workers=3) as pool:
            futs = {str(d.get("listing_id", "")): pool.submit(inspect_contact_form, d, contact) for d in targets}
            for lid, fut in futs.items():
                try:
                    results[lid] = fut.result()
                except Exception as exc:  # noqa: BLE001
                    results[lid] = {
                        "status": "error",
                        "badge": "Check Failed",
                        "form_url": "",
                        "has_captcha": False,
                        "note": str(exc),
                        "fields": [],
                        "missing_required_fields": [],
                        "adjusted_fields": [],
                        "over_limit_fields": [],
                        "ready_to_fill": False,
                    }
    ready = sum(1 for item in results.values() if item.get("ready_to_fill"))
    needs_phone = sum(1 for item in results.values() if any("phone" in m.lower() for m in item.get("missing_required_fields", [])))
    shortened = sum(1 for item in results.values() if item.get("adjusted_fields"))
    return {
        "results": results,
        "summary": {
            "checked": len(results),
            "ready": ready,
            "needs_phone": needs_phone,
            "shortened": shortened,
        },
    }


def _reserve_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _ws_connect_and_eval(ws_url: str, js_expr: str) -> Any:
    """Send one CDP Runtime.evaluate message over raw RFC 6455 WebSocket without third-party libs."""
    cdp = _CdpConnection(ws_url)
    try:
        return cdp.eval(js_expr)
    finally:
        cdp.close()


_AUTOFILL_BODY_JS = """
(() => {
  const cfg = __CFG_JSON__;
  const inputs = [];
  const collectRoots = (root) => {
    for (const el of root.querySelectorAll("input, textarea, select")) inputs.push({ el, root });
    for (const host of root.querySelectorAll("*")) {
      if (host.shadowRoot) collectRoots(host.shadowRoot);
    }
    for (const frame of root.querySelectorAll("iframe")) {
      try {
        if (frame.contentDocument) collectRoots(frame.contentDocument);
      } catch (_err) {
        /* Ignore cross-origin frame */
      }
    }
  };
  collectRoots(document);

  const visibleCandidates = inputs.filter(pair => {
    const el = pair.el;
    const ftype = (el.type || el.tagName || "").toLowerCase();
    if (["hidden", "submit", "button", "reset", "image", "file"].includes(ftype)) return false;
    const rect = el.getBoundingClientRect();
    const cs = window.getComputedStyle(el);
    if (rect.width < 4 || rect.height < 4 || rect.right <= 2 || rect.left < -50) return false;
    if (cs.opacity === "0" || cs.visibility === "hidden" || cs.display === "none") return false;
    const hay = `${el.name || ""} ${el.id || ""} ${el.placeholder || ""} ${el.getAttribute("aria-label") || ""}`.toLowerCase();
    if (cfg.honeypots.some(tok => hay.includes(tok)) || hay.includes("friend") || hay.includes("search")) return false;
    return true;
  });

  const hasSplitName = visibleCandidates.some(pair => {
    const auto = (pair.el.getAttribute("autocomplete") || "").toLowerCase();
    const h = `${pair.el.name || ""} ${pair.el.id || ""} ${pair.el.placeholder || ""}`.toLowerCase();
    return auto.includes("given-name") || auto.includes("family-name") || h.includes("first") || h.includes("last");
  });

  const pickCompactMessage = (maxLen, phoneRequired) => {
    const raw = phoneRequired ? cfg.email_only_message : cfg.message;
    const presets = phoneRequired ? cfg.email_only_presets : cfg.message_presets;
    if (!maxLen || raw.length <= maxLen) return raw;
    for (const k of ["500", "400", "300", "250"]) {
      const cand = presets[k] || "";
      if (cand && cand.length <= maxLen) return cand;
    }
    if (phoneRequired) {
      const shortRequest = `${cfg.short_email_only_notice}\\n\\nOTD quote?`;
      const withVin = cfg.vin ? `${shortRequest} VIN: ${cfg.vin}` : shortRequest;
      if (withVin.length <= maxLen) return withVin;
      if (shortRequest.length <= maxLen) return shortRequest;
      return cfg.short_email_only_notice.length <= maxLen ? cfg.short_email_only_notice : "";
    }
    return (presets["250"] || raw).slice(0, maxLen).trimEnd();
  };

  const filled = [];
  const missingRequired = [];
  const radioSelected = new Set();
  const hasCaptcha = Boolean(document.querySelector("iframe[src*='recaptcha'], iframe[src*='hcaptcha'], iframe[src*='turnstile'], .g-recaptcha, .cf-turnstile"));
  const setNative = (el, val) => {
    el.dispatchEvent(new FocusEvent("focus", { bubbles: false }));
    el.dispatchEvent(new FocusEvent("focusin", { bubbles: true }));
    if (!cfg.background_tab) el.focus();
    const proto = el.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype : el.tagName === "SELECT" ? HTMLSelectElement.prototype : HTMLInputElement.prototype;
    const desc = Object.getOwnPropertyDescriptor(proto, "value");
    if (el.tagName === "SELECT") {
      const opts = Array.from(el.options || []);
      const optIdx = opts.findIndex(o => o.value === val);
      if (optIdx >= 0) {
        opts[optIdx].selected = true;
        el.selectedIndex = optIdx;
      }
    }
    if (desc && desc.set) desc.set.call(el, val);
    else el.value = val;
    el.dispatchEvent(new Event("input", { bubbles: true }));
    el.dispatchEvent(new Event("change", { bubbles: true }));
    if (!cfg.background_tab) el.blur();
    el.dispatchEvent(new FocusEvent("blur", { bubbles: false }));
    el.dispatchEvent(new FocusEvent("focusout", { bubbles: true }));
  };

  const escRx = (s) => String(s || "").replace(/[.*+?^${}()|[\\]\\\\]/g, "\\\\$&");
  const resolveLabel = (el, root) => {
    if (el.id) {
      const l = root.querySelector(`label[for="${CSS.escape(el.id)}"]`) || document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
      if (l) return l.textContent || "";
    }
    if (el.labels?.[0]) return (el.labels[0].textContent || "").replace(/\\s+/g, " ").trim();
    let cur = el.parentElement;
    for (let depth = 0; cur && depth < 3; depth += 1, cur = cur.parentElement) {
      const nearby = cur.querySelector("label:not([for])");
      if (nearby && cur.querySelectorAll("input:not([type=hidden]), textarea, select").length <= (el.tagName === "SELECT" ? 2 : 1)) {
        return (nearby.textContent || "").replace(/\\s+/g, " ").trim();
      }
    }
    return "";
  };

  const pickSelectOption = (el, roleKey) => {
    const opts = Array.from(el.options || []).filter(o => !o.disabled);
    const nonPlaceholder = opts.filter(o => {
      const t = (o.text || "").trim();
      return (o.value || "").trim() !== "" || (t && !/^(select|choose|pick|--)/i.test(t));
    });
    if (roleKey === "preferred_contact") {
      return nonPlaceholder.find(o => /email/i.test(o.text) || /email/i.test(o.value)) || null;
    }
    if (roleKey === "department") {
      return nonPlaceholder.find(o => /^sales$/i.test(o.text.trim()) || /^sales$/i.test(o.value.trim()))
        || nonPlaceholder.find(o => /^(new\\s*(car|vehicle)?\\s*sales|internet\\s*sales)$/i.test(o.text.trim()))
        || nonPlaceholder.find(o => /sales/i.test(o.text) && !/parts|service|collision|body/i.test(o.text))
        || null;
    }
    if (roleKey === "make" && cfg.make) {
      const rxExact = new RegExp(`^${escRx(cfg.make)}$`, "i");
      const rxWord = new RegExp(`\\\\b${escRx(cfg.make)}\\\\b`, "i");
      return nonPlaceholder.find(o => rxExact.test(o.text.trim()) || rxExact.test(o.value.trim()))
        || nonPlaceholder.find(o => rxWord.test(o.text) || rxWord.test(o.value))
        || null;
    }
    if (roleKey === "model" && Array.isArray(cfg.models) && cfg.models.length) {
      const eligible = nonPlaceholder.filter(o => cfg.is_phev || !/plug-?in|phev|prime/i.test(o.text));
      for (const candidate of cfg.models) {
        const rxExact = new RegExp(`^${escRx(candidate)}$`, "i");
        const rxWord = new RegExp(`\\\\b${escRx(candidate)}\\\\b`, "i");
        const match = eligible.find(o => rxExact.test(o.text.trim()) || rxExact.test(o.value.trim()))
          || eligible.find(o => rxWord.test(o.text) || rxWord.test(o.value));
        if (match) return match;
      }
      return null;
    }
    if (roleKey === "year" && cfg.year) {
      const rxExact = new RegExp(`^${escRx(cfg.year)}$`, "i");
      return nonPlaceholder.find(o => rxExact.test(o.text.trim()) || rxExact.test(o.value.trim())) || null;
    }
    return null;
  };

  const classifySelectRole = (el, hay) => {
    const opts = Array.from(el.options || []);
    const optTexts = opts.map(o => (o.text || o.value || "").replace(/\\s+/g, " ").trim());
    const firstOpt = (optTexts[0] || "").toLowerCase();
    const selHay = `${hay} ${firstOpt}`;
    if (selHay.includes("preferred") && selHay.includes("contact")) return "preferred_contact";
    if (
      selHay.includes("department")
      || selHay.includes("formtype")
      || selHay.includes("inquiry type")
      || optTexts.some(t => /^(new\\s*(car|vehicle)?\\s*sales|internet\\s*sales|sales)$/i.test(t))
    ) {
      return "department";
    }
    const makeHits = (cfg.known_makes || []).filter(m =>
      optTexts.some(t => new RegExp(`^${escRx(m)}$`, "i").test(t))
    ).length;
    if (((/\b(make|brand)\b/.test(selHay) && !/\bmodel\b/.test(selHay)) || makeHits >= 2)) {
      return "make";
    }
    const hasModelOpt = Array.isArray(cfg.models) && cfg.models.some(m =>
      optTexts.some(t => new RegExp(`\\\\b${escRx(m)}\\\\b`, "i").test(t))
    );
    if (/\bmodel\b/.test(selHay) || hasModelOpt) return "model";
    if (/\byear\b/.test(selHay) && optTexts.some(t => /^(2026|2027)$/.test(t))) return "year";
    return "";
  };

  const fields = visibleCandidates.map(pair => {
    const el = pair.el;
    const root = pair.root;
    const ftype = (el.type || "").toLowerCase();
    const lbl = resolveLabel(el, root);
    const autoAttr = (el.getAttribute("autocomplete") || "").toLowerCase();
    const autoTokens = new Set(autoAttr.split(/\\s+/).filter(Boolean));
    const hay = `${el.name || ""} ${el.id || ""} ${el.placeholder || ""} ${el.getAttribute("aria-label") || ""} ${lbl}`.toLowerCase();
    const attrMax = parseInt(el.getAttribute("data-val-length-max") || el.getAttribute("ng-maxlength") || "0", 10) || 0;
    const maxLen = el.maxLength && el.maxLength > 0 && el.maxLength < 100000 ? el.maxLength : attrMax;
    const isReq = Boolean(el.required || el.classList.contains("req") || el.getAttribute("aria-required") === "true" || (el.placeholder || "").includes("*") || lbl.includes("*") || (el.getAttribute("aria-label") || "").includes("*"));
    const group = el.form || el.closest(".dealerOnform, [class*='contact-form' i]") || root;
    const isMessage = el.tagName === "TEXTAREA" || (["text", "search"].includes(ftype) && /comment|message|question|note|inquiry/.test(hay));
    const isPhone = !/zip|postal/.test(hay) && !["radio", "checkbox", "select-one", "select-multiple"].includes(ftype) && (ftype === "tel" || autoTokens.has("tel") || autoTokens.has("tel-national") || /phone|mobile|cell/.test(hay));
    return { el, ftype, lbl, autoTokens, hay, maxLen, isReq, group, isMessage, isPhone };
  });
  const phoneGroups = new Set(fields.filter(field => field.isPhone && field.isReq).map(field => field.group));
  const blockedGroups = new Set([...phoneGroups].filter(group => !fields.some(field =>
    field.group === group && field.isMessage && !field.el.readOnly && !field.el.disabled && pickCompactMessage(field.maxLen, true)
  )));
  if (blockedGroups.size) missingRequired.push("Room for an email-only quote request (email directly or skip this form)");

  const splitPhoneMap = new Map();
  for (const field of fields) {
    if (field.isPhone && (field.maxLen === 3 || field.maxLen === 4)) {
      const list = splitPhoneMap.get(field.group) || [];
      list.push(field.el);
      splitPhoneMap.set(field.group, list);
    }
  }
  const phoneSliceFor = (el, group, rawPhone) => {
    const parts = splitPhoneMap.get(group);
    if (!parts || parts.length < 2) return rawPhone;
    const idx = parts.indexOf(el);
    if (idx < 0) return rawPhone;
    let digits = rawPhone.replace(/\\D/g, "");
    if (digits.length === 11 && digits.startsWith("1")) digits = digits.slice(1);
    if (idx === 0) return digits.slice(0, 3);
    if (idx === 1) return digits.slice(3, 6);
    if (idx === 2) return digits.slice(6, 10);
    return "";
  };

  let cascaded = false;
  let needsModelRetry = false;
  const selectEntries = [];

  for (const { el, ftype, lbl, autoTokens, hay, maxLen, isReq, group, isMessage, isPhone } of fields) {
    if (blockedGroups.has(group) || el.readOnly || el.disabled) continue;
    if (ftype === "checkbox") {
      if (!el.checked && el.name && /sms|text|call|promo|marketing|contact|notif/i.test(hay)) {
        const sameName = fields.filter(f => f.ftype === "checkbox" && f.el.name === el.name);
        const choiceTxt = `${el.value || ""} ${lbl}`.trim();
        if (sameName.length >= 2 && !sameName.some(f => f.el.checked) && /^no\\b/i.test(choiceTxt)) {
          el.click();
          el.dispatchEvent(new Event("change", { bubbles: true }));
          filled.push({ label: lbl.trim() || "SMS / Contact Opt-Out", name: el.name, role: "checkbox", value: "No", char_count: 2, max_length: 0 });
        }
      }
      if (isReq) {
        if (cfg.ack_required_checkbox && !el.checked) {
          el.click();
          el.dispatchEvent(new Event("change", { bubbles: true }));
          filled.push({ label: lbl.trim() || "Required Consent", name: el.name || el.id || "consent", role: "checkbox", value: "Checked", char_count: 7, max_length: 0 });
        } else if (!el.checked) {
          missingRequired.push(lbl.trim() || "Required consent checkbox");
        }
      }
      continue;
    }

    if (ftype === "radio") {
      const groupKey = el.name || "preferred_contact";
      if (!radioSelected.has(groupKey) && hay.includes("preferred") && hay.includes("contact")) {
        const radioChoice = `${el.value || ""} ${lbl}`.toLowerCase();
        if (radioChoice.includes("email")) {
          el.click();
          el.dispatchEvent(new Event("change", { bubbles: true }));
          radioSelected.add(groupKey);
          filled.push({ label: "Preferred Contact", name: groupKey, role: "preferred_contact", value: "Email", char_count: 5, max_length: 0 });
        }
      }
      continue;
    }

    if (el.tagName === "SELECT") {
      const selRole = classifySelectRole(el, hay);
      if (selRole) {
        selectEntries.push({ el, lbl, selRole, isReq });
        const opt = pickSelectOption(el, selRole);
        if (opt) {
          if (el.value !== opt.value) {
            setNative(el, opt.value);
            if (selRole === "department" || selRole === "make") cascaded = true;
          }
          filled.push({ label: lbl.trim() || selRole, name: el.name || el.id || selRole, role: selRole, value: opt.text.trim(), char_count: opt.text.trim().length, max_length: 0 });
        } else if (selRole === "model" && cascaded) {
          needsModelRetry = true;
        }
      }
      continue;
    }

    let val = "";
    let role = "";
    let roleKey = "";
    if (isMessage) {
      val = pickCompactMessage(maxLen, phoneGroups.has(group)); role = "Comments / Message"; roleKey = "message";
      if (val && phoneGroups.has(group)) el.dataset.carfinderEmailOnly = "true";
    } else if (autoTokens.has("given-name") || autoTokens.has("fname") || hay.includes("first")) {
      val = cfg.first_name; role = "First Name"; roleKey = "first_name";
    } else if (autoTokens.has("family-name") || autoTokens.has("lname") || hay.includes("last")) {
      val = cfg.last_name; role = "Last Name"; roleKey = "last_name";
    } else if (autoTokens.has("email") || ((ftype === "email" || hay.includes("email")) && !hay.includes("name"))) {
      val = cfg.email; role = "Email"; roleKey = "email";
    } else if (autoTokens.has("postal-code") || /zip|postal/.test(hay)) {
      val = cfg.zip; role = "ZIP Code"; roleKey = "zip";
    } else if (isPhone) {
      const rawPhone = (cfg.phone_only_if_required && !isReq) ? "" : cfg.phone;
      val = rawPhone ? phoneSliceFor(el, group, rawPhone) : "";
      role = "Phone"; roleKey = "phone";
    } else if ((autoTokens.has("name") || /full name|your name|contact name|customer name|\\bname\\b/.test(hay)) && !hay.includes("user") && !hasSplitName) {
      val = cfg.full_name; role = "Full Name"; roleKey = "full_name";
    } else if (hay.includes("vin")) {
      val = cfg.vin; role = "VIN"; roleKey = "vin";
    } else if (hay.includes("stock")) {
      val = cfg.stock_number; role = "Stock #"; roleKey = "stock_number";
    } else if (hay.includes("subject")) {
      val = cfg.subject; role = "Subject"; roleKey = "subject";
    } else if (/\\b(make|brand)\\b/.test(hay) && !/\\bmodel\\b/.test(hay) && cfg.make) {
      val = cfg.make; role = "Make / Brand"; roleKey = "make";
    } else if (/\\bmodel\\b/.test(hay) && !/\\byear\\b/.test(hay) && Array.isArray(cfg.models) && cfg.models.length) {
      val = cfg.models[0]; role = "Model"; roleKey = "model";
    }

    if (role && val) {
      const safeVal = maxLen > 0 && val.length > maxLen ? val.slice(0, maxLen) : val;
      if (el.value !== safeVal) setNative(el, safeVal);
      filled.push({
        label: lbl.trim() || el.placeholder || role,
        name: el.name || el.id || roleKey,
        role: roleKey,
        value: safeVal,
        char_count: safeVal.length,
        max_length: maxLen,
        required: isReq,
      });
    } else if (role && isReq && !val) {
      missingRequired.push(lbl.trim() || role);
    }
  }

  if (cascaded) {
    needsModelRetry = false;
    for (const entry of selectEntries) {
      if (entry.selRole === "model" || entry.selRole === "year") {
        const opt = pickSelectOption(entry.el, entry.selRole);
        if (opt) {
          if (entry.el.value !== opt.value) setNative(entry.el, opt.value);
          if (!filled.some(item => item.role === entry.selRole)) {
            filled.push({ label: entry.lbl.trim() || entry.selRole, name: entry.el.name || entry.el.id || entry.selRole, role: entry.selRole, value: opt.text.trim(), char_count: opt.text.trim().length, max_length: 0 });
          }
        } else if (entry.selRole === "model") {
          needsModelRetry = true;
        }
      }
    }
  }
  return { count: visibleCandidates.length, filled, missingRequired, hasCaptcha, privacyBlocked: blockedGroups.size > 0, needsModelRetry };
})()
"""


def _build_compact_presets(draft: dict[str, Any], contact: dict[str, str]) -> tuple[str, dict[str, str]]:
    """Build length-tiered message presets once for pre-fill and post-fill compaction."""
    raw_msg = str(draft.get("body", "")).strip()
    presets: dict[str, str] = {}
    for limit_chars in (500, 400, 300, 250):
        compacted, _ = compact_message_for_limit(raw_msg, draft, limit_chars, contact)
        presets[str(limit_chars)] = compacted
    return raw_msg, presets


def _build_browser_autofill_script(
    draft: dict[str, Any],
    contact: dict[str, str],
    consent_acknowledged: bool = False,
    background_tab: bool = False,
) -> str:
    raw_msg, presets = _build_compact_presets(draft, contact)
    veh = _extract_vehicle_parts(draft)
    payload = {
        "first_name": str(contact.get("first_name", "")).strip(),
        "last_name": str(contact.get("last_name", "")).strip(),
        "full_name": f"{str(contact.get('first_name', '')).strip()} {str(contact.get('last_name', '')).strip()}".strip(),
        "email": str(contact.get("email", "")).strip(),
        "phone": str(contact.get("phone", "")).strip(),
        "phone_only_if_required": bool(contact.get("phone_only_if_required", False)),
        "zip": str(contact.get("home_zip", "")).strip(),
        "vin": str(draft.get("vin", "")).strip(),
        "stock_number": str(draft.get("stock_number", "")).strip(),
        "subject": str(draft.get("subject", "")).strip(),
        "make": veh["make"],
        "models": veh["models"],
        "year": veh["year"],
        "is_phev": veh["is_phev"],
        "known_makes": list(KNOWN_VEHICLE_MAKES),
        "background_tab": bool(background_tab),
        "message": raw_msg,
        "message_presets": presets,
        "short_email_only_notice": SHORT_EMAIL_ONLY_FORM_NOTICE,
        "email_only_message": _email_only_form_message(draft, contact)[0],
        "email_only_presets": {limit: _email_only_form_message(draft, contact, int(limit))[0] for limit in presets},
        "ack_required_checkbox": bool(consent_acknowledged),
        "honeypots": list(HONEYPOT_TOKENS),
    }
    return _AUTOFILL_BODY_JS.replace("__CFG_JSON__", json.dumps(payload))


def _build_post_fill_validation_script(
    compact_300: str, compact_250: str, email_only_300: str, email_only_250: str,
) -> str:
    payload = json.dumps({
        "compact_300": compact_300, "compact_250": compact_250,
        "email_only_300": email_only_300, "email_only_250": email_only_250,
        "notices": [EMAIL_ONLY_FORM_NOTICE, SHORT_EMAIL_ONLY_FORM_NOTICE],
    })
    return f"""(() => {{
  const cfg = {payload};
  const candidateForms = Array.from(document.querySelectorAll("form, .dealerOnform, [class*='contact-form' i], [id*='ContactSales' i]")).filter(
    f => !f.closest("header, nav, footer") && f.querySelector("textarea, input[type='email']")
  );
  const visibleForm = candidateForms.find(f => {{
    const r = f.getBoundingClientRect();
    const cs = window.getComputedStyle(f);
    if (r.width <= 20 || r.height <= 20 || cs.display === "none" || cs.visibility === "hidden") return false;
    return Array.from(f.querySelectorAll("textarea, input[type='email']")).some(el => {{
      const er = el.getBoundingClientRect();
      return er.width > 4 && er.height > 4 && window.getComputedStyle(el).display !== "none";
    }});
  }});
  const formRoot = visibleForm || candidateForms[0] || document;
  const errRx = /character limit|too long|exceed|invalid|required|please enter|must be|maximum/i;
  const findErrors = () => {{
    const msgs = [];
    for (const el of formRoot.querySelectorAll("input, textarea, select")) {{
      if (el.closest("header, nav, footer")) continue;
      const r = el.getBoundingClientRect();
      const cs = window.getComputedStyle(el);
      if (r.width <= 4 || r.height <= 4 || cs.display === "none" || cs.visibility === "hidden") continue;
      if (typeof el.checkValidity === "function" && !el.checkValidity() && el.validationMessage) {{
        msgs.push(el.validationMessage);
      }}
      if (el.getAttribute("aria-invalid") === "true") {{
        msgs.push((el.placeholder || el.name || el.id || "Field") + " invalid");
      }}
    }}
    for (const errEl of formRoot.querySelectorAll(".field-validation-error, .invalid-feedback, .error-message, [role='alert']")) {{
      if (errEl.closest("header, nav, footer")) continue;
      const rect = errEl.getBoundingClientRect();
      const text = (errEl.textContent || "").replace(/\\s+/g, " ").trim();
      if (rect.width > 0 && rect.height > 0 && errRx.test(text)) msgs.push(text);
    }}
    return Array.from(new Set(msgs));
  }};

  const keepsEmailOnly = (el) => cfg.notices.some(notice => el.value.startsWith(notice));
  let errors = findErrors();
  let adjusted = false;
  if (errors.some(m => /character limit|too long|exceed|max/i.test(m))) {{
    for (const ta of formRoot.querySelectorAll("textarea")) {{
      const rect = ta.getBoundingClientRect();
      if (rect.width <= 4 || rect.height <= 4) continue;
      const guarded = ta.dataset.carfinderEmailOnly || keepsEmailOnly(ta);
      const nextText = ta.value.length > 300
        ? (guarded ? cfg.email_only_300 : cfg.compact_300)
        : (guarded ? cfg.email_only_250 : cfg.compact_250);
      if (nextText && nextText.length < ta.value.length) {{
        ta.value = nextText;
        ta.dispatchEvent(new Event("input", {{ bubbles: true }}));
        ta.dispatchEvent(new Event("change", {{ bubbles: true }}));
        ta.dispatchEvent(new FocusEvent("blur", {{ bubbles: false }}));
        ta.dispatchEvent(new FocusEvent("focusout", {{ bubbles: true }}));
        adjusted = true;
      }}
    }}
    errors = findErrors();
  }}
  if ([...formRoot.querySelectorAll('[data-carfinder-email-only]')].some(el => !keepsEmailOnly(el))) {{
    errors.push("The site removed the email-only request. Email the dealer directly or skip this form.");
  }}
  return {{ errors, adjusted }};
}})()"""


def _build_submit_readiness_script() -> str:
    """Ensure deferred focusout lead-token requests and active AJAX settle before clicking Submit."""
    return """(() => {
  const busyAjax = Boolean(window.$ && typeof window.$.active === "number" && window.$.active > 0);
  const pendingFormPlugin = Boolean(document.querySelector(".dealerOnform")) && typeof window.dealerOnFormSub === "undefined";
  const hasPendingToken = Boolean(
    window.DealeronLead &&
    window.DealeronLead.token &&
    window.DealeronLead.token.value == null
  );
  if (hasPendingToken && !busyAjax) {
    const filledInput = Array.from(
      document.querySelectorAll("#field2, form input, form textarea, .dealerOnform input, [id^='field'], main input, main textarea")
    ).find(el => !el.closest("header, nav, footer") && el.value && el.getBoundingClientRect().width > 4);
    if (filledInput) {
      filledInput.dispatchEvent(new FocusEvent("focus", { bubbles: false }));
      filledInput.dispatchEvent(new FocusEvent("focusout", { bubbles: true }));
    }
    if (typeof window.DealeronLead.begin === "function") {
      window.DealeronLead.begin();
    }
  }
  const ready = document.readyState !== "loading" && !busyAjax && !pendingFormPlugin && !hasPendingToken;
  return { ready, readyState: document.readyState, busyAjax, pendingFormPlugin, hasPendingToken };
})()"""


def _dismiss_cookie_banners_script() -> str:
    return """(() => {
  const rejectRx = /deny|reject|decline|necessary only|dismiss|close|no thanks/i;
  const acceptRx = /allow all|accept all|accept|got it|agree|ok/i;
  const containers = Array.from(document.querySelectorAll(
    ".ca-banner, #ca-banner, [id*='cookie' i], [class*='cookie' i], [id*='consent' i], [class*='consent' i], #onetrust-banner-sdk"
  )).filter(el => {
    const r = el.getBoundingClientRect();
    return r.width > 40 && r.height > 20 && window.getComputedStyle(el).display !== "none";
  });
  const btns = containers.flatMap(c => Array.from(c.querySelectorAll("button, [role='button']"))).filter(b => {
    const r = b.getBoundingClientRect();
    return !b.disabled && r.width > 12 && r.height > 12 && window.getComputedStyle(b).display !== "none";
  });
  const pick = btns.find(b => rejectRx.test((b.textContent || "").trim())) || btns.find(b => acceptRx.test((b.textContent || "").trim()));
  if (!pick) return false;
  pick.click();
  return true;
})()"""


def _build_submit_button_coords_script() -> str:
    return """(() => {
  const rx = /^(submit|send|send message|send request|send inquiry|request quote|get quote|get e-?price|confirm availability|submit inquiry|submit form|let'?s talk)$/i;
  const ignoreRx = /\\b(search|close|menu|cookie|accept|deny|reject|decline|screen-reader|reset|cancel|clear)\\b/i;
  const chromeSel = "header, nav, footer, .ca-banner, #ca-banner, [id*='cookie' i], [class*='cookie' i], [id*='consent' i], [class*='consent' i], #onetrust-banner-sdk";
  const allContainers = [];
  const collectRoots = (root, offsetX, offsetY, depth) => {
    allContainers.push({ root, offsetX, offsetY });
    if (depth > 3) return;
    for (const host of root.querySelectorAll("*")) {
      if (host.shadowRoot) collectRoots(host.shadowRoot, offsetX, offsetY, depth + 1);
      if (host.tagName === "IFRAME") {
        try {
          if (host.contentDocument) {
            const fr = host.getBoundingClientRect();
            collectRoots(host.contentDocument, offsetX + fr.left, offsetY + fr.top, depth + 1);
          }
        } catch (_err) {
          /* Cross-origin iframe */
        }
      }
    }
  };
  collectRoots(document, 0, 0, 0);

  const formRoots = [];
  for (const ctx of allContainers) {
    const forms = Array.from(ctx.root.querySelectorAll("form, .dealerOnform, [class*='contact-form' i], [id*='ContactSales' i]"));
    for (const f of forms) {
      if (f.closest && f.closest(chromeSel)) continue;
      const score = f.querySelectorAll("textarea, input[type='email'], input[name*='first' i], input[name*='comment' i]").length;
      if (score > 0) formRoots.push({ container: f, score, ctx });
    }
  }
  formRoots.sort((a, b) => b.score - a.score);
  const searchScopes = formRoots.length ? formRoots.map(r => ({ node: r.container, ctx: r.ctx })) : allContainers.map(ctx => ({ node: ctx.root, ctx }));

  const candidates = [];
  for (const scope of searchScopes) {
    for (const el of scope.node.querySelectorAll("button[type='submit'], input[type='submit'], input[type='button'], button, [role='button']")) {
      if (el.disabled) continue;
      if (el.closest && el.closest(chromeSel)) continue;
      const cs = window.getComputedStyle(el);
      const rect = el.getBoundingClientRect();
      if (rect.width < 12 || rect.height < 12 || cs.display === "none" || cs.visibility === "hidden" || cs.opacity === "0") continue;
      const txt = (el.textContent || el.value || "").replace(/\\s+/g, " ").trim();
      const meta = `${txt} ${el.id || ""} ${el.name || ""} ${el.className || ""} ${el.getAttribute("aria-label") || ""}`;
      if (ignoreRx.test(meta)) continue;
      let score = 0;
      if (rx.test(txt)) score += 20;
      if ((el.id || "").toLowerCase() === "submit" || (el.name || "").toLowerCase() === "submit") score += 10;
      if ((el.type || "").toLowerCase() === "submit") score += 8;
      if (el.closest && el.closest("form, .dealerOnform")) score += 6;
      if (score >= 8) candidates.push({ el, score, rect, ctx: scope.ctx });
    }
  }
  if (!candidates.length) return null;
  candidates.sort((a, b) => b.score - a.score);
  const chosen = candidates[0];
  const target = chosen.el;
  target.scrollIntoView({ block: "center", inline: "center" });
  const box = target.getBoundingClientRect();
  const localX = Math.round(box.left + box.width / 2);
  const localY = Math.round(box.top + box.height / 2);
  const viewX = Math.round(chosen.ctx.offsetX + localX);
  const viewY = Math.round(chosen.ctx.offsetY + localY);
  const topEl = chosen.ctx.root.elementFromPoint ? chosen.ctx.root.elementFromPoint(localX, localY) : document.elementFromPoint(viewX, viewY);
  const uncovered = Boolean(topEl && (topEl === target || target.contains(topEl)));
  if (!uncovered) {
    target.click();
  }
  return { x: viewX, y: viewY, uncovered };
})()"""


def _build_post_submit_confirm_script(pre_url: str, manual_mode: bool = False) -> str:
    pre_json = json.dumps(pre_url)
    manual_json = "true" if manual_mode else "false"
    return f"""(() => {{
  if (document.readyState === "loading") {{
    return {{ loading: true }};
  }}
  const preUrl = {pre_json};
  const manualMode = {manual_json};
  const errRx = /character limit|too long|exceed|invalid|is required|field is required|please enter|must be|maximum|error|unable to process|oops! you missed/i;
  const confirmRx = /thank you|thanks for|thank you for contacting|thanks for reaching out|we received|we've received|will be in touch|we'll be in touch|will contact|get back to you|someone will reach out|message sent|has been sent|has been submitted|your inquiry|inquiry sent|request submitted|successfully submitted|submitted successfully|confirmation/i;
  const urlConfirmRx = /thank|confirm|success|submitted/i;
  const isVisibleOverlay = (el) => {{
    if (!el) return false;
    const cs = window.getComputedStyle(el);
    if (cs.display === "none" || cs.visibility === "hidden" || Number(cs.opacity || "1") === 0) return false;
    const r = el.getBoundingClientRect();
    return r.width >= 40 && r.height >= 40 && r.bottom > 0 && r.right > 0 && r.top < window.innerHeight && r.left < window.innerWidth;
  }};
  const captchaChallenge = Array.from(
    document.querySelectorAll("iframe[src*='recaptcha/api2/bframe'], iframe[src*='recaptcha/enterprise/bframe'], .g-recaptcha, iframe[src*='turnstile']")
  ).some(isVisibleOverlay);
  const docs = [document];
  for (const frame of document.querySelectorAll("iframe")) {{
    try {{
      if (frame.contentDocument && frame.contentDocument.body) docs.push(frame.contentDocument);
    }} catch (_err) {{
      /* Cross-origin iframe */
    }}
  }}
  const bodyText = docs
    .map(doc => (doc.body ? doc.body.innerText : ""))
    .join(" ")
    .replace(/\\s+/g, " ")
    .trim();
  const forms = docs.flatMap(doc => Array.from(doc.querySelectorAll("form, .dealerOnform, [class*='contact-form' i], [id*='ContactSales' i]"))).filter(
    f => !f.closest("header, nav, footer") && f.querySelector("textarea, input[type='email']")
  );
  const formVisible = forms.some(f => {{
    const r = f.getBoundingClientRect();
    return r.width > 20 && r.height > 20 && window.getComputedStyle(f).display !== "none";
  }});
  const activeTa = forms.flatMap(f => Array.from(f.querySelectorAll("textarea"))).find(t => t.getBoundingClientRect().width > 20);
  const taEmpty = !activeTa || activeTa.value.trim() === "";
  const urlChanged = location.href !== preUrl && !location.href.startsWith(preUrl + "#");
  const errMsgs = [];
  for (const root of (forms.length ? forms : docs)) {{
    for (const errEl of root.querySelectorAll(".field-validation-error, .invalid-feedback, .error-message, [role='alert']")) {{
      const r = errEl.getBoundingClientRect();
      const t = (errEl.textContent || "").replace(/\\s+/g, " ").trim();
      if (r.width > 0 && r.height > 0 && errRx.test(t)) errMsgs.push(t);
    }}
  }}
  const successEl = docs.some(doc => Boolean(doc.querySelector("#ContactUsSuccess, .alert-success, .thank-you, .confirmation-message")));
  const hasConfirmText = confirmRx.test(bodyText) || successEl;
  const urlConfirmed = urlChanged && (!manualMode || hasConfirmText || (urlConfirmRx.test(location.href) && !/unable to process|error/i.test(bodyText)));
  const confirmed = !captchaChallenge && errMsgs.length === 0 && (urlConfirmed || (hasConfirmText && (!formVisible || taEmpty || successEl)) || (!formVisible && hasConfirmText));
  return {{ loading: false, confirmed, captchaChallenge, errMsgs, urlChanged, hasConfirmText, formVisible, taEmpty }};
}})()"""


def _verify_submission_after_click(
    cdp: _CdpConnection,
    pre_url: str,
    validation_script: str,
    deadline: float | None = None,
    cancel_event: threading.Event | None = None,
) -> tuple[bool, bool, list[str]]:
    """Poll briefly after clicking Submit with bounded deadline and frozen-tab/dialog protection."""
    confirm_script = _build_post_submit_confirm_script(pre_url)
    stop_at = deadline if deadline is not None else (time.monotonic() + 12.0)
    consecutive_errors = 0
    for _ in range(25):
        if cancel_event is not None and cancel_event.is_set():
            return False, False, ["Submission cancelled before dealer confirmation."]
        remaining = stop_at - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(0.4, remaining))
        try:
            status = cdp.eval(confirm_script)
            consecutive_errors = 0
        except (OSError, RuntimeError, ValueError):
            consecutive_errors += 1
            dialog_msgs = list(getattr(cdp, "dialog_messages", []))
            if dialog_msgs:
                return False, False, dialog_msgs
            if consecutive_errors >= 2:
                return False, False, ["Dealer page stopped responding while confirming submission."]
            continue

        dialog_msgs = list(getattr(cdp, "dialog_messages", []))
        if dialog_msgs:
            return False, False, dialog_msgs
        if not isinstance(status, dict) or status.get("loading"):
            continue
        if status.get("captchaChallenge"):
            return False, True, []
        if status.get("errMsgs"):
            return False, False, list(status["errMsgs"])
        if status.get("confirmed"):
            return True, False, []

    dialog_msgs = list(getattr(cdp, "dialog_messages", []))
    if dialog_msgs:
        return False, False, dialog_msgs
    try:
        post_validation = cdp.eval(validation_script)
        if isinstance(post_validation, dict) and post_validation.get("errors"):
            return False, False, list(post_validation["errors"])
    except (OSError, RuntimeError, ValueError):
        return False, False, ["Dealer page became unresponsive after clicking Submit."]
    return False, False, []


_CORE_FILL_ROLES = {"email", "message", "first_name", "full_name"}


def _probe_has_core_fill(probe: Any) -> bool:
    """Require core contact fields (not just a stray ZIP/search input) before marking a tab filled."""
    if not isinstance(probe, dict):
        return False
    if probe.get("privacyBlocked"):
        return True
    filled_list = probe.get("filled")
    if not isinstance(filled_list, list) or not filled_list:
        return False
    return any(str(item.get("role", "")) in _CORE_FILL_ROLES for item in filled_list if isinstance(item, dict))


def _follow_contact_link_if_missing_form(cdp: _CdpConnection) -> bool:
    """Navigate from a 404/Oops page or bare homepage to its real Contact Us page when no form inputs exist."""
    next_href = cdp.eval("""(() => {
  const title = (document.title || "").trim();
  const isErrorPage = /\\b(?:oops|page not found|404|not found)\\b/i.test(title);
  const isRoot = (location.pathname || "/") === "/";
  if (!isErrorPage && !isRoot) return "";
  const curBase = location.href.split("#")[0].split("?")[0];
  const links = Array.from(document.querySelectorAll("a[href]"));
  const scored = [];
  for (const a of links) {
    const rawHref = (a.getAttribute("href") || "").trim();
    if (!rawHref || rawHref.startsWith("#") || rawHref.startsWith("javascript:") || rawHref.startsWith("mailto:") || rawHref.startsWith("tel:")) continue;
    const absHref = a.href || "";
    if (!absHref.startsWith("http") || absHref.split("#")[0].split("?")[0] === curBase) continue;
    try {
      if (new URL(absHref).hostname !== location.hostname) continue;
    } catch (_e) { continue; }
    const txt = (a.textContent || "").replace(/\\s+/g, " ").trim();
    const path = new URL(absHref).pathname.toLowerCase();
    let score = 0;
    if (/^contact(\\s+us)?$/i.test(txt)) score += 20;
    else if (/contact/i.test(txt)) score += 10;
    if (/^\\/contact(-?us)?\\.(?:htm|html|aspx)$|^\\/contact(-?us)?\\/?$/i.test(path)) score += 25;
    else if (/contact/i.test(path)) score += 10;
    if (score >= 20) scored.push({ absHref, score });
  }
  scored.sort((a, b) => b.score - a.score);
  return scored.length ? scored[0].absHref : "";
})()""")
    if isinstance(next_href, str) and next_href.startswith("https://"):
        cdp.eval(f"location.href = {json.dumps(next_href)}; true")
        return True
    return False


def _run_cdp_autofill_loop(
    ws_url: str,
    draft: dict[str, Any],
    contact: dict[str, str],
    submit: bool,
    consent_acknowledged: bool = False,
    cancel_event: threading.Event | None = None,
    max_duration_s: float = 40.0,
    target_url: str = "",
) -> tuple[dict[str, Any] | None, list[str], bool, bool, bool, bool, bool]:
    """Wait for form inputs to mount via CDP, pre-fill once, validate limits, and verify submission."""
    cdp = _CdpConnection(ws_url, timeout_s=4.5)
    _deny_browser_permissions(cdp)
    script = _build_browser_autofill_script(draft, contact, consent_acknowledged=consent_acknowledged)
    _, presets = _build_compact_presets(draft, contact)
    validation_script = _build_post_fill_validation_script(
        presets["300"], presets["250"], _email_only_form_message(draft, contact, 300)[0],
        _email_only_form_message(draft, contact, 250)[0],
    )
    result: dict[str, Any] | None = None
    validation_errors: list[str] = []
    submitted = False
    post_captcha = False
    timed_out = False
    cancelled = False
    access_denied = False
    deadline = time.monotonic() + max_duration_s
    try:
        try:
            cdp.call("Page.enable")
            cdp.call("Page.bringToFront")
        except (OSError, RuntimeError, ValueError):
            result = None

        # Phase A: Wait for navigation, DOM scripts, and banners to settle, then fill form controls once.
        ready_checks = 0
        loaded_steps = 0
        for _ in range(45):
            if cancel_event is not None and cancel_event.is_set():
                cancelled = True
                break
            if time.monotonic() >= deadline:
                timed_out = True
                break
            try:
                page_meta = cdp.eval("({href: location.href, rs: document.readyState})")
                href_now = str(page_meta.get("href", "")) if isinstance(page_meta, dict) else ""
                doc_state = str(page_meta.get("rs", "")) if isinstance(page_meta, dict) else ""
                if target_url and target_url != "about:blank" and href_now == "about:blank":
                    time.sleep(0.3)
                    continue
                if doc_state == "loading":
                    time.sleep(0.3)
                    continue
                if doc_state == "interactive" and ready_checks < 4:
                    ready_checks += 1
                    time.sleep(0.35)
                    continue
                gate = cdp.eval(_detect_page_gate_script())
                if isinstance(gate, dict):
                    if gate.get("accessDenied"):
                        access_denied = True
                        break
                    if gate.get("verification") and loaded_steps >= 4:
                        result = {"filled": [], "missingRequired": [], "hasCaptcha": True}
                        break
                cdp.eval(_dismiss_cookie_banners_script())
                if loaded_steps in (3, 7, 12, 17, 22):
                    _reveal_dealer_form_modals(cdp)
                probe = cdp.eval(script)
                if _probe_has_core_fill(probe):
                    if probe.get("needsModelRetry"):
                        for _ in range(2):
                            time.sleep(0.55)
                            retry_probe = cdp.eval(script)
                            if _probe_has_core_fill(retry_probe):
                                probe = retry_probe
                            if not isinstance(retry_probe, dict) or not retry_probe.get("needsModelRetry"):
                                break
                    result = probe
                    break
                if loaded_steps in (2, 8) and isinstance(probe, dict) and int(probe.get("count", 0)) == 0:
                    if _follow_contact_link_if_missing_form(cdp):
                        loaded_steps = 0
                        time.sleep(1.0)
                        continue
                loaded_steps += 1
            except (OSError, RuntimeError, ValueError):
                if cancel_event is not None and cancel_event.is_set():
                    cancelled = True
                    break
            time.sleep(0.35)

        if not result and not access_denied and not cancelled and not timed_out and time.monotonic() >= deadline:
            timed_out = True

        # Phase B: Wait for async lead tokens/AJAX, validate once, and perform a single bounded submit attempt.
        if result and result.get("filled") and not cancelled and not timed_out:
            try:
                if submit:
                    readiness_js = _build_submit_readiness_script()
                    wait_until = min(deadline, time.monotonic() + 4.5)
                    while time.monotonic() < wait_until:
                        if cancel_event is not None and cancel_event.is_set():
                            cancelled = True
                            break
                        state_info = cdp.eval(readiness_js)
                        if isinstance(state_info, dict) and state_info.get("ready"):
                            break
                        time.sleep(0.25)
                else:
                    time.sleep(0.35)
                validation_result = cdp.eval(validation_script)
                if isinstance(validation_result, dict):
                    validation_errors = list(validation_result.get("errors", []))
                missing_now = list(result.get("missingRequired", []))
                captcha_now = bool(result.get("hasCaptcha", False))
                if submit and not cancelled and not captcha_now and not missing_now and not validation_errors:
                    if cancel_event is not None and cancel_event.is_set():
                        cancelled = True
                    elif time.monotonic() >= deadline:
                        timed_out = True
                    else:
                        if cdp.eval(_dismiss_cookie_banners_script()):
                            time.sleep(0.35)
                        submit_coords = cdp.eval(_build_submit_button_coords_script())
                        if isinstance(submit_coords, dict):
                            pre_url = str(cdp.eval("location.href") or "")
                            if submit_coords.get("uncovered") and submit_coords.get("x") and submit_coords.get("y"):
                                cdp.click_point(int(submit_coords["x"]), int(submit_coords["y"]))
                            verify_deadline = min(deadline, time.monotonic() + 14.0)
                            submitted, post_captcha, post_errs = _verify_submission_after_click(
                                cdp,
                                pre_url,
                                validation_script,
                                deadline=verify_deadline,
                                cancel_event=cancel_event,
                            )
                            if cancel_event is not None and cancel_event.is_set():
                                cancelled = True
                            if post_errs:
                                validation_errors = post_errs
                                if any("stopped responding" in e.lower() or "unresponsive" in e.lower() for e in post_errs):
                                    timed_out = True
                            elif not submitted and not post_captcha and time.monotonic() >= deadline:
                                timed_out = True
            except (OSError, RuntimeError, ValueError):
                if cancel_event is not None and cancel_event.is_set():
                    cancelled = True
                else:
                    timed_out = True
                    dialog_msgs = list(getattr(cdp, "dialog_messages", []))
                    if dialog_msgs:
                        validation_errors = dialog_msgs
                    elif not validation_errors:
                        validation_errors = ["Dealer page stopped responding during submission."]
    finally:
        cdp.close()
    return result, validation_errors, submitted, post_captcha, timed_out, cancelled, access_denied


def _resolve_browser_session(
    target_url: str,
    browser_exe: str,
    headless: bool,
    cancel_event: threading.Event | None = None,
) -> tuple[str, subprocess.Popen[bytes] | None, Path | None]:
    """Attach to an open CarFinder browser session (non-headless) or spawn an isolated headless Chrome session."""
    debug_port = _reserve_free_port()
    base_flags = [
        browser_exe,
        "--deny-permission-prompts",
        "--disable-notifications",
        "--disable-geolocation",
        "--use-fake-ui-for-media-stream",
        "--disable-background-timer-throttling",
        "--disable-backgrounding-occluded-windows",
        "--disable-renderer-backgrounding",
        "--disable-features=CalculateNativeWinOcclusion",
        "--window-size=1280,900",
        "--remote-allow-origins=*",
        "--no-first-run",
    ]
    kwargs: dict[str, Any] = {}
    browser_env = _browser_subprocess_env()
    if browser_env is not None:
        kwargs["env"] = browser_env
    if sys.platform == "win32":
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW

    if headless:
        temp_prof = Path(tempfile.mkdtemp(prefix="carfinder_submit_"))
        proc = subprocess.Popen(
            [*base_flags, "--headless=new", f"--remote-debugging-port={debug_port}", f"--user-data-dir={temp_prof}", target_url],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            **kwargs,
        )
        ws_url = _wait_for_cdp_ws_url(debug_port, attempts=30, cancel_event=cancel_event, proc=proc)
        if not ws_url and cancel_event is not None and cancel_event.is_set():
            proc.kill()
        return ws_url, proc, temp_prof

    prof_dir = Path(tempfile.gettempdir()) / "carfinder_form_browser"
    prof_dir.mkdir(parents=True, exist_ok=True)
    active_port_file = prof_dir / "DevToolsActivePort"
    port_marker = prof_dir / "carfinder_debug_port.txt"
    candidate_ports: list[int] = []
    for marker in (port_marker, active_port_file):
        if marker.exists():
            with contextlib.suppress(OSError, ValueError, IndexError):
                candidate = int(marker.read_text(encoding="utf-8").splitlines()[0].strip())
                if candidate > 0 and candidate not in candidate_ports:
                    candidate_ports.append(candidate)
    for existing_port in candidate_ports:
        ws_url = _open_tab_on_debug_port(existing_port, target_url)
        if ws_url:
            with contextlib.suppress(OSError):
                port_marker.write_text(str(existing_port), encoding="utf-8")
            return ws_url, None, None
    active_port_file.unlink(missing_ok=True)
    port_marker.unlink(missing_ok=True)

    proc = subprocess.Popen(
        [*base_flags, f"--remote-debugging-port={debug_port}", f"--user-data-dir={prof_dir}", "--new-window", target_url],
        **kwargs,
    )
    with contextlib.suppress(OSError):
        port_marker.write_text(str(debug_port), encoding="utf-8")
    ws_url = _wait_for_cdp_ws_url(debug_port, attempts=30, cancel_event=cancel_event, proc=proc)
    if ws_url:
        return ws_url, None, None

    port_marker.unlink(missing_ok=True)
    if cancel_event is not None and cancel_event.is_set():
        return "", None, None

    # Existing non-debug Chrome holding prof_dir causes spawned Chrome to forward the URL and exit without opening debug_port.
    fallback_dir = Path(tempfile.gettempdir()) / f"carfinder_form_browser_{debug_port}"
    fallback_dir.mkdir(parents=True, exist_ok=True)
    fallback_proc = subprocess.Popen(
        [*base_flags, f"--remote-debugging-port={debug_port}", f"--user-data-dir={fallback_dir}", "--new-window", target_url],
        **kwargs,
    )
    return _wait_for_cdp_ws_url(debug_port, attempts=30, cancel_event=cancel_event, proc=fallback_proc), None, None


def _empty_fill_response(
    target_url: str,
    message: str,
    timed_out: bool = False,
    cancelled: bool = False,
) -> dict[str, Any]:
    return {
        "ok": True,
        "form_url": target_url,
        "filled_fields": [],
        "missing_required": [],
        "validation_errors": [],
        "has_captcha": False,
        "access_denied": False,
        "submitted": False,
        "timed_out": timed_out,
        "cancelled": cancelled,
        "message": message,
    }


def _start_process_watchdog(
    proc: subprocess.Popen[bytes] | None,
    done_flag: threading.Event,
    cancel_event: threading.Event | None,
    hard_limit_s: float,
) -> threading.Thread | None:
    """Kill an unresponsive headless Chrome process on cancellation or hard timeout."""
    if proc is None:
        return None
    stop_at = time.monotonic() + hard_limit_s

    def _watch() -> None:
        while not done_flag.wait(timeout=0.25):
            if (cancel_event is not None and cancel_event.is_set()) or time.monotonic() >= stop_at:
                with contextlib.suppress(OSError):
                    proc.kill()
                return

    watcher = threading.Thread(target=_watch, daemon=True)
    watcher.start()
    return watcher


def fill_contact_form_in_browser(
    target_url: str,
    draft: dict[str, Any],
    contact: dict[str, str],
    browser_exe: str | None,
    submit: bool = False,
    consent_acknowledged: bool = False,
    cancel_event: threading.Event | None = None,
    max_duration_s: float = 42.0,
) -> dict[str, Any]:
    """Open Chrome (headless when submitting, windowed for manual review) and auto-fill dealer contact fields."""
    if not target_url.startswith("https://"):
        raise ValueError("Only https dealer contact pages can be opened.")
    if cancel_event is not None and cancel_event.is_set():
        return _empty_fill_response(target_url, "Submission cancelled before opening browser.", cancelled=True)
    if not browser_exe:
        webbrowser.open(target_url)
        return _empty_fill_response(target_url, "Opened contact page in your default browser.")

    ws_url, headless_proc, temp_prof = _resolve_browser_session(
        target_url,
        browser_exe,
        headless=submit,
        cancel_event=cancel_event,
    )
    watchdog_done = threading.Event()
    _start_process_watchdog(headless_proc, watchdog_done, cancel_event, max_duration_s + 2.0)
    timed_out = False
    cancelled = False
    access_denied = False
    try:
        if cancel_event is not None and cancel_event.is_set():
            return _empty_fill_response(target_url, "Submission cancelled before connecting.", cancelled=True)
        if not ws_url:
            return _empty_fill_response(target_url, "Could not connect to browser page; try Fill Only (Review in Browser).")

        result, validation_errors, submitted, post_captcha, timed_out, cancelled, access_denied = _run_cdp_autofill_loop(
            ws_url,
            draft,
            contact,
            submit=submit,
            consent_acknowledged=consent_acknowledged,
            cancel_event=cancel_event,
            max_duration_s=max_duration_s,
            target_url=target_url,
        )
    finally:
        watchdog_done.set()
        if headless_proc is not None:
            with contextlib.suppress(OSError):
                headless_proc.kill()
        if temp_prof is not None:
            shutil.rmtree(temp_prof, ignore_errors=True)

    filled_fields = result.get("filled", []) if result else []
    missing_req = result.get("missingRequired", []) if result else []
    has_captcha = bool((result.get("hasCaptcha", False) if result else False) or post_captcha)
    if cancelled:
        msg = f"Cancelled background submission for {draft.get('dealer_name', 'dealer')}."
    elif submitted:
        msg = f"Confirmed submitted: filled {len(filled_fields)} boxes on {draft.get('dealer_name', 'dealer')} and received page confirmation."
    elif submit:
        if access_denied:
            msg = "Blocked by dealer site security (Access Denied) in background mode. Open the contact link in your normal browser or skip this dealer."
        elif post_captcha or has_captcha:
            msg = "Submission paused: dealer requested human verification. Choose Fill Only (Review in Browser) to solve and submit."
        elif missing_req:
            msg = f"Not submitted: missing required field(s) on this dealer form: {', '.join(missing_req)}."
        elif validation_errors:
            msg = f"Not submitted: dealer form reported: {'; '.join(validation_errors[:2])}."
        elif timed_out:
            msg = "Timed out waiting for dealer page response (detected possible freeze). Try Fill Only (Review in Browser) or Skip."
        elif filled_fields:
            msg = f"Filled {len(filled_fields)} boxes and clicked Submit, but the dealer page did not confirm acceptance. Try Fill Only (Review in Browser) to submit manually."
        else:
            msg = "Could not detect active input boxes in background mode. Try Fill Only (Review in Browser)."
    elif access_denied:
        msg = (
            "Opened Chrome, but this site blocked initial automated checks (Access Denied). "
            "Focus the browser, wait ~10 seconds (if the page still blocks, open the contact link in your normal browser), "
            "and submit manually. CarFinder will watch for confirmation automatically."
        )
    elif filled_fields:
        msg = f"Pre-filled {len(filled_fields)} boxes in Chrome."
        if missing_req:
            msg += f" Still needed on this form: {', '.join(missing_req)}."
        elif validation_errors:
            msg += f" Form check: {'; '.join(validation_errors[:2])}."
        elif has_captcha:
            msg += (
                " Focus the browser, wait ~10 seconds if the page is settling, complete the human-verification check, "
                "and click Submit. CarFinder is watching for confirmation automatically."
            )
        else:
            msg += (
                " Focus the browser, review the pre-filled form, and click Submit. "
                "CarFinder is watching for confirmation automatically."
            )
    elif has_captcha:
        msg = (
            "Opened Chrome behind a security check. Focus the browser, complete the check and wait ~10 seconds for the form "
            "to load and pre-fill automatically, then click Submit. CarFinder will watch for confirmation automatically."
        )
    else:
        msg = (
            "Opened Chrome. Focus the browser, wait ~10 seconds for the page to navigate and pre-fill the form, "
            "then click Submit (or paste via Copy Subject & Message if a custom frame blocks access). "
            "CarFinder will watch for confirmation automatically."
        )
    return {
        "ok": True,
        "form_url": target_url,
        "filled_fields": filled_fields,
        "missing_required": missing_req,
        "validation_errors": validation_errors,
        "has_captcha": has_captcha,
        "access_denied": access_denied,
        "submitted": submitted,
        "timed_out": timed_out,
        "cancelled": cancelled,
        "ws_url": ws_url if not submit else "",
        "already_filled": bool(filled_fields),
        "message": msg,
    }


def open_manual_batch_tabs(
    targets: list[dict[str, str]],
    browser_exe: str | None,
) -> list[dict[str, str]]:
    """Open multiple https dealer form URLs as tabs inside one Chrome window so background filling saves RAM."""
    if not targets:
        return []
    if not browser_exe:
        for item in targets:
            url = str(item.get("form_url", "")).strip()
            if url.startswith("https://"):
                webbrowser.open(url)
        return [{**item, "ws_url": ""} for item in targets]

    opened: list[dict[str, str]] = []
    batch_port: int | None = None
    for item in targets:
        url = str(item.get("form_url", "")).strip()
        if not url.startswith("https://"):
            continue
        ws_url = _open_tab_on_debug_port(batch_port, url) if batch_port else ""
        if not ws_url:
            ws_url, _, _ = _resolve_browser_session(url, browser_exe, headless=False)
            if ws_url:
                parsed_port = urllib.parse.urlparse(ws_url).port
                if parsed_port:
                    batch_port = parsed_port
                    with contextlib.suppress(OSError, RuntimeError, ValueError):
                        lead_cdp = _CdpConnection(ws_url, timeout_s=2.0)
                        try:
                            lead_cdp.call("Page.bringToFront")
                        finally:
                            lead_cdp.close()
        opened.append({**item, "ws_url": ws_url})
    return opened


def _cdp_target_is_open(ws_url: str) -> bool:
    """Return False immediately when the Chrome debug port or specific page target is gone."""
    parsed = urllib.parse.urlparse(ws_url)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port
    if not port:
        return False
    target_id = parsed.path.rstrip("/").rsplit("/", 1)[-1] if "/devtools/page/" in parsed.path else ""
    try:
        with contextlib.closing(http.client.HTTPConnection(host, port, timeout=0.6)) as conn:
            conn.request("GET", "/json/list")
            res = conn.getresponse()
            if res.status != 200:
                return False
            tabs = json.loads(res.read().decode("utf-8"))
    except (OSError, http.client.HTTPException, ValueError):
        return False
    if not target_id:
        return bool(tabs)
    return any(str(tab.get("id") or "") == target_id for tab in tabs if isinstance(tab, dict))


def watch_manual_form_submission(
    ws_url: str,
    target_url: str,
    draft: dict[str, Any],
    contact: dict[str, str],
    *,
    already_filled: bool = False,
    consent_acknowledged: bool = False,
    background_tab: bool = False,
    stop_event: threading.Event | None = None,
    max_wait_s: float = 600.0,
) -> dict[str, Any]:
    """Passively watch a visible Fill-Only tab (including unfocused background tabs) and detect close or Submit confirmation."""
    if not ws_url:
        return {"submitted": False, "closed": True, "filled": already_filled}

    def _connect_cdp_resilient() -> _CdpConnection | None:
        for _attempt in range(3):
            try:
                conn = _CdpConnection(ws_url, timeout_s=7.5)
                with contextlib.suppress(AttributeError, OSError, RuntimeError, ValueError):
                    conn.call("Page.enable")
                return conn
            except (OSError, RuntimeError, ValueError):
                if not _cdp_target_is_open(ws_url):
                    return None
                time.sleep(0.4)
        return None

    cdp = _connect_cdp_resilient()
    if cdp is None:
        return {"submitted": False, "closed": True, "filled": already_filled}

    filled = bool(already_filled)
    settle_checked = bool(already_filled)
    navigated_contact = False
    pre_url = target_url
    autofill_script = _build_browser_autofill_script(
        draft, contact, consent_acknowledged=consent_acknowledged, background_tab=background_tab,
    )
    _, presets = _build_compact_presets(draft, contact)
    validation_script = _build_post_fill_validation_script(
        presets["300"], presets["250"], _email_only_form_message(draft, contact, 300)[0],
        _email_only_form_message(draft, contact, 250)[0],
    )
    deadline = time.monotonic() + max_wait_s
    poll_step = 0
    confirm_nav_seen = False
    confirm_url_re = re.compile(r"thank|confirm|success|submitted", re.I)
    try:
        if filled:
            with contextlib.suppress(OSError, RuntimeError, ValueError):
                href_now = str(cdp.eval("location.href") or "")
                if href_now and href_now != "about:blank":
                    pre_url = href_now

        while time.monotonic() < deadline:
            poll_interval = 0.35 if (filled and confirm_nav_seen) else 0.6
            if stop_event is not None:
                if stop_event.wait(timeout=poll_interval):
                    return {"submitted": False, "closed": True, "filled": filled}
            else:
                time.sleep(poll_interval)
            try:
                meta = cdp.eval("({href: location.href, rs: document.readyState})")
            except (OSError, RuntimeError, ValueError) as exc:
                msg_low = str(exc).lower()
                if (
                    isinstance(exc, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError, EOFError))
                    or "closed" in msg_low
                    or not _cdp_target_is_open(ws_url)
                ):
                    return {"submitted": confirm_nav_seen, "closed": not confirm_nav_seen, "filled": filled}
                with contextlib.suppress(OSError):
                    cdp.close()
                cdp = _connect_cdp_resilient()
                if cdp is None:
                    return {"submitted": confirm_nav_seen, "closed": not confirm_nav_seen, "filled": filled}
                continue

            if not isinstance(meta, dict):
                continue
            href_now = str(meta.get("href") or "")
            if filled and href_now and href_now != pre_url and not href_now.startswith(pre_url + "#") and confirm_url_re.search(href_now):
                confirm_nav_seen = True
            if href_now == "about:blank" or meta.get("rs") == "loading":
                continue

            if not filled:
                try:
                    gate = cdp.eval(_detect_page_gate_script())
                    if isinstance(gate, dict) and (gate.get("accessDenied") or gate.get("verification")):
                        continue
                    cdp.eval(_dismiss_cookie_banners_script())
                    if poll_step in (0, 5, 12, 22) or (poll_step > 22 and poll_step % 15 == 0):
                        _reveal_dealer_form_modals(cdp, background_tab=background_tab)
                    poll_step += 1
                    probe = cdp.eval(autofill_script)
                    if _probe_has_core_fill(probe):
                        if probe.get("needsModelRetry"):
                            for _ in range(2):
                                time.sleep(0.55)
                                retry_probe = cdp.eval(autofill_script)
                                if not isinstance(retry_probe, dict) or not retry_probe.get("needsModelRetry"):
                                    break
                        cdp.eval(validation_script)
                        filled = True
                        pre_url = href_now or target_url
                    elif not navigated_contact and poll_step in (3, 9) and isinstance(probe, dict) and int(probe.get("count", 0)) == 0:
                        if _follow_contact_link_if_missing_form(cdp):
                            navigated_contact = True
                            poll_step = 0
                except (OSError, RuntimeError, ValueError):
                    if not _cdp_target_is_open(ws_url):
                        return {"submitted": False, "closed": True, "filled": filled}
                    continue
                continue

            try:
                status = cdp.eval(_build_post_submit_confirm_script(pre_url, manual_mode=True))
                if isinstance(status, dict) and not status.get("loading") and status.get("confirmed"):
                    return {"submitted": True, "closed": False, "filled": filled}
                if not settle_checked:
                    settle_checked = True
                    settle_probe = cdp.eval(autofill_script)
                    if isinstance(settle_probe, dict) and settle_probe.get("filled"):
                        cdp.eval(validation_script)
            except (OSError, RuntimeError, ValueError):
                if not _cdp_target_is_open(ws_url):
                    return {"submitted": False, "closed": True, "filled": filled}
                continue
    finally:
        if cdp is not None:
            with contextlib.suppress(OSError):
                cdp.close()
    return {"submitted": False, "closed": False, "filled": filled}
