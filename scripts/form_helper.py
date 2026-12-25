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
from functools import lru_cache
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

HONEYPOT_TOKENS = (
    "fax",
    "address_line3",
    "ui_state",
    "honeypot",
    "hp_",
    "botcheck",
    "do_not_fill",
)
CONTACT_HREF_RE = re.compile(r'href=["\']([^"\']*(?:contact-us|contactus)[^"\']*)["\']', re.IGNORECASE)
CAPTCHA_RE = re.compile(r"g-recaptcha|recaptcha|hcaptcha|cf-turnstile|turnstile", re.IGNORECASE)
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"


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
            self.forms[self.form_index]["fields"].append(
                {
                    "tag": t,
                    "type": attr_map.get("type", "textarea" if t == "textarea" else "select" if t == "select" else "text").lower(),
                    "name": attr_map.get("name", "").strip(),
                    "id": attr_map.get("id", "").strip(),
                    "placeholder": attr_map.get("placeholder", "").strip(),
                    "aria_label": attr_map.get("aria-label", "").strip(),
                    "required": "required" in attr_map,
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
    ftype = field.get("type", "text")
    if ftype in ("hidden", "submit", "button", "reset", "image", "file"):
        return True
    ident = f"{field.get('name', '')} {field.get('id', '')} {field.get('placeholder', '')}".lower()
    if any(tok in ident for tok in HONEYPOT_TOKENS):
        return True
    return "friend" in ident


def _map_field_role(field: dict[str, Any], label_text: str) -> tuple[str, str]:
    """Return `(role, friendly_label)` for an HTML form field."""
    combined = f"{field.get('name', '')} {field.get('id', '')} {field.get('placeholder', '')} {field.get('aria_label', '')} {label_text}".lower()
    ftype = field.get("type", "text")
    if field.get("tag") == "textarea" or any(k in combined for k in ("comment", "message", "question", "note", "inquiry")):
        return "message", label_text or field.get("placeholder") or "Comments / Message"
    if ftype == "checkbox":
        return "checkbox", label_text or field.get("name") or "Consent / Check"
    if "first" in combined:
        return "first_name", label_text or "First Name"
    if "last" in combined:
        return "last_name", label_text or "Last Name"
    if any(k in combined for k in ("full name", "your name", "contact name", "customer name", "name")) and "user" not in combined:
        return "full_name", label_text or field.get("placeholder") or "Full Name"
    if ftype == "email" or "email" in combined:
        return "email", label_text or "Email"
    if ftype == "tel" or any(k in combined for k in ("phone", "mobile", "cell")):
        return "phone", label_text or "Phone"
    if any(k in combined for k in ("zip", "postal")):
        return "zip", label_text or "ZIP Code"
    if "vin" in combined:
        return "vin", label_text or "VIN"
    if "stock" in combined:
        return "stock_number", label_text or "Stock #"
    if "subject" in combined:
        return "subject", label_text or "Subject"
    return "other", label_text or field.get("placeholder") or field.get("name") or "Optional Field"


def _value_for_role(role: str, draft: dict[str, Any], contact: dict[str, str]) -> str:
    first = str(contact.get("first_name", "")).strip()
    last = str(contact.get("last_name", "")).strip()
    full_name = f"{first} {last}".strip()
    mapping = {
        "first_name": first or "[Add First Name above]",
        "last_name": last or "[Add Last Name above]",
        "full_name": full_name or "[Add Name above]",
        "email": str(contact.get("email", "")).strip() or "[Add your contact email above]",
        "phone": str(contact.get("phone", "")).strip() or "(Left blank)",
        "zip": str(contact.get("home_zip", "")).strip() or "(Left blank)",
        "vin": str(draft.get("vin", "")).strip() or "(Optional)",
        "stock_number": str(draft.get("stock_number", "")).strip() or "(Optional)",
        "subject": str(draft.get("subject", "")).strip(),
        "message": str(draft.get("body", "")).strip(),
        "checkbox": "(Leave unchecked unless required consent)",
        "other": "(Skipped unless needed)",
    }
    return mapping.get(role, "")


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
            ("first_name", "First Name"),
            ("last_name", "Last Name"),
            ("email", "Email"),
            ("phone", "Phone"),
            ("zip", "ZIP Code"),
            ("message", "Comments / Message"),
        ]
        preview_rows = [
            {
                "role": role,
                "label": label,
                "name": role,
                "value": _value_for_role(role, draft, contact),
                "required": role in ("first_name", "last_name", "email", "message"),
            }
            for role, label in standard_roles
        ]
        return {
            "status": "dynamic_form",
            "badge": "Form Detected (Browser Page)",
            "form_url": discovered_contact or page_url,
            "has_captcha": has_captcha,
            "note": "This dealer loads its form dynamically in your browser. Click Fill Form in Browser to populate these boxes automatically.",
            "fields": preview_rows,
        }

    preview_rows = []
    seen_roles: set[str] = set()
    for field in best_fields:
        label_text = parser.labels_by_for.get(field["id"], "")
        role, friendly = _map_field_role(field, label_text)
        if role == "other" and not field.get("required"):
            continue
        if role in seen_roles and role != "other":
            continue
        seen_roles.add(role)
        preview_rows.append(
            {
                "role": role,
                "label": friendly,
                "name": field.get("name") or field.get("id") or role,
                "value": _value_for_role(role, draft, contact),
                "required": bool(field.get("required")),
            }
        )
    return {
        "status": "form_detected",
        "badge": f"Form Detected ({len(preview_rows)} boxes)",
        "form_url": page_url,
        "has_captcha": has_captcha,
        "note": (
            "Human verification check detected on this page: browser auto-fill will fill all boxes and pause for you to confirm."
            if has_captcha
            else "All mapped boxes above are ready to pre-fill in your browser for quick review and submission."
        ),
        "fields": preview_rows,
    }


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
    for field in raw_fields:
        if _is_honeypot_or_ignored(field):
            continue
        label_text = str(field.get("label", "")).strip()
        role, friendly = _map_field_role(field, label_text)
        if role == "other" and not field.get("required"):
            continue
        if role in seen_roles and role != "other":
            continue
        seen_roles.add(role)
        preview_rows.append(
            {
                "role": role,
                "label": friendly,
                "name": field.get("name") or field.get("id") or role,
                "value": _value_for_role(role, draft, contact),
                "required": bool(field.get("required")),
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
      if (rect.width < 4 || rect.height < 4) continue;
      const hay = `${{el.name || ""}} ${{el.id || ""}} ${{el.placeholder || ""}}`.toLowerCase();
      if (honeypots.some(tok => hay.includes(tok)) || hay.includes("friend")) continue;
      let labelText = "";
      if (el.id) {{
        const lbl = root.querySelector(`label[for="${{CSS.escape(el.id)}}"]`) || document.querySelector(`label[for="${{CSS.escape(el.id)}}"]`);
        if (lbl) labelText = (lbl.textContent || "").trim();
      }}
      out.push({{
        tag: el.tagName.toLowerCase(),
        type: ftype,
        name: el.name || "",
        id: el.id || "",
        placeholder: el.placeholder || "",
        aria_label: el.getAttribute("aria-label") || "",
        label: labelText,
        required: Boolean(el.required || (el.placeholder || "").includes("*")),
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
                return {
                    "status": "form_detected",
                    "badge": f"Form Detected ({len(rows)} boxes)",
                    "form_url": parsed["form_url"],
                    "has_captcha": bool(parsed["has_captcha"] or dyn_captcha),
                    "note": (
                        "Human verification check detected: browser auto-fill will populate these boxes and pause for you to confirm."
                        if (parsed["has_captcha"] or dyn_captcha)
                        else "Detected live boxes on the dealer form. Click Fill Contact Form in Browser to open and populate them automatically."
                    ),
                    "fields": rows,
                }
    return parsed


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
        "message": str(draft.get("body", "")).strip(),
        "honeypots": list(HONEYPOT_TOKENS),
    }
    data_json = json.dumps(payload)
    return f"""
(() => {{
  window.focus();
  const cfg = {data_json};
  const inputs = [];
  const collectRoots = (root) => {{
    for (const el of root.querySelectorAll("input, textarea")) inputs.push({{ el, root }});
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

  const filled = [];
  const hasCaptcha = Boolean(document.querySelector("iframe[src*='recaptcha'], iframe[src*='hcaptcha'], iframe[src*='turnstile'], .g-recaptcha, .cf-turnstile"));
  const setNative = (el, val) => {{
    el.focus();
    const proto = el.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
    const desc = Object.getOwnPropertyDescriptor(proto, "value");
    if (desc && desc.set) desc.set.call(el, val);
    else el.value = val;
    el.dispatchEvent(new Event("input", {{ bubbles: true }}));
    el.dispatchEvent(new Event("change", {{ bubbles: true }}));
    el.dispatchEvent(new Event("blur", {{ bubbles: true }}));
  }};

  for (const pair of inputs) {{
    const el = pair.el;
    const root = pair.root;
    const ftype = (el.type || "").toLowerCase();
    if (["hidden", "submit", "button", "reset", "image", "file", "checkbox", "radio"].includes(ftype)) continue;
    const rect = el.getBoundingClientRect();
    if (rect.width < 4 || rect.height < 4) continue;
    let lbl = "";
    if (el.id) {{
      const l = root.querySelector(`label[for="${{CSS.escape(el.id)}}"]`) || document.querySelector(`label[for="${{CSS.escape(el.id)}}"]`);
      if (l) lbl = l.textContent || "";
    }}
    const hay = `${{el.name || ""}} ${{el.id || ""}} ${{el.placeholder || ""}} ${{el.getAttribute("aria-label") || ""}} ${{lbl}}`.toLowerCase();
    if (cfg.honeypots.some(tok => hay.includes(tok)) || hay.includes("friend") || hay.includes("search")) continue;
    let val = "";
    let role = "";
    if (el.tagName === "TEXTAREA" || /comment|message|question|note|inquiry/.test(hay)) {{
      val = cfg.message; role = "Comments / Message";
    }} else if (hay.includes("first")) {{
      val = cfg.first_name; role = "First Name";
    }} else if (hay.includes("last")) {{
      val = cfg.last_name; role = "Last Name";
    }} else if (/full name|your name|contact name|customer name|\\bname\\b/.test(hay) && !hay.includes("user")) {{
      val = cfg.full_name; role = "Full Name";
    }} else if (ftype === "email" || hay.includes("email")) {{
      val = cfg.email; role = "Email";
    }} else if (ftype === "tel" || /phone|mobile|cell/.test(hay)) {{
      val = cfg.phone; role = "Phone";
    }} else if (/zip|postal/.test(hay)) {{
      val = cfg.zip; role = "ZIP Code";
    }} else if (hay.includes("vin")) {{
      val = cfg.vin; role = "VIN";
    }} else if (hay.includes("stock")) {{
      val = cfg.stock_number; role = "Stock #";
    }} else if (hay.includes("subject")) {{
      val = cfg.subject; role = "Subject";
    }}
    if (role && val) {{
      setNative(el, val);
      filled.push({{ label: lbl.trim() || role, name: el.name || el.id || role, value: val }});
    }}
  }}
  return {{ count: inputs.length, filled, hasCaptcha }};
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
    has_captcha = bool(result.get("hasCaptcha", False)) if result else False
    if filled_fields:
        msg = (
            f"Filled {len(filled_fields)} boxes on the dealer contact form. "
            + ("Complete the human-verification check in the browser window and click Submit." if has_captcha else "Review the pre-filled browser window and click Submit when ready.")
        )
    else:
        msg = "Opened the dealer page in your browser. If a contact modal or security check appeared, complete it first and paste via Copy Subject & Message if needed."
    return {
        "ok": True,
        "form_url": target_url,
        "filled_fields": filled_fields,
        "has_captcha": has_captcha,
        "message": msg,
    }
