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
        if isinstance(data, dict) and isinstance(data.get("advisories"), dict):
            return data
    except (OSError, ValueError):
        pass
    return {"advisories": {}}


def _write_unlocked(path: Path, data: dict[str, Any]) -> None:
    advisories = data.get("advisories")
    if isinstance(advisories, dict) and len(advisories) > _MAX_ENTRIES:
        ordered = sorted(
            advisories.items(),
            key=lambda kv: float((kv[1] or {}).get("updated_at") or (kv[1] or {}).get("started_at") or 0),
        )
        data["advisories"] = dict(ordered[-_MAX_ENTRIES:])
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
