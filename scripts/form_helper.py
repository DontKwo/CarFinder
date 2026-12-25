"""Inspect dealer web contact forms and pre-fill visible fields in a browser window."""

from __future__ import annotations

import base64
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
        self.labels_by_for: dict[str, str] = {}
        self._active_label_for: str | None = None
        self._active_label_chunks: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        t = tag.lower()
        if t == "label":
            self._active_label_for = attr_map.get("for", "").strip()
            self._active_label_chunks = []
        elif t == "form":
            self.in_form = True
            self.form_index += 1
            self.forms.append({"action": attr_map.get("action", ""), "fields": []})
        elif self.in_form and t in ("input", "textarea", "select"):
            placeholder = attr_map.get("placeholder", "").strip()
            style_lower = attr_map.get("style", "").replace(" ", "").lower()
            hidden_style = (
                "display:none" in style_lower
                or "visibility:hidden" in style_lower
                or "opacity:0" in style_lower
                or "-9999" in style_lower
                or "honeypot" in attr_map.get("class", "").lower()
            )
            self.forms[self.form_index]["fields"].append(
                {
                    "tag": t,
                    "type": attr_map.get("type", "textarea" if t == "textarea" else "select" if t == "select" else "text").lower(),
                    "name": attr_map.get("name", "").strip(),
                    "id": attr_map.get("id", "").strip(),
                    "placeholder": placeholder,
                    "aria_label": attr_map.get("aria-label", "").strip(),
                    "required": (
                        "required" in attr_map
                        or attr_map.get("aria-required", "").lower() == "true"
                        or "*" in placeholder
                    ),
                    "max_length": _parse_max_length(attr_map),
                    "hidden_style": hidden_style,
                }
            )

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


def _map_field_role(field: dict[str, Any], label_text: str) -> tuple[str, str]:
    """Return `(role, friendly_label)` for an HTML form field."""
    combined = f"{field.get('name', '')} {field.get('id', '')} {field.get('placeholder', '')} {field.get('aria_label', '')} {label_text}".lower()
    ftype = field.get("type", "text")
    tag = field.get("tag", "input")
    if tag == "textarea" or any(k in combined for k in ("comment", "message", "question", "note", "inquiry")):
        return "message", label_text or field.get("placeholder") or "Comments / Message"
    if ftype == "checkbox":
        return "checkbox", label_text or field.get("name") or "Consent / Check"
    if tag == "select":
        if "preferred" in combined and "contact" in combined:
            return "preferred_contact", label_text or "Preferred Contact"
        if "department" in combined or "formtype" in combined:
            return "department", label_text or "Department"
        return "other", label_text or field.get("name") or "Select Option"
    if "first" in combined:
        return "first_name", label_text or "First Name"
    if "last" in combined:
        return "last_name", label_text or "Last Name"
    if (ftype == "email" or "email" in combined) and "name" not in combined:
        return "email", label_text or "Email"
    if any(k in combined for k in ("zip", "postal")):
        return "zip", label_text or "ZIP Code"
    if ftype == "tel" or any(k in combined for k in ("phone", "mobile", "cell")):
        return "phone", label_text or "Phone"
    if any(k in combined for k in ("full name", "your name", "contact name", "customer name", "name")) and "user" not in combined:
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


def _raw_value_for_role(role: str, draft: dict[str, Any], contact: dict[str, str]) -> str:
    first = str(contact.get("first_name", "")).strip()
    last = str(contact.get("last_name", "")).strip()
    full_name = f"{first} {last}".strip()
    mapping = {
        "first_name": first,
        "last_name": last,
        "full_name": full_name,
        "email": str(contact.get("email", "")).strip(),
        "phone": str(contact.get("phone", "")).strip(),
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


def _value_for_role(role: str, draft: dict[str, Any], contact: dict[str, str]) -> str:
    raw = _raw_value_for_role(role, draft, contact)
    if raw:
        return raw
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


def _build_inspect_summary(rows: list[dict[str, Any]], has_captcha: bool, form_url: str, dynamic: bool = False) -> dict[str, Any]:
    missing_req = [row["label"].replace("*", "").strip() for row in rows if row.get("missing_required")]
    adjusted_notes = [
        f"{row['label'].replace('*', '').strip()} ({row['raw_char_count']} -> {row['char_count']} / {row['max_length']} chars)"
        for row in rows
        if row.get("adjusted_for_limit")
    ]
    over_limit = [row["label"].replace("*", "").strip() for row in rows if row.get("over_limit")]
    if dynamic:
        badge = "Form Detected (Browser Page)"
        note = "This dealer loads its form in your browser. Fill or adjust the previewed Contact Info above before opening."
    else:
        badge = f"Form Detected ({len(rows)} boxes)"
        if missing_req:
            note = f"Required on this form: {', '.join(missing_req)}. Add above before filling."
        elif has_captcha:
            note = "Human verification check detected: browser auto-fill will fill all mapped boxes and pause for you to confirm."
        elif adjusted_notes:
            note = f"Auto-condensed to fit dealer character limit: {'; '.join(adjusted_notes)}."
        else:
            note = "All mapped boxes above fit site limits and are ready to verify and fill in your browser."
    return {
        "status": "dynamic_form" if dynamic else "form_detected",
        "badge": badge,
        "form_url": form_url,
        "has_captcha": has_captcha,
        "note": note,
        "fields": rows,
        "missing_required_fields": missing_req,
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
            raw_val = _raw_value_for_role(role, draft, contact)
            preview_rows.append(
                {
                    "role": role,
                    "label": label,
                    "box_name": label,
                    "name": role,
                    "value": _value_for_role(role, draft, contact),
                    "raw_char_count": len(raw_val),
                    "char_count": len(raw_val),
                    "max_length": 0,
                    "adjusted_for_limit": False,
                    "required": req,
                    "missing_required": bool(req and not raw_val),
                    "over_limit": False,
                }
            )
        return _build_inspect_summary(preview_rows, has_captcha, discovered_contact or page_url, dynamic=True)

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
        if role == "other" and not field.get("required"):
            continue
        if role in seen_roles and role != "other":
            continue
        seen_roles.add(role)
        max_len = int(field.get("max_length") or 0)
        raw_val = _raw_value_for_role(role, draft, contact)
        fitted_val, adjusted = _fit_role_value(role, raw_val, max_len, draft, contact)
        is_req = bool(field.get("required") or "*" in friendly or "*" in str(field.get("placeholder", "")))
        missing_req = bool(is_req and role in ("first_name", "last_name", "full_name", "email", "phone", "zip", "message") and not raw_val)
        if missing_req:
            display_val = f"[Required by dealer: add {friendly.replace('*', '').strip()} above]"
        elif fitted_val:
            display_val = fitted_val
        else:
            display_val = _value_for_role(role, draft, contact)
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

    def __init__(self, ws_url: str) -> None:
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
        self.sock = socket.create_connection((host, port), timeout=10)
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

    def call(self, method: str, params: dict[str, Any] | None = None) -> Any:
        self._seq += 1
        call_id = self._seq
        payload = json.dumps({"id": call_id, "method": method, "params": params or {}}).encode("utf-8")
        mask = os.urandom(4)
        header = bytearray([0x81])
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
        while True:
            b1, b2 = self._recv_exact(2)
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
            if (b1 & 0x0F) == 0x8:
                raise RuntimeError("Browser closed debugging socket.")
            msg = json.loads(frame.decode("utf-8"))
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


def _reveal_dealer_form_modals(cdp: _CdpConnection) -> None:
    """Click progressive CTA and department modal buttons so hidden contact inputs render visibly."""
    for regex_src in (
        "^(send us a message|confirm availability|check availability|get quote|get e-?price|message us|email us)$",
        "^(sales|internet sales|new car sales)$",
    ):
        probe = cdp.eval(_collect_inputs_script())
        if isinstance(probe, dict) and probe.get("hasFormInputs"):
            return
        coords = cdp.eval(f"""(() => {{
  const rx = new RegExp({json.dumps(regex_src)}, "i");
  const candidates = Array.from(document.querySelectorAll("a, button"));
  const target = candidates.find(el => {{
    const text = (el.textContent || "").replace(/\\s+/g, " ").trim();
    const rect = el.getBoundingClientRect();
    return rect.width > 12 && rect.height > 12 && rx.test(text);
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
      const attrMax = parseInt(el.getAttribute("data-val-length-max") || el.getAttribute("ng-maxlength") || "0", 10) || 0;
      const rawMax = el.maxLength && el.maxLength > 0 && el.maxLength < 100000 ? el.maxLength : attrMax;
      out.push({{
        tag: el.tagName.toLowerCase(),
        type: ftype,
        name: el.name || "",
        id: el.id || "",
        placeholder: el.placeholder || "",
        aria_label: el.getAttribute("aria-label") || "",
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
        /* Cross-origin frame skipped intentionally */
      }}
    }}
  }};
  walk(document);
  const hasCaptcha = Boolean(document.querySelector("iframe[src*='recaptcha'], iframe[src*='hcaptcha'], iframe[src*='turnstile'], .g-recaptcha, .cf-turnstile"));
  const hasFormInputs = out.some(item => {{
    const text = `${{item.name}} ${{item.id}} ${{item.placeholder}} ${{item.aria_label}} ${{item.label}}`.toLowerCase();
    return item.type === "email" || item.tag === "textarea" || text.includes("first") || text.includes("comment") || text.includes("message");
  }});
  return {{ fields: out, hasCaptcha, hasFormInputs }};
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


@lru_cache(maxsize=64)
def _probe_dynamic_form_via_browser(target_url: str) -> tuple[tuple[tuple[str, Any], ...], bool]:
    """Use headless Chromium briefly to detect JS/modal-rendered contact form fields."""
    browser_exe = find_chromium_executable()
    if not browser_exe or not target_url.startswith("https://"):
        return (), False
    port = _reserve_free_port()
    prof_dir = Path(tempfile.mkdtemp(prefix="carfinder_probe_"))
    proc = subprocess.Popen(
        [
            browser_exe,
            "--headless=new",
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
    ws_url = ""
    try:
        for _ in range(25):
            try:
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=1.0)
                conn.request("GET", "/json")
                res = conn.getresponse()
                if res.status == 200:
                    tabs = json.loads(res.read().decode("utf-8"))
                    page_tab = next((t for t in tabs if t.get("type") == "page" and t.get("webSocketDebuggerUrl")), None)
                    if page_tab:
                        ws_url = str(page_tab["webSocketDebuggerUrl"])
                        break
            except (OSError, http.client.HTTPException, ValueError):
                ws_url = ""
            time.sleep(0.2)
        if not ws_url:
            return (), False
        cdp = _CdpConnection(ws_url)
        try:
            cta_probe = (
                "Boolean(Array.from(document.querySelectorAll('a,button')).find(el => "
                "/^(send us a message|confirm availability|check availability|get quote|get e-?price|message us|email us)$/i"
                ".test((el.textContent||'').replace(/\\s+/g,' ').trim()) && el.getBoundingClientRect().width > 12))"
            )
            for _ in range(20):
                probe = cdp.eval(_collect_inputs_script())
                if isinstance(probe, dict) and probe.get("hasFormInputs"):
                    break
                if cdp.eval(cta_probe):
                    break
                time.sleep(0.25)
            _reveal_dealer_form_modals(cdp)
            final_probe = cdp.eval(_collect_inputs_script())
            if isinstance(final_probe, dict) and final_probe.get("fields"):
                frozen = tuple(tuple(sorted(field.items())) for field in final_probe["fields"])
                return frozen, bool(final_probe.get("hasCaptcha", False))
        finally:
            cdp.close()
    except (OSError, RuntimeError, ValueError):
        return (), False
    finally:
        proc.kill()
    return (), False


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
        frozen_fields, dyn_captcha = _probe_dynamic_form_via_browser(parsed["form_url"])
        if frozen_fields:
            raw_fields = [dict(pairs) for pairs in frozen_fields]
            rows = _build_role_rows_from_raw(raw_fields, draft, contact)
            if rows:
                return _build_inspect_summary(
                    rows,
                    bool(parsed["has_captcha"] or dyn_captcha),
                    parsed["form_url"],
                    dynamic=False,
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


def _build_browser_autofill_script(draft: dict[str, Any], contact: dict[str, str]) -> str:
    raw_msg = str(draft.get("body", "")).strip()
    compact_500, _ = compact_message_for_limit(raw_msg, draft, 500, contact)
    compact_400, _ = compact_message_for_limit(raw_msg, draft, 400, contact)
    compact_300, _ = compact_message_for_limit(raw_msg, draft, 300, contact)
    compact_250, _ = compact_message_for_limit(raw_msg, draft, 250, contact)
    payload = {
        "first_name": str(contact.get("first_name", "")).strip(),
        "last_name": str(contact.get("last_name", "")).strip(),
        "full_name": f"{str(contact.get('first_name', '')).strip()} {str(contact.get('last_name', '')).strip()}".strip(),
        "email": str(contact.get("email", "")).strip(),
        "phone": str(contact.get("phone", "")).strip(),
        "zip": str(contact.get("home_zip", "")).strip(),
        "vin": str(draft.get("vin", "")).strip(),
        "stock_number": str(draft.get("stock_number", "")).strip(),
        "subject": str(draft.get("subject", "")).strip(),
        "message": raw_msg,
        "message_presets": {
            "500": compact_500,
            "400": compact_400,
            "300": compact_300,
            "250": compact_250,
        },
        "honeypots": list(HONEYPOT_TOKENS),
    }
    data_json = json.dumps(payload)
    return f"""
(() => {{
  window.focus();
  const cfg = {data_json};
  const inputs = [];
  const collectRoots = (root) => {{
    for (const el of root.querySelectorAll("input, textarea, select")) inputs.push({{ el, root }});
    for (const host of root.querySelectorAll("*")) {{
      if (host.shadowRoot) collectRoots(host.shadowRoot);
    }}
    for (const frame of root.querySelectorAll("iframe")) {{
      try {{
        if (frame.contentDocument) collectRoots(frame.contentDocument);
      }} catch (_err) {{
        /* Ignore cross-origin frame */
      }}
    }}
  }};
  collectRoots(document);

  const visibleCandidates = inputs.filter(pair => {{
    const el = pair.el;
    const ftype = (el.type || el.tagName || "").toLowerCase();
    if (["hidden", "submit", "button", "reset", "image", "file", "checkbox", "radio"].includes(ftype)) return false;
    const rect = el.getBoundingClientRect();
    const cs = window.getComputedStyle(el);
    if (rect.width < 4 || rect.height < 4 || rect.right <= 2 || rect.left < -50) return false;
    if (cs.opacity === "0" || cs.visibility === "hidden" || cs.display === "none") return false;
    const hay = `${{el.name || ""}} ${{el.id || ""}} ${{el.placeholder || ""}} ${{el.getAttribute("aria-label") || ""}}`.toLowerCase();
    if (cfg.honeypots.some(tok => hay.includes(tok)) || hay.includes("friend") || hay.includes("search")) return false;
    return true;
  }});

  const hasSplitName = visibleCandidates.some(pair => {{
    const h = `${{pair.el.name || ""}} ${{pair.el.id || ""}} ${{pair.el.placeholder || ""}}`.toLowerCase();
    return h.includes("first") || h.includes("last");
  }});

  const pickCompactMessage = (maxLen) => {{
    if (!maxLen || cfg.message.length <= maxLen) return cfg.message;
    for (const k of ["500", "400", "300", "250"]) {{
      const cand = cfg.message_presets[k] || "";
      if (cand && cand.length <= maxLen) return cand;
    }}
    const base = cfg.message_presets["250"] || cfg.message;
    return base.slice(0, maxLen).trimEnd();
  }};

  const filled = [];
  const missingRequired = [];
  const hasCaptcha = Boolean(document.querySelector("iframe[src*='recaptcha'], iframe[src*='hcaptcha'], iframe[src*='turnstile'], .g-recaptcha, .cf-turnstile"));
  const setNative = (el, val) => {{
    el.focus();
    const proto = el.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype : el.tagName === "SELECT" ? HTMLSelectElement.prototype : HTMLInputElement.prototype;
    const desc = Object.getOwnPropertyDescriptor(proto, "value");
    if (desc && desc.set) desc.set.call(el, val);
    else el.value = val;
    el.dispatchEvent(new Event("input", {{ bubbles: true }}));
    el.dispatchEvent(new Event("change", {{ bubbles: true }}));
    el.dispatchEvent(new Event("blur", {{ bubbles: true }}));
  }};

  for (const pair of visibleCandidates) {{
    const el = pair.el;
    const root = pair.root;
    const ftype = (el.type || "").toLowerCase();
    let lbl = "";
    if (el.id) {{
      const l = root.querySelector(`label[for="${{CSS.escape(el.id)}}"]`) || document.querySelector(`label[for="${{CSS.escape(el.id)}}"]`);
      if (l) lbl = l.textContent || "";
    }}
    const hay = `${{el.name || ""}} ${{el.id || ""}} ${{el.placeholder || ""}} ${{el.getAttribute("aria-label") || ""}} ${{lbl}}`.toLowerCase();
    const attrMax = parseInt(el.getAttribute("data-val-length-max") || el.getAttribute("ng-maxlength") || "0", 10) || 0;
    const maxLen = el.maxLength && el.maxLength > 0 && el.maxLength < 100000 ? el.maxLength : attrMax;
    const isReq = Boolean(el.required || el.getAttribute("aria-required") === "true" || (el.placeholder || "").includes("*") || lbl.includes("*"));

    if (el.tagName === "SELECT") {{
      if (hay.includes("preferred") && hay.includes("contact")) {{
        const opt = Array.from(el.options).find(o => /email/i.test(o.text) || /email/i.test(o.value));
        if (opt) {{
          setNative(el, opt.value);
          filled.push({{ label: lbl.trim() || "Preferred Contact", name: el.name || el.id, role: "preferred_contact", value: opt.text.trim(), char_count: opt.text.trim().length, max_length: 0 }});
        }}
      }} else if (hay.includes("department") || hay.includes("formtype")) {{
        const opt = Array.from(el.options).find(o => /^sales$/i.test(o.text.trim()) || /sales/i.test(o.text));
        if (opt) {{
          setNative(el, opt.value);
          filled.push({{ label: lbl.trim() || "Department", name: el.name || el.id, role: "department", value: opt.text.trim(), char_count: opt.text.trim().length, max_length: 0 }});
        }}
      }}
      continue;
    }}

    let val = "";
    let role = "";
    let roleKey = "";
    if (el.tagName === "TEXTAREA" || /comment|message|question|note|inquiry/.test(hay)) {{
      val = pickCompactMessage(maxLen); role = "Comments / Message"; roleKey = "message";
    }} else if (hay.includes("first")) {{
      val = cfg.first_name; role = "First Name"; roleKey = "first_name";
    }} else if (hay.includes("last")) {{
      val = cfg.last_name; role = "Last Name"; roleKey = "last_name";
    }} else if ((ftype === "email" || hay.includes("email")) && !hay.includes("name")) {{
      val = cfg.email; role = "Email"; roleKey = "email";
    }} else if (/zip|postal/.test(hay)) {{
      val = cfg.zip; role = "ZIP Code"; roleKey = "zip";
    }} else if (ftype === "tel" || /phone|mobile|cell/.test(hay)) {{
      val = cfg.phone; role = "Phone"; roleKey = "phone";
    }} else if (/full name|your name|contact name|customer name|\\bname\\b/.test(hay) && !hay.includes("user") && !hasSplitName) {{
      val = cfg.full_name; role = "Full Name"; roleKey = "full_name";
    }} else if (hay.includes("vin")) {{
      val = cfg.vin; role = "VIN"; roleKey = "vin";
    }} else if (hay.includes("stock")) {{
      val = cfg.stock_number; role = "Stock #"; roleKey = "stock_number";
    }} else if (hay.includes("subject")) {{
      val = cfg.subject; role = "Subject"; roleKey = "subject";
    }}

    if (role && val) {{
      const safeVal = maxLen > 0 && val.length > maxLen ? val.slice(0, maxLen) : val;
      setNative(el, safeVal);
      filled.push({{
        label: lbl.trim() || el.placeholder || role,
        name: el.name || el.id || roleKey,
        role: roleKey,
        value: safeVal,
        char_count: safeVal.length,
        max_length: maxLen,
      }});
    }} else if (role && isReq && !val) {{
      missingRequired.push(lbl.trim() || role);
    }}
  }}
  return {{ count: visibleCandidates.length, filled, missingRequired, hasCaptcha }};
}})()
"""


def fill_contact_form_in_browser(
    target_url: str,
    draft: dict[str, Any],
    contact: dict[str, str],
    browser_exe: str | None,
) -> dict[str, Any]:
    """Open a full browser window to the dealer contact page and auto-fill visible boxes."""
    if not target_url.startswith("https://"):
        raise ValueError("Only https dealer contact pages can be opened.")
    if not browser_exe:
        webbrowser.open(target_url)
        return {
            "ok": True,
            "form_url": target_url,
            "filled_fields": [],
            "has_captcha": False,
            "message": "Opened contact page in your default browser.",
        }

    debug_port = _reserve_free_port()
    prof_dir = Path(tempfile.gettempdir()) / "carfinder_form_browser"
    prof_dir.mkdir(parents=True, exist_ok=True)
    ws_url = ""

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
                debug_port = existing_port
        except (OSError, ValueError, http.client.HTTPException, IndexError):
            ws_url = ""

    if not ws_url:
        kwargs: dict[str, Any] = {}
        if sys.platform == "win32":
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        subprocess.Popen(
            [
                browser_exe,
                "--window-size=1280,900",
                "--remote-allow-origins=*",
                f"--remote-debugging-port={debug_port}",
                f"--user-data-dir={prof_dir}",
                "--no-first-run",
                "--new-window",
                target_url,
            ],
            **kwargs,
        )

        for _ in range(30):
            try:
                conn = http.client.HTTPConnection("127.0.0.1", debug_port, timeout=1.5)
                conn.request("GET", "/json")
                res = conn.getresponse()
                if res.status == 200:
                    tabs = json.loads(res.read().decode("utf-8"))
                    page_tab = next((t for t in tabs if t.get("type") == "page" and t.get("webSocketDebuggerUrl")), None)
                    if page_tab:
                        ws_url = page_tab["webSocketDebuggerUrl"]
                        break
            except (OSError, http.client.HTTPException, ValueError):
                ws_url = ""
            time.sleep(0.2)

    if not ws_url:
        return {
            "ok": True,
            "form_url": target_url,
            "filled_fields": [],
            "has_captcha": False,
            "message": "Opened contact page in your browser (ready for manual review or paste).",
        }

    cdp = _CdpConnection(ws_url)
    script = _build_browser_autofill_script(draft, contact)
    result: dict[str, Any] | None = None
    try:
        cdp.call("Page.bringToFront")
        for step in range(25):
            try:
                if step in (3, 7, 11, 15):
                    _reveal_dealer_form_modals(cdp)
                probe = cdp.eval(script)
                if isinstance(probe, dict) and probe.get("filled"):
                    result = probe
                    break
            except (OSError, RuntimeError, ValueError):
                result = None
            time.sleep(0.35)
    finally:
        cdp.close()

    filled_fields = result.get("filled", []) if result else []
    missing_req = result.get("missingRequired", []) if result else []
    has_captcha = bool(result.get("hasCaptcha", False)) if result else False
    if filled_fields:
        msg = f"Filled {len(filled_fields)} boxes on the dealer contact form."
        if missing_req:
            msg += f" Still needed on this form: {', '.join(missing_req)}."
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
        "has_captcha": has_captcha,
        "message": msg,
    }
