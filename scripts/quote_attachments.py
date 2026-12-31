"""Recover quote documents from dealer email without following marketing links."""

import email.message
import hashlib
import http.cookiejar
import re
import shutil
import subprocess
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

FILE_VIEWER = "fileproxy.drivecentric.io"
FILE_STORAGE = "prod-use1-s3-outgoing-email-attachments.drivecentric.io"
MAX_DOCUMENT_BYTES = 12_000_000


class _QuoteLinks(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.urls: list[str] = []
        self.wrapped_urls: list[str] = []
        self.view_button = False
        self._view_form = False
        self._active_href = ""
        self._active_text: list[str] = []
        self.nonce = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if tag == "a":
            target = str(values.get("href") or "")
            if _valid_host(target, {FILE_VIEWER}) and target not in self.urls:
                self.urls.append(target)
            elif target.startswith(("http://", "https://")) and "unsubscribe" not in target.lower():
                self._active_href = target
                self._active_text = []
        elif tag == "form":
            self._view_form = str(values.get("method") or "").lower() == "post" and not values.get("action")
        elif self._view_form and tag == "input" and values.get("name") == "nonce" and values.get("type") == "hidden":
            self.nonce = str(values.get("value") or "")
        elif self._view_form and tag == "button" and values.get("type") == "submit":
            self.view_button = True

    def handle_data(self, data: str) -> None:
        if self._active_href:
            self._active_text.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._active_href:
            label = " ".join("".join(self._active_text).split()).lower()
            if label.endswith(".pdf") and self._active_href not in self.wrapped_urls:
                self.wrapped_urls.append(self._active_href)
            self._active_href = ""
            self._active_text = []
        elif tag == "form":
            self._view_form = False


def _valid_host(url: str, hosts: set[str]) -> bool:
    try:
        parsed = urllib.parse.urlsplit(url)
    except ValueError:
        return False
    return parsed.scheme == "https" and parsed.netloc in hosts


class _DocumentRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: urllib.request.Request, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> urllib.request.Request | None:
        if not _valid_host(newurl, {FILE_VIEWER, FILE_STORAGE}):
            return None
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class _StopRedirect(urllib.request.HTTPRedirectHandler):
    def __init__(self) -> None:
        self.location = ""

    def redirect_request(self, req: urllib.request.Request, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> urllib.request.Request | None:
        self.location = newurl
        return None


def _resolve_wrapped_quote_url(url: str) -> str:
    """Resolve one click-wrapped PDF link and keep it only if it lands on the quote viewer."""
    probe = _StopRedirect()
    opener = urllib.request.build_opener(probe)
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}, method="HEAD")
    try:
        opener.open(request, timeout=10)
    except urllib.error.HTTPError as exc:
        probe.location = probe.location or str(exc.headers.get("Location") or "")
    target = probe.location
    return target if _valid_host(target, {FILE_VIEWER, FILE_STORAGE}) else ""


def _read_response(opener: urllib.request.OpenerDirector, request: str | urllib.request.Request) -> bytes:
    with opener.open(request, timeout=12) as response:
        payload = response.read(MAX_DOCUMENT_BYTES + 1)
    if len(payload) > MAX_DOCUMENT_BYTES:
        raise ValueError("Quote document exceeds the size limit.")
    return payload


def _download_secure_quote(url: str) -> bytes:
    if not _valid_host(url, {FILE_VIEWER}):
        raise ValueError("Unrecognized quote viewer.")
    opener = urllib.request.build_opener(_DocumentRedirect(), urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    payload = _read_response(opener, url)
    if payload.startswith(b"%PDF-"):
        return payload
    view = _QuoteLinks()
    view.feed(payload.decode("utf-8", errors="replace"))
    if not view.view_button or not view.nonce:
        raise ValueError("Quote viewer requires manual access.")
    request = urllib.request.Request(url, data=urllib.parse.urlencode({"nonce": view.nonce}).encode("ascii"), headers={"Referer": url})
    payload = _read_response(opener, request)
    if not payload.startswith(b"%PDF-"):
        raise ValueError("Quote viewer did not return a PDF.")
    return payload


def _document_suffix(payload: bytes) -> str:
    if payload.startswith(b"%PDF-"):
        return ".pdf"
    if payload.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if payload.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    return ""


def _extract_text(document: Path) -> str:
    is_pdf = document.suffix == ".pdf"
    tool = shutil.which("pdftotext" if is_pdf else "tesseract")
    if not tool:
        return ""
    args = [tool, "-enc", "UTF-8", "-raw", str(document), "-"] if is_pdf else [tool, str(document), "stdout"]
    try:
        result = subprocess.run(args, capture_output=True, timeout=25, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return result.stdout.decode("utf-8", errors="replace").strip() if result.returncode == 0 else ""


ATTACHMENT_LIMIT = 8 * 1024 * 1024
EMAIL_ATTACHMENT_LIMIT = 16 * 1024 * 1024
ATTACHMENT_TYPES = {".pdf": "application/pdf", ".png": "image/png", ".jpg": "image/jpeg",
                    ".jpeg": "image/jpeg", ".txt": "text/plain"}


def _attached_payload_type(name: str, payload: bytes) -> str:
    suffix = Path(name).suffix.lower()
    kind = "image/jpeg" if suffix == ".jpeg" and _document_suffix(payload) == ".jpg" else ATTACHMENT_TYPES.get(_document_suffix(payload))
    if suffix == ".txt":
        payload.decode("utf-8")
        if b"\x00" not in payload:
            kind = "text/plain"
    if not kind or kind != ATTACHMENT_TYPES.get(suffix):
        raise ValueError("Choose a valid PDF, PNG, JPEG or UTF-8 text file.")
    return kind


def add_email_attachment(drafts_dir: Path, draft: dict[str, Any], name: str, payload: bytes) -> None:
    if draft.get("status") in {"sent", "skipped"} or draft.get("email_attempt_id"):
        raise ValueError("This draft is closed or waiting for send confirmation.")
    if not name.strip() or len(name) > 140 or any(c in name for c in '/\\<>:"|?*') or any(ord(c) < 32 for c in name):
        raise ValueError("Choose a file with a valid filename.")
    if not payload or len(payload) > ATTACHMENT_LIMIT:
        raise ValueError("Each attachment must be between 1 byte and 8 MB.")
    kind = _attached_payload_type(name, payload)
    key = hashlib.sha256(payload).hexdigest()
    files = draft.setdefault("attachments", [])
    if any(f["id"] == key for f in files):
        raise ValueError("That file is already attached to this draft.")
    if len(files) >= 5 or sum(f["size"] for f in files) + len(payload) > EMAIL_ATTACHMENT_LIMIT:
        raise ValueError("Use at most five files and 16 MB per email.")
    directory = drafts_dir / ".email_attachments"
    directory.mkdir(exist_ok=True)
    path = directory / key
    if not path.exists():
        path.write_bytes(payload)
    files.append({"id": key, "name": name, "type": kind, "size": len(payload)})
    draft["approved"] = False


def read_email_attachment(drafts_dir: Path, file: dict[str, Any]) -> bytes:
    key = file["id"]
    if not re.fullmatch(r"[0-9a-f]{64}", key):
        raise ValueError("Invalid attachment reference.")
    path = drafts_dir / ".email_attachments" / key
    if path.stat().st_size != file["size"] or file["size"] > ATTACHMENT_LIMIT:
        raise ValueError(f"Attachment changed: {file['name']}. Attach it again before sending.")
    content = path.read_bytes()
    if hashlib.sha256(content).hexdigest() != key or _attached_payload_type(file["name"], content) != file["type"]:
        raise ValueError(f"Attachment changed: {file['name']}. Attach it again before sending.")
    return content


def received_documents(drafts_dir: Path, listing_id: str) -> list[Path]:
    if not re.fullmatch(r"[A-Za-z0-9_-]+", listing_id):
        return []
    folder = drafts_dir.parent / "quote_files" / listing_id
    return sorted(p for p in folder.glob("quote-*") if re.fullmatch(r"quote-[0-9a-f]{16}\.(pdf|png|jpg)", p.name) and p.is_file())


def collect_quote_documents(message: email.message.Message, folder: Path) -> dict[str, int]:
    """Save supported MIME attachments and known secure quote links with extracted text when available."""
    payloads: list[bytes] = []
    links = _QuoteLinks()
    for part in message.walk():
        if part.is_multipart():
            continue
        raw = part.get_payload(decode=True)
        if not isinstance(raw, bytes) or not raw or len(raw) > MAX_DOCUMENT_BYTES:
            continue
        if part.get_content_type() == "text/html" and part.get_content_disposition() != "attachment":
            links.feed(raw.decode(part.get_content_charset() or "utf-8", errors="replace"))
        elif _document_suffix(raw) and (part.get_content_type() == "application/pdf" or part.get_filename() or len(raw) >= 15000):
            payloads.append(raw)

    unavailable = 0
    candidate_urls = list(links.urls)
    for wrapped in links.wrapped_urls[:6]:
        try:
            resolved = _resolve_wrapped_quote_url(wrapped)
        except OSError:
            resolved = ""
        if resolved and resolved not in candidate_urls:
            candidate_urls.append(resolved)
    for url in candidate_urls[:12]:
        try:
            payloads.append(_download_secure_quote(url))
        except (OSError, ValueError):
            unavailable += 1
    saved = 0
    text_count = 0
    for payload in dict.fromkeys(payloads):
        suffix = _document_suffix(payload)
        if not suffix:
            continue
        folder.mkdir(parents=True, exist_ok=True)
        key = hashlib.sha256(payload).hexdigest()[:16]
        document = folder / f"quote-{key}{suffix}"
        document.write_bytes(payload)
        text = _extract_text(document)
        if text:
            document.with_suffix(".txt").write_text(text, encoding="utf-8")
            text_count += 1
        saved += 1
    return {"saved": saved, "text": text_count, "unavailable": unavailable}
