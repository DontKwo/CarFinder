"""Exchange durable review notes with the current trusted Pi session."""

import json
import os
import re
import time
import uuid
from pathlib import Path
from typing import Any


REQUEST_FILENAME = ".revision_request.local"
SESSION_ID_RE = re.compile(r"[a-zA-Z0-9_-]{1,96}")


def _sole_active_session_id(out_dir: Path) -> str:
    listener_dir = out_dir / ".carfinder-feedback"
    if not listener_dir.is_dir():
        return ""
    now = time.time()
    active: list[str] = []
    for path in listener_dir.glob("*.json"):
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
            session_id = str(record.get("session_id") or "")
            age = now - float(record["seen_ms"]) / 1000
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            continue
        if SESSION_ID_RE.fullmatch(session_id) and path.stem == session_id and 0 <= age < 5.0:
            active.append(session_id)
    return active[0] if len(active) == 1 else ""


def current_session_id(drafts_dir: Path) -> str:
    out_dir = Path.cwd() / "out"
    folder = drafts_dir.resolve()
    if folder.name != "outreach_drafts" or folder.parent.parent != out_dir.resolve():
        return ""
    session_id = os.environ.get("PI_SESSION_ID", "")
    if SESSION_ID_RE.fullmatch(session_id):
        return session_id
    return _sole_active_session_id(out_dir.resolve())


def listener_is_active(session_id: str) -> bool:
    if not SESSION_ID_RE.fullmatch(session_id):
        return False
    heartbeat = Path("out") / ".carfinder-feedback" / f"{session_id}.json"
    try:
        record = json.loads(heartbeat.read_text(encoding="utf-8"))
        return record.get("session_id") == session_id and 0 <= time.time() - float(record["seen_ms"]) / 1000 < 5.0
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return False


def _save_json(path: Path, record: dict[str, Any]) -> None:
    temp_path = path.with_suffix(".tmp")
    temp_path.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
    temp_path.replace(path)


def save_review_result(drafts_dir: Path, session_id: str, notes: dict[str, str], summary: dict[str, Any]) -> None:
    request = {"session_id": session_id, "request_id": uuid.uuid4().hex, "notes": notes, "summary": summary}
    _save_json(drafts_dir / ".review_result.local", request)
    if session_id:
        _save_json(drafts_dir / REQUEST_FILENAME, request)


def finish_revision(drafts_dir: Path, current_notes: dict[str, str]) -> dict[str, Any]:
    path = drafts_dir / REQUEST_FILENAME
    if not path.exists():
        return {"done": False, "pending": len(current_notes)}
    request = json.loads(path.read_text(encoding="utf-8"))
    submitted = request.get("notes", request)
    pending = sum(1 for listing_id in submitted if listing_id in current_notes)
    if pending:
        return {"done": False, "pending": pending}
    path.unlink()
    return {"done": True, "pending": 0}
