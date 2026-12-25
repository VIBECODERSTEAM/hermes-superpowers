"""Persistent, atomic, restart-safe deduplication state for Superpowers advisory calls."""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

_THREAD_LOCK = threading.Lock()
_TERMINAL_STATUSES = {"completed", "timed_out", "failed", "config_error"}
_MAX_ENTRIES = 500
_SECRET_KEY_EXACT = frozenset({
    "api_key",
    "apikey",
    "secret",
    "secret_key",
    "password",
    "passwd",
    "token",
    "access_token",
    "refresh_token",
    "oauth_token",
    "auth_token",
    "bearer_token",
    "session_token",
    "private_key",
    "client_secret",
    "credential",
    "credentials",
})
_SECRET_KEY_SUFFIXES = ("_api_key", "_secret", "_password", "_token", "_private_key")


def is_secret_key(key: str) -> bool:
    norm = str(key or "").strip().lower()
    if not norm:
        return False
    return norm in _SECRET_KEY_EXACT or norm.endswith(_SECRET_KEY_SUFFIXES)


def strip_secret_fields(value: Any) -> Any:
    """Recursively strip secret-like keys from nested dicts/lists before persistence."""
    if isinstance(value, dict):
        return {
            k: strip_secret_fields(v)
            for k, v in value.items()
            if not is_secret_key(str(k))
        }
    if isinstance(value, list):
        return [strip_secret_fields(item) for item in value]
    return value


def state_path() -> Path:
    override = os.environ.get("SUPERPOWERS_STATE", "").strip()
    if override:
        return Path(override)
    try:
        from . import _hermes
    except ImportError:
        import _hermes

    return _hermes.hermes_data_dir() / "superpowers-state.json"


def advisory_key(board: str | None, task_id: str, rejection_event_id: int) -> str:
    return f"{(board or 'default').strip() or 'default'}:{task_id}:rev-{int(rejection_event_id)}"


@contextlib.contextmanager
def _file_lock(target: Path):
    """Cross-process best-effort exclusive lock paired with an in-process thread lock."""
    target.parent.mkdir(parents=True, exist_ok=True)
    lock_file = target.with_suffix(target.suffix + ".lock")
    with _THREAD_LOCK:
        fh = lock_file.open("a+b")
        locked = False
        try:
            if os.name == "nt":
                import msvcrt

                fh.seek(0, os.SEEK_END)
                if fh.tell() == 0:
                    fh.write(b"0")
                    fh.flush()
                deadline = time.monotonic() + 5.0
                while True:
                    try:
                        fh.seek(0)
                        msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                        locked = True
                        break
                    except OSError:
                        if time.monotonic() >= deadline:
                            break
                        time.sleep(0.01)
            else:
                import fcntl

                fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
                locked = True
            yield
        finally:
            if locked:
                try:
                    if os.name == "nt":
                        import msvcrt

                        fh.seek(0)
                        msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                    else:
                        import fcntl

                        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                except OSError:
                    pass
            fh.close()


def _read_unlocked(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            if not isinstance(data.get("advisories"), dict):
                data["advisories"] = {}
            if not isinstance(data.get("closed_sessions"), dict):
                data["closed_sessions"] = {}
            if not isinstance(data.get("pending_handoffs"), dict):
                data["pending_handoffs"] = {}
            if not isinstance(data.get("project_metadata"), dict):
                data["project_metadata"] = {}
            return data
    except (OSError, ValueError):
        pass
    return {"advisories": {}, "closed_sessions": {}, "pending_handoffs": {}, "project_metadata": {}}


def _write_unlocked(path: Path, data: dict[str, Any]) -> None:
    advisories = data.get("advisories")
    if isinstance(advisories, dict) and len(advisories) > _MAX_ENTRIES:
        ordered = sorted(
            advisories.items(),
            key=lambda kv: float((kv[1] or {}).get("updated_at") or (kv[1] or {}).get("started_at") or 0),
        )
        data["advisories"] = dict(ordered[-_MAX_ENTRIES:])
    closed_sessions = data.get("closed_sessions")
    if isinstance(closed_sessions, dict) and len(closed_sessions) > _MAX_ENTRIES:
        ordered_closed = sorted(
            closed_sessions.items(),
            key=lambda kv: float((kv[1] or {}).get("closed_at") or 0),
        )
        data["closed_sessions"] = dict(ordered_closed[-_MAX_ENTRIES:])
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".sp-state-", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, sort_keys=True)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except Exception:
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        raise


def claim_advisory(
    key: str,
    *,
    timeout_s: float,
    now: float | None = None,
    path: Path | None = None,
) -> tuple[str, dict[str, Any]]:
    """Atomically claim a Mom first-review consultation key.

    Returns ``(outcome, record)`` where ``outcome`` is one of:
    - ``"claimed"``: caller owns the single Mom LLM call for this key.
    - ``"in_flight"``: another hook/process is currently running it before ``deadline_at``.
    - ``"timed_out"``: a prior ``pending`` entry exceeded ``deadline_at`` (now persisted as ``timed_out``).
    - ``"already_done"``: already completed, timed out, or failed previously.
    """
    target = path or state_path()
    ts = float(time.time() if now is None else now)
    with _file_lock(target):
        data = _read_unlocked(target)
        advisories = data["advisories"]
        existing = advisories.get(key)
        if isinstance(existing, dict):
            status = existing.get("status")
            if status in _TERMINAL_STATUSES:
                return "already_done", dict(existing)
            if status == "pending":
                deadline = float(existing.get("deadline_at") or 0.0)
                if ts < deadline:
                    return "in_flight", dict(existing)
                existing["status"] = "timed_out"
                existing["updated_at"] = ts
                existing["note"] = existing.get("note") or "deadline expired"
                advisories[key] = existing
                _write_unlocked(target, data)
                return "timed_out", dict(existing)
        record = {
            "status": "pending",
            "started_at": ts,
            "deadline_at": ts + float(timeout_s),
            "updated_at": ts,
            "pid": os.getpid(),
            "note": "",
        }
        advisories[key] = record
        _write_unlocked(target, data)
        return "claimed", dict(record)


def get_advisory(
    key: str,
    *,
    now: float | None = None,
    path: Path | None = None,
) -> dict[str, Any] | None:
    """Return current advisory record, transitioning an expired ``pending`` entry to ``timed_out``."""
    target = path or state_path()
    ts = float(time.time() if now is None else now)
    with _file_lock(target):
        data = _read_unlocked(target)
        advisories = data["advisories"]
        existing = advisories.get(key)
        if not isinstance(existing, dict):
            return None
        if existing.get("status") == "pending" and ts >= float(existing.get("deadline_at") or 0.0):
            existing["status"] = "timed_out"
            existing["updated_at"] = ts
            existing["note"] = existing.get("note") or "deadline expired"
            advisories[key] = existing
            _write_unlocked(target, data)
        return dict(existing)


def finish_advisory(
    key: str,
    status: str,
    *,
    note: str = "",
    now: float | None = None,
    path: Path | None = None,
) -> dict[str, Any]:
    """Persist terminal status (``completed``, ``timed_out``, or ``failed``) for ``key``."""
    if status not in _TERMINAL_STATUSES:
        raise ValueError(f"invalid terminal status: {status!r}")
    target = path or state_path()
    ts = float(time.time() if now is None else now)
    with _file_lock(target):
        data = _read_unlocked(target)
        advisories = data["advisories"]
        record = dict(advisories.get(key) or {"started_at": ts, "deadline_at": ts, "pid": os.getpid()})
        record["status"] = status
        record["updated_at"] = ts
        if note:
            record["note"] = note
        advisories[key] = record
        _write_unlocked(target, data)
        return dict(record)


def _project_key(project_dir: str | Path) -> str:
    return os.path.normcase(str(Path(project_dir).expanduser().resolve()))


def mark_session_closed(
    session_id: str,
    *,
    handoff_path: str,
    project_dir: str,
    stage: str = "",
    status: str = "",
    now: float | None = None,
    path: Path | None = None,
) -> dict[str, Any] | None:
    """Persistently mark ``session_id`` closed after a session refresh handoff."""
    sid = str(session_id or "").strip()
    if not sid:
        return None
    target = path or state_path()
    ts = float(time.time() if now is None else now)
    record = {
        "session_id": sid,
        "handoff_path": str(handoff_path),
        "project_dir": str(Path(project_dir).expanduser().resolve()),
        "stage": str(stage or ""),
        "status": str(status or ""),
        "closed_at": ts,
    }
    with _file_lock(target):
        data = _read_unlocked(target)
        data["closed_sessions"][sid] = record
        _write_unlocked(target, data)
    return dict(record)


def get_closed_session(session_id: str | None, *, path: Path | None = None) -> dict[str, Any] | None:
    """Return closed-session record if ``session_id`` was closed by ``/refresh-session``, else None."""
    sid = str(session_id or "").strip()
    if not sid:
        return None
    target = path or state_path()
    with _file_lock(target):
        data = _read_unlocked(target)
        rec = data["closed_sessions"].get(sid)
        return dict(rec) if isinstance(rec, dict) else None


def set_pending_handoff(
    project_dir: str | Path,
    record: dict[str, Any],
    *,
    path: Path | None = None,
) -> dict[str, Any]:
    """Store the latest pending handoff for ``project_dir`` (auto-loaded by the next fresh session)."""
    key = _project_key(project_dir)
    target = path or state_path()
    stored = dict(record)
    stored["project_dir"] = str(Path(project_dir).expanduser().resolve())
    with _file_lock(target):
        data = _read_unlocked(target)
        data["pending_handoffs"][key] = stored
        _write_unlocked(target, data)
    return dict(stored)


def get_pending_handoff(project_dir: str | Path, *, path: Path | None = None) -> dict[str, Any] | None:
    """Return the pending handoff record for ``project_dir``, or None."""
    key = _project_key(project_dir)
    target = path or state_path()
    with _file_lock(target):
        data = _read_unlocked(target)
        rec = data["pending_handoffs"].get(key)
        return dict(rec) if isinstance(rec, dict) else None


def get_latest_pending_handoff(*, path: Path | None = None) -> dict[str, Any] | None:
    """Return the most recently created pending handoff for this Hermes profile, or None."""
    target = path or state_path()
    with _file_lock(target):
        data = _read_unlocked(target)
        recs = [r for r in data["pending_handoffs"].values() if isinstance(r, dict) and r.get("handoff_path")]
        if not recs:
            return None
        recs.sort(key=lambda r: (str(r.get("created_at") or ""), str(r.get("handoff_path") or "")), reverse=True)
        return dict(recs[0])


def get_last_project_dir(*, path: Path | None = None) -> str | None:
    """Return the most recent project_dir recorded by handoffs or closed sessions in this profile."""
    target = path or state_path()
    with _file_lock(target):
        data = _read_unlocked(target)
        pending = [r for r in data["pending_handoffs"].values() if isinstance(r, dict) and r.get("project_dir")]
        if pending:
            pending.sort(key=lambda r: str(r.get("created_at") or ""), reverse=True)
            return str(pending[0]["project_dir"])
        closed = [r for r in data["closed_sessions"].values() if isinstance(r, dict) and r.get("project_dir")]
        if closed:
            closed.sort(key=lambda r: float(r.get("closed_at") or 0.0), reverse=True)
            return str(closed[0]["project_dir"])
        return None


def consume_pending_handoff(
    project_dir: str | Path,
    *,
    session_id: str = "",
    handoff_path: str = "",
    path: Path | None = None,
) -> dict[str, Any] | None:
    """Atomically clear and return the pending handoff for ``project_dir`` (optionally matching ``handoff_path``)."""
    key = _project_key(project_dir)
    target = path or state_path()
    with _file_lock(target):
        data = _read_unlocked(target)
        rec = data["pending_handoffs"].get(key)
        if not isinstance(rec, dict):
            return None
        if handoff_path and str(rec.get("handoff_path") or "") != str(handoff_path):
            return None
        popped = dict(data["pending_handoffs"].pop(key))
        popped["consumed_by_session_id"] = str(session_id or "")
        _write_unlocked(target, data)
        return popped


def get_project_metadata(project_dir: str | Path, *, path: Path | None = None) -> dict[str, Any]:
    """Return durable project-level workflow metadata (classification, OhMyGame outcome/paths) for ``project_dir``."""
    key = _project_key(project_dir)
    target = path or state_path()
    with _file_lock(target):
        data = _read_unlocked(target)
        rec = data["project_metadata"].get(key)
        return dict(rec) if isinstance(rec, dict) else {}


def update_project_metadata(
    project_dir: str | Path,
    updates: dict[str, Any],
    *,
    path: Path | None = None,
) -> dict[str, Any]:
    """Atomically merge non-None sanitized metadata fields for ``project_dir``."""
    key = _project_key(project_dir)
    target = path or state_path()
    clean_updates = strip_secret_fields({k: v for k, v in (updates or {}).items() if v is not None})
    with _file_lock(target):
        data = _read_unlocked(target)
        existing = data["project_metadata"].get(key)
        merged = dict(existing) if isinstance(existing, dict) else {}
        merged.update(clean_updates)
        merged["project_dir"] = str(Path(project_dir).expanduser().resolve())
        merged["updated_at"] = time.time()
        data["project_metadata"][key] = merged
        if len(data["project_metadata"]) > _MAX_ENTRIES:
            ordered = sorted(
                data["project_metadata"].items(),
                key=lambda kv: float((kv[1] or {}).get("updated_at") or 0.0),
            )
            data["project_metadata"] = dict(ordered[-_MAX_ENTRIES:])
        _write_unlocked(target, data)
        return dict(merged)
