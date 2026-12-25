"""Inspect dealer web contact forms and pre-fill visible fields in a browser window."""

from __future__ import annotations

import base64
import contextlib
import hashlib
import http.client
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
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
        return {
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
                or "req" in class_tokens
            ),
            "max_length": _parse_max_length(attr_map),
            "hidden_style": hidden_style,
        }

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = {attr_key.lower(): (attr_val or "") for attr_key, attr_val in attrs}
        tag_lower = tag.lower()
        if tag_lower == "label":
            self._active_label_for = attr_map.get("for", "").strip()
            self._active_label_chunks = []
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

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t == "label" and self._active_label_for is not None:
            label_text = " ".join("".join(self._active_label_chunks).split())
            if self._active_label_for and label_text:
                self.labels_by_for[self._active_label_for] = label_text
            self._active_label_for = None
            self._active_label_chunks = []
        elif t == "form":
            self.in_form = False

    def handle_data(self, data: str) -> None:
        if self._active_label_for is not None:
            self._active_label_chunks.append(data)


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


def _map_field_role(field: dict[str, Any], label_text: str) -> tuple[str, str]:
    """Return `(role, friendly_label)` for an HTML form field."""
    combined = f"{field.get('name', '')} {field.get('id', '')} {field.get('placeholder', '')} {field.get('aria_label', '')} {label_text}".lower()
    autocomplete = str(field.get("autocomplete", "")).strip().lower()
    ftype = field.get("type", "text")
    tag = field.get("tag", "input")
    if tag == "textarea" or any(tok in combined for tok in ("comment", "message", "question", "note", "inquiry")):
        return "message", label_text or field.get("placeholder") or "Comments / Message"
    if ftype == "checkbox":
        return "checkbox", label_text or field.get("name") or "Consent / Check"
    if tag == "select":
        if "preferred" in combined and "contact" in combined:
            return "preferred_contact", label_text or "Preferred Contact"
        if "department" in combined or "formtype" in combined:
            return "department", label_text or "Department"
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

    # Parse vehicle lines from draft body ("1. 2027 Kia ... (VIN: X, Stock #: Y)") when available.
    veh_lines = re.findall(r"^\d+\.\s+(.+?)$", no_urls, flags=re.MULTILINE)
    veh_lines = [ln for ln in veh_lines if "VIN:" in ln or "Stock #:" in ln]
    if not veh_lines and draft.get("vehicle_label"):
        vin_label = f" (VIN: {', '.join(vins)})" if vins else ""
        veh_lines = [f"{draft.get('vehicle_label')}{vin_label}"]

    if veh_lines:
        header = f"Hello {dealer} Sales,\nBest upfront written OTD quote{zip_tag} (price, rebates/APR, doc fee, $0 add-ons, tax/reg):"
        candidate = "\n".join([header, *[f"{idx}. {ln}" for idx, ln in enumerate(veh_lines, 1)], signoff])
        if len(candidate) <= max_chars:
            return candidate, True

    if vins:
        short_header = f"Hello {dealer},\nWritten OTD quote{zip_tag} (price, rebates, doc fee, $0 add-ons, tax/reg) for VINs: {', '.join(vins)}."
        candidate = f"{short_header}\n{signoff}"
        if len(candidate) <= max_chars:
            return candidate, True

    # Final hard boundary cap preserving signoff if possible.
    if len(signoff) + 20 < max_chars:
        budget = max_chars - len(signoff) - 5
        clipped = no_urls[:budget].rsplit(" ", 1)[0].rstrip()
        return f"{clipped}...\n{signoff}"[:max_chars], True
    return no_urls[:max_chars], True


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
    if role == "phone" and str(contact.get("phone", "")).strip() and bool(contact.get("phone_only_if_required", False)) and not is_required:
        return "(Optional - left blank per your setting)"
    placeholders = {
        "first_name": "[Add First Name above]",
        "last_name": "[Add Last Name above]",
        "full_name": "[Add Name above]",
        "email": "[Add your contact email above]",
        "phone": "(Left blank)",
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
    if dynamic:
        badge = "Embedded Frame Form" if cross_origin_frames > 0 else "Form Detected (Browser Page)"
        if cross_origin_frames > 0:
            note = "This dealer embeds a protected third-party widget frame. Click Fill Only (Review in Browser) to open it in Chrome and finish filling."
        else:
            note = "This dealer loads its form in your browser. Adjust Contact Info if needed before opening."
    else:
        badge = f"Form Detected ({len(rows)} boxes)"
        if missing_req:
            note = f"Required on this form: {', '.join(missing_req)}. Add above before filling."
        elif has_captcha:
            note = "Human verification check detected: choose Fill Only (Review in Browser) to pre-fill all mapped boxes, solve the check, and submit."
        elif adjusted_notes:
            note = f"Auto-condensed to fit dealer character limit: {'; '.join(adjusted_notes)}."
        else:
            note = "All mapped boxes above fit site limits. Choose Fill Only to review in Chrome, or Fill & Submit to submit silently in background."
    return {
        "status": "dynamic_form" if dynamic else "form_detected",
        "badge": badge,
        "form_url": form_url,
        "has_captcha": has_captcha,
        "cross_origin_frames": cross_origin_frames,
        "note": note,
        "fields": rows,
        "missing_required_fields": missing_req,
        "required_checkboxes": required_checkboxes,
        "adjusted_fields": adjusted_notes,
        "over_limit_fields": over_limit,
        "ready_to_fill": bool(rows and not missing_req and not over_limit),
    }


def parse_html_form_fields(html_text: str, page_url: str, draft: dict[str, Any], contact: dict[str, str]) -> dict[str, Any]:
    """Parse HTML to detect contact forms, CAPTCHA gates, and mapped field values."""
    parser = _FormExtractor()
    parser.feed(html_text)
    has_captcha = bool(CAPTCHA_RE.search(html_text))
    best_fields: list[dict[str, Any]] = []
    for form in parser.forms:
        visible = [f for f in form["fields"] if not _is_honeypot_or_ignored(f)]
        roles = {_map_field_role(f, parser.labels_by_for.get(f["id"], ""))[0] for f in visible}
        if roles & {"email", "first_name", "full_name", "message"} and len(visible) >= len(best_fields):
            best_fields = visible

    if not best_fields and parser.loose_fields:
        visible_loose = [f for f in parser.loose_fields if not _is_honeypot_or_ignored(f)]
        loose_roles = {_map_field_role(f, parser.labels_by_for.get(f["id"], ""))[0] for f in visible_loose}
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


@lru_cache(maxsize=64)
def _fetch_html_cached(url: str, timeout_s: float = 8.0) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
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
        if _is_honeypot_or_ignored(field):
            continue
        label_text = str(field.get("label", "")).strip()
        role, friendly = _map_field_role(field, label_text)
        mapped.append((field, label_text, role, friendly))

    detected_roles = {item[2] for item in mapped}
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
        max_len = int(field.get("max_length") or 0)
        is_req = bool(field.get("required") or "*" in friendly or "*" in str(field.get("placeholder", "")))
        raw_val = _raw_value_for_role(role, draft, contact, is_required=is_req)
        fitted_val, adjusted = _fit_role_value(role, raw_val, max_len, draft, contact)
        missing_req = bool(is_req and role in ("first_name", "last_name", "full_name", "email", "phone", "zip", "message") and not raw_val)
        if missing_req:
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
                "value": display_val,
                "raw_char_count": len(raw_val),
                "char_count": len(fitted_val) if fitted_val else 0,
                "max_length": max_len,
                "adjusted_for_limit": adjusted,
                "required": is_req,
                "missing_required": missing_req,
                "over_limit": bool(max_len > 0 and len(fitted_val) > max_len),
            }
        )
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


def _reveal_dealer_form_modals(cdp: _CdpConnection) -> None:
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
  const box = target.getBoundingClientRect();
  return {{ x: Math.round(box.left + box.width / 2), y: Math.round(box.top + box.height / 2) }};
}})()""")
        if isinstance(coords, dict) and coords.get("x") and coords.get("y"):
            cdp.click_point(int(coords["x"]), int(coords["y"]))
            time.sleep(1.5)


def _collect_inputs_script() -> str:
    return f"""(() => {{
  const honeypots = {json.dumps(list(HONEYPOT_TOKENS))};
  const out = [];
  let crossOriginFrames = 0;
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
      let labelText = "";
      if (el.id) {{
        const lbl = root.querySelector(`label[for="${{CSS.escape(el.id)}}"]`) || document.querySelector(`label[for="${{CSS.escape(el.id)}}"]`);
        if (lbl) labelText = (lbl.textContent || "").trim();
      }}
      if (!labelText) {{
        const wrapLbl = el.closest("label") || (el.parentElement ? el.parentElement.querySelector("label") : null);
        if (wrapLbl) labelText = (wrapLbl.textContent || "").replace(/\\s+/g, " ").trim();
      }}
      const attrMax = parseInt(el.getAttribute("data-val-length-max") || el.getAttribute("ng-maxlength") || "0", 10) || 0;
      const rawMax = el.maxLength && el.maxLength > 0 && el.maxLength < 100000 ? el.maxLength : attrMax;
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
) -> str:
    """Poll Chrome's local debugging JSON endpoint until a page WebSocket URL is available."""
    for _ in range(attempts):
        if cancel_event is not None and cancel_event.is_set():
            return ""
        try:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=1.5)
            conn.request("GET", "/json")
            res = conn.getresponse()
            if res.status == 200:
                tabs = json.loads(res.read().decode("utf-8"))
                page_tab = next((tab for tab in tabs if tab.get("type") == "page" and tab.get("webSocketDebuggerUrl")), None)
                if page_tab:
                    return str(page_tab["webSocketDebuggerUrl"])
        except (OSError, http.client.HTTPException, ValueError):
            time.sleep(0.2)
            continue
        time.sleep(0.2)
    return ""


@lru_cache(maxsize=64)
def _probe_dynamic_form_via_browser(target_url: str) -> tuple[tuple[tuple[str, Any], ...], bool, int]:
    """Use headless Chromium briefly to detect JS/modal-rendered contact form fields."""
    browser_exe = find_chromium_executable()
    if not browser_exe or not target_url.startswith("https://"):
        return (), False, 0
    port = _reserve_free_port()
    prof_dir = Path(tempfile.mkdtemp(prefix="carfinder_probe_"))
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
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
    )
    try:
        ws_url = _wait_for_cdp_ws_url(port, attempts=25)
        if not ws_url:
            return (), False, 0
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
            for step in range(30):
                if step in (2, 8, 16):
                    cdp.eval(_dismiss_cookie_banners_script())
                probe = cdp.eval(_collect_inputs_script())
                if isinstance(probe, dict) and probe.get("hasFormInputs"):
                    break
                if cdp.eval(cta_probe):
                    break
                time.sleep(0.25)
            cdp.eval(_dismiss_cookie_banners_script())
            _reveal_dealer_form_modals(cdp)
            final_probe = cdp.eval(_collect_inputs_script())
            if isinstance(final_probe, dict):
                frozen = tuple(tuple(sorted(field.items())) for field in final_probe.get("fields", []))
                return frozen, bool(final_probe.get("hasCaptcha", False)), int(final_probe.get("crossOriginFrames", 0))
        finally:
            cdp.close()
    except (OSError, RuntimeError, ValueError):
        return (), False, 0
    finally:
        proc.kill()
    return (), False, 0


def inspect_contact_form(draft: dict[str, Any], contact: dict[str, str]) -> dict[str, Any]:
    """Fetch and inspect a dealer's contact form, returning mapped box-by-box preview data."""
    target_url = resolve_form_url(draft)
    if not target_url.startswith("https://"):
        return {
            "status": "no_url",
            "badge": "No Contact URL",
            "form_url": "",
            "has_captcha": False,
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
    if parsed["status"] == "dynamic_form":
        frozen_fields, dyn_captcha, cross_frames = _probe_dynamic_form_via_browser(parsed["form_url"])
        if frozen_fields:
            raw_fields = [dict(pairs) for pairs in frozen_fields]
            rows = _build_role_rows_from_raw(raw_fields, draft, contact)
            if rows:
                return _build_inspect_summary(
                    rows,
                    bool(parsed["has_captcha"] or dyn_captcha),
                    parsed["form_url"],
                    dynamic=False,
                    cross_origin_frames=cross_frames,
                )
        if cross_frames > int(parsed.get("cross_origin_frames", 0)):
            return _build_inspect_summary(
                parsed["fields"],
                bool(parsed["has_captcha"] or dyn_captcha),
                parsed["form_url"],
                dynamic=True,
                cross_origin_frames=cross_frames,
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
  window.focus();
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

  const pickCompactMessage = (maxLen) => {
    if (!maxLen || cfg.message.length <= maxLen) return cfg.message;
    for (const k of ["500", "400", "300", "250"]) {
      const cand = cfg.message_presets[k] || "";
      if (cand && cand.length <= maxLen) return cand;
    }
    const base = cfg.message_presets["250"] || cfg.message;
    return base.slice(0, maxLen).trimEnd();
  };

  const filled = [];
  const missingRequired = [];
  const radioSelected = new Set();
  const hasCaptcha = Boolean(document.querySelector("iframe[src*='recaptcha'], iframe[src*='hcaptcha'], iframe[src*='turnstile'], .g-recaptcha, .cf-turnstile"));
  const setNative = (el, val) => {
    el.dispatchEvent(new FocusEvent("focus", { bubbles: false }));
    el.dispatchEvent(new FocusEvent("focusin", { bubbles: true }));
    el.focus();
    const proto = el.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype : el.tagName === "SELECT" ? HTMLSelectElement.prototype : HTMLInputElement.prototype;
    const desc = Object.getOwnPropertyDescriptor(proto, "value");
    if (desc && desc.set) desc.set.call(el, val);
    else el.value = val;
    el.dispatchEvent(new Event("input", { bubbles: true }));
    el.dispatchEvent(new Event("change", { bubbles: true }));
    el.blur();
    el.dispatchEvent(new FocusEvent("blur", { bubbles: false }));
    el.dispatchEvent(new FocusEvent("focusout", { bubbles: true }));
  };

  for (const pair of visibleCandidates) {
    const el = pair.el;
    const root = pair.root;
    const ftype = (el.type || "").toLowerCase();
    let lbl = "";
    if (el.id) {
      const l = root.querySelector(`label[for="${CSS.escape(el.id)}"]`) || document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
      if (l) lbl = l.textContent || "";
    }
    if (!lbl) {
      const wrapLbl = el.closest("label") || (el.parentElement ? el.parentElement.querySelector("label") : null);
      if (wrapLbl) lbl = (wrapLbl.textContent || "").replace(/\\s+/g, " ").trim();
    }
    const autoAttr = (el.getAttribute("autocomplete") || "").toLowerCase();
    const autoTokens = new Set(autoAttr.split(/\\s+/).filter(Boolean));
    const hay = `${el.name || ""} ${el.id || ""} ${el.placeholder || ""} ${el.getAttribute("aria-label") || ""} ${lbl}`.toLowerCase();
    const attrMax = parseInt(el.getAttribute("data-val-length-max") || el.getAttribute("ng-maxlength") || "0", 10) || 0;
    const maxLen = el.maxLength && el.maxLength > 0 && el.maxLength < 100000 ? el.maxLength : attrMax;
    const isReq = Boolean(el.required || el.getAttribute("aria-required") === "true" || (el.placeholder || "").includes("*") || lbl.includes("*"));

    if (ftype === "checkbox") {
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
      if (hay.includes("preferred") && hay.includes("contact")) {
        const opt = Array.from(el.options).find(o => /email/i.test(o.text) || /email/i.test(o.value));
        if (opt) {
          setNative(el, opt.value);
          filled.push({ label: lbl.trim() || "Preferred Contact", name: el.name || el.id, role: "preferred_contact", value: opt.text.trim(), char_count: opt.text.trim().length, max_length: 0 });
        }
      } else if (hay.includes("department") || hay.includes("formtype")) {
        const opt = Array.from(el.options).find(o => /^sales$/i.test(o.text.trim()) || /sales/i.test(o.text));
        if (opt) {
          setNative(el, opt.value);
          filled.push({ label: lbl.trim() || "Department", name: el.name || el.id, role: "department", value: opt.text.trim(), char_count: opt.text.trim().length, max_length: 0 });
        }
      }
      continue;
    }

    let val = "";
    let role = "";
    let roleKey = "";
    if (el.tagName === "TEXTAREA" || /comment|message|question|note|inquiry/.test(hay)) {
      val = pickCompactMessage(maxLen); role = "Comments / Message"; roleKey = "message";
    } else if (autoTokens.has("given-name") || autoTokens.has("fname") || hay.includes("first")) {
      val = cfg.first_name; role = "First Name"; roleKey = "first_name";
    } else if (autoTokens.has("family-name") || autoTokens.has("lname") || hay.includes("last")) {
      val = cfg.last_name; role = "Last Name"; roleKey = "last_name";
    } else if (autoTokens.has("email") || ((ftype === "email" || hay.includes("email")) && !hay.includes("name"))) {
      val = cfg.email; role = "Email"; roleKey = "email";
    } else if (autoTokens.has("postal-code") || /zip|postal/.test(hay)) {
      val = cfg.zip; role = "ZIP Code"; roleKey = "zip";
    } else if (autoTokens.has("tel") || autoTokens.has("tel-national") || ftype === "tel" || /phone|mobile|cell/.test(hay)) {
      val = (cfg.phone_only_if_required && !isReq) ? "" : cfg.phone;
      role = "Phone"; roleKey = "phone";
    } else if ((autoTokens.has("name") || /full name|your name|contact name|customer name|\\bname\\b/.test(hay)) && !hay.includes("user") && !hasSplitName) {
      val = cfg.full_name; role = "Full Name"; roleKey = "full_name";
    } else if (hay.includes("vin")) {
      val = cfg.vin; role = "VIN"; roleKey = "vin";
    } else if (hay.includes("stock")) {
      val = cfg.stock_number; role = "Stock #"; roleKey = "stock_number";
    } else if (hay.includes("subject")) {
      val = cfg.subject; role = "Subject"; roleKey = "subject";
    }

    if (role && val) {
      const safeVal = maxLen > 0 && val.length > maxLen ? val.slice(0, maxLen) : val;
      setNative(el, safeVal);
      filled.push({
        label: lbl.trim() || el.placeholder || role,
        name: el.name || el.id || roleKey,
        role: roleKey,
        value: safeVal,
        char_count: safeVal.length,
        max_length: maxLen,
      });
    } else if (role && isReq && !val) {
      missingRequired.push(lbl.trim() || role);
    }
  }
  return { count: visibleCandidates.length, filled, missingRequired, hasCaptcha };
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
) -> str:
    raw_msg, presets = _build_compact_presets(draft, contact)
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
        "message": raw_msg,
        "message_presets": presets,
        "ack_required_checkbox": bool(consent_acknowledged),
        "honeypots": list(HONEYPOT_TOKENS),
    }
    return _AUTOFILL_BODY_JS.replace("__CFG_JSON__", json.dumps(payload))


def _build_post_fill_validation_script(compact_300: str, compact_250: str) -> str:
    payload = json.dumps({"compact_300": compact_300, "compact_250": compact_250})
    return f"""(() => {{
  const cfg = {payload};
  const formRoot = (
    Array.from(document.querySelectorAll("form, .dealerOnform, [class*='contact-form' i], [id*='ContactSales' i]")).find(
      f => !f.closest("header, nav, footer") && f.querySelector("textarea, input[type='email']")
    ) || document
  );
  const errRx = /character limit|too long|exceed|invalid|required|please enter|must be|maximum/i;
  const findErrors = () => {{
    const msgs = [];
    for (const el of formRoot.querySelectorAll("input, textarea, select")) {{
      if (el.closest("header, nav, footer")) continue;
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

  let errors = findErrors();
  let adjusted = false;
  if (errors.some(m => /character limit|too long|exceed|max/i.test(m))) {{
    for (const ta of formRoot.querySelectorAll("textarea")) {{
      const rect = ta.getBoundingClientRect();
      if (rect.width <= 4 || rect.height <= 4) continue;
      const nextText = ta.value.length > 300 ? cfg.compact_300 : cfg.compact_250;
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


def _build_post_submit_confirm_script(pre_url: str) -> str:
    pre_json = json.dumps(pre_url)
    return f"""(() => {{
  if (document.readyState === "loading") {{
    return {{ loading: true }};
  }}
  const preUrl = {pre_json};
  const errRx = /character limit|too long|exceed|invalid|required|please enter|must be|maximum|error/i;
  const confirmRx = /thank you|thanks for|we received|we've received|will be in touch|will contact|get back to you|message sent|has been sent|has been submitted|your inquiry|inquiry sent|request submitted|successfully submitted|confirmation/i;
  const captchaChallenge = Boolean(document.querySelector("iframe[src*='recaptcha/api2/bframe'], .g-recaptcha:not([style*='display: none']), iframe[src*='turnstile']"));
  const bodyText = (document.body ? document.body.innerText : "").replace(/\\s+/g, " ").trim();
  const forms = Array.from(document.querySelectorAll("form, .dealerOnform, [class*='contact-form' i], [id*='ContactSales' i]")).filter(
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
  for (const root of (forms.length ? forms : [document])) {{
    for (const errEl of root.querySelectorAll(".field-validation-error, .invalid-feedback, .error-message, [role='alert']")) {{
      const r = errEl.getBoundingClientRect();
      const t = (errEl.textContent || "").replace(/\\s+/g, " ").trim();
      if (r.width > 0 && r.height > 0 && errRx.test(t)) errMsgs.push(t);
    }}
  }}
  const successEl = Boolean(document.querySelector("#ContactUsSuccess, .alert-success, .thank-you, .confirmation-message"));
  const hasConfirmText = confirmRx.test(bodyText) || successEl;
  const confirmed = !captchaChallenge && errMsgs.length === 0 && (urlChanged || (hasConfirmText && (!formVisible || taEmpty || successEl)) || (!formVisible && hasConfirmText));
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


def _run_cdp_autofill_loop(
    ws_url: str,
    draft: dict[str, Any],
    contact: dict[str, str],
    submit: bool,
    consent_acknowledged: bool = False,
    cancel_event: threading.Event | None = None,
    max_duration_s: float = 40.0,
) -> tuple[dict[str, Any] | None, list[str], bool, bool, bool, bool]:
    """Wait for form inputs to mount via CDP, pre-fill once, validate limits, and verify submission."""
    cdp = _CdpConnection(ws_url, timeout_s=4.5)
    _deny_browser_permissions(cdp)
    script = _build_browser_autofill_script(draft, contact, consent_acknowledged=consent_acknowledged)
    _, presets = _build_compact_presets(draft, contact)
    validation_script = _build_post_fill_validation_script(presets["300"], presets["250"])
    result: dict[str, Any] | None = None
    validation_errors: list[str] = []
    submitted = False
    post_captcha = False
    timed_out = False
    cancelled = False
    deadline = time.monotonic() + max_duration_s
    try:
        try:
            cdp.call("Page.enable")
            cdp.call("Page.bringToFront")
        except (OSError, RuntimeError, ValueError):
            result = None

        # Phase A: Wait for DOM scripts/banners to settle, then fill form controls once.
        ready_checks = 0
        for step in range(28):
            if cancel_event is not None and cancel_event.is_set():
                cancelled = True
                break
            if time.monotonic() >= deadline:
                timed_out = True
                break
            try:
                doc_state = str(cdp.eval("document.readyState") or "")
                if doc_state == "loading":
                    time.sleep(0.3)
                    continue
                if doc_state == "interactive" and ready_checks < 4:
                    ready_checks += 1
                    time.sleep(0.35)
                    continue
                cdp.eval(_dismiss_cookie_banners_script())
                if step in (3, 7, 12, 17, 22):
                    _reveal_dealer_form_modals(cdp)
                probe = cdp.eval(script)
                if isinstance(probe, dict) and probe.get("filled"):
                    result = probe
                    break
            except (OSError, RuntimeError, ValueError):
                if cancel_event is not None and cancel_event.is_set():
                    cancelled = True
                    break
            time.sleep(0.35)

        if not result and not cancelled and not timed_out and time.monotonic() >= deadline:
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
    return result, validation_errors, submitted, post_captcha, timed_out, cancelled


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
        "--window-size=1280,900",
        "--remote-allow-origins=*",
        "--no-first-run",
    ]
    kwargs: dict[str, Any] = {}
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
        ws_url = _wait_for_cdp_ws_url(debug_port, attempts=30, cancel_event=cancel_event)
        if not ws_url and cancel_event is not None and cancel_event.is_set():
            proc.kill()
        return ws_url, proc, temp_prof

    prof_dir = Path(tempfile.gettempdir()) / "carfinder_form_browser"
    prof_dir.mkdir(parents=True, exist_ok=True)
    active_port_file = prof_dir / "DevToolsActivePort"
    if active_port_file.exists():
        try:
            existing_port = int(active_port_file.read_text(encoding="utf-8").splitlines()[0].strip())
            conn = http.client.HTTPConnection("127.0.0.1", existing_port, timeout=1.5)
            conn.request("PUT", f"/json/new?{urllib.parse.quote(target_url, safe='')}")
            res = conn.getresponse()
            if res.status == 200:
                created = json.loads(res.read().decode("utf-8"))
                ws_url = str(created.get("webSocketDebuggerUrl", ""))
                if ws_url:
                    return ws_url, None, None
        except (OSError, ValueError, http.client.HTTPException, IndexError):
            active_port_file.unlink(missing_ok=True)

    subprocess.Popen(
        [*base_flags, f"--remote-debugging-port={debug_port}", f"--user-data-dir={prof_dir}", "--new-window", target_url],
        **kwargs,
    )
    return _wait_for_cdp_ws_url(debug_port, attempts=30, cancel_event=cancel_event), None, None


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
    try:
        if cancel_event is not None and cancel_event.is_set():
            return _empty_fill_response(target_url, "Submission cancelled before connecting.", cancelled=True)
        if not ws_url:
            return _empty_fill_response(target_url, "Could not connect to browser page; try Fill Only (Review in Browser).")

        result, validation_errors, submitted, post_captcha, timed_out, cancelled = _run_cdp_autofill_loop(
            ws_url,
            draft,
            contact,
            submit=submit,
            consent_acknowledged=consent_acknowledged,
            cancel_event=cancel_event,
            max_duration_s=max_duration_s,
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
        if post_captcha or has_captcha:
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
    elif filled_fields:
        msg = f"Filled {len(filled_fields)} boxes on the dealer contact form."
        if missing_req:
            msg += f" Still needed on this form: {', '.join(missing_req)}."
        elif validation_errors:
            msg += f" Form check: {'; '.join(validation_errors[:2])}."
        elif has_captcha:
            msg += " Complete the human-verification check in the browser window and click Submit."
        else:
            msg += " Review the pre-filled browser window and click Submit when ready."
    else:
        msg = "Opened the dealer page in your browser. If a contact modal or security check appeared, complete it first and paste via Copy Subject & Message if needed."
    return {
        "ok": True,
        "form_url": target_url,
        "filled_fields": filled_fields,
        "missing_required": missing_req,
        "validation_errors": validation_errors,
        "has_captcha": has_captcha,
        "submitted": submitted,
        "timed_out": timed_out,
        "cancelled": cancelled,
        "message": msg,
    }
