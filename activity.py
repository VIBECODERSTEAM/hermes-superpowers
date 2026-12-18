"""Zero-LLM execution & escalation logger backed by a complete Markdown log and one blocked Kanban card.

Captures every card lifecycle transition, escalation, and model used (worker, reviewer,
Superpowers Mom advice/takeover, Calling Mom pre-flight/advisor/Olymp) without making any LLM
calls:

1. Appends every event to ``<project>/.superpowers/logs/execution-log.md`` (human-readable complete
   log) and ``<project>/.superpowers/logs/events.jsonl`` (structured index for fast card rendering).
2. Maintains one protected blocked Kanban card on the project board:
   ``[execution-log] [human] [local-only] Live Execution & Escalation Log``
   showing plan progress, the latest active card's step-by-step history (with exact models used),
   recent activity across all cards, and a clickable link to the complete ``execution-log.md``.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

try:
    from . import _hermes, config, state
except ImportError:
    import _hermes
    import config
    import state

logger = logging.getLogger(__name__)

EXECUTION_LOG_MARKER = "[execution-log]"
EXECUTION_LOG_TITLE = "[execution-log] [human] [local-only] Live Execution & Escalation Log"

_LOG_LOCK = threading.Lock()
_RUN_MODELS: dict[str, str] = {}

_FILE_SUPERPOWERS_RE = re.compile(r"file://([^)\s]+?)/\.superpowers/", re.I)
_PROJECT_ROOT_LINE_RE = re.compile(r"(?m)^-\s*\*\*Project Root:\*\*\s*`([^`]+)`\s*$")
_CM_ADVISOR_RE = re.compile(
    r"^\[([a-z_]+/[a-z_]+)\]\s+run\s+\d+\s*[·\-]\s*([^\s(]+)(?:\s*\(([^)]+)\))?\s*:\s*(.*)",
    re.I | re.S,
)
_CM_TOKENS_RE = re.compile(r"(\d[\d,]*)\s+in\s*/\s*(\d[\d,]*)\s+out", re.I)
_SP_ADVICE_MODEL_RE = re.compile(r"\(([^/(),\s]+/[^(),\s]+)")


def _utc_iso(ts: float | int | None = None) -> str:
    dt = datetime.fromtimestamp(float(ts if ts is not None else time.time()), tz=timezone.utc)
    return dt.strftime("%Y-%m-%d %H:%M:%S UTC")


def _utc_hms(iso_or_ts: str | float | int | None) -> str:
    if isinstance(iso_or_ts, (int, float)):
        return datetime.fromtimestamp(float(iso_or_ts), tz=timezone.utc).strftime("%H:%M:%S")
    text = str(iso_or_ts or "").strip()
    m = re.search(r"(\d{2}:\d{2}:\d{2})", text)
    return m.group(1) if m else text[:19]


def _file_link(path: Path) -> str:
    resolved = path.resolve()
    posix = resolved.as_posix()
    encoded = quote(posix, safe="/:")
    prefix = "file:///" if not encoded.startswith("/") else "file://"
    return f"[{resolved.name}]({prefix}{encoded})"


def _is_hermes_internal_dir(path: Path | str) -> bool:
    resolved = Path(path).expanduser().resolve()
    if any(part.lower() == ".hermes" for part in resolved.parts):
        return True
    hermes_home = os.environ.get("HERMES_HOME", "").strip()
    if hermes_home:
        try:
            hh = Path(hermes_home).expanduser().resolve()
            if resolved == hh or hh in resolved.parents:
                return True
        except OSError:
            pass
    return False


def _strip_worktree_path(raw: str) -> Path | None:
    text = (raw or "").strip()
    if not text:
        return None
    p = Path(text).expanduser()
    # Pattern 1: /path/to/repo.worktrees/<slug>
    for candidate in (p, *p.parents):
        if candidate.name.endswith(".worktrees") and len(candidate.name) > len(".worktrees"):
            return candidate.parent / candidate.name[: -len(".worktrees")]
        if candidate.name == ".worktrees":
            return candidate.parent
    return p


def _project_dir_from_task(task: Any) -> Path | None:
    if task is None:
        return None
    body = getattr(task, "body", "") or ""
    m = _FILE_SUPERPOWERS_RE.search(body)
    if m:
        raw = m.group(1)
        if raw.startswith("/") and len(raw) > 2 and raw[2] == ":":
            raw = raw[1:]
        cand = Path(raw)
        if not _is_hermes_internal_dir(cand):
            return cand
    m_root = _PROJECT_ROOT_LINE_RE.search(body)
    if m_root:
        cand = Path(m_root.group(1)).expanduser()
        if not _is_hermes_internal_dir(cand):
            return cand
    ws = getattr(task, "workspace_path", None) or ""
    if ws:
        cand = _strip_worktree_path(ws)
        if cand is not None and not _is_hermes_internal_dir(cand):
            return cand
    return None


def resolve_project_dir(
    conn: Any | None = None,
    *,
    task: Any | None = None,
    explicit_project_dir: str | Path | None = None,
) -> Path | None:
    """Locate an existing main project root (never a worktree subdir or ~/.hermes)."""
    if explicit_project_dir:
        cand = _strip_worktree_path(str(explicit_project_dir))
        if cand is not None and not _is_hermes_internal_dir(cand) and cand.is_dir():
            return cand.resolve()

    cand = _project_dir_from_task(task)
    if cand is not None and cand.is_dir():
        return cand.resolve()

    if conn is not None:
        try:
            for other in _hermes.list_tasks(conn):
                found = _project_dir_from_task(other)
                if found is not None and found.is_dir():
                    return found.resolve()
        except Exception:
            pass

    last_proj = state.get_last_project_dir()
    if last_proj:
        cand = Path(last_proj).expanduser()
        if not _is_hermes_internal_dir(cand) and cand.is_dir():
            return cand.resolve()

    return None


def _log_paths(project_dir: Path) -> tuple[Path, Path]:
    logs_dir = project_dir / ".superpowers" / "logs"
    return logs_dir / "execution-log.md", logs_dir / "events.jsonl"


def _meta_path(project_dir: Path) -> Path:
    return project_dir / ".superpowers" / "logs" / "meta.json"


def _load_log_meta(project_dir: Path) -> dict[str, Any]:
    mp = _meta_path(project_dir)
    if not mp.is_file():
        return {}
    try:
        data = json.loads(mp.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_log_meta(project_dir: Path, meta: dict[str, Any]) -> None:
    mp = _meta_path(project_dir)
    mp.parent.mkdir(parents=True, exist_ok=True)
    mp.write_text(json.dumps(meta, indent=2), encoding="utf-8")


def format_model_label(model: str | None = None, provider: str | None = None) -> str:
    mod = (model or "").strip()
    prov = (provider or "").strip()
    if mod and prov:
        if mod.startswith(f"{prov}/"):
            return mod
        return f"{prov}/{mod}"
    if mod:
        return mod
    if prov:
        return prov
    return ""


def default_profile_model(raw_config: dict[str, Any] | None = None) -> str:
    cfg = raw_config if raw_config is not None else _hermes.load_config()
    m = cfg.get("model") if isinstance(cfg, dict) else None
    if isinstance(m, dict):
        return format_model_label(
            str(m.get("default") or m.get("model") or ""),
            str(m.get("provider") or ""),
        )
    if isinstance(m, str):
        return m.strip()
    return ""


def remember_run_model(task_id: str | None, model: str | None, *, provider: str | None = None) -> None:
    tid = (task_id or "").strip()
    if not tid:
        return
    label = format_model_label(model, provider)
    if label:
        _RUN_MODELS[tid] = label


def get_run_model(task_id: str | None, *, task: Any | None = None, raw_config: dict[str, Any] | None = None) -> str:
    tid = (task_id or "").strip()
    if tid and tid in _RUN_MODELS:
        return _RUN_MODELS[tid]
    if task is not None and getattr(task, "model_override", None):
        return format_model_label(
            getattr(task, "model_override", None),
            getattr(task, "provider_override", None),
        )
    return default_profile_model(raw_config) or "(profile default)"


def _clean_one_line(text: str | None, *, limit: int = 180) -> str:
    cleaned = " ".join(str(text or "").replace("|", "/").split())
    if len(cleaned) <= limit:
        return cleaned
    return f"{cleaned[: limit - 3].rstrip()}..."


def _is_log_card(task: Any) -> bool:
    title = (getattr(task, "title", "") or "").lower()
    return EXECUTION_LOG_MARKER in title


def _read_events(jsonl_path: Path) -> list[dict[str, Any]]:
    if not jsonl_path.is_file():
        return []
    out: list[dict[str, Any]] = []
    try:
        for line in jsonl_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
                if isinstance(row, dict):
                    out.append(row)
            except ValueError:
                continue
    except OSError:
        return []
    return out


def _append_log_entry(project_dir: Path, entry: dict[str, Any]) -> bool:
    """Append ``entry`` to events.jsonl and execution-log.md (deduped by ``dedupe_key`` if set)."""
    md_path, jsonl_path = _log_paths(project_dir)
    with _LOG_LOCK:
        md_path.parent.mkdir(parents=True, exist_ok=True)
        dedupe_key = entry.get("dedupe_key")
        if dedupe_key:
            existing = _read_events(jsonl_path)
            if any(r.get("dedupe_key") == dedupe_key for r in existing):
                return False
            # Also avoid duplicating a live-logged event with the same (task_id, event) within +-30s
            ev_ts = float(entry.get("ts") or 0.0)
            ev_tid = entry.get("task_id") or ""
            ev_name = entry.get("event") or ""
            if ev_tid and ev_name and ev_ts > 0.0:
                if any(
                    r.get("task_id") == ev_tid
                    and r.get("event") == ev_name
                    and abs(float(r.get("ts") or 0.0) - ev_ts) <= 30.0
                    for r in existing
                ):
                    return False

        with jsonl_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")

        if not md_path.exists():
            header = (
                f"# Superpowers Execution & Escalation Log\n\n"
                f"- **Project Root:** `{project_dir}`\n"
                f"- **Created:** `{_utc_iso()}`\n\n"
                "| Time (UTC) | Card | Event | Actor | Model | Details |\n"
                "|---|---|---|---|---|---|\n"
            )
            md_path.write_text(header, encoding="utf-8")

        card_col = f"`{entry['task_id']}`" if entry.get("task_id") else "—"
        if entry.get("task_title"):
            card_col = f"`{entry['task_id']}` {_clean_one_line(entry['task_title'], limit=55)}"
        row_md = (
            f"| `{entry['time']}` | {card_col} | `{entry['event']}` | "
            f"`{entry.get('actor') or '—'}` | `{entry.get('model') or '—'}` | "
            f"{_clean_one_line(entry.get('summary'), limit=220)} |\n"
        )
        with md_path.open("a", encoding="utf-8") as fh:
            fh.write(row_md)
        return True


def _plan_progress_line(tasks: list[Any]) -> str:
    plan_tasks = [
        t for t in tasks
        if not _is_log_card(t)
        and "[brainstorming]" not in (t.title or "").lower()
        and "[planning]" not in (t.title or "").lower()
        and "[decision]" not in (t.title or "").lower()
    ]
    if not plan_tasks:
        return "No execution cards yet"
    counts: dict[str, int] = {"done": 0, "running": 0, "review": 0, "blocked": 0, "ready": 0, "todo": 0}
    for t in plan_tasks:
        st = (getattr(t, "status", "") or "").lower()
        if st in counts:
            counts[st] += 1
        elif st == "scheduled" or st == "triage":
            counts.setdefault(st, 0)
            counts[st] += 1
    total = len(plan_tasks)
    parts = [
        f"Done `{counts['done']}/{total}`",
        f"Running `{counts['running']}`",
        f"Review `{counts['review']}`",
        f"Blocked `{counts['blocked']}`",
        f"Ready `{counts['ready']}`",
        f"Todo `{counts['todo']}`",
    ]
    for extra in ("scheduled", "triage"):
        if counts.get(extra):
            parts.append(f"{extra.title()} `{counts[extra]}`")
    return " · ".join(parts)


def _find_or_create_log_card(conn: Any, *, board: str | None, body: str) -> str:
    for t in _hermes.list_tasks(conn):
        if _is_log_card(t):
            _hermes.update_card(conn, t.id, body=body)
            return t.id
    return _hermes.create_card(
        conn,
        title=EXECUTION_LOG_TITLE,
        body=body,
        assignee=None,
        created_by="superpowers",
        initial_status="blocked",
        block_kind="needs_input",
        block_reason="Live Superpowers execution & escalation log (auto-updated; never dispatched).",
        board=board,
    )


def _read_session_tokens_map(db_to_sids: dict[str, set[str]]) -> dict[tuple[str, str], dict[str, Any]]:
    """Read token counters from Hermes profile ``state.db`` files in read-only mode (best-effort)."""
    results: dict[tuple[str, str], dict[str, Any]] = {}
    for db_str, sids in db_to_sids.items():
        if not db_str or not sids:
            continue
        db_path = Path(db_str)
        if not db_path.is_file():
            continue
        uri = f"{db_path.resolve().as_uri()}?mode=ro"
        conn_ro = None
        try:
            conn_ro = sqlite3.connect(uri, uri=True, timeout=2.0)
            conn_ro.row_factory = sqlite3.Row
            cols = {
                str(r["name"])
                for r in conn_ro.execute("PRAGMA table_info(sessions)").fetchall()
            }
            if "id" not in cols or "input_tokens" not in cols or "output_tokens" not in cols:
                continue
            want_cols = [
                c
                for c in (
                    "id",
                    "model",
                    "input_tokens",
                    "output_tokens",
                    "cache_read_tokens",
                    "cache_write_tokens",
                    "reasoning_tokens",
                )
                if c in cols
            ]
            sid_list = sorted(sids)
            placeholders = ",".join("?" for _ in sid_list)
            rows = conn_ro.execute(
                f"SELECT {', '.join(want_cols)} FROM sessions WHERE id IN ({placeholders})",
                tuple(sid_list),
            ).fetchall()
            for r in rows:
                results[(db_str, str(r["id"]))] = {
                    "model": str(r["model"] or "") if "model" in want_cols else "",
                    "in": int(r["input_tokens"] or 0),
                    "out": int(r["output_tokens"] or 0),
                    "cache_read": int(r["cache_read_tokens"] or 0) if "cache_read_tokens" in want_cols else 0,
                    "reasoning": int(r["reasoning_tokens"] or 0) if "reasoning_tokens" in want_cols else 0,
                }
        except Exception:
            continue
        finally:
            if conn_ro is not None:
                try:
                    conn_ro.close()
                except Exception:
                    pass
    return results


def collect_board_token_usage(
    conn: Any,
    tasks: list[Any],
    *,
    reviewer_profile: str = "reviewer",
    since_ts: float = 0.0,
) -> list[dict[str, Any]]:
    """Aggregate real token usage across all execution cards by role/escalation bucket (zero LLM)."""
    bucket_order = [
        "Worker (default)",
        "Reviewer",
        "Superpowers Takeover",
        "Calling Mom Takeover",
        "Calling Mom Advice",
        "Olymp Advice",
    ]
    buckets: dict[str, dict[str, Any]] = {
        name: {"bucket": name, "count": 0, "models": set(), "in": 0, "out": 0, "cache_read": 0, "reasoning": 0}
        for name in bucket_order
    }

    rev_prof_l = (reviewer_profile or "reviewer").strip().lower()
    run_entries: list[tuple[str, str, str, str]] = []
    seen_sessions: set[tuple[str, str]] = set()
    db_to_sids: dict[str, set[str]] = {}

    for t in tasks:
        if _is_log_card(t):
            continue
        title_l = (getattr(t, "title", "") or "").lower()
        if "[brainstorming]" in title_l or "[planning]" in title_l or "[decision]" in title_l:
            continue

        try:
            events = _hermes.list_events(conn, t.id)
            comments = _hermes.list_comments(conn, t.id)
        except Exception:
            continue

        sp_esc_times = [
            int(getattr(c, "created_at", 0) or 0)
            for c in comments
            if "[superpowers/review-escalation:" in (getattr(c, "body", "") or "")
        ]
        cm_esc_times = [
            int(getattr(c, "created_at", 0) or 0)
            for c in comments
            if (getattr(c, "author", "") or "").strip().lower() == "escalation"
            or (
                "[superpowers/" not in (getattr(c, "body", "") or "")
                and "escalated to " in (getattr(c, "body", "") or "").lower()
            )
        ]

        for c in comments:
            c_ts = float(getattr(c, "created_at", 0) or 0)
            if since_ts > 0.0 and c_ts < since_ts:
                continue
            body = (getattr(c, "body", "") or "").strip()
            m_adv = _CM_ADVISOR_RE.match(body)
            if not m_adv:
                continue
            m_tok = _CM_TOKENS_RE.search(m_adv.group(4) or "")
            if not m_tok:
                continue
            in_tok = int(m_tok.group(1).replace(",", ""))
            out_tok = int(m_tok.group(2).replace(",", ""))
            prov_tag = (m_adv.group(3) or "").lower()
            bname = "Olymp Advice" if "olymp" in prov_tag else "Calling Mom Advice"
            b = buckets[bname]
            b["count"] += 1
            b["in"] += in_tok
            b["out"] += out_tok
            mod_name = (m_adv.group(2) or "").strip()
            if mod_name:
                b["models"].add(mod_name)

        active_override = ""
        override_source = ""
        last_claim_is_review = False

        for ev in events:
            kind = getattr(ev, "kind", "")
            payload = getattr(ev, "payload", None) or {}
            ev_ts = int(getattr(ev, "created_at", 0) or 0)

            if kind == "model_override_set":
                mod = str(payload.get("model") or "").strip()
                active_override = mod
                if not mod:
                    override_source = ""
                else:
                    if any(abs(ts - ev_ts) <= 15 for ts in sp_esc_times):
                        override_source = "superpowers"
                    elif any(abs(ts - ev_ts) <= 15 for ts in cm_esc_times):
                        override_source = "calling_mom"
                    elif sp_esc_times and not cm_esc_times:
                        override_source = "superpowers"
                    else:
                        override_source = "calling_mom"
            elif kind == "claimed":
                last_claim_is_review = str(payload.get("source_status") or "").lower() == "review"
            elif kind == "owner_admitted":
                if since_ts > 0.0 and float(ev_ts) < since_ts:
                    continue
                db_str = str(payload.get("db") or "").strip()
                sid = str(payload.get("session_id") or "").strip()
                if not (db_str and sid):
                    continue
                if (db_str, sid) in seen_sessions:
                    continue
                seen_sessions.add((db_str, sid))

                db_profile = Path(db_str).parent.name.lower()
                if last_claim_is_review or (rev_prof_l and db_profile == rev_prof_l):
                    bname = "Reviewer"
                elif active_override:
                    bname = "Superpowers Takeover" if override_source == "superpowers" else "Calling Mom Takeover"
                else:
                    bname = "Worker (default)"

                run_entries.append((bname, db_str, sid, active_override))
                db_to_sids.setdefault(db_str, set()).add(sid)

    sess_map = _read_session_tokens_map(db_to_sids)
    for bname, db_str, sid, fallback_mod in run_entries:
        rec = sess_map.get((db_str, sid))
        if rec is None:
            continue
        b = buckets[bname]
        b["count"] += 1
        b["in"] += rec["in"]
        b["out"] += rec["out"]
        b["cache_read"] += rec["cache_read"]
        b["reasoning"] += rec["reasoning"]
        m_lbl = rec["model"] or fallback_mod
        if m_lbl:
            b["models"].add(m_lbl)

    rows_out: list[dict[str, Any]] = []
    for name in bucket_order:
        b = buckets[name]
        if name == "Olymp Advice" and b["count"] == 0:
            continue
        rows_out.append({
            "bucket": name,
            "count": b["count"],
            "models": sorted(b["models"]),
            "in": b["in"],
            "out": b["out"],
            "cache_read": b["cache_read"],
            "reasoning": b["reasoning"],
            "total": b["in"] + b["out"],
        })
    return rows_out


def _format_token_usage_markdown(
    rows: list[dict[str, Any]],
    *,
    since_ts: float = 0.0,
    board: str | None = None,
    profile: str | None = None,
) -> list[str]:
    scope = f"Since {_utc_iso(since_ts)}" if since_ts > 0.0 else "All Plan Cards"
    prof = (profile or "").strip()
    prefix = f"hermes -p {prof}" if prof and prof != "default" else "hermes"
    board_flag = f" --board {board}" if board and board != "default" else ""
    reset_hint = f"_Reset token counter:_ `{prefix} superpowers log{board_flag} --reset-tokens`"
    if not rows or not any(r["count"] > 0 for r in rows):
        if since_ts > 0.0:
            return [
                f"## Token Usage Summary ({scope})",
                "_Token counter reset — no completed runs recorded since reset yet._",
                reset_hint,
                "",
            ]
        return []
    lines = [
        f"## Token Usage Summary ({scope})",
        "| Role / Bucket | Runs / Calls | Models | Input | Output | Cache Read | Total (In+Out) |",
        "|---|---:|---|---:|---:|---:|---:|",
    ]
    tot_c = tot_in = tot_out = tot_cr = tot_all = 0
    for r in rows:
        tot_c += r["count"]
        tot_in += r["in"]
        tot_out += r["out"]
        tot_cr += r["cache_read"]
        tot_all += r["total"]
        models_str = ", ".join(f"`{m}`" for m in r["models"]) if r["models"] else "—"
        lines.append(
            f"| {r['bucket']} | {r['count']} | {models_str} | "
            f"{r['in']:,} | {r['out']:,} | {r['cache_read']:,} | {r['total']:,} |"
        )
    lines.append(
        f"| **Total** | **{tot_c}** | | **{tot_in:,}** | **{tot_out:,}** | **{tot_cr:,}** | **{tot_all:,}** |"
    )
    lines.append("")
    lines.append(reset_hint)
    lines.append("")
    return lines


def _render_log_card_body(
    *,
    project_dir: Path,
    tasks: list[Any],
    events: list[dict[str, Any]],
    focus_task_id: str | None = None,
    token_rows: list[dict[str, Any]] | None = None,
    token_since_ts: float = 0.0,
    board: str | None = None,
    profile: str | None = None,
) -> str:
    md_path, _ = _log_paths(project_dir)
    log_link = _file_link(md_path)
    progress = _plan_progress_line(tasks)
    updated_at = _utc_iso()
    events = sorted(events, key=lambda r: float(r.get("ts") or 0.0))

    tasks_by_id = {t.id: t for t in tasks}
    target_id = focus_task_id
    if not target_id or target_id not in tasks_by_id:
        for ev in reversed(events):
            tid = ev.get("task_id")
            if tid and tid in tasks_by_id and not _is_log_card(tasks_by_id[tid]):
                target_id = tid
                break

    lines = [
        "# Live Execution & Escalation Log",
        "",
        f"- **Complete Log:** {log_link}",
        f"- **Project Root:** `{project_dir}`",
        f"- **Plan Progress:** {progress}",
        f"- **Last Updated:** `{updated_at}`",
        "",
    ]

    if target_id and target_id in tasks_by_id:
        t = tasks_by_id[target_id]
        override = format_model_label(getattr(t, "model_override", None), getattr(t, "provider_override", None))
        lines.extend([
            "## Latest Card Overview",
            f"- **Card:** `{t.id}` — `{t.title}`",
            f"- **Status:** `{t.status}` | **Assignee:** `{t.assignee or '(unassigned)'}` | "
            f"**Model Override:** `{override or '(default)'}`",
            "",
            "### Step-by-Step History (this card)",
        ])
        card_events = [e for e in events if e.get("task_id") == target_id][-20:]
        if card_events:
            for idx, ev in enumerate(card_events, start=1):
                hms = _utc_hms(ev.get("time"))
                lines.append(
                    f"{idx}. `{hms}` **{ev.get('event')}** — `{ev.get('actor') or '—'}` · "
                    f"`{ev.get('model') or '—'}` — {_clean_one_line(ev.get('summary'), limit=160)}"
                )
        else:
            lines.append("_No logged steps for this card yet._")
        lines.append("")

    if token_rows is not None:
        lines.extend(
            _format_token_usage_markdown(
                token_rows,
                since_ts=token_since_ts,
                board=board,
                profile=profile,
            )
        )

    lines.append("## Recent Activity Across All Cards")
    recent = list(reversed(events[-15:]))
    if recent:
        lines.extend([
            "| Time (UTC) | Card | Event | Actor | Model | Details |",
            "|---|---|---|---|---|---|",
        ])
        for ev in recent:
            hms = _utc_hms(ev.get("time"))
            cid = f"`{ev['task_id']}`" if ev.get("task_id") else "—"
            lines.append(
                f"| `{hms}` | {cid} | `{ev.get('event')}` | `{ev.get('actor') or '—'}` | "
                f"`{ev.get('model') or '—'}` | {_clean_one_line(ev.get('summary'), limit=110)} |"
            )
    else:
        lines.append("_No activity recorded yet._")

    return "\n".join(lines).strip() + "\n"


def _sync_calling_mom_comments_for_task(
    project_dir: Path,
    task: Any,
    comments: list[Any],
    *,
    board: str | None = None,
) -> int:
    """Ingest Calling Mom advisory/pre-flight comments not yet in the log (deduped by comment ID)."""
    added = 0
    for c in comments:
        body = (getattr(c, "body", "") or "").strip()
        if not body:
            continue
        body_l = body.lower()
        cid = getattr(c, "id", None)
        ts = getattr(c, "created_at", None)
        author = getattr(c, "author", "") or "calling-mom"
        event_name = ""
        model_label = ""
        summary = ""

        if body_l.startswith("[pre-flight] hold:"):
            event_name = "calling_mom_preflight_hold (mid-run)"
            model_label = "(pre-flight)"
            summary = f"Mid-run command blocked (worker continues): {body.splitlines()[0]}"
        elif body_l.startswith("[mom answered]"):
            event_name = "calling_mom_answered"
            model_label = "Mom"
            summary = body.splitlines()[0]
        elif body_l.startswith("[olymp answered]"):
            event_name = "calling_mom_olymp_answered"
            model_label = "Olymp"
            summary = body.splitlines()[0]
        else:
            m = _CM_ADVISOR_RE.match(body)
            if m:
                event_name = "calling_mom_advice (mid-run)"
                model_label = format_model_label(m.group(2), m.group(3))
                summary = f"Mid-run Mom advice (worker continues): [{m.group(1)}] {m.group(4)}"

        if not event_name:
            continue

        entry = {
            "ts": float(ts) if ts else time.time(),
            "time": _utc_iso(ts),
            "board": board or "default",
            "task_id": task.id,
            "task_title": task.title,
            "event": event_name,
            "actor": author,
            "model": model_label or "(calling-mom)",
            "summary": _clean_one_line(summary, limit=220),
            "dedupe_key": f"cm_comment:{board or 'default'}:{task.id}:{cid}",
        }
        if _append_log_entry(project_dir, entry):
            added += 1
    return added


def record_event(
    conn: Any | None,
    *,
    task_id: str | None = None,
    event: str,
    actor: str = "",
    model: str = "",
    summary: str = "",
    board: str | None = None,
    project_dir: str | Path | None = None,
    dedupe_key: str | None = None,
    ts: float | int | None = None,
    update_card: bool = True,
) -> dict[str, Any]:
    """Append one zero-LLM event to execution-log.md and refresh the [execution-log] blocked card."""
    try:
        task = _hermes.get_task(conn, task_id) if (conn is not None and task_id) else None
        if task is not None and _is_log_card(task):
            return {"ok": False, "skipped": "log_card"}

        resolved_proj = resolve_project_dir(conn, task=task, explicit_project_dir=project_dir)
        if resolved_proj is None:
            return {"ok": False, "skipped": "no_project_dir"}

        if conn is not None and task is not None:
            try:
                _sync_calling_mom_comments_for_task(
                    resolved_proj, task, _hermes.list_comments(conn, task.id), board=board
                )
            except Exception:
                pass

        entry: dict[str, Any] = {
            "ts": float(ts) if ts is not None else time.time(),
            "time": _utc_iso(ts),
            "board": board or "default",
            "task_id": task.id if task is not None else (task_id or ""),
            "task_title": task.title if task is not None else "",
            "event": event,
            "actor": actor or _hermes.current_profile(),
            "model": model or get_run_model(task_id, task=task),
            "summary": _clean_one_line(summary, limit=240),
        }
        if dedupe_key:
            entry["dedupe_key"] = dedupe_key

        appended = _append_log_entry(resolved_proj, entry)
        log_card_id = None
        if update_card and conn is not None:
            tasks = _hermes.list_tasks(conn)
            _, jsonl_path = _log_paths(resolved_proj)
            events = _read_events(jsonl_path)
            rev_prof = config.read_calling_mom_routes().get("reviewer_profile") or "reviewer"
            since_ts = float(_load_log_meta(resolved_proj).get("token_usage_since_ts") or 0.0)
            token_rows = collect_board_token_usage(
                conn, tasks, reviewer_profile=rev_prof, since_ts=since_ts
            )
            body = _render_log_card_body(
                project_dir=resolved_proj,
                tasks=tasks,
                events=events,
                focus_task_id=task.id if task is not None else None,
                token_rows=token_rows,
                token_since_ts=since_ts,
                board=board,
                profile=(getattr(task, "assignee", None) if task is not None else None) or _hermes.current_profile(),
            )
            log_card_id = _find_or_create_log_card(conn, board=board, body=body)

        md_path, _ = _log_paths(resolved_proj)
        return {
            "ok": True,
            "appended": appended,
            "log_path": str(md_path),
            "log_card_id": log_card_id,
        }
    except Exception as exc:  # pragma: no cover - logger must never break hooks
        logger.warning("superpowers: activity.record_event failed: %s", exc)
        return {"ok": False, "error": str(exc)}


def sync_board_log(
    *,
    board: str | None = None,
    project_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Backfill existing board events/comments (idempotently) and refresh the [execution-log] card."""
    if not _hermes.has_kanban_db():
        return {"ok": False, "error": "Hermes Kanban DB unavailable"}
    with _hermes.connect_board(board) as conn:
        tasks = _hermes.list_tasks(conn)
        resolved_proj = resolve_project_dir(conn, explicit_project_dir=project_dir)
        if resolved_proj is None:
            return {"ok": False, "error": "Could not resolve project directory for this board"}

        raw_cfg = _hermes.load_config()
        routes = config.resolve_effective_mom_routes(raw_cfg)
        worker_default = default_profile_model(raw_cfg) or "(worker default)"
        reviewer_prof = routes["reviewer_profile"] or "reviewer"
        reviewer_model = ""
        try:
            rev_cfg = _hermes.load_profile_config(reviewer_prof)
            reviewer_model = default_profile_model(rev_cfg)
        except Exception:
            reviewer_model = ""
        if not reviewer_model:
            reviewer_model = f"({reviewer_prof} model)"

        synced = 0
        latest_tid: str | None = None
        latest_ts: float = 0.0

        for t in tasks:
            if _is_log_card(t):
                continue
            if "[brainstorming]" in (t.title or "").lower() or "[planning]" in (t.title or "").lower():
                continue

            comments = _hermes.list_comments(conn, t.id)
            events = _hermes.list_events(conn, t.id)
            synced += _sync_calling_mom_comments_for_task(resolved_proj, t, comments, board=board)

            # Backfill Superpowers advice / escalation comments
            for c in comments:
                cbody = (getattr(c, "body", "") or "").strip()
                m_mod = _SP_ADVICE_MODEL_RE.search(cbody)
                c_model = m_mod.group(1) if m_mod else format_model_label(routes["mom_model"], routes["mom_provider"])
                cid = getattr(c, "id", None)
                cts = getattr(c, "created_at", None)
                if "[superpowers/mom-advice:rev-" in cbody:
                    first_line = cbody.splitlines()[1] if len(cbody.splitlines()) > 1 else cbody
                    entry = {
                        "ts": float(cts) if cts else time.time(),
                        "time": _utc_iso(cts),
                        "board": board or "default",
                        "task_id": t.id,
                        "task_title": t.title,
                        "event": "mom_advice",
                        "actor": "superpowers",
                        "model": c_model or "(mom)",
                        "summary": _clean_one_line(first_line, limit=220),
                        "dedupe_key": f"sp_comment:{board or 'default'}:{t.id}:{cid}",
                    }
                    if _append_log_entry(resolved_proj, entry):
                        synced += 1
                elif "[superpowers/review-escalation:rev-" in cbody:
                    entry = {
                        "ts": float(cts) if cts else time.time(),
                        "time": _utc_iso(cts),
                        "board": board or "default",
                        "task_id": t.id,
                        "task_title": t.title,
                        "event": "mom_takeover",
                        "actor": "superpowers",
                        "model": c_model or "(mom)",
                        "summary": _clean_one_line(cbody, limit=220),
                        "dedupe_key": f"sp_comment:{board or 'default'}:{t.id}:{cid}",
                    }
                    if _append_log_entry(resolved_proj, entry):
                        synced += 1

            # Track model override evolution as we walk events chronologically
            active_override = ""
            for ev in events:
                kind = getattr(ev, "kind", "")
                payload = getattr(ev, "payload", None) or {}
                ev_ts = getattr(ev, "created_at", None) or 0
                ev_id = getattr(ev, "id", None)
                if ev_ts >= latest_ts:
                    latest_ts = float(ev_ts)
                    latest_tid = t.id

                if kind == "model_override_set":
                    active_override = format_model_label(payload.get("model"), payload.get("provider"))
                    entry = {
                        "ts": float(ev_ts),
                        "time": _utc_iso(ev_ts),
                        "board": board or "default",
                        "task_id": t.id,
                        "task_title": t.title,
                        "event": "model_override_set",
                        "actor": "superpowers",
                        "model": active_override or "(cleared)",
                        "summary": f"Card model override set to {active_override or '(default)'}",
                        "dedupe_key": f"kb_event:{board or 'default'}:{t.id}:{ev_id}",
                    }
                    if _append_log_entry(resolved_proj, entry):
                        synced += 1
                elif kind == "claimed":
                    is_rev = str(payload.get("source_status") or "").lower() == "review"
                    run_num = payload.get("run_id")
                    run_tag = f"run #{run_num} " if run_num is not None else ""
                    ev_name = "review_started" if is_rev else "worker_started"
                    actor = reviewer_prof if is_rev else str(t.assignee or "worker")
                    model_str = reviewer_model if is_rev else (active_override or worker_default)
                    summ = (
                        f"Independent review {run_tag}started"
                        if is_rev
                        else f"Worker execution {run_tag}started"
                    )
                    entry = {
                        "ts": float(ev_ts),
                        "time": _utc_iso(ev_ts),
                        "board": board or "default",
                        "task_id": t.id,
                        "task_title": t.title,
                        "event": ev_name,
                        "actor": actor,
                        "model": model_str,
                        "summary": summ,
                        "dedupe_key": f"kb_event:{board or 'default'}:{t.id}:{ev_id}",
                    }
                    if _append_log_entry(resolved_proj, entry):
                        synced += 1
                elif kind in {
                    "review_requested",
                    "changes_requested",
                    "completed",
                    "blocked",
                    "reclaimed",
                    "crashed",
                    "timed_out",
                    "gave_up",
                    "spawn_failed",
                }:
                    if kind == "changes_requested":
                        ev_name = "review_finished [CHANGES_REQUESTED]"
                        actor = str(payload.get("reviewer") or reviewer_prof)
                        model_str = reviewer_model
                        summ = str(payload.get("reason") or "Changes requested")
                    elif kind == "completed":
                        actor = str(t.assignee or reviewer_prof)
                        is_rev_done = actor == reviewer_prof or "[review]" in (t.title or "").lower()
                        ev_name = "review_finished [APPROVED]" if is_rev_done else "worker_finished [OK]"
                        model_str = reviewer_model if actor == reviewer_prof else (active_override or worker_default)
                        summ = str(payload.get("summary") or t.summary or "Completed")
                    elif kind == "blocked":
                        ev_name = "worker_finished [BLOCKED]"
                        actor = str(t.assignee or "worker")
                        model_str = active_override or worker_default
                        summ = str(payload.get("reason") or t.block_reason or "Blocked")
                    elif kind in {"crashed", "timed_out", "gave_up", "spawn_failed"}:
                        ev_name = f"worker_finished [ERROR: {kind}]"
                        actor = str(t.assignee or "worker")
                        model_str = active_override or worker_default
                        summ = str(payload.get("error") or payload.get("reason") or kind)
                    elif kind == "reclaimed":
                        ev_name = "worker_reclaimed"
                        actor = str(t.assignee or "dispatcher")
                        model_str = active_override or worker_default
                        summ = str(payload.get("reason") or "Reclaimed")
                    else:
                        ev_name = "worker_finished [OK -> review]"
                        actor = str(payload.get("implementer") or t.assignee or "worker")
                        model_str = active_override or worker_default
                        summ = str(payload.get("summary") or "Worker finished OK; submitted for review")
                    entry = {
                        "ts": float(ev_ts),
                        "time": _utc_iso(ev_ts),
                        "board": board or "default",
                        "task_id": t.id,
                        "task_title": t.title,
                        "event": ev_name,
                        "actor": actor,
                        "model": model_str,
                        "summary": _clean_one_line(summ, limit=220),
                        "dedupe_key": f"kb_event:{board or 'default'}:{t.id}:{ev_id}",
                    }
                    if _append_log_entry(resolved_proj, entry):
                        synced += 1

        md_path, jsonl_path = _log_paths(resolved_proj)
        all_events = _read_events(jsonl_path)
        all_events.sort(key=lambda r: float(r.get("ts") or 0.0))
        if all_events and synced > 0:
            with _LOG_LOCK:
                header = (
                    f"# Superpowers Execution & Escalation Log\n\n"
                    f"- **Project Root:** `{resolved_proj}`\n"
                    f"- **Updated:** `{_utc_iso()}`\n\n"
                    "| Time (UTC) | Card | Event | Actor | Model | Details |\n"
                    "|---|---|---|---|---|---|\n"
                )
                rows_md = []
                for entry in all_events:
                    card_col = f"`{entry['task_id']}`" if entry.get("task_id") else "—"
                    if entry.get("task_title"):
                        card_col = f"`{entry['task_id']}` {_clean_one_line(entry['task_title'], limit=55)}"
                    rows_md.append(
                        f"| `{entry['time']}` | {card_col} | `{entry['event']}` | "
                        f"`{entry.get('actor') or '—'}` | `{entry.get('model') or '—'}` | "
                        f"{_clean_one_line(entry.get('summary'), limit=220)} |\n"
                    )
                md_path.write_text(header + "".join(rows_md), encoding="utf-8")
                jsonl_path.write_text(
                    "".join(json.dumps(entry, ensure_ascii=False) + "\n" for entry in all_events),
                    encoding="utf-8",
                )
        since_ts = float(_load_log_meta(resolved_proj).get("token_usage_since_ts") or 0.0)
        token_rows = collect_board_token_usage(
            conn, tasks, reviewer_profile=reviewer_prof, since_ts=since_ts
        )
        body = _render_log_card_body(
            project_dir=resolved_proj,
            tasks=tasks,
            events=all_events,
            focus_task_id=latest_tid,
            token_rows=token_rows,
            token_since_ts=since_ts,
            board=board,
            profile=_hermes.current_profile(),
        )
        log_card_id = _find_or_create_log_card(conn, board=board, body=body)
        return {
            "ok": True,
            "events_synced": synced,
            "total_events": len(all_events),
            "log_path": str(md_path),
            "log_card_id": log_card_id,
            "project_dir": str(resolved_proj),
            "token_usage": token_rows,
            "token_usage_since_ts": since_ts,
        }


def reset_token_usage(
    *,
    board: str | None = None,
    project_dir: str | Path | None = None,
    now_ts: float | None = None,
) -> dict[str, Any]:
    """Reset the token usage summary window to ``now`` (non-destructive: keeps all DB history)."""
    if not _hermes.has_kanban_db():
        return {"ok": False, "error": "Hermes Kanban DB unavailable"}
    with _hermes.connect_board(board) as conn:
        resolved_proj = resolve_project_dir(conn, explicit_project_dir=project_dir)
    if resolved_proj is None:
        return {"ok": False, "error": "Could not resolve project directory for this board"}
    ts = float(now_ts if now_ts is not None else time.time())
    meta = _load_log_meta(resolved_proj)
    meta["token_usage_since_ts"] = ts
    _save_log_meta(resolved_proj, meta)
    return sync_board_log(board=board, project_dir=resolved_proj)


def _classify_tool_result(result: Any) -> tuple[str, str]:
    """Classify a Kanban tool call result as ``('ok', '')``, ``('ignore', '')``, ``('review_handoff', '')``, or ``('blocked', reason)``."""
    if result is None:
        return "ok", ""
    text = ""
    if isinstance(result, dict):
        text = str(result.get("error") or result.get("message") or result.get("blocked") or "")
        is_err = bool(result.get("ok") is False or result.get("error") or result.get("blocked"))
    else:
        raw = str(result).strip()
        is_err = False
        if raw.startswith("{"):
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, dict):
                    text = str(parsed.get("error") or parsed.get("message") or parsed.get("blocked") or "")
                    is_err = bool(parsed.get("ok") is False or parsed.get("error") or parsed.get("blocked"))
                else:
                    text = raw
            except ValueError:
                text = raw
        else:
            text = raw

    low = text.lower()
    # Calling Mom async verify: polling wait — skip completely to avoid log spam
    if "verify running:" in low or "call kanban_complete again" in low:
        return "ignore", ""
    # Calling Mom intercepts kanban_complete on [review] cards and hands off to reviewer — that IS success!
    if "handed to the reviewer profile" in low or ("marked for review" in low and "kanban_request_review" in low):
        return "review_handoff", ""
    if is_err:
        return "blocked", text or "rejected"
    if any(
        marker in low
        for marker in (
            "blocked by ",
            "[pre-flight]",
            "verify failed",
            "verification failed",
            "cannot complete",
            "refused:",
            "error:",
        )
    ):
        return "blocked", text
    return "ok", ""


def on_post_tool_call(
    *,
    tool_name: str = "",
    args: dict[str, Any] | None = None,
    result: Any = None,
    status: str | None = None,
    **_: Any,
) -> None:
    """Zero-LLM hook logging worker & reviewer Kanban status transitions with the active run model."""
    watched = {"kanban_complete", "kanban_request_review", "kanban_request_changes", "kanban_block"}
    if tool_name not in watched:
        return
    if not _hermes.has_kanban_db():
        return
    task_id = str((args or {}).get("task_id") or os.environ.get("HERMES_KANBAN_TASK", "")).strip()
    if not task_id:
        return
    board = str((args or {}).get("board") or os.environ.get("HERMES_KANBAN_BOARD", "")).strip() or None
    try:
        raw_cfg = _hermes.load_config()
        routes = config.read_calling_mom_routes(raw_cfg)
        profile = _hermes.current_profile()
        is_reviewer = bool(routes["reviewer_profile"] and profile == routes["reviewer_profile"])

        with _hermes.connect_board(board) as conn:
            task = _hermes.get_task(conn, task_id)
            if task is None or _is_log_card(task):
                return
            model_label = get_run_model(task_id, task=task, raw_config=raw_cfg)
            a = args or {}

            kind, detail = _classify_tool_result(result)
            if kind == "ignore":
                return
            if kind == "blocked" or (status == "error" and kind != "review_handoff"):
                reason = detail or _clean_one_line(str(result or f"{tool_name} failed"), limit=200)
                record_event(
                    conn,
                    task_id=task_id,
                    event=f"{tool_name}_blocked (mid-run)",
                    actor=profile,
                    model=model_label,
                    summary=f"Blocked/rejected (worker continues): {reason}",
                    board=board,
                )
                return

            if kind == "review_handoff":
                event_name = "worker_finished [OK -> review]"
                summary = str(a.get("summary") or "Worker finished OK; handed off to reviewer")
            elif tool_name == "kanban_request_changes":
                event_name = "review_finished [CHANGES_REQUESTED]"
                summary = str(a.get("reason") or a.get("summary") or "Changes requested by reviewer")
            elif tool_name == "kanban_block":
                event_name = "worker_finished [BLOCKED]"
                summary = str(a.get("reason") or "Card blocked")
            elif tool_name == "kanban_request_review":
                event_name = "worker_finished [OK -> review]"
                summary = str(a.get("summary") or "Worker finished OK; submitted for review")
            else:
                # kanban_complete: reviewer approves (APPROVED), worker submits for [review] or finishes OK
                if is_reviewer:
                    event_name = "review_finished [APPROVED]"
                    summary = str(a.get("summary") or "Reviewed and approved")
                elif "[review]" in (task.title or "").lower() or "[review]" in (task.body or "").lower():
                    event_name = "worker_finished [OK -> review]"
                    summary = str(a.get("summary") or "Worker finished OK; routed to review")
                else:
                    event_name = "worker_finished [OK]"
                    summary = str(a.get("summary") or "Worker finished OK")

            record_event(
                conn,
                task_id=task_id,
                event=event_name,
                actor=profile,
                model=model_label,
                summary=summary,
                board=board,
            )

            # Keep reviewer isolated on its own profile model: clear worker override on review handoff,
            # and restore it when reviewer requests changes so the worker retains Mom/Terra takeover.
            try:
                try:
                    from . import escalation as _esc
                except ImportError:
                    import escalation as _esc
                if event_name == "worker_finished [OK -> review]" and not is_reviewer:
                    _esc.clear_model_override_for_review(conn, task_id)
                    _esc.ensure_independent_reviewer_assigned(
                        conn,
                        task_id,
                        reviewer_profile=routes["reviewer_profile"],
                        current_profile=profile,
                    )
                elif tool_name == "kanban_request_changes" and is_reviewer:
                    _esc.restore_worker_model_override_after_review(conn, task_id)
                    _esc.defer_deepseek_card_after_review(conn, task_id, approved=False, board=board)
                elif tool_name == "kanban_complete" and is_reviewer:
                    _esc.defer_deepseek_card_after_review(conn, task_id, approved=True, board=board)
            except Exception as exc:
                logger.warning("superpowers: reviewer model_override handoff failed for %s: %s", task_id, exc)
    except Exception as exc:  # pragma: no cover - hook must fail open
        logger.warning("superpowers: activity.on_post_tool_call failed for %s: %s", task_id, exc)
