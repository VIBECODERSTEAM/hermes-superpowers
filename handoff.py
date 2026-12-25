"""Session refresh, timestamped handoff files, stage-aware skill routing, and hard session locking."""

from __future__ import annotations

import datetime
import json
import re
from pathlib import Path
from typing import Any

try:
    from . import _hermes, state, tools
except ImportError:
    import _hermes
    import state
    import tools

_STAGE_SKILL_DEFAULTS: dict[str, list[str]] = {
    "brainstorming": ["superpowers:brainstorming"],
    "ohmygame-design": ["superpowers:ohmygame-design"],
    "planning": ["superpowers:writing-plans", "superpowers:kanban-driven-development"],
    "polishing": [
        "superpowers:systematic-debugging",
        "superpowers:verification-before-completion",
        "superpowers:test-driven-development",
    ],
    "finishing": [
        "superpowers:finishing-a-development-branch",
        "superpowers:verification-before-completion",
    ],
    "maintenance": ["superpowers:verification-before-completion"],
}

_REFRESH_CMD_RE = re.compile(
    r"(?im)^\s*(?:/(?:superpowers:)?|superpowers:)refresh[-_]session(?:\s+(.*))?$"
)

SESSION_HANDOFF_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "action": {
            "type": "string",
            "enum": ["create", "list", "load"],
            "description": "Create a timestamped handoff and lock the current session, list existing handoffs, or load a specific handoff.",
        },
        "project_dir": {
            "type": "string",
            "description": "Project root directory (defaults to current working directory).",
        },
        "stage": {
            "type": "string",
            "enum": ["brainstorming", "ohmygame-design", "planning", "polishing", "finishing", "maintenance"],
            "description": "Active workflow stage for the next session (determines which skills to load).",
        },
        "status": {
            "type": "string",
            "enum": ["in_progress", "awaiting_approval", "approved", "skipped", "finished"],
            "description": "Current stage status (in_progress, awaiting_approval, approved, skipped, or finished; default: 'in_progress').",
        },
        "summary": {
            "type": "string",
            "description": "Concise 1-2 sentence summary shown in handoff listings and auto-load pointers.",
        },
        "content": {
            "type": "string",
            "description": "Full distilled markdown context written to HANDOFF-YYYY-MM-DD_HHMMSS.md (no 10KB limit).",
        },
        "board": {
            "type": "string",
            "description": "Optional Kanban board slug for context.",
        },
        "active_card_id": {
            "type": "string",
            "description": "Optional active Kanban milestone card ID (e.g. [planning] card).",
        },
        "key_files": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Important file paths (e.g. IDEA.MD, DESIGN.MD, PLAN.MD) for the next session.",
        },
        "skills_to_load": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Optional override list of Superpowers skills to load when starting the next session.",
        },
        "close_session": {
            "type": "boolean",
            "description": "Lock the current chat session so further messages prompt the user to start a new session (default: true).",
        },
        "session_id": {
            "type": "string",
            "description": "Optional explicit session_id (auto-detected from Hermes runtime when omitted).",
        },
        "handoff": {
            "type": "string",
            "description": "For action='load': filename (e.g. HANDOFF-2026-12-15_143022.md) or absolute path (defaults to newest).",
        },
        "project_classification": {
            "type": "string",
            "enum": ["designed", "non-designed", "unknown"],
            "description": "Optional project classification metadata.",
        },
        "idea_path": {"type": "string", "description": "Optional path to IDEA.MD."},
        "design_ui_path": {"type": "string", "description": "Optional path to DESIGN_UI.MD."},
        "spec_path": {"type": "string", "description": "Optional path to DESIGN.MD."},
        "design_status": {"type": "string", "description": "Optional logical ohmygame-design status."},
        "approval_status": {"type": "string", "description": "Optional design approval status."},
        "skip_reason": {"type": "string", "description": "Optional skip reason when ohmygame-design is skipped."},
        "ohmygame_project_dir": {"type": "string", "description": "Optional OhMyGame working directory (defaults to project_dir)."},
        "ohmygame_project_name": {"type": "string", "description": "Optional OhMyGame project folder basename."},
        "canvas_board_id": {"type": "string", "description": "Optional OhMyGame canvas board ID (distinct from Kanban board)."},
        "chat_id": {"type": "string", "description": "Optional OhMyGame browser chat ID."},
        "chat_agent": {"type": "string", "description": "Optional OhMyGame chat agent."},
        "chat_model": {"type": "string", "description": "Optional OhMyGame chat model."},
        "chat_effort": {"type": "string", "description": "Optional OhMyGame chat effort level."},
        "chat_mode": {"type": "string", "description": "Optional OhMyGame chat mode."},
        "connected_plugins": {"type": "array", "items": {"type": "string"}, "description": "Optional list of connected/starred OhMyGame engine plugins."},
        "last_prompt": {"type": "string", "description": "Optional last OhMyGame prompt."},
        "last_attachments": {"type": "array", "items": {"type": "string"}, "description": "Optional attachment paths from last OhMyGame prompt."},
        "last_plan_mode": {"type": "boolean", "description": "Optional --plan flag state for last OhMyGame prompt."},
        "latest_backup": {"description": "Optional latest OhMyGame backup reference."},
        "backup_history": {"type": "array", "description": "Optional backup history list."},
        "old_project_dir": {"type": "string", "description": "Optional separate read-only legacy project directory for Option D migration."},
        "migration_mode": {"type": ["string", "null"], "enum": ["transfer_and_adapt", "new_codebase", None], "description": "Optional Option D migration mode."},
        "old_project_retired": {"type": "boolean", "description": "Optional flag noting whether old_project_dir is retired."},
        "server_lan_ip": {"type": "string", "description": "Optional server LAN IP for OhMyGame pairing."},
        "browser_url": {"type": "string", "description": "Optional OhMyGame LAN browser review URL."},
        "browser_access_method": {"type": "string", "enum": ["lan_pair", "none"], "description": "Optional browser access method."},
        "paired_devices": {"type": "array", "description": "Optional paired LAN devices."},
        "browser_access_status": {"type": "string", "description": "Optional browser access verification status."},
        "browser_access_verified_at": {"type": "string", "description": "Optional browser access verification timestamp."},
        "compatibility_status": {"type": "string", "description": "Optional OhMyGame compatibility status."},
        "environment_status": {"type": "string", "description": "Optional OhMyGame environment status."},
        "media_provider_status": {"type": "object", "description": "Optional media provider readiness metadata (no secrets)."},
    },
    "required": ["action"],
}


def _dedupe(items: list[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in items:
        s = str(raw or "").strip()
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out


def resolve_stage_skills(
    stage: str,
    status: str = "in_progress",
    *,
    skills_to_load: list[str] | None = None,
) -> list[str]:
    """Return ``skills_to_load`` tailored to ``stage`` and ``status``."""
    stage_norm = (stage or "polishing").strip().lower()
    status_norm = (status or "in_progress").strip().lower()

    if stage_norm == "ohmygame-design":
        if status_norm in {"approved", "skipped", "finished"}:
            default_load = ["superpowers:writing-plans"]
        else:
            default_load = list(_STAGE_SKILL_DEFAULTS["ohmygame-design"])
    elif status_norm == "finished" and stage_norm in {"brainstorming", "planning"}:
        next_stage = "planning" if stage_norm == "brainstorming" else "finishing"
        default_load = _STAGE_SKILL_DEFAULTS[next_stage]
    elif status_norm == "finished" and stage_norm not in {"finishing"}:
        default_load = _STAGE_SKILL_DEFAULTS["finishing"]
    else:
        default_load = _STAGE_SKILL_DEFAULTS.get(stage_norm, _STAGE_SKILL_DEFAULTS["polishing"])

    return _dedupe(list(skills_to_load)) if skills_to_load is not None else list(default_load)


def _next_handoff_path(directory: Path, now: datetime.datetime | None = None) -> tuple[Path, str]:
    dt = now or datetime.datetime.now().astimezone()
    stamp = dt.strftime("%Y-%m-%d_%H%M%S")
    iso = dt.isoformat(timespec="seconds")
    directory.mkdir(parents=True, exist_ok=True)
    candidate = directory / f"HANDOFF-{stamp}.md"
    if not candidate.exists():
        return candidate.resolve(), iso
    for idx in range(1, 100):
        alt = directory / f"HANDOFF-{stamp}-{idx:02d}.md"
        if not alt.exists():
            return alt.resolve(), iso
    return (directory / f"HANDOFF-{stamp}-{int(dt.timestamp())}.md").resolve(), iso


def _yaml_quote(val: str) -> str:
    escaped = str(val or "").replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")
    return f'"{escaped}"'


def _render_handoff_markdown(meta: dict[str, Any], body: str) -> str:
    clean_meta = state.strip_secret_fields(meta)
    lines = [
        "---",
        f"stage: {clean_meta['stage']}",
        f"status: {clean_meta['status']}",
        f"created_at: {_yaml_quote(clean_meta['created_at'])}",
        f"project_dir: {_yaml_quote(clean_meta['project_dir'])}",
        f"source_session_id: {_yaml_quote(clean_meta.get('source_session_id') or '')}",
        f"board: {_yaml_quote(clean_meta.get('board') or '')}",
        f"active_card_id: {_yaml_quote(clean_meta.get('active_card_id') or '')}",
        f"summary: {_yaml_quote(clean_meta.get('summary') or '')}",
        f"skills_to_load: {json.dumps(clean_meta.get('skills_to_load') or [])}",
        f"key_files: {json.dumps(clean_meta.get('key_files') or [])}",
    ]
    for key in tools.OHMYGAME_HANDOFF_METADATA_KEYS:
        if key in clean_meta and clean_meta[key] is not None:
            lines.append(f"{key}: {json.dumps(clean_meta[key])}")
    lines.extend([
        "---",
        "",
        (body or "").strip() or "_No additional handoff notes recorded._",
        "",
    ])
    return "\n".join(lines)


def _parse_handoff_file(path: Path) -> tuple[dict[str, Any], str]:
    text = path.read_text(encoding="utf-8")
    meta: dict[str, Any] = {}
    body = text
    m = re.match(r"^---\r?\n([\s\S]*?)\r?\n---\r?\n?([\s\S]*)$", text)
    if m:
        raw_fm, body = m.group(1), m.group(2).strip()
        for line in raw_fm.splitlines():
            key, sep, val = line.partition(":")
            if not sep:
                continue
            k = key.strip()
            v = val.strip()
            if (v.startswith("[") and v.endswith("]")) or (v.startswith("{") and v.endswith("}")):
                try:
                    meta[k] = json.loads(v)
                    continue
                except ValueError:
                    pass
            if v in {"true", "false", "null"}:
                try:
                    meta[k] = json.loads(v)
                    continue
                except ValueError:
                    pass
            if len(v) >= 2 and v[0] == '"' and v[-1] == '"':
                try:
                    meta[k] = json.loads(v)
                    continue
                except ValueError:
                    meta[k] = v[1:-1]
                    continue
            meta[k] = v.strip("'\"")
    return state.strip_secret_fields(meta), body


def detect_refresh_session_invocation(user_message: str | None) -> tuple[str | None, str]:
    """Detect ``/refresh-session`` or ``superpowers:refresh-session`` (optionally with ``resume [file]``)."""
    text = (user_message or "").strip()
    if not text:
        return None, ""
    m = _REFRESH_CMD_RE.search(text)
    if not m:
        return None, ""
    rest = (m.group(1) or "").strip()
    if rest.lower() == "resume" or rest.lower().startswith("resume "):
        target = rest[6:].strip() if len(rest) > 6 else ""
        return "resume", target
    return "refresh", rest


def format_closed_session_message(record: dict[str, Any]) -> str:
    hpath = str(record.get("handoff_path") or "").strip()
    hname = Path(hpath).name if hpath else "HANDOFF.md"
    return (
        f"This session was closed by /refresh-session (handoff saved to `{hname}`). "
        "Please start a new chat session to continue — your distilled context and stage-appropriate skills "
        "will load automatically (or run `superpowers:refresh-session resume` in the new session to choose a handoff file)."
    )


def format_auto_load_pointer(record: dict[str, Any]) -> str:
    """Compact (< 1.5 KB) pointer block for ``pre_llm_call`` so full handoffs never hit Hermes's 10 KB spill cap."""
    hpath = str(record.get("handoff_path") or "")
    stage = str(record.get("stage") or "polishing")
    status = str(record.get("status") or "in_progress")
    summary = str(record.get("summary") or "").strip()
    load_skills = record.get("skills_to_load") or []
    key_files = record.get("key_files") or []
    board = str(record.get("board") or "").strip()
    active_card = str(record.get("active_card_id") or "").strip()

    lines = [
        "<SUPERPOWERS_SESSION_HANDOFF>",
        f"A distilled handoff from your previous session is ready at `{hpath}`.",
        f"- **Stage:** `{stage}` (`{status}`)",
    ]
    if summary:
        lines.append(f"- **Summary:** {summary}")
    if board:
        lines.append(f"- **Kanban Board:** `{board}`")
    if active_card:
        lines.append(f"- **Active Milestone Card:** `{active_card}`")
    if stage == "ohmygame-design":
        canvas_id = str(record.get("canvas_board_id") or "").strip()
        chat_id = str(record.get("chat_id") or "").strip()
        browser_url = str(record.get("browser_url") or "").strip()
        omg_bits = []
        if canvas_id:
            omg_bits.append(f"canvas=`{canvas_id}`")
        if chat_id:
            omg_bits.append(f"chat=`{chat_id}`")
        if browser_url:
            omg_bits.append(f"url=`{browser_url}`")
        if omg_bits:
            lines.append("- **OhMyGame Session:** " + " · ".join(omg_bits))
    if key_files:
        lines.append("- **Key Project Files:** " + ", ".join(f"`{p}`" for p in key_files[:8]))
    lines.extend([
        "",
        "## Mandatory Startup Actions (Do These First)",
        f'1. Call `read_file("{hpath}")` immediately to load the full distilled project context before responding.',
        "2. Load the active stage skill(s) via `skill_view(...)`: "
        + (", ".join(f"`{s}`" for s in load_skills) if load_skills else "_none required_"),
        "</SUPERPOWERS_SESSION_HANDOFF>",
    ])
    return "\n".join(lines)


def _resolve_handoff_project_dir(explicit_project_dir: Any) -> Path:
    if explicit_project_dir and str(explicit_project_dir).strip():
        return Path(str(explicit_project_dir)).expanduser().resolve()
    cwd = Path.cwd().resolve()
    is_non_project = tools.is_hermes_internal_dir(cwd)
    if not is_non_project:
        try:
            is_non_project = cwd == Path.home().resolve()
        except Exception:
            pass
    if is_non_project:
        last_proj = state.get_last_project_dir()
        if last_proj:
            return Path(last_proj).expanduser().resolve()
    return cwd


def handle_session_handoff(args: dict[str, Any] | None, **_: Any) -> str:
    args = args or {}
    action = str(args.get("action") or "").strip().lower()
    proj = _resolve_handoff_project_dir(args.get("project_dir"))
    hdir = tools.handoffs_dir(proj)

    try:
        if action == "create":
            stage = str(args.get("stage") or "polishing").strip().lower()
            status = str(args.get("status") or "in_progress").strip().lower()
            summary = str(args.get("summary") or "").strip()
            content = str(args.get("content") or "").strip()
            if not content:
                return json.dumps({"ok": False, "error": "content is required for action='create'"})
            board = str(args.get("board") or "").strip()
            active_card_id = str(args.get("active_card_id") or "").strip()
            extra_meta = tools._collect_metadata_updates(
                {k: args[k] for k in tools.OHMYGAME_HANDOFF_METADATA_KEYS if k in args},
                project_dir=proj,
            )
            key_files = _dedupe(list(args.get("key_files") or []))
            if stage == "ohmygame-design":
                att_dir = tools.attachments_dir(proj)
                idea_kf = str(extra_meta.get("idea_path") or (att_dir / "IDEA.MD").resolve())
                design_ui_kf = str(extra_meta.get("design_ui_path") or (att_dir / "DESIGN_UI.MD").resolve())
                key_files = _dedupe([idea_kf, design_ui_kf, *key_files])
            close_session = True if args.get("close_session") is None else bool(args.get("close_session"))
            sid = str(args.get("session_id") or "").strip() or _hermes.get_current_session_id()

            load_skills = resolve_stage_skills(
                stage,
                status,
                skills_to_load=args.get("skills_to_load"),
            )
            hpath, created_at = _next_handoff_path(hdir)
            meta: dict[str, Any] = {
                "stage": stage,
                "status": status,
                "created_at": created_at,
                "project_dir": str(proj),
                "source_session_id": sid,
                "board": board,
                "active_card_id": active_card_id,
                "summary": summary,
                "skills_to_load": load_skills,
                "key_files": key_files,
                "handoff_path": str(hpath),
            }
            for k, v in extra_meta.items():
                if v is not None:
                    meta[k] = v
            hpath.write_text(_render_handoff_markdown(meta, content), encoding="utf-8")
            state.set_pending_handoff(proj, meta)
            linked_card_id = tools.attach_handoff_to_card(
                project_dir=proj,
                handoff_path=hpath,
                board=board or None,
                active_card_id=active_card_id,
                key_files=key_files,
                summary=summary,
                metadata=extra_meta or None,
            )

            session_lock = "unlocked"
            if close_session:
                if sid:
                    state.mark_session_closed(
                        sid,
                        handoff_path=str(hpath),
                        project_dir=str(proj),
                        stage=stage,
                        status=status,
                    )
                    session_lock = "locked"
                else:
                    session_lock = "locking_on_return"

            create_out: dict[str, Any] = {
                "ok": True,
                "action": "create",
                "handoff_path": str(hpath),
                "filename": hpath.name,
                "stage": stage,
                "status": status,
                "skills_to_load": load_skills,
                "key_files": key_files,
                "close_session": close_session,
                "session_lock": session_lock,
                "linked_card_id": linked_card_id,
                "project_dir": str(proj),
            }
            for k, v in extra_meta.items():
                if v is not None:
                    create_out[k] = v
            return json.dumps(create_out)

        if action == "list":
            pending = state.get_pending_handoff(proj)
            pending_path = str(pending.get("handoff_path") or "") if pending else ""
            files = sorted(hdir.glob("HANDOFF-*.md"), key=lambda p: p.stem, reverse=True) if hdir.is_dir() else []
            entries: list[dict[str, Any]] = []
            for f in files:
                meta, _ = _parse_handoff_file(f)
                entries.append({
                    "filename": f.name,
                    "handoff_path": str(f.resolve()),
                    "created_at": meta.get("created_at") or "",
                    "stage": meta.get("stage") or "",
                    "status": meta.get("status") or "",
                    "summary": meta.get("summary") or "",
                    "pending": str(f.resolve()) == pending_path,
                })
            return json.dumps({
                "ok": True,
                "action": "list",
                "project_dir": str(proj),
                "handoffs_dir": str(hdir),
                "handoffs": entries,
            })

        if action == "load":
            requested = str(args.get("handoff") or "").strip()
            target: Path | None = None
            if requested:
                cand = Path(requested).expanduser()
                if cand.is_file():
                    target = cand.resolve()
                elif (hdir / requested).is_file():
                    target = (hdir / requested).resolve()
                else:
                    return json.dumps({"ok": False, "error": f"Handoff file not found: {requested!r}"})
            else:
                files = sorted(hdir.glob("HANDOFF-*.md"), key=lambda p: p.stem, reverse=True) if hdir.is_dir() else []
                if not files:
                    return json.dumps({"ok": False, "error": f"No HANDOFF-*.md files found in {hdir}"})
                target = files[0].resolve()

            meta, body = _parse_handoff_file(target)
            stage = str(meta.get("stage") or "polishing")
            status = str(meta.get("status") or "in_progress")
            raw_load = meta.get("skills_to_load") if isinstance(meta.get("skills_to_load"), list) else None
            load_skills = resolve_stage_skills(stage, status, skills_to_load=raw_load)
            sid = str(args.get("session_id") or "").strip() or _hermes.get_current_session_id()
            state.consume_pending_handoff(proj, session_id=sid, handoff_path=str(target))
            load_out: dict[str, Any] = {
                "ok": True,
                "action": "load",
                "filename": target.name,
                "handoff_path": str(target),
                "stage": stage,
                "status": status,
                "created_at": meta.get("created_at") or "",
                "summary": meta.get("summary") or "",
                "board": meta.get("board") or "",
                "active_card_id": meta.get("active_card_id") or "",
                "key_files": meta.get("key_files") or [],
                "skills_to_load": load_skills,
                "content": body,
            }
            for k in tools.OHMYGAME_HANDOFF_METADATA_KEYS:
                if k in meta and meta[k] is not None:
                    load_out[k] = meta[k]
            return json.dumps(load_out)

        return json.dumps({"ok": False, "error": f"Unknown action: {action!r}"})
    except Exception as exc:
        return json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"})


def on_post_tool_call(
    tool_name: str = "",
    args: dict[str, Any] | None = None,
    result: Any = None,
    session_id: str | None = None,
    **_: Any,
) -> None:
    """Belt-and-suspenders lock using Hermes's authoritative ``post_tool_call`` ``session_id``."""
    if tool_name != "superpowers_session_handoff":
        return
    sid = str(session_id or "").strip()
    if not sid:
        return
    try:
        parsed = json.loads(result) if isinstance(result, str) else (result if isinstance(result, dict) else None)
    except ValueError:
        return
    if not isinstance(parsed, dict) or not parsed.get("ok"):
        return
    if parsed.get("action") != "create" or not parsed.get("close_session", True):
        return
    hpath = str(parsed.get("handoff_path") or "").strip()
    proj = str(parsed.get("project_dir") or "").strip() or str(Path.cwd().resolve())
    if not hpath:
        return
    state.mark_session_closed(
        sid,
        handoff_path=hpath,
        project_dir=proj,
        stage=str(parsed.get("stage") or ""),
        status=str(parsed.get("status") or ""),
    )
