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
        and "[ohmygame-design]" not in (t.title or "").lower()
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
        if "[brainstorming]" in title_l or "[ohmygame-design]" in title_l or "[planning]" in title_l or "[decision]" in title_l:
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
            if "[brainstorming]" in (t.title or "").lower() or "[ohmygame-design]" in (t.title or "").lower() or "[planning]" in (t.title or "").lower():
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
    # Calling Mom intercepts kanban_complete on [review] cards and hands off to reviewer — that IS success!
    # Check BEFORE verify-poll ignore because Calling Mom's redirect ends with "do not call kanban_complete again".
    if "handed to the reviewer profile" in low or ("marked for review" in low and "kanban_request_review" in low):
        return "review_handoff", ""
    # Calling Mom async verify: polling wait — skip completely to avoid log spam
    if "verify running:" in low or (
        ("call kanban_complete again" in low or "call kanban_request_review again" in low)
        and "do not call kanban_complete again" not in low
    ):
        return "ignore", ""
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


_TASK_NUM_RE = re.compile(r"\[Task\s+(\d+)/", re.I)
_HEX_PREFIX_RE = re.compile(r"^(?:t_)?([0-9a-f]{4,16})$", re.I)
_VERIFY_CMD_LINE_RE = re.compile(r"(?im)^\s*verify\s*:\s*(.+?)\s*$")
_FULL_VERIFY_CALL_RE = re.compile(r"(?:^|\s)(?:(?:python3?|bash|sh)\s+|\./)(?:\S*/)?(verify\S*\.(?:py|sh))(?:\s+([^|;&\n>]+))?", re.I)
_SHELL_INSPECT_RE = re.compile(r"\b(sed|grep|rg|egrep|fgrep|cat|head|tail|find|awk|wc|nl)\b")
_UNIT_TEST_RE = re.compile(r"\b(?:pytest|vitest|jest|mocha|unittest)\b|\b(?:cargo|go|npm|pnpm|yarn|bun)\s+test\b", re.I)
_SHELL_SEG_SPLIT_RE = re.compile(r"\s*(?:&&|\|\||;|\n)\s*")
_SHELL_PREFIX_RE = re.compile(r"^(?:(?:timeout(?:\s+\S+)?|set\s+-[a-zA-Z]+|set\s+-o\s+\S+)\s+|[A-Za-z_][A-Za-z0-9_]*=\S+\s+)+")
_NON_EXEC_LEADING_RE = re.compile(r"^(?:grep|rg|egrep|fgrep|sed|awk|cat|head|tail|less|wc|ls|stat|git|diff|echo|printf|test|\[)\b", re.I)
_LOG_TS_RE = re.compile(r"^(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2})(?:[.,]\d+)?\s+")
_LOG_SID_RE = re.compile(r"\[\s*([a-z0-9_-]+-[0-9a-f]{12,})\s*\]", re.I)


def parse_card_selector(spec: str | None) -> dict[str, Any] | None:
    """Parse card selector supporting task numbers/ranges (``1``, ``1-15``), short/full task IDs
    (``640728``, ``e7321a``, ``t_640728de``), ``final`` (Final Review), or ``all``/empty -> None."""
    raw = str(spec or "").strip()
    if not raw or raw.lower() in {"all", "*"}:
        return None
    nums: set[int] = set()
    id_prefixes: set[str] = set()
    include_final = False
    for part in raw.split(","):
        token = part.strip()
        if not token:
            continue
        low = token.lower()
        if low in {"final", "final-review", "final_review"}:
            include_final = True
            continue
        if "-" in token and not low.startswith("t_"):
            a, sep, b = token.partition("-")
            if not (sep and a.strip().isdigit() and b.strip().isdigit()):
                raise ValueError(
                    f"Invalid card range {token!r}; expected e.g. '1', '1-15', '640728', or 't_640728de'"
                )
            lo, hi = int(a.strip()), int(b.strip())
            if lo < 1 or hi < lo or (hi - lo) > 500:
                raise ValueError(f"Invalid card range {token!r}")
            nums.update(range(lo, hi + 1))
            continue
        if low.startswith("t_"):
            m_hex = _HEX_PREFIX_RE.match(low)
            if not m_hex:
                raise ValueError(f"Invalid task ID {token!r}; expected e.g. 't_640728de' or '640728'")
            id_prefixes.add(m_hex.group(1).lower())
            continue
        if token.isdigit():
            # 6+ digit tokens (e.g. '640728' shown next to status in Hermes UI) are short task IDs;
            # 1-5 digit tokens are plan card numbers.
            if len(token) >= 6:
                id_prefixes.add(low)
            else:
                val = int(token)
                if val < 1:
                    raise ValueError(f"Card number must be >= 1, got {token!r}")
                nums.add(val)
            continue
        m_hex = _HEX_PREFIX_RE.match(low)
        if m_hex:
            id_prefixes.add(m_hex.group(1).lower())
            continue
        raise ValueError(
            f"Invalid card spec {token!r}; expected e.g. '1', '1-15', '640728', 't_640728de', or 'final'"
        )
    if not (nums or id_prefixes or include_final):
        raise ValueError(f"Empty card spec {spec!r}")
    return {"nums": nums, "id_prefixes": id_prefixes, "include_final": include_final}


def parse_card_spec(spec: str | None) -> set[int] | None:
    """Parse numeric card selector ``1``, ``1-15``, ``1,5,19-22``, or ``all``/empty -> None."""
    sel = parse_card_selector(spec)
    if sel is None:
        return None
    if sel["id_prefixes"] or sel["include_final"]:
        raise ValueError(f"Expected numeric card spec, got {spec!r}")
    return set(sel["nums"])


def _classify_error_log_line(line: str) -> tuple[str, bool]:
    """Return ``(category, is_actionable)`` for one line from Hermes ``errors.log``."""
    low = line.lower()
    if "plugin 'basic' tried to register dashboard-auth" in low:
        return "basic_plugin_scope", False
    if "this card is marked for review" in low and "kanban_request_review" in low:
        return "review_redirect", False
    if "verify running:" in low:
        return "verify_poll", False
    if "tool write_file returned error" in low and "refusing to overwrite" in low:
        return "write_guard", False
    if "tool patch returned error" in low:
        return "patch_retry", False
    if "tool terminal returned error" in low:
        return "tdd_terminal_exit", False
    if "tool execute_code returned error" in low and "blocked: execute_code" in low:
        return "execute_code_blocked", False
    if "tool execute_code returned error" in low and (
        "hermes_kernel_runner.py" in low or '"status": "error"' in low
    ) and "superpowers:" not in low and "calling-mom" not in low and "calling_mom" not in low:
        return "execute_code_probe", False
    if "tool read_file returned error" in low and "file not found" in low:
        return "read_file_not_found", False
    if "fresh diagnostics timed out" in low or "hermes.lint.lsp:" in low:
        return "lsp_timeout", True
    if "stream drop" in low or "streaming failed" in low or "agent.stream_diag" in low:
        return "stream_drop", True
    if "superpowers:" in low or "calling-mom" in low or "calling_mom" in low:
        return "plugin_error", True
    if " error " in low or "traceback (most recent call last)" in low or "critical " in low:
        return "error_or_traceback", True
    return "other_warning", True


def _parse_log_line_ts(line: str) -> float | None:
    """Parse leading ``YYYY-MM-DD HH:MM:SS`` log timestamp into local epoch seconds (matching Python logging)."""
    m = _LOG_TS_RE.match(line)
    if not m:
        return None
    try:
        return datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S").timestamp()
    except ValueError:
        return None


def _ts_in_windows(ts: float | None, windows: list[tuple[float, float]]) -> bool:
    if ts is None or not windows:
        return False
    return any(lo <= ts <= hi for lo, hi in windows)


def _audit_error_logs(
    profiles: list[str],
    *,
    tail_lines: int = 400,
    scoped: bool = False,
    run_windows: list[tuple[float, float]] | None = None,
    session_ids: set[str] | None = None,
) -> dict[str, Any]:
    """Scan ``errors.log`` (plus rotated backups when card-scoped) and separate actionable vs benign lines.

    When ``scoped=True``, only lines belonging to the selected cards are included:
    - Session-tagged lines (``[local-<sid>]``) must match ``session_ids``.
    - Untagged lines (e.g. ``hermes.lint.lsp``) must fall inside one of ``run_windows``.
    Missing, empty, or truncated error logs are handled gracefully without errors.
    """
    seen_paths: set[Path] = set()
    scanned: list[dict[str, Any]] = []
    actionable_counts: dict[str, int] = {}
    benign_counts: dict[str, int] = {}
    samples: list[dict[str, str]] = []
    entries: list[dict[str, Any]] = []
    windows = list(run_windows or [])
    sids = set(session_ids or set())
    max_win_end = max((hi for _, hi in windows), default=None)
    earliest_seen_ts: float | None = None
    matched_lines = 0

    for prof in profiles:
        p_name = str(prof or "").strip()
        if not p_name:
            continue
        try:
            logs_dir = (_hermes.profile_dir(p_name) / "logs").resolve()
        except Exception:
            continue
        # Read rotated backups oldest -> newest when card-scoped so older cards stay covered
        candidates = (
            [logs_dir / "errors.log.2", logs_dir / "errors.log.1", logs_dir / "errors.log"]
            if scoped
            else [logs_dir / "errors.log"]
        )
        all_lines: list[str] = []
        primary_path = logs_dir / "errors.log"
        if primary_path in seen_paths:
            continue
        found_any = False
        for lp in candidates:
            if not lp.is_file():
                continue
            found_any = True
            try:
                all_lines.extend(ln for ln in lp.read_text(encoding="utf-8", errors="ignore").splitlines() if ln.strip())
            except OSError:
                continue
        if not found_any:
            continue
        seen_paths.add(primary_path)

        if scoped:
            selected_lines: list[str] = []
            prev_matched = False
            for ln in all_lines:
                ts = _parse_log_line_ts(ln)
                if ts is not None and (earliest_seen_ts is None or ts < earliest_seen_ts):
                    earliest_seen_ts = ts
                if ts is None:
                    # Continuation line (e.g. multiline traceback) inherits previous entry's match
                    if prev_matched:
                        selected_lines.append(ln)
                    continue
                m_sid = _LOG_SID_RE.search(ln)
                if m_sid:
                    keep = m_sid.group(1) in sids
                else:
                    keep = _ts_in_windows(ts, windows)
                prev_matched = keep
                if keep:
                    selected_lines.append(ln)
            window = selected_lines[-max(1, int(tail_lines)) :]
        else:
            window = all_lines[-max(1, int(tail_lines)) :]

        matched_lines += len(window)
        scanned.append({
            "profile": p_name,
            "path": str(primary_path),
            "lines_scanned": len(window),
            "total_lines": len(all_lines),
        })
        for ln in window:
            cat, is_act = _classify_error_log_line(ln)
            ts = _parse_log_line_ts(ln)
            entries.append({
                "ts": ts if ts is not None else float("inf"),
                "profile": p_name,
                "category": cat,
                "actionable": is_act,
                "line": ln,
            })
            if is_act:
                actionable_counts[cat] = actionable_counts.get(cat, 0) + 1
                samples.append({"profile": p_name, "category": cat, "line": ln})
            else:
                benign_counts[cat] = benign_counts.get(cat, 0) + 1

    entries.sort(key=lambda e: e["ts"])

    truncated_note = ""
    if scoped and windows and matched_lines == 0:
        if not scanned or all(f["total_lines"] == 0 for f in scanned):
            truncated_note = "errors.log absent or empty (OK)"
        elif earliest_seen_ts is not None and max_win_end is not None and earliest_seen_ts > max_win_end:
            truncated_note = "errors.log starts after selected card window (logs were truncated/rotated; OK)"

    return {
        "scoped": scoped,
        "files": scanned,
        "matched_lines": matched_lines,
        "truncated_note": truncated_note,
        "actionable_counts": actionable_counts,
        "benign_counts": benign_counts,
        "actionable_samples": samples,
        "entries": entries,
    }


def _extract_verify_signature(cmd: str) -> tuple[str, str]:
    """Extract ``(script_basename_lower, first_positional_arg_lower)`` from a ``verify:`` command, if present."""
    clean = " ".join((cmd or "").strip().split())
    if not clean:
        return "", ""
    m = _FULL_VERIFY_CALL_RE.search(clean)
    if not m:
        return "", ""
    script = (m.group(1) or "").strip().lower()
    rest_tokens = [tok for tok in (m.group(2) or "").strip().split() if tok and not tok.startswith("-")]
    target = rest_tokens[0].lower() if rest_tokens else ""
    return script, target


def _parse_terminal_command(raw_args: Any) -> str:
    """Extract the shell command string from serialized or dict ``terminal`` tool arguments."""
    if isinstance(raw_args, dict):
        return str(raw_args.get("command") or "")
    s = str(raw_args or "")
    try:
        parsed = json.loads(s)
        if isinstance(parsed, dict) and "command" in parsed:
            return str(parsed.get("command") or "")
    except Exception:
        pass
    return s


def _match_verify_segment(seg: str, norm_verify: str, card_script: str, card_target: str) -> tuple[str, bool] | None:
    """Return ``(short_label, is_cross_card)`` if shell segment actually executes a verify harness, else None."""
    s = seg.strip()
    if s.startswith("env "):
        s = s[4:].lstrip()
    s = _SHELL_PREFIX_RE.sub("", s).strip()
    if not s or _NON_EXEC_LEADING_RE.match(s):
        return None
    # Strip trailing pipes/redirections for clean matching & display
    core = re.split(r"\s*(?:\||2>&1|>>?|<)", s, maxsplit=1)[0].strip()
    if not core or _NON_EXEC_LEADING_RE.match(core):
        return None
    m = _FULL_VERIFY_CALL_RE.search(core)
    if m:
        # Ensure nothing like `grep ... python3 scripts/verify...` preceded it
        prefix = core[: m.start()].strip()
        if prefix and _NON_EXEC_LEADING_RE.match(prefix):
            return None
        script_name = (m.group(1) or "").strip()
        arg_tail = " ".join((m.group(2) or "").strip().split())
        arg_tokens_l = [tok.lower() for tok in arg_tail.split() if tok]
        if any(tok in {"-h", "--help", "--list"} for tok in arg_tokens_l):
            return None
        label = f"{script_name} {arg_tail}".strip() if arg_tail else script_name
        pos_args = [tok for tok in arg_tokens_l if not tok.startswith("-")]
        is_cross = bool(
            card_script
            and script_name.lower() == card_script
            and card_target
            and pos_args
            and (pos_args[0] != card_target or len(pos_args) > 1)
        )
        return label[:90], is_cross
    if norm_verify and core.lower().startswith(norm_verify.lower()):
        return core[:90], False
    return None


def _inspect_session_telemetry(db_path: str, sid: str, card_verify_cmd: str) -> dict[str, Any]:
    """Collect project-agnostic per-session batching, tool mix, unit-test, and verify-harness metrics."""
    empty = {
        "turns": 0,
        "batched": 0,
        "read_file": 0,
        "search_files": 0,
        "shell_inspect": 0,
        "unit_tests": 0,
        "execute_code": 0,
        "verify_calls": 0,
        "blocked_verify_calls": 0,
        "cross_card_verify": 0,
        "verify_cmds": {},
        "pre_handoff_verify": False,
    }
    if not db_path or not sid:
        return empty
    p = Path(db_path)
    if not p.is_file():
        return empty
    blocked_call_ids: set[str] = set()
    try:
        conn = sqlite3.connect(p.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            rows = conn.execute(
                "SELECT tool_calls FROM messages WHERE session_id=? AND role='assistant' AND tool_calls IS NOT NULL ORDER BY id",
                (sid,),
            ).fetchall()
            cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(messages)").fetchall()}
            if "tool_call_id" in cols and "content" in cols:
                for (tcid,) in conn.execute(
                    "SELECT tool_call_id FROM messages WHERE session_id=? AND role='tool' "
                    "AND tool_call_id IS NOT NULL AND content LIKE '%Blocked by Superpowers verify%'",
                    (sid,),
                ).fetchall():
                    if tcid:
                        blocked_call_ids.add(str(tcid))
        finally:
            conn.close()
    except Exception:
        return empty

    norm_verify = " ".join(card_verify_cmd.strip().split())
    card_script, card_target = _extract_verify_signature(norm_verify)
    turns = batched = rf = sf = insp = unit_tests = ec = v_calls = blocked_v = cross_v = 0
    verify_cmds: dict[str, int] = {}
    last_terminal_was_full = False
    pre_handoff = False

    for (tc_raw,) in rows:
        try:
            tcs = json.loads(tc_raw)
        except Exception:
            continue
        if not isinstance(tcs, list):
            continue
        turns += 1
        if len(tcs) > 1:
            batched += 1
        for tc in tcs:
            if not isinstance(tc, dict):
                continue
            fn = tc.get("function") if isinstance(tc.get("function"), dict) else None
            name = (fn.get("name") if isinstance(fn, dict) else tc.get("name")) or ""
            raw_args = (fn.get("arguments") if isinstance(fn, dict) else tc.get("arguments")) or ""
            tc_id = str(tc.get("id") or tc.get("call_id") or "")
            if name == "read_file":
                rf += 1
            elif name == "search_files":
                sf += 1
            elif name == "execute_code":
                ec += 1
            elif name == "terminal":
                cmd = _parse_terminal_command(raw_args)
                cmd_one = " ".join(cmd.split())
                matched_here: list[tuple[str, bool]] = []
                for seg in _SHELL_SEG_SPLIT_RE.split(cmd):
                    hit = _match_verify_segment(seg, norm_verify, card_script, card_target)
                    if hit is not None:
                        matched_here.append(hit)
                if tc_id and tc_id in blocked_call_ids:
                    if matched_here:
                        blocked_v += len(matched_here)
                    continue
                if matched_here:
                    for lbl, is_cross in matched_here:
                        v_calls += 1
                        if is_cross:
                            cross_v += 1
                        verify_cmds[lbl] = verify_cmds.get(lbl, 0) + 1
                    last_terminal_was_full = True
                elif _UNIT_TEST_RE.search(cmd_one):
                    unit_tests += 1
                    last_terminal_was_full = False
                else:
                    if not any(g in cmd_one for g in ("git add", "git commit", "git status", "git diff", "git log")):
                        last_terminal_was_full = False
                        if _SHELL_INSPECT_RE.search(cmd_one):
                            insp += 1
            elif name in {"kanban_complete", "kanban_request_review"}:
                if last_terminal_was_full:
                    pre_handoff = True

    return {
        "turns": turns,
        "batched": batched,
        "read_file": rf,
        "search_files": sf,
        "shell_inspect": insp,
        "unit_tests": unit_tests,
        "execute_code": ec,
        "verify_calls": v_calls,
        "blocked_verify_calls": blocked_v,
        "cross_card_verify": cross_v,
        "verify_cmds": verify_cmds,
        "pre_handoff_verify": pre_handoff,
    }


def _inspect_session_verify_calls(db_path: str, sid: str, card_verify_cmd: str) -> tuple[int, bool]:
    """Return ``(full_verify_count, ran_verify_right_before_handoff)`` from a worker/reviewer session."""
    tel = _inspect_session_telemetry(db_path, sid, card_verify_cmd)
    return int(tel["verify_calls"]), bool(tel["pre_handoff_verify"])


def _read_calling_mom_gate_counts() -> dict[str, int]:
    """Count completed ``calling-mom`` verify gate verdicts per task_id from ``calling-mom.jsonl``."""
    counts: dict[str, int] = {}
    candidates = [
        _hermes.profile_dir("default") / "logs" / "calling-mom.jsonl",
        _hermes.profile_dir() / "logs" / "calling-mom.jsonl",
    ]
    seen: set[Path] = set()
    for p in candidates:
        try:
            rp = p.resolve()
        except Exception:
            continue
        if rp in seen or not rp.is_file():
            continue
        seen.add(rp)
        try:
            for line in rp.read_text(encoding="utf-8", errors="ignore").splitlines():
                if not line.strip() or "verify" not in line:
                    continue
                try:
                    rec = json.loads(line)
                except Exception:
                    continue
                if (rec.get("event") or rec.get("kind")) == "verify" and (
                    rec.get("phase") in {"done", "verdict", "pass", "fail"} or rec.get("ok") is not None
                ):
                    tid = str(rec.get("task") or rec.get("task_id") or "").strip()
                    if tid:
                        counts[tid] = counts.get(tid, 0) + 1
        except OSError:
            continue
    return counts


def diagnose_board(
    cards: str | None = None,
    *,
    board: str | None = None,
    error_tail: int = 400,
) -> dict[str, Any]:
    """Run zero-LLM read-only Superpowers diagnostics across selected cards and error logs."""
    if not _hermes.has_kanban_db():
        return {"ok": False, "error": f"Hermes Kanban DB unavailable: {_hermes.ERROR}"}
    try:
        card_selector = parse_card_selector(cards)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}

    try:
        from . import escalation as _esc
    except ImportError:
        import escalation as _esc

    raw_cfg = _hermes.load_config()
    sp_cfg = config.load_superpowers_config(raw_cfg)
    routes = config.resolve_effective_mom_routes(raw_cfg)
    cur_prof = _hermes.current_profile()
    rev_prof = str(routes.get("reviewer_profile") or "reviewer").strip()
    rev_exists = bool(rev_prof and _hermes.profile_exists(rev_prof))
    rev_default_model = ""
    if rev_exists:
        try:
            rev_default_model = default_profile_model(_hermes.load_profile_config(rev_prof))
        except Exception:
            rev_default_model = ""
    cm_gate_on, cm_gate_src = config.resolve_calling_mom_verify_gate(raw_cfg)
    gate_counts = _read_calling_mom_gate_counts()

    card_rows: list[dict[str, Any]] = []
    totals = {
        "base": {"runs": 0, "in": 0, "out": 0, "cache_read": 0},
        "reviewer": {"runs": 0, "in": 0, "out": 0, "cache_read": 0},
        "mom": {"runs": 0, "in": 0, "out": 0, "cache_read": 0},
    }

    self_reviews: list[str] = []
    wrong_rev_models: list[str] = []
    peak_starts: list[str] = []
    timed_out_runs: list[str] = []
    dup_pre_handoff_verify: list[str] = []
    stray_overrides: list[str] = []
    reviewer_override_reclaims: list[str] = []
    protected_issues: list[str] = []
    selected_run_windows: list[tuple[float, float]] = []
    selected_session_ids: set[str] = set()
    card_details: list[dict[str, Any]] = []
    resolved_board = (board or "").strip() or _hermes.current_board()

    with _hermes.connect_board(board) as conn:
        all_tasks = _hermes.list_tasks(conn)
        # Check protected cards across whole board
        for t in all_tasks:
            tl = (t.title or "").lower()
            if any(m in tl for m in ("[brainstorming]", "[ohmygame-design]", "[planning]", "[execution-log]", "[decision]")):
                if getattr(t, "assignee", None) is not None and t.status not in {"done", "archived"}:
                    protected_issues.append(f"{t.id} ({t.title[:40]}) has assignee={t.assignee!r}")

        matched_tasks: list[tuple[int | None, str, Any]] = []
        for t in all_tasks:
            tl = (t.title or "").lower()
            is_protected_meta = any(m in tl for m in ("[brainstorming]", "[ohmygame-design]", "[planning]", "[execution-log]", "[decision]"))
            m = _TASK_NUM_RE.search(t.title or "")
            num = int(m.group(1)) if m else None
            tid_core = str(t.id or "").lower().removeprefix("t_")
            is_final = "[final review]" in tl

            if card_selector is None:
                if is_protected_meta:
                    continue
            else:
                hit_num = num is not None and num in card_selector["nums"]
                hit_id = any(tid_core.startswith(pref) for pref in card_selector["id_prefixes"])
                hit_final = card_selector["include_final"] and is_final
                if not (hit_num or hit_id or hit_final):
                    continue

            label = f"Card {num}" if num is not None else ("Final" if is_final else tid_core[:6])
            matched_tasks.append((num, label, t))
        matched_tasks.sort(key=lambda item: (0 if item[0] is not None else 1, item[0] or 0, str(item[2].id)))

        # Pre-collect all (db, sid) pairs so session token reads are batched per DB
        task_runs_map: dict[str, list[dict[str, Any]]] = {}
        task_events_map: dict[str, list[Any]] = {}
        db_to_sids: dict[str, set[str]] = {}
        run_admit: dict[tuple[str, int], tuple[str, str]] = {}

        for _num, _label, t in matched_tasks:
            evs = _hermes.list_events(conn, t.id)
            task_events_map[t.id] = evs
            for ev in evs:
                if getattr(ev, "kind", "") == "owner_admitted" and getattr(ev, "run_id", None) is not None:
                    pl = getattr(ev, "payload", None) or {}
                    dbp = str(pl.get("db") or "").strip()
                    sid = str(pl.get("session_id") or "").strip()
                    if dbp and sid:
                        run_admit[(t.id, int(ev.run_id))] = (dbp, sid)
                        db_to_sids.setdefault(dbp, set()).add(sid)
            try:
                r_rows = [
                    dict(r)
                    for r in conn.execute("SELECT * FROM task_runs WHERE task_id=? ORDER BY id", (t.id,)).fetchall()
                ]
            except Exception:
                r_rows = []
            task_runs_map[t.id] = r_rows

        sess_tokens = _read_session_tokens_map(db_to_sids)
        now_ts = time.time()
        rev_short = rev_default_model.split("/")[-1].lower() if rev_default_model else ""

        for num, label, t in matched_tasks:
            runs = task_runs_map.get(t.id, [])
            if card_selector is None and not runs and t.status in {"todo", "ready"}:
                continue
            evs = task_events_map.get(t.id, [])
            claim_source_by_run: dict[int, str] = {}
            reclaim_reason_by_run: dict[int, str] = {}
            for ev in evs:
                ev_rid = getattr(ev, "run_id", None)
                if ev_rid is None:
                    continue
                ev_kind = getattr(ev, "kind", "")
                pl = getattr(ev, "payload", None) or {}
                if ev_kind == "claimed":
                    claim_source_by_run[int(ev_rid)] = str(pl.get("source_status") or "")
                elif ev_kind == "reclaimed":
                    reclaim_reason_by_run[int(ev_rid)] = _clean_one_line(str(pl.get("reason") or ""), limit=140)

            m_ver = _VERIFY_CMD_LINE_RE.search(t.body or "")
            card_verify_cmd = m_ver.group(1).strip() if m_ver else ""

            if t.status in {"review", "done"} and getattr(t, "model_override", None):
                stray_overrides.append(f"{label} ({t.id}) status={t.status} still has model_override={t.model_override}")

            w_runs = r_runs = mom_runs = 0
            w_sec = r_sec = 0.0
            b_in = b_out = b_cr = 0
            r_in = r_out = r_cr = 0
            m_in = m_out = m_cr = 0
            w_v64 = r_v64 = 0
            run_history: list[dict[str, Any]] = []

            for rd in runs:
                rid = int(rd["id"])
                prof = str(rd.get("profile") or "")
                outcome = str(rd.get("outcome") or "")
                err_txt = str(rd.get("error") or "")
                dur = max(0.0, float(rd.get("ended_at") or now_ts) - float(rd.get("started_at") or now_ts))
                dbp, sid = run_admit.get((t.id, rid), ("", ""))
                tok = sess_tokens.get((dbp, sid), {"model": "", "in": 0, "out": 0, "cache_read": 0})
                mod_name = str(tok.get("model") or "")
                is_rev = bool(rev_prof and prof == rev_prof)
                reclaim_reason = reclaim_reason_by_run.get(rid, "") if outcome == "reclaimed" else ""
                run_entry: dict[str, Any] = {
                    "id": rid,
                    "profile": prof,
                    "outcome": outcome or "active",
                    "model": mod_name,
                    "min": round(dur / 60.0, 1),
                    "started_at": rd.get("started_at"),
                    "error": _clean_one_line(err_txt, limit=120) if err_txt else "",
                    "summary": _clean_one_line(str(rd.get("summary") or ""), limit=130),
                }
                if reclaim_reason:
                    run_entry["reclaim_reason"] = reclaim_reason
                run_history.append(run_entry)
                if outcome == "reclaimed":
                    if is_rev and "model_override" in reclaim_reason.lower():
                        reviewer_override_reclaims.append(f"{label} run #{rid}")
                    continue
                if outcome == "timed_out" or "iteration budget exhausted" in err_txt.lower():
                    timed_out_runs.append(f"{label} run #{rid} ({prof}): {err_txt or outcome}")

                if rd.get("started_at"):
                    st_epoch = float(rd["started_at"])
                    en_epoch = float(rd.get("ended_at") or now_ts)
                    selected_run_windows.append((st_epoch - 5.0, max(st_epoch, en_epoch) + 5.0))
                if sid:
                    selected_session_ids.add(sid)
                mod_l = mod_name.lower()

                # Detect worker self-review (non-reviewer profile claimed from review or returned changes_requested)
                if rev_exists and not is_rev and (
                    outcome == "changes_requested" or claim_source_by_run.get(rid) == "review"
                ):
                    self_reviews.append(f"{label} run #{rid} (profile={prof}, outcome={outcome or 'active'})")

                tel = _inspect_session_telemetry(dbp, sid, card_verify_cmd)
                run_entry["telemetry"] = tel
                v_cnt = int(tel["verify_calls"])
                pre_handoff = bool(tel["pre_handoff_verify"])

                if is_rev:
                    r_runs += 1
                    r_sec += dur
                    r_in += tok["in"]
                    r_out += tok["out"]
                    r_cr += tok["cache_read"]
                    r_v64 += v_cnt
                    totals["reviewer"]["runs"] += 1
                    totals["reviewer"]["in"] += tok["in"]
                    totals["reviewer"]["out"] += tok["out"]
                    totals["reviewer"]["cache_read"] += tok["cache_read"]
                    if rev_short and mod_l and rev_short not in mod_l:
                        wrong_rev_models.append(f"{label} run #{rid} ran on {mod_name} (expected {rev_default_model})")
                else:
                    w_sec += dur
                    w_v64 += v_cnt
                    if cm_gate_on and card_verify_cmd and pre_handoff and outcome == "review_requested":
                        dup_pre_handoff_verify.append(f"{label} run #{rid}")
                    # Distinguish base model vs Mom takeover
                    is_mom_run = bool(
                        mod_l
                        and "deepseek" not in mod_l
                        and (
                            (routes["mom_model"] and routes["mom_model"].lower() in mod_l)
                            or (default_profile_model(raw_cfg) and default_profile_model(raw_cfg).split("/")[-1].lower() not in mod_l)
                        )
                    )
                    if is_mom_run:
                        mom_runs += 1
                        m_in += tok["in"]
                        m_out += tok["out"]
                        m_cr += tok["cache_read"]
                        totals["mom"]["runs"] += 1
                        totals["mom"]["in"] += tok["in"]
                        totals["mom"]["out"] += tok["out"]
                        totals["mom"]["cache_read"] += tok["cache_read"]
                    else:
                        w_runs += 1
                        b_in += tok["in"]
                        b_out += tok["out"]
                        b_cr += tok["cache_read"]
                        totals["base"]["runs"] += 1
                        totals["base"]["in"] += tok["in"]
                        totals["base"]["out"] += tok["out"]
                        totals["base"]["cache_read"] += tok["cache_read"]
                        if sp_cfg.get("deepseek_offpeak_only") and "deepseek" in mod_l and rd.get("started_at"):
                            st_dt = datetime.fromtimestamp(float(rd["started_at"]), tz=timezone.utc)
                            if _esc.deepseek_next_offpeak_utc(st_dt) is not None:
                                peak_starts.append(f"{label} run #{rid} started {st_dt.strftime('%Y-%m-%d %H:%M UTC')}")

            card_rows.append({
                "card": num,
                "label": label,
                "task_id": t.id,
                "title": str(t.title or ""),
                "status": t.status,
                "w_runs": w_runs,
                "r_runs": r_runs,
                "mom_runs": mom_runs,
                "w_min": round(w_sec / 60.0, 1),
                "r_min": round(r_sec / 60.0, 1),
                "base_in": b_in,
                "base_out": b_out,
                "base_cache_read": b_cr,
                "rev_in": r_in,
                "rev_out": r_out,
                "rev_cache_read": r_cr,
                "mom_in": m_in,
                "mom_out": m_out,
                "w_v64": w_v64,
                "gate_v64": gate_counts.get(t.id, 0),
                "r_v64": r_v64,
            })

            # Collect current state + full run history when inspecting <=3 cards or active/blocked cards
            if (card_selector is not None and len(matched_tasks) <= 3) or t.status in {"blocked", "running", "review", "scheduled"}:
                sched_until = getattr(t, "scheduled_until", None)
                block_reason = getattr(t, "block_reason", None)
                recent_comments: list[dict[str, Any]] = []
                if t.status == "blocked":
                    if not block_reason:
                        for ev in reversed(evs):
                            if getattr(ev, "kind", "") == "blocked":
                                r_txt = str((getattr(ev, "payload", None) or {}).get("reason") or "").strip()
                                if r_txt:
                                    block_reason = r_txt
                                    break
                    if not block_reason:
                        block_reason = str(getattr(t, "last_failure_error", None) or "").strip() or None
                    try:
                        raw_comments = _hermes.list_comments(conn, t.id)
                        for c in raw_comments[-3:]:
                            c_body = (getattr(c, "body", None) or "").strip()
                            if c_body:
                                recent_comments.append({
                                    "id": getattr(c, "id", None),
                                    "author": str(getattr(c, "author", None) or "unknown"),
                                    "body": c_body,
                                })
                    except Exception:
                        recent_comments = []
                card_entry: dict[str, Any] = {
                    "label": label,
                    "task_id": t.id,
                    "title": str(t.title or ""),
                    "status": str(t.status or ""),
                    "assignee": getattr(t, "assignee", None),
                    "model_override": getattr(t, "model_override", None),
                    "provider_override": getattr(t, "provider_override", None),
                    "block_kind": getattr(t, "block_kind", None),
                    "block_reason": block_reason,
                    "scheduled_until": _utc_iso(sched_until) if isinstance(sched_until, (int, float)) and sched_until > 0 else sched_until,
                    "runs": run_history,
                }
                if recent_comments:
                    card_entry["recent_comments"] = recent_comments
                card_details.append(card_entry)

    checks: list[dict[str, str]] = [
        {
            "name": "self_review_isolation",
            "status": "FAIL" if self_reviews else "OK",
            "detail": (
                f"{len(self_reviews)} worker self-review run(s): {', '.join(self_reviews[:5])}"
                if self_reviews
                else "0 worker self-review runs detected"
            ),
        },
        {
            "name": "reviewer_model_isolation",
            "status": "WARN" if wrong_rev_models else "OK",
            "detail": (
                f"{len(wrong_rev_models)} reviewer run(s) off default model: {', '.join(wrong_rev_models[:4])}"
                if wrong_rev_models
                else f"All reviewer runs matched {rev_default_model or rev_prof}"
            ),
        },
        {
            "name": "stray_model_override",
            "status": "WARN" if (stray_overrides or reviewer_override_reclaims) else "OK",
            "detail": (
                "; ".join(
                    ([*stray_overrides[:3]] if stray_overrides else [])
                    + (
                        [
                            f"{len(reviewer_override_reclaims)} reviewer override-reclaim(s) (Layer 1 handoff miss): "
                            f"{', '.join(reviewer_override_reclaims[:5])}"
                        ]
                        if reviewer_override_reclaims
                        else []
                    )
                )
                if (stray_overrides or reviewer_override_reclaims)
                else "No stray model_override on review/done cards or reviewer override-reclaims"
            ),
        },
        {
            "name": "iteration_timeouts",
            "status": "WARN" if timed_out_runs else "OK",
            "detail": (
                f"{len(timed_out_runs)} timed-out run(s): {', '.join(timed_out_runs[:4])}"
                if timed_out_runs
                else "0 iteration-budget or run timeouts"
            ),
        },
        {
            "name": "calling_mom_verify_gate",
            "status": "WARN" if (cm_gate_on and dup_pre_handoff_verify) else "OK",
            "detail": (
                f"Active ({cm_gate_src}); {len(dup_pre_handoff_verify)} run(s) still ran full verify right before handoff: {', '.join(dup_pre_handoff_verify[:5])}"
                if (cm_gate_on and dup_pre_handoff_verify)
                else f"{'Active' if cm_gate_on else 'Off'} ({cm_gate_src}); 0 pre-handoff duplicate full verifies"
            ),
        },
        {
            "name": "deepseek_offpeak",
            "status": "WARN" if (sp_cfg.get("deepseek_offpeak_only") and peak_starts) else "OK",
            "detail": (
                f"Enabled; {len(peak_starts)} DeepSeek run(s) started during peak UTC: {', '.join(peak_starts[-4:])}"
                if (sp_cfg.get("deepseek_offpeak_only") and peak_starts)
                else ("Enabled; 0 DeepSeek runs started in peak UTC" if sp_cfg.get("deepseek_offpeak_only") else "Disabled")
            ),
        },
        {
            "name": "protected_cards",
            "status": "FAIL" if protected_issues else "OK",
            "detail": "; ".join(protected_issues[:4]) if protected_issues else "All milestone/log/decision cards properly unassigned",
        },
    ]

    error_audit = _audit_error_logs(
        [cur_prof, rev_prof, "default"],
        tail_lines=error_tail,
        scoped=(card_selector is not None),
        run_windows=selected_run_windows,
        session_ids=selected_session_ids,
    )
    act_total = sum(error_audit["actionable_counts"].values())
    if error_audit.get("truncated_note"):
        err_detail = error_audit["truncated_note"]
    elif act_total > 0:
        err_detail = f"{act_total} actionable warning/error line(s) across {len(error_audit['files'])} error log(s)"
    else:
        scope_lbl = "matching selected card(s)" if card_selector is not None else f"across {len(error_audit['files'])} error log(s)"
        err_detail = f"0 actionable errors ({scope_lbl})"
    checks.append({
        "name": "error_log_health",
        "status": "WARN" if act_total > 0 else "OK",
        "detail": err_detail,
    })

    return {
        "ok": True,
        "profile": cur_prof,
        "board": resolved_board,
        "cards_spec": cards or "all",
        "cards": card_rows,
        "card_details": card_details,
        "totals": totals,
        "checks": checks,
        "error_audit": error_audit,
        "config": {
            "reviewer_profile": rev_prof,
            "reviewer_model": rev_default_model,
            "worker_fails_before_mom": sp_cfg["worker_review_failures_before_mom"],
            "mom_fails_before_human": sp_cfg["mom_failures_after_advice_before_human"],
            "deepseek_offpeak_only": sp_cfg["deepseek_offpeak_only"],
            "calling_mom_verify_gate": f"{'on' if cm_gate_on else 'off'} ({cm_gate_src})",
        },
    }


def format_diagnose_report(report: dict[str, Any]) -> str:
    """Format a ``diagnose_board()`` result for CLI or chat slash-command output."""
    if not report.get("ok"):
        return f"Superpowers diagnose error: {report.get('error', 'unknown error')}"

    lines: list[str] = [
        f"Superpowers Diagnostics (profile: {report['profile']}, board: {report['board']}, cards: {report['cards_spec']})",
    ]
    rows = report.get("cards") or []
    if rows:
        lines.append("")
        for c in rows:
            lbl = str(c.get("label") or (f"Card {c['card']}" if c.get("card") is not None else c["task_id"]))
            title_s = _clean_one_line(str(c.get("title") or ""), limit=140)
            lines.append(f"{lbl} | {c['task_id']} | {c['status']} | {title_s}")
    else:
        lines.append("\nNo matching executed cards found.")

    totals = report.get("totals") or {}
    lines.append("\n=== Model Totals ===")
    for label, key in (("Base Worker", "base"), ("Reviewer", "reviewer"), ("Mom Takeover", "mom")):
        t = totals.get(key) or {"runs": 0, "in": 0, "out": 0, "cache_read": 0}
        denom = t["in"] + t["cache_read"]
        hit_pct = (100.0 * t["cache_read"] / denom) if denom > 0 else 0.0
        lines.append(
            f"  {label:<14} runs={t['runs']:<3} | IN={t['in']:>10,} | OUT={t['out']:>9,} | "
            f"CACHE={t['cache_read'] / 1e6:>6.1f}M ({hit_pct:>4.1f}% hit)"
        )

    lines.append("\n=== Expected Behavior Checks ===")
    for chk in report.get("checks") or []:
        lines.append(f"  [{chk['status']:<4}] {chk['name']:<26} {chk['detail']}")

    details = report.get("card_details") or []
    if details:
        lines.append("\n=== Card State & History ===")
        for d in details:
            mod_lbl = (
                f"{d['provider_override']}/{d['model_override']}"
                if (d.get("provider_override") and d.get("model_override"))
                else (d.get("model_override") or "default")
            )
            extra = []
            if d.get("block_kind"):
                extra.append(f"block_kind={d['block_kind']}")
            if d.get("scheduled_until"):
                extra.append(f"until={d['scheduled_until']}")
            extra_s = (" | " + " | ".join(extra)) if extra else ""
            lines.append(
                f"  {d['label']} ({d['task_id']}) | status={d['status']} | assignee={d.get('assignee') or 'none'} | model={mod_lbl}{extra_s}"
            )
            if d.get("block_reason"):
                lines.append(f"    Block reason: {_clean_one_line(str(d['block_reason']), limit=400)}")
            if d.get("recent_comments"):
                lines.append("    Recent comments (blocked):")
                for c in d["recent_comments"]:
                    cid_lbl = f"c#{c['id']} " if c.get("id") is not None else ""
                    lines.append(f"      - {cid_lbl}[{c['author']}]: {c['body']}")
            if d.get("runs"):
                lines.append("    Runs:")
                for rh in d["runs"]:
                    m_part = f" [{rh['model']}]" if rh.get("model") else ""
                    suffix = ""
                    if rh.get("reclaim_reason"):
                        suffix = f" | reason={rh['reclaim_reason']}"
                    else:
                        tel = rh.get("telemetry")
                        if isinstance(tel, dict) and tel.get("turns", 0) > 0:
                            ver_tags: list[str] = []
                            if tel.get("cross_card_verify"):
                                ver_tags.append(f"x{tel['cross_card_verify']}")
                            if tel.get("blocked_verify_calls"):
                                ver_tags.append(f"{tel['blocked_verify_calls']}blk")
                            ver_s = f"{tel['verify_calls']}({','.join(ver_tags)})" if ver_tags else str(tel["verify_calls"])
                            suffix = (
                                f" | batch={tel['batched']}/{tel['turns']} "
                                f"rf={tel['read_file']} sf={tel['search_files']} "
                                f"insp={tel['shell_inspect']} test={tel['unit_tests']} "
                                f"ver={ver_s} ec={tel['execute_code']}"
                            )
                    lines.append(
                        f"      #{rh['id']:<3} {rh['profile']:<20} {rh['outcome']:<17} {rh['min']:>5.1f}m{m_part}{suffix}"
                    )
                    tel = rh.get("telemetry")
                    if isinstance(tel, dict) and tel.get("verify_cmds"):
                        cmds_s = ", ".join(f"{cmd} (x{cnt})" for cmd, cnt in tel["verify_cmds"].items())
                        lines.append(f"        ver_cmds: {cmds_s}")

    ea = report.get("error_audit") or {}
    scope_hdr = " (card-scoped)" if ea.get("scoped") else ""
    lines.append(f"\n=== Error Log Audit{scope_hdr} ===")
    if ea.get("truncated_note"):
        lines.append(f"  Note       : {ea['truncated_note']}")
    elif not ea.get("files"):
        lines.append("  No errors.log files found (OK).")
    else:
        act = ea.get("actionable_counts") or {}
        ben = ea.get("benign_counts") or {}
        act_str = ", ".join(f"{k}={v}" for k, v in sorted(act.items())) or "none"
        ben_str = ", ".join(f"{k}={v}" for k, v in sorted(ben.items())) or "none"
        lines.append(f"  Matched    : {ea.get('matched_lines', 0)} line(s)")
        lines.append(f"  Actionable : {act_str}")
        lines.append(f"  Benign/TDD : {ben_str}")
        for ent in ea.get("entries") or []:
            lines.append(f"    - [{ent['profile']}/{ent['category']}] {ent['line']}")
    return "\n".join(lines)
