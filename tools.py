"""Deterministic Hermes plugin tools for Superpowers Kanban lifecycle management."""

from __future__ import annotations

import json
import os
import re
import shlex
from pathlib import Path
from typing import Any

try:
    from . import _hermes, activity, config, state
except ImportError:
    import _hermes
    import activity
    import config
    import state

_SLUG_RE = re.compile(r"[^a-z0-9]+")

ATTACHMENTS_REL_DIR = Path(".superpowers") / "attachments"
HANDOFFS_REL_DIR = Path(".superpowers") / "handoffs"
INBOX_REL_DIR = Path(".superpowers") / "inbox"
BACKUPS_REL_DIR = Path(".superpowers") / "backups"


def attachments_dir(project_dir: Path | str) -> Path:
    """Hardcoded project directory for Kanban card attachment files (IDEA.MD, DESIGN_UI.MD, DESIGN.MD, PLAN.MD)."""
    return (Path(project_dir).expanduser().resolve() / ATTACHMENTS_REL_DIR).resolve()


def handoffs_dir(project_dir: Path | str) -> Path:
    """Hardcoded project directory for timestamped session handoff snapshots."""
    return (Path(project_dir).expanduser().resolve() / HANDOFFS_REL_DIR).resolve()


def inbox_dir(project_dir: Path | str) -> Path:
    """Hardcoded project inbox directory for initial specs, attachments, or starter .zip archives."""
    return (Path(project_dir).expanduser().resolve() / INBOX_REL_DIR).resolve()


def backups_dir(project_dir: Path | str) -> Path:
    """Hardcoded project backups directory for OhMyGame rollback snapshots (never cleaned up by plugin)."""
    return (Path(project_dir).expanduser().resolve() / BACKUPS_REL_DIR).resolve()


def is_hermes_internal_dir(path: Path | str) -> bool:
    """Return True if ``path`` points to or inside a Hermes home/config directory (never a project repo)."""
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


def list_inbox_files(inbox_path: Path) -> list[str]:
    """Return sorted relative file paths currently inside ``inbox_path`` (ignoring dotfiles)."""
    if not inbox_path.is_dir():
        return []
    found: list[str] = []
    for item in sorted(inbox_path.rglob("*")):
        if item.is_file() and not any(part.startswith(".") for part in item.relative_to(inbox_path).parts):
            found.append(item.relative_to(inbox_path).as_posix())
    return found

BRAINSTORM_CARD_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "action": {
            "type": "string",
            "enum": ["start", "update", "complete", "skip"],
            "description": "Lifecycle action for a protected interactive stage milestone card (brainstorming, ohmygame-design, or planning).",
        },
        "stage": {
            "type": "string",
            "enum": ["brainstorming", "ohmygame-design", "planning"],
            "description": "Interactive chat milestone stage (default: 'brainstorming').",
        },
        "topic": {"type": "string", "description": "Short topic title (optional for 'start'; defaults when omitted)."},
        "task_id": {"type": "string", "description": "Existing stage card ID (required for 'update'/'complete'/'skip')."},
        "parent_task_id": {"type": "string", "description": "Optional parent milestone card ID (e.g. link ohmygame-design or planning card to prior stage card)."},
        "next_stage": {
            "type": "boolean",
            "description": "When completing brainstorming or completing/skipping ohmygame-design, automatically create or reuse the next protected stage milestone card (default: true).",
        },
        "project_classification": {
            "type": "string",
            "enum": ["designed", "non-designed", "unknown"],
            "description": "Whether the project enters the interactive ohmygame-design stage ('designed'), skips straight to planning ('non-designed'), or requires human confirmation ('unknown').",
        },
        "project_dir": {"type": "string", "description": "Project root directory (defaults to current working directory)."},
        "idea_path": {"type": "string", "description": "Explicit path for IDEA.MD (defaults to <project_dir>/.superpowers/attachments/IDEA.MD)."},
        "design_ui_path": {"type": "string", "description": "Explicit path for DESIGN_UI.MD (defaults to <project_dir>/.superpowers/attachments/DESIGN_UI.MD for ohmygame-design)."},
        "summary": {"type": "string", "description": "Current understanding or final summary of stage decisions."},
        "spec_path": {"type": "string", "description": "Optional path to DESIGN.MD (absent during ohmygame-design; defaults to <project_dir>/.superpowers/attachments/DESIGN.MD for planning)."},
        "plan_path": {"type": "string", "description": "Path to the Implementation Plan markdown file (defaults to <project_dir>/.superpowers/attachments/PLAN.MD for planning)."},
        "attachments": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Optional extra file paths created during this stage (e.g. AUDIT.md, notes, diagrams) to link on the card.",
        },
        "board": {"type": "string", "description": "Optional Hermes Kanban board slug (auto-resolves or creates project board if omitted; distinct from canvas_board_id)."},
        "design_status": {
            "type": "string",
            "enum": ["in_progress", "awaiting_approval", "approved", "skipped"],
            "description": "Optional logical ohmygame-design stage status.",
        },
        "approval_status": {"type": "string", "description": "Optional approval status for the stage design."},
        "skip_reason": {"type": "string", "description": "Optional reason recorded when action='skip' skips ohmygame-design."},
        "ohmygame_project_dir": {"type": "string", "description": "OhMyGame working directory (defaults to project_dir)."},
        "ohmygame_project_name": {"type": "string", "description": "OhMyGame project folder basename used in /p/<name>?chat=<chat-id>."},
        "canvas_board_id": {"type": "string", "description": "OhMyGame canvas board ID (distinct from Hermes Kanban board)."},
        "chat_id": {"type": "string", "description": "Active OhMyGame browser chat ID."},
        "chat_agent": {"type": "string", "description": "Selected OhMyGame chat agent."},
        "chat_model": {"type": "string", "description": "Selected OhMyGame chat model."},
        "chat_effort": {"type": "string", "description": "Optional OhMyGame chat effort level."},
        "chat_mode": {"type": "string", "description": "Selected OhMyGame chat mode (e.g. accept-edits)."},
        "connected_plugins": {"type": "array", "items": {"type": "string"}, "description": "Starred OhMyGame engine plugins (e.g. godot, unity, blender)."},
        "last_prompt": {"type": "string", "description": "Last prompt sent to OhMyGame chat."},
        "last_attachments": {"type": "array", "items": {"type": "string"}, "description": "Attachment paths sent with last OhMyGame prompt."},
        "last_plan_mode": {"type": "boolean", "description": "Whether --plan mode was enabled for the last prompt."},
        "latest_backup": {"description": "Latest OhMyGame rollback backup reference (path string or backup pair object)."},
        "backup_history": {"type": "array", "description": "History of timestamped DESIGN_UI-<TS>.MD + omg-backup-<TS>.zip rollback points."},
        "old_project_dir": {"type": "string", "description": "Optional separate read-only legacy project directory for Option D migration."},
        "migration_mode": {"type": ["string", "null"], "enum": ["transfer_and_adapt", "new_codebase", None], "description": "Optional Option D migration mode."},
        "old_project_retired": {"type": "boolean", "description": "Whether old_project_dir has been retired after migration approval."},
        "server_lan_ip": {"type": "string", "description": "Server LAN IP used for OhMyGame trusted-LAN browser pairing."},
        "browser_url": {"type": "string", "description": "OhMyGame trusted-LAN HTTP browser review URL."},
        "browser_access_method": {"type": "string", "enum": ["lan_pair", "none"], "description": "Browser access method ('lan_pair' or 'none')."},
        "paired_devices": {"type": "array", "description": "Paired LAN devices reported by omg device list."},
        "browser_access_status": {"type": "string", "description": "Browser access readiness/verification status."},
        "browser_access_verified_at": {"type": "string", "description": "ISO timestamp when LAN browser access was verified."},
        "compatibility_status": {"type": "string", "description": "Optional OhMyGame compatibility classification."},
        "environment_status": {"type": "string", "description": "Optional OhMyGame environment readiness summary."},
        "media_provider_status": {
            "type": "object",
            "description": "Optional provider readiness metadata by category (coding, image, video, 3d, audio); never stores secrets.",
        },
    },
    "required": ["action"],
}

PUBLISH_PLAN_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "plan_title": {"type": "string", "description": "Human-readable plan title."},
        "plan_slug": {"type": "string", "description": "Optional short slug (derived from plan_title if omitted)."},
        "plan_path": {"type": "string", "description": "Path to the implementation plan markdown file."},
        "spec_path": {"type": "string", "description": "Path to the design spec markdown file (DESIGN.MD)."},
        "idea_path": {"type": "string", "description": "Optional path to IDEA.MD brainstorming log."},
        "design_ui_path": {"type": "string", "description": "Optional path to approved DESIGN_UI.MD graphical design specification."},
        "worktree_path": {"type": "string", "description": "Path to the single shared git worktree for this plan."},
        "workspace_mode": {
            "type": "string",
            "enum": ["shared", "isolated"],
            "description": "Defaults to 'shared'. Isolated parallel worktrees are deferred in v1.",
        },
        "assignee": {"type": "string", "description": "Regular Kanban worker profile name (must differ from reviewer profile)."},
        "full_test_command": {"type": "string", "description": "Optional full-suite verify command for the Final Whole-Branch Review card."},
        "brainstorm_task_id": {"type": "string", "description": "Optional Brainstorming card ID to auto-complete with plan links."},
        "planning_task_id": {"type": "string", "description": "Optional Planning milestone card ID to auto-complete with plan links."},
        "board": {"type": "string", "description": "Optional Kanban board slug."},
        "allow_missing_reviewer": {"type": "boolean", "description": "Test/offline override if reviewer profile is not installed yet."},
        "tasks": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "key": {"type": "string"},
                    "title": {"type": "string"},
                    "brief": {
                        "type": "string",
                        "description": (
                            "Compact task brief in Simplified Technical English (ASD-STE100): short active sentences, "
                            "positive imperatives, exact file paths, interfaces, tests, and line-range links to PLAN.MD/DESIGN.MD. "
                            "Include only card-specific requirements and reference DESIGN.MD for global rules."
                        ),
                    },
                    "verify_command": {"type": "string"},
                    "depends_on": {"type": "array", "items": {"type": "string"}},
                    "workspace": {"type": "string"},
                    "critical": {"type": "boolean"},
                    "design_ui_path": {"type": "string", "description": "Optional per-task override path to DESIGN_UI.MD."},
                    "include_design_ui": {"type": "boolean", "description": "Set false to omit top-level DESIGN_UI.MD link on a non-UI task card."},
                },
                "required": ["key", "title", "brief"],
            },
        },
    },
    "required": ["plan_title", "plan_path", "spec_path", "worktree_path", "assignee", "tasks"],
}

PLAN_STATUS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "plan_slug": {"type": "string", "description": "Plan slug matching [plan:<slug>] cards."},
        "board": {"type": "string", "description": "Optional Kanban board slug."},
    },
    "required": ["plan_slug"],
}


def _slugify(text: str) -> str:
    slug = _SLUG_RE.sub("-", (text or "").strip().lower()).strip("-")
    return slug[:48] or "plan"


def _file_link(path_str: str | None) -> str:
    if not path_str:
        return ""
    p = Path(path_str).expanduser().resolve()
    return f"[{p.name}]({p.as_uri()})"


def ensure_idea_file(idea_path: Path, topic: str, summary: str = "") -> Path:
    """Create IDEA.MD with initial understanding & Q&A sections if missing (never overwrites)."""
    resolved = idea_path.expanduser().resolve()
    resolved.parent.mkdir(parents=True, exist_ok=True)
    if not resolved.exists():
        summary_block = summary.strip() or "_Initial task understanding will be refined during interactive Q&A._"
        resolved.write_text(
            f"# {topic} — Brainstorming & Idea Log\n\n"
            f"## 1. Task Understanding\n\n{summary_block}\n\n"
            f"## 2. Q&A Log\n\n",
            encoding="utf-8",
        )
    return resolved


def ensure_design_ui_file(design_ui_path: Path, topic: str, summary: str = "") -> Path:
    """Create DESIGN_UI.MD with initial OhMyGame graphical design sections if missing (never overwrites)."""
    resolved = design_ui_path.expanduser().resolve()
    resolved.parent.mkdir(parents=True, exist_ok=True)
    if not resolved.exists():
        summary_block = summary.strip() or "_Visual direction, scenes, and OhMyGame canvas references._"
        resolved.write_text(
            f"# {topic} — Graphical and Interface Design\n\n"
            f"## 1. Header\n\n"
            f"- **Project:** {topic}\n"
            f"- **Design Status:** in_progress\n"
            f"- **Approval Status:** pending\n\n"
            f"## 2. Global Visual Style\n\n{summary_block}\n\n"
            f"## 3. Scene Inventory & Scene Designs\n\n"
            f"## 4. Shared Components & Responsive Layouts\n\n"
            f"## 5. Media Assets & OhMyGame Canvas References\n\n"
            f"## 6. Migration & Backups / Prompt History\n\n"
            f"## 7. Open Visual Questions & Final Approval\n\n",
            encoding="utf-8",
        )
    return resolved


def ensure_design_file(design_path: Path, topic: str, summary: str = "") -> Path:
    """Create DESIGN.MD with design specification & Q&A sections if missing (never overwrites)."""
    resolved = design_path.expanduser().resolve()
    resolved.parent.mkdir(parents=True, exist_ok=True)
    if not resolved.exists():
        summary_block = summary.strip() or "_Architecture, interfaces, and design decisions agreed during design & planning._"
        resolved.write_text(
            f"# {topic} — Design Specification\n\n"
            f"## 1. Architecture & Decisions\n\n{summary_block}\n\n"
            f"## 2. Design Q&A & Tradeoffs\n\n",
            encoding="utf-8",
        )
    return resolved


def ensure_plan_file(plan_path: Path, topic: str, summary: str = "") -> Path:
    """Create PLAN.MD with implementation plan & planning Q&A sections if missing (never overwrites)."""
    resolved = plan_path.expanduser().resolve()
    resolved.parent.mkdir(parents=True, exist_ok=True)
    if not resolved.exists():
        summary_block = summary.strip() or "_Sequential implementation tasks, verification commands, and planning Q&A._"
        resolved.write_text(
            f"# {topic} — Implementation Plan\n\n"
            f"## 1. Plan Summary\n\n{summary_block}\n\n"
            f"## 2. Tasks & Verification\n\n"
            f"## 3. Planning Q&A\n\n",
            encoding="utf-8",
        )
    return resolved


_PRIMARY_STAGE_FILES = frozenset({"IDEA.MD", "DESIGN_UI.MD", "DESIGN.MD", "PLAN.MD"})
_SUPPORTED_STAGES = frozenset({"brainstorming", "ohmygame-design", "planning"})
_VALID_CLASSIFICATIONS = frozenset({"designed", "non-designed", "unknown"})
_VALID_OHMYGAME_STATES = frozenset({"in_progress", "awaiting_approval", "approved", "skipped"})
_VALID_MIGRATION_MODES = frozenset({"transfer_and_adapt", "new_codebase"})
_VALID_BROWSER_METHODS = frozenset({"lan_pair", "none"})

STAGE_METADATA_KEYS: tuple[str, ...] = (
    "project_dir",
    "board",
    "project_classification",
    "idea_path",
    "design_ui_path",
    "spec_path",
    "design_status",
    "approval_status",
    "skip_reason",
    "ohmygame_stage_outcome",
    "ohmygame_card_id",
    "ohmygame_project_dir",
    "ohmygame_project_name",
    "canvas_board_id",
    "chat_id",
    "chat_agent",
    "chat_model",
    "chat_effort",
    "chat_mode",
    "connected_plugins",
    "last_prompt",
    "last_attachments",
    "last_plan_mode",
    "latest_backup",
    "backup_history",
    "old_project_dir",
    "migration_mode",
    "old_project_retired",
    "server_lan_ip",
    "browser_url",
    "browser_access_method",
    "paired_devices",
    "browser_access_status",
    "browser_access_verified_at",
    "compatibility_status",
    "environment_status",
    "media_provider_status",
)

OHMYGAME_HANDOFF_METADATA_KEYS: tuple[str, ...] = tuple(
    k for k in STAGE_METADATA_KEYS if k not in {"project_dir", "board"}
)

_PROJECT_PERSIST_KEYS: tuple[str, ...] = (
    "project_classification",
    "design_ui_path",
    "ohmygame_stage_outcome",
    "ohmygame_card_id",
    "ohmygame_project_dir",
    "ohmygame_project_name",
    "skip_reason",
    "old_project_dir",
    "migration_mode",
    "old_project_retired",
)

_MD_LINK_RE = re.compile(r"\[[^\]]+\]\([^)]+\)")
_META_COMMENT_RE = re.compile(r"\n?<!-- superpowers-meta:\s*(\{[\s\S]*?\})\s*-->\s*$")


def _normalize_stage(stage: str | None) -> str:
    raw = str(stage or "").strip().lower()
    if not raw:
        return "brainstorming"
    if raw not in _SUPPORTED_STAGES:
        raise ValueError(
            f"Unsupported stage {stage!r}. Expected one of: brainstorming, ohmygame-design, planning."
        )
    return raw


def _normalize_classification(value: Any) -> str | None:
    if value is None:
        return None
    raw = str(value).strip().lower()
    if not raw:
        return None
    if raw not in _VALID_CLASSIFICATIONS:
        raise ValueError(
            f"Unsupported project_classification {value!r}. Expected one of: designed, non-designed, unknown."
        )
    return raw


def _stage_label(stage: str) -> str:
    if stage == "planning":
        return "Planning"
    if stage == "ohmygame-design":
        return "OhMyGame Design"
    return "Brainstorming"


def _extract_stage_metadata(body: str) -> dict[str, Any]:
    m = _META_COMMENT_RE.search(body or "")
    if not m:
        return {}
    try:
        parsed = json.loads(m.group(1))
        return state.strip_secret_fields(parsed) if isinstance(parsed, dict) else {}
    except ValueError:
        return {}


def _strip_stage_metadata_comment(body: str) -> str:
    return _META_COMMENT_RE.sub("", body or "")


def _collect_metadata_updates(args: dict[str, Any], *, project_dir: str | Path | None = None) -> dict[str, Any]:
    updates: dict[str, Any] = {}
    for key in STAGE_METADATA_KEYS:
        if key not in args or args[key] is None:
            continue
        val = args[key]
        if key == "project_classification":
            norm_cls = _normalize_classification(val)
            if norm_cls is not None:
                updates[key] = norm_cls
            continue
        if key == "design_status":
            ds = str(val).strip().lower()
            if ds and ds not in _VALID_OHMYGAME_STATES:
                raise ValueError(
                    f"Unsupported design_status {val!r}. Expected one of: {', '.join(sorted(_VALID_OHMYGAME_STATES))}."
                )
            if ds:
                updates[key] = ds
            continue
        if key == "migration_mode":
            mm = str(val).strip().lower()
            if mm and mm not in _VALID_MIGRATION_MODES:
                raise ValueError(
                    f"Unsupported migration_mode {val!r}. Expected one of: transfer_and_adapt, new_codebase."
                )
            if mm:
                updates[key] = mm
            continue
        if key == "browser_access_method":
            bm = str(val).strip().lower()
            if bm and bm not in _VALID_BROWSER_METHODS:
                raise ValueError(
                    f"Unsupported browser_access_method {val!r}. Expected one of: lan_pair, none."
                )
            if bm:
                updates[key] = bm
            continue
        if key in {"ohmygame_project_dir", "project_dir", "idea_path", "design_ui_path", "spec_path"}:
            s = str(val).strip()
            if s:
                if project_dir and not Path(s).expanduser().is_absolute():
                    updates[key] = str(_resolve_file_path(s, project_dir))
                else:
                    updates[key] = str(Path(s).expanduser().resolve())
            continue
        updates[key] = state.strip_secret_fields(val)
    return updates


def _merge_metadata(existing: dict[str, Any] | None, updates: dict[str, Any] | None) -> dict[str, Any]:
    merged: dict[str, Any] = dict(state.strip_secret_fields(existing or {}))
    for k, v in (updates or {}).items():
        if v is None or state.is_secret_key(k):
            continue
        merged[k] = state.strip_secret_fields(v)
    return merged


def _sync_project_metadata(project_dir: str | Path, meta: dict[str, Any]) -> None:
    payload = {k: meta[k] for k in _PROJECT_PERSIST_KEYS if k in meta and meta[k] is not None}
    if payload:
        try:
            state.update_project_metadata(project_dir, payload)
        except Exception:
            pass


def _extract_existing_link(body: str, label: str) -> str:
    m = re.search(rf"(?m)^- \*\*{re.escape(label)}:\*\* (.+)$", body or "")
    return m.group(1).strip() if m else ""


def _extract_existing_links(body: str, label: str) -> list[str]:
    raw = _extract_existing_link(body, label)
    return _MD_LINK_RE.findall(raw) if raw else []


def _extract_existing_summary(body: str) -> str:
    clean = _strip_stage_metadata_comment(body)
    m = re.search(r"(?ms)^### Task Understanding & Decisions\s*\n([\s\S]*)$", clean)
    return m.group(1).strip() if m else ""


def _resolve_file_path(path_str: str, project_dir: str | Path) -> Path:
    p = Path(path_str).expanduser()
    if not p.is_absolute():
        p = Path(project_dir).expanduser().resolve() / p
    return p.resolve()


def _discover_extra_attachment_links(project_dir: str | Path) -> list[str]:
    att_dir = attachments_dir(project_dir)
    if not att_dir.is_dir():
        return []
    links: list[str] = []
    for item in sorted(att_dir.iterdir(), key=lambda p: p.name.lower()):
        if not item.is_file() or item.name.startswith("."):
            continue
        if item.name.upper() in _PRIMARY_STAGE_FILES:
            continue
        links.append(_file_link(str(item)))
    return links


def _discover_handoff_links(project_dir: str | Path) -> list[str]:
    hdir = handoffs_dir(project_dir)
    if not hdir.is_dir():
        return []
    files = sorted(hdir.glob("HANDOFF-*.md"), key=lambda p: p.stem, reverse=True)
    return [_file_link(str(f)) for f in files]


def _merge_links(*groups: list[str]) -> list[str]:
    merged: list[str] = []
    seen: set[str] = set()
    for group in groups:
        for link in group:
            clean = str(link or "").strip()
            if clean and clean not in seen:
                seen.add(clean)
                merged.append(clean)
    return merged


def _paths_to_extra_links(
    paths: list[str] | tuple[str, ...] | None,
    project_dir: str | Path,
    *,
    skip_inbox: bool = False,
) -> list[str]:
    if not paths:
        return []
    inbox_root = inbox_dir(project_dir)
    handoff_root = handoffs_dir(project_dir)
    links: list[str] = []
    for raw in paths:
        if not raw or not str(raw).strip():
            continue
        resolved = _resolve_file_path(str(raw).strip(), project_dir)
        if resolved.name.upper() in _PRIMARY_STAGE_FILES:
            continue
        if handoff_root in resolved.parents:
            continue
        if skip_inbox and inbox_root in resolved.parents:
            continue
        links.append(_file_link(str(resolved)))
    return links


def _render_stage_body(
    *,
    stage: str,
    idea_link: str,
    project_dir: str,
    summary: str,
    design_ui_link: str = "",
    spec_link: str = "",
    plan_link: str = "",
    extra_links: list[str] | None = None,
    handoff_links: list[str] | None = None,
    metadata: dict[str, Any] | None = None,
    completed: bool = False,
    skipped: bool = False,
) -> str:
    stage_norm = _normalize_stage(stage)
    clean_meta = state.strip_secret_fields(dict(metadata or {}))
    if stage_norm == "planning":
        banner = "**SPECIAL PLANNING MILESTONE CARD — DO NOT PROCESS WITH WORKERS OR CALLING MOM**"
        status_line = (
            "Interactive planning completed in Hermes chat. Approved spec and implementation plan are linked below."
            if completed
            else "Interactive planning session running in regular Hermes chat (human milestone only — not processed by workers)."
        )
        default_summary = "_Interactive planning in progress in Hermes chat._"
    elif stage_norm == "ohmygame-design":
        banner = "**SPECIAL OHMYGAME DESIGN CARD — DO NOT PROCESS WITH WORKERS OR CALLING MOM**"
        if skipped:
            status_line = "Interactive OhMyGame graphical design stage skipped. Skip reason and handoff references are recorded below."
        elif completed:
            status_line = "Interactive OhMyGame graphical design completed and approved. DESIGN_UI.MD and references are linked below."
        else:
            status_line = "Interactive OhMyGame graphical design session running in Hermes chat + browser (human milestone only — not processed by workers)."
        default_summary = "_OhMyGame graphical design in progress._"
    else:
        banner = "**SPECIAL BRAINSTORMING CARD — DO NOT PROCESS WITH WORKERS OR CALLING MOM**"
        status_line = (
            "Interactive brainstorming completed in Hermes chat. Full brainstorming log and approved artifacts are linked below for human review."
            if completed
            else "Interactive brainstorming session running in regular Hermes chat (human milestone only — not processed by workers)."
        )
        default_summary = "_Brainstorming in progress._"
    lines = [
        banner,
        "Markers: `[human]` `[local-only]`",
        "",
        status_line,
        f"- **Idea & Q/A Log:** {idea_link}",
        f"- **Project Root:** `{project_dir}`",
    ]
    omg_dir = str(clean_meta.get("ohmygame_project_dir") or "").strip()
    if omg_dir and (stage_norm == "ohmygame-design" or omg_dir != project_dir):
        lines.append(f"- **OhMyGame Working Directory:** `{omg_dir}`")
    if design_ui_link:
        lines.append(f"- **Graphical Design (UI):** {design_ui_link}")
    if spec_link:
        lines.append(f"- **Design Spec:** {spec_link}")
    if plan_link:
        lines.append(f"- **Implementation Plan:** {plan_link}")
    if clean_meta.get("old_project_dir"):
        lines.append(f"- **Legacy Project Source:** `{clean_meta['old_project_dir']}`")
    if clean_meta.get("canvas_board_id"):
        lines.append(f"- **OhMyGame Canvas Board:** `{clean_meta['canvas_board_id']}`")
    if clean_meta.get("chat_id"):
        lines.append(f"- **OhMyGame Chat ID:** `{clean_meta['chat_id']}`")
    if clean_meta.get("browser_url"):
        lines.append(f"- **Browser Review URL:** {clean_meta['browser_url']}")
    if clean_meta.get("ohmygame_stage_outcome") and stage_norm == "planning":
        lines.append(f"- **OhMyGame Stage Outcome:** `{clean_meta['ohmygame_stage_outcome']}`")
    if clean_meta.get("skip_reason"):
        lines.append(f"- **Skip Reason:** {clean_meta['skip_reason']}")
    if extra_links:
        lines.append(f"- **Additional Files:** {', '.join(extra_links)}")
    if handoff_links:
        lines.append(f"- **Session Handoffs:** {', '.join(handoff_links)}")
    lines.extend(["", "### Task Understanding & Decisions", summary.strip() or default_summary])
    if clean_meta:
        lines.extend(["", f"<!-- superpowers-meta: {json.dumps(clean_meta, sort_keys=True)} -->"])
    return "\n".join(lines) + "\n"


def _detect_stage_from_title(title: str | None) -> str:
    low = (title or "").lower()
    if "[planning]" in low:
        return "planning"
    if "[ohmygame-design]" in low:
        return "ohmygame-design"
    return "brainstorming"


def _extract_topic_from_title(title: str | None) -> str:
    cleaned = re.sub(r"\[[^\]]+\]", "", title or "").strip()
    return cleaned or "Superpowers Session"


def _find_active_stage_card(conn: Any, stage: str) -> Any | None:
    stage_norm = _normalize_stage(stage)
    tag = f"[{stage_norm}]"
    for task in _hermes.list_tasks(conn):
        if task.status in {"done", "archived"}:
            continue
        if tag in (task.title or "").lower():
            return task
    return None


def _spawn_or_reuse_ohmygame_card(
    conn: Any,
    *,
    topic: str,
    project_dir: str,
    resolved_board: str | None,
    parent_task_id: str,
    idea_link: str,
    extra_links: list[str],
    handoff_links: list[str],
    design_ui_path: str | None = None,
    ohmygame_project_dir: str | None = None,
    extra_meta: dict[str, Any] | None = None,
) -> tuple[str, dict[str, Any]]:
    routes = config.read_calling_mom_routes()
    human_marker = routes["human_marker"] or "[human]"
    local_marker = routes["local_only_marker"] or "[local-only]"
    proj = Path(project_dir).expanduser().resolve()
    att_dir = attachments_dir(proj)
    target_idea = (att_dir / "IDEA.MD").resolve()
    target_design_ui = (
        Path(design_ui_path).expanduser().resolve()
        if design_ui_path
        else (att_dir / "DESIGN_UI.MD").resolve()
    )
    ensure_design_ui_file(target_design_ui, topic)
    omg_dir = (
        Path(ohmygame_project_dir).expanduser().resolve()
        if ohmygame_project_dir
        else proj
    )
    effective_board = resolved_board or _hermes.current_board() or "default"

    existing_omg = _find_active_stage_card(conn, "ohmygame-design")
    if existing_omg is not None:
        existing_meta = _extract_stage_metadata(existing_omg.body or "")
        return existing_omg.id, {
            "task_id": existing_omg.id,
            "stage": "ohmygame-design",
            "title": existing_omg.title,
            "board": effective_board,
            "project_dir": str(proj),
            "ohmygame_project_dir": str(existing_meta.get("ohmygame_project_dir") or omg_dir),
            "idea_path": str(existing_meta.get("idea_path") or target_idea),
            "design_ui_path": str(existing_meta.get("design_ui_path") or target_design_ui),
            "reused": True,
        }

    omg_meta = _merge_metadata(
        {
            "project_dir": str(proj),
            "board": effective_board,
            "project_classification": "designed",
            "idea_path": str(target_idea),
            "design_ui_path": str(target_design_ui),
            "ohmygame_project_dir": str(omg_dir),
            "design_status": "in_progress",
            "approval_status": "pending",
        },
        extra_meta,
    )
    omg_title = f"[ohmygame-design] {human_marker} {local_marker} {topic}"
    omg_body = _render_stage_body(
        stage="ohmygame-design",
        idea_link=idea_link or _file_link(str(target_idea)),
        project_dir=str(proj),
        design_ui_link=_file_link(str(target_design_ui)),
        summary="Brainstorming approved for a designed project. Interactive OhMyGame graphical design in progress.",
        extra_links=extra_links,
        handoff_links=handoff_links,
        metadata=omg_meta,
        completed=False,
    )
    omg_card_id = _hermes.create_card(
        conn,
        title=omg_title,
        body=omg_body,
        assignee=None,
        parents=[parent_task_id],
        created_by="user",
        initial_status="blocked",
        block_kind="needs_input",
        block_reason="Interactive OhMyGame graphical design in progress in Hermes chat + browser — do NOT dispatch to workers or Calling Mom.",
        board=resolved_board,
    )
    _sync_project_metadata(proj, omg_meta)
    return omg_card_id, {
        "task_id": omg_card_id,
        "stage": "ohmygame-design",
        "title": omg_title,
        "board": effective_board,
        "project_dir": str(proj),
        "ohmygame_project_dir": str(omg_dir),
        "idea_path": str(target_idea),
        "design_ui_path": str(target_design_ui),
        "reused": False,
    }


def _spawn_or_reuse_planning_card(
    conn: Any,
    *,
    topic: str,
    project_dir: str,
    resolved_board: str | None,
    parent_task_id: str,
    idea_link: str,
    spec_path: str | None,
    plan_path: str | None,
    spec_link: str,
    plan_link: str,
    extra_links: list[str],
    handoff_links: list[str],
    handoff_inputs: dict[str, Any] | None = None,
) -> tuple[str, dict[str, Any]]:
    routes = config.read_calling_mom_routes()
    human_marker = routes["human_marker"] or "[human]"
    local_marker = routes["local_only_marker"] or "[local-only]"
    proj = Path(project_dir).expanduser().resolve()
    att_dir = attachments_dir(proj)
    target_idea = (att_dir / "IDEA.MD").resolve()
    next_design_path = (
        Path(spec_path).expanduser().resolve()
        if spec_path
        else (att_dir / "DESIGN.MD").resolve()
    )
    next_plan_path = (
        Path(plan_path).expanduser().resolve()
        if plan_path
        else (att_dir / "PLAN.MD").resolve()
    )
    ensure_design_file(next_design_path, topic)
    ensure_plan_file(next_plan_path, topic)
    next_spec_link = spec_link or _file_link(str(next_design_path))
    next_plan_link = plan_link or _file_link(str(next_plan_path))
    effective_board = resolved_board or _hermes.current_board() or "default"

    inputs = dict(handoff_inputs or {})
    outcome = str(inputs.get("ohmygame_stage_outcome") or "not_applicable")
    design_ui_path = str(inputs.get("design_ui_path") or "").strip()
    design_ui_link = _file_link(design_ui_path) if design_ui_path else ""

    plan_meta = _merge_metadata(
        {
            "project_dir": str(proj),
            "board": effective_board,
            "idea_path": str(inputs.get("idea_path") or target_idea),
            "spec_path": str(next_design_path),
            "ohmygame_stage_outcome": outcome,
        },
        {
            k: inputs.get(k)
            for k in (
                "project_classification",
                "design_ui_path",
                "ohmygame_card_id",
                "ohmygame_project_dir",
                "skip_reason",
                "old_project_dir",
                "migration_mode",
                "old_project_retired",
            )
            if inputs.get(k) is not None
        },
    )

    existing_plan = _find_active_stage_card(conn, "planning")
    if existing_plan is not None:
        card_id = existing_plan.id
        plan_title = existing_plan.title
        reused = True
    else:
        plan_title = f"[planning] {human_marker} {local_marker} {topic}"
        if outcome == "approved":
            plan_summary = "OhMyGame graphical design approved (DESIGN_UI.MD). Interactive architecture & planning in progress in Hermes chat."
        elif outcome == "skipped":
            reason = str(inputs.get("skip_reason") or "").strip()
            plan_summary = (
                f"OhMyGame graphical design skipped ({reason}). Interactive design & planning in progress in Hermes chat."
                if reason
                else "OhMyGame graphical design skipped. Interactive design & planning in progress in Hermes chat."
            )
        else:
            plan_summary = "Brainstorming approved. Interactive design & planning session in progress in Hermes chat."
        plan_body = _render_stage_body(
            stage="planning",
            idea_link=idea_link or _file_link(str(target_idea)),
            project_dir=str(proj),
            design_ui_link=design_ui_link,
            summary=plan_summary,
            spec_link=next_spec_link,
            plan_link=next_plan_link,
            extra_links=extra_links,
            handoff_links=handoff_links,
            metadata=plan_meta,
            completed=False,
        )
        card_id = _hermes.create_card(
            conn,
            title=plan_title,
            body=plan_body,
            assignee=None,
            parents=[parent_task_id],
            created_by="user",
            initial_status="blocked",
            block_kind="needs_input",
            block_reason="Interactive design & planning in progress in Hermes chat — do NOT dispatch to workers or Calling Mom.",
            board=resolved_board,
        )
        reused = False

    card_info: dict[str, Any] = {
        "task_id": card_id,
        "stage": "planning",
        "title": plan_title,
        "board": effective_board,
        "idea_path": str(inputs.get("idea_path") or target_idea),
        "design_path": str(next_design_path),
        "plan_path": str(next_plan_path),
        "ohmygame_stage_outcome": outcome,
        "reused": reused,
    }
    for key in (
        "design_ui_path",
        "ohmygame_card_id",
        "ohmygame_project_dir",
        "skip_reason",
        "old_project_dir",
        "migration_mode",
        "old_project_retired",
    ):
        if key in inputs and inputs[key] is not None:
            card_info[key] = inputs[key]
    return card_id, card_info


def start_brainstorm_card(
    *,
    topic: str = "",
    stage: str = "brainstorming",
    project_dir: str | None = None,
    idea_path: str | None = None,
    design_ui_path: str | None = None,
    spec_path: str | None = None,
    plan_path: str | None = None,
    attachments: list[str] | None = None,
    summary: str = "",
    parent_task_id: str | None = None,
    board: str | None = None,
    project_classification: str | None = None,
    ohmygame_project_dir: str | None = None,
    extra_meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Ensure the project Kanban board exists and create (or reuse) a protected chat milestone card."""
    stage_norm = _normalize_stage(stage)
    default_topic = "OhMyGame Design" if stage_norm == "ohmygame-design" else "New Superpowers Session"
    clean_topic = (topic or "").strip() or default_topic
    norm_classification = _normalize_classification(project_classification)
    routes = config.read_calling_mom_routes()
    proj = Path(project_dir).expanduser().resolve() if project_dir else Path.cwd().resolve()
    if is_hermes_internal_dir(proj):
        raise ValueError(
            f"Refusing to initialize a Superpowers project inside Hermes home directory `{proj}`. "
            "Pass the actual project repository path as `project_dir`."
        )
    att_dir = attachments_dir(proj)
    inbox_path = inbox_dir(proj)
    inbox_path.mkdir(parents=True, exist_ok=True)
    inbox_files = list_inbox_files(inbox_path)
    resolved_board, board_created = _hermes.ensure_project_board(proj, explicit_board=board)
    target_idea = (
        Path(idea_path).expanduser().resolve()
        if idea_path
        else (att_dir / "IDEA.MD").resolve()
    )
    ensure_idea_file(target_idea, clean_topic, summary)

    stored_proj_meta = state.get_project_metadata(proj)
    target_design_ui: Path | None = None
    target_design: Path | None = None
    target_plan: Path | None = None
    resolved_omg_dir: Path | None = None

    if stage_norm == "ohmygame-design":
        target_design_ui = (
            Path(design_ui_path).expanduser().resolve()
            if design_ui_path
            else (att_dir / "DESIGN_UI.MD").resolve()
        )
        ensure_design_ui_file(target_design_ui, clean_topic, summary)
        resolved_omg_dir = (
            Path(ohmygame_project_dir).expanduser().resolve()
            if ohmygame_project_dir
            else proj
        )
        if spec_path:
            target_design = Path(spec_path).expanduser().resolve()
        if plan_path:
            target_plan = Path(plan_path).expanduser().resolve()
    elif stage_norm == "planning":
        target_design = (
            Path(spec_path).expanduser().resolve()
            if spec_path
            else (att_dir / "DESIGN.MD").resolve()
        )
        target_plan = (
            Path(plan_path).expanduser().resolve()
            if plan_path
            else (att_dir / "PLAN.MD").resolve()
        )
        ensure_design_file(target_design, clean_topic, summary)
        ensure_plan_file(target_plan, clean_topic, summary)
        cand_ui = design_ui_path or stored_proj_meta.get("design_ui_path")
        if cand_ui:
            target_design_ui = Path(str(cand_ui)).expanduser().resolve()
    else:
        if design_ui_path:
            target_design_ui = Path(design_ui_path).expanduser().resolve()
        if spec_path:
            target_design = Path(spec_path).expanduser().resolve()
        if plan_path:
            target_plan = Path(plan_path).expanduser().resolve()

    base_meta: dict[str, Any] = {}
    if stage_norm == "ohmygame-design":
        base_meta.update({
            "project_dir": str(proj),
            "board": resolved_board,
            "idea_path": str(target_idea),
            "design_ui_path": str(target_design_ui),
            "ohmygame_project_dir": str(resolved_omg_dir),
            "design_status": "in_progress",
            "approval_status": "pending",
        })
        if target_design:
            base_meta["spec_path"] = str(target_design)
    elif stage_norm == "planning":
        for k in (
            "project_classification",
            "design_ui_path",
            "ohmygame_stage_outcome",
            "ohmygame_card_id",
            "ohmygame_project_dir",
            "skip_reason",
            "old_project_dir",
            "migration_mode",
            "old_project_retired",
        ):
            if stored_proj_meta.get(k) is not None:
                base_meta[k] = stored_proj_meta[k]
        if target_design_ui:
            base_meta["design_ui_path"] = str(target_design_ui)
    if norm_classification is not None:
        base_meta["project_classification"] = norm_classification
    card_meta = _merge_metadata(base_meta, extra_meta)
    if stage_norm == "ohmygame-design":
        card_meta["board"] = resolved_board
        card_meta["project_dir"] = str(proj)
        if "ohmygame_project_dir" not in card_meta:
            card_meta["ohmygame_project_dir"] = str(resolved_omg_dir or proj)

    human_marker = routes["human_marker"] or "[human]"
    local_marker = routes["local_only_marker"] or "[local-only]"
    title = f"[{stage_norm}] {human_marker} {local_marker} {clean_topic}"
    extra_links = _merge_links(
        _discover_extra_attachment_links(proj),
        _paths_to_extra_links(attachments, proj),
    )
    handoff_links = _discover_handoff_links(proj)
    body = _render_stage_body(
        stage=stage_norm,
        idea_link=_file_link(str(target_idea)),
        project_dir=str(proj),
        design_ui_link=_file_link(str(target_design_ui)) if target_design_ui else "",
        summary=summary,
        spec_link=_file_link(str(target_design)) if target_design else "",
        plan_link=_file_link(str(target_plan)) if target_plan else "",
        extra_links=extra_links,
        handoff_links=handoff_links,
        metadata=card_meta or None,
        completed=False,
    )
    if stage_norm == "planning":
        block_reason = "Interactive design & planning in progress in Hermes chat — do NOT dispatch to workers or Calling Mom."
    elif stage_norm == "ohmygame-design":
        block_reason = "Interactive OhMyGame graphical design in progress in Hermes chat + browser — do NOT dispatch to workers or Calling Mom."
    else:
        block_reason = "Interactive brainstorming in progress in Hermes chat — do NOT dispatch to workers or Calling Mom."

    with _hermes.connect_board(resolved_board) as conn:
        existing = _find_active_stage_card(conn, stage_norm)
        if existing is not None:
            existing_meta = _extract_stage_metadata(existing.body or "")
            out: dict[str, Any] = {
                "ok": True,
                "task_id": existing.id,
                "board": resolved_board,
                "board_created": board_created,
                "reused": True,
                "stage": stage_norm,
                "project_dir": str(proj),
                "idea_path": str(target_idea),
                "inbox_path": str(inbox_path),
                "inbox_files": inbox_files,
                "title": existing.title,
            }
            if stage_norm == "ohmygame-design":
                out["ohmygame_project_dir"] = str(existing_meta.get("ohmygame_project_dir") or resolved_omg_dir or proj)
                out["design_ui_path"] = str(existing_meta.get("design_ui_path") or target_design_ui)
                out["design_status"] = str(existing_meta.get("design_status") or "in_progress")
                out["approval_status"] = str(existing_meta.get("approval_status") or "pending")
                out["metadata"] = existing_meta
            elif target_design_ui:
                out["design_ui_path"] = str(target_design_ui)
            if target_design:
                out["design_path"] = str(target_design)
            if target_plan:
                out["plan_path"] = str(target_plan)
            return out
        parents = [parent_task_id] if parent_task_id else []
        task_id = _hermes.create_card(
            conn,
            title=title,
            body=body,
            assignee=None,
            parents=parents,
            created_by="user",
            initial_status="blocked",
            block_kind="needs_input",
            block_reason=block_reason,
            board=resolved_board,
        )
    if card_meta:
        _sync_project_metadata(proj, card_meta)
    out = {
        "ok": True,
        "task_id": task_id,
        "board": resolved_board,
        "board_created": board_created,
        "reused": False,
        "stage": stage_norm,
        "project_dir": str(proj),
        "idea_path": str(target_idea),
        "inbox_path": str(inbox_path),
        "inbox_files": inbox_files,
        "title": title,
    }
    if stage_norm == "ohmygame-design":
        out["ohmygame_project_dir"] = str(card_meta.get("ohmygame_project_dir") or resolved_omg_dir or proj)
        out["design_ui_path"] = str(target_design_ui)
        out["design_status"] = str(card_meta.get("design_status") or "in_progress")
        out["approval_status"] = str(card_meta.get("approval_status") or "pending")
        out["metadata"] = card_meta
    elif target_design_ui:
        out["design_ui_path"] = str(target_design_ui)
    if target_design:
        out["design_path"] = str(target_design)
    if target_plan:
        out["plan_path"] = str(target_plan)
    return out


def handle_brainstorm_card(args: dict[str, Any] | None, **_: Any) -> str:
    args = args or {}
    action = str(args.get("action") or "").strip().lower()
    board = args.get("board") or None
    try:
        if action == "start":
            proj_hint = args.get("project_dir")
            extra_meta = _collect_metadata_updates(args, project_dir=proj_hint)
            res = start_brainstorm_card(
                topic=str(args.get("topic") or ""),
                stage=str(args.get("stage") or ""),
                project_dir=proj_hint,
                idea_path=args.get("idea_path"),
                design_ui_path=args.get("design_ui_path"),
                spec_path=args.get("spec_path"),
                plan_path=args.get("plan_path"),
                attachments=args.get("attachments"),
                summary=str(args.get("summary") or ""),
                parent_task_id=args.get("parent_task_id"),
                board=board,
                project_classification=args.get("project_classification"),
                ohmygame_project_dir=args.get("ohmygame_project_dir"),
                extra_meta=extra_meta,
            )
            return json.dumps(res)

        if action not in {"update", "complete", "skip"}:
            return json.dumps({"ok": False, "error": f"Unknown action: {action!r}"})

        task_id = str(args.get("task_id") or "").strip()
        if not task_id:
            return json.dumps({"ok": False, "error": f"task_id is required for action='{action}'"})

        resolved_board = board
        if resolved_board is None and args.get("project_dir"):
            resolved_board, _ = _hermes.ensure_project_board(args["project_dir"], explicit_board=None)

        with _hermes.connect_board(resolved_board) as conn:
            task = _hermes.get_task(conn, task_id)
            if task is None:
                return json.dumps({"ok": False, "error": f"Stage card {task_id!r} not found"})

            stage = _detect_stage_from_title(task.title)
            existing_body = task.body or ""
            existing_meta = _extract_stage_metadata(existing_body)
            effective_board = resolved_board or str(existing_meta.get("board") or "") or _hermes.current_board() or "default"

            project_match = re.search(r"(?m)^- \*\*Project Root:\*\* `([^`]+)`$", existing_body)
            project_dir = str(
                Path(args["project_dir"]).expanduser().resolve()
                if args.get("project_dir")
                else (
                    existing_meta.get("project_dir")
                    or (project_match.group(1) if project_match else Path.cwd().resolve())
                )
            )
            incoming_meta = _collect_metadata_updates(args, project_dir=project_dir)
            # Never let a Kanban board arg overwrite canvas_board_id or vice-versa; always anchor board to Kanban board.
            merged_meta = _merge_metadata(existing_meta, incoming_meta)
            if stage == "ohmygame-design" or merged_meta:
                merged_meta["board"] = effective_board
                merged_meta["project_dir"] = project_dir
                if stage == "ohmygame-design" and "ohmygame_project_dir" not in merged_meta:
                    merged_meta["ohmygame_project_dir"] = project_dir

            idea_link = (
                _file_link(args["idea_path"])
                if args.get("idea_path")
                else _extract_existing_link(existing_body, "Idea & Q/A Log") or "`IDEA.MD`"
            )
            design_ui_link = (
                _file_link(args["design_ui_path"])
                if args.get("design_ui_path")
                else _extract_existing_link(existing_body, "Graphical Design (UI)")
            )
            spec_link = (
                _file_link(args["spec_path"])
                if args.get("spec_path")
                else _extract_existing_link(existing_body, "Design Spec")
            )
            plan_link = (
                _file_link(args["plan_path"])
                if args.get("plan_path")
                else _extract_existing_link(existing_body, "Implementation Plan")
            )
            extra_links = _merge_links(
                _extract_existing_links(existing_body, "Additional Files"),
                _discover_extra_attachment_links(project_dir),
                _paths_to_extra_links(args.get("attachments"), project_dir),
            )
            handoff_links = _merge_links(
                _discover_handoff_links(project_dir),
                _extract_existing_links(existing_body, "Session Handoffs"),
            )
            summary = str(args.get("summary") or "").strip()

            if action == "update":
                if stage == "ohmygame-design":
                    ds = str(merged_meta.get("design_status") or "in_progress")
                    if ds not in {"in_progress", "awaiting_approval"}:
                        ds = "in_progress"
                    merged_meta["design_status"] = ds
                    merged_meta.setdefault("approval_status", "pending")
                new_body = _render_stage_body(
                    stage=stage,
                    idea_link=idea_link,
                    project_dir=project_dir,
                    design_ui_link=design_ui_link,
                    summary=summary or _extract_existing_summary(existing_body),
                    spec_link=spec_link,
                    plan_link=plan_link,
                    extra_links=extra_links,
                    handoff_links=handoff_links,
                    metadata=merged_meta or None,
                    completed=False,
                )
                _hermes.update_card(conn, task_id, body=new_body)
                if task.status != "blocked":
                    _hermes.block_card(
                        conn,
                        task_id,
                        reason=f"Interactive {stage} in progress in Hermes chat — do NOT dispatch to workers or Calling Mom.",
                        kind="needs_input",
                    )
                if merged_meta:
                    _sync_project_metadata(project_dir, merged_meta)
                out_upd: dict[str, Any] = {
                    "ok": True,
                    "task_id": task_id,
                    "board": effective_board,
                    "stage": stage,
                    "status": "blocked",
                    "metadata": merged_meta,
                }
                if stage == "ohmygame-design":
                    out_upd["design_status"] = merged_meta.get("design_status")
                    out_upd["approval_status"] = merged_meta.get("approval_status")
                if merged_meta.get("project_classification"):
                    out_upd["project_classification"] = merged_meta["project_classification"]
                return json.dumps(out_upd)

            if action == "skip":
                if stage != "ohmygame-design":
                    return json.dumps({
                        "ok": False,
                        "error": f"action='skip' is only supported for stage='ohmygame-design' (got {stage!r}).",
                    })
                prev_status = str(existing_meta.get("design_status") or "").lower()
                if task.status == "done" and prev_status == "approved":
                    return json.dumps({
                        "ok": False,
                        "error": f"Stage card {task_id!r} is already approved and cannot be skipped.",
                    })

                already_skipped = task.status == "done" and prev_status == "skipped"
                skip_reason = (
                    str(args.get("skip_reason") or "").strip()
                    or str(existing_meta.get("skip_reason") or "").strip()
                    or summary
                    or "Skipped by user"
                )
                merged_meta["design_status"] = "skipped"
                merged_meta["approval_status"] = "skipped"
                merged_meta["skip_reason"] = skip_reason
                merged_meta["ohmygame_stage_outcome"] = "skipped"
                merged_meta["ohmygame_card_id"] = task_id

                if not already_skipped:
                    new_body = _render_stage_body(
                        stage="ohmygame-design",
                        idea_link=idea_link,
                        project_dir=project_dir,
                        design_ui_link=design_ui_link,
                        summary=summary or _extract_existing_summary(existing_body) or f"OhMyGame Design skipped: {skip_reason}",
                        spec_link=spec_link,
                        plan_link=plan_link,
                        extra_links=extra_links,
                        handoff_links=handoff_links,
                        metadata=merged_meta,
                        completed=True,
                        skipped=True,
                    )
                    _hermes.update_card(conn, task_id, body=new_body)
                    comment = f"OhMyGame Design skipped. {skip_reason}"
                    _hermes.add_comment(conn, task_id, author="superpowers", body=comment)
                    _hermes.complete_card(conn, task_id, summary=comment)
                    _sync_project_metadata(project_dir, merged_meta)

                result: dict[str, Any] = {
                    "ok": True,
                    "task_id": task_id,
                    "board": effective_board,
                    "stage": "ohmygame-design",
                    "status": "done",
                    "design_status": "skipped",
                    "approval_status": "skipped",
                    "skip_reason": skip_reason,
                    "idempotent": already_skipped,
                    "metadata": merged_meta,
                }
                want_next = args.get("next_stage")
                if want_next is not False:
                    handoff_inputs = {
                        "idea_path": merged_meta.get("idea_path") or str((attachments_dir(project_dir) / "IDEA.MD").resolve()),
                        "design_ui_path": merged_meta.get("design_ui_path"),
                        "ohmygame_stage_outcome": "skipped",
                        "ohmygame_card_id": task_id,
                        "ohmygame_project_dir": merged_meta.get("ohmygame_project_dir") or project_dir,
                        "skip_reason": skip_reason,
                        "project_classification": merged_meta.get("project_classification"),
                        "old_project_dir": merged_meta.get("old_project_dir"),
                        "migration_mode": merged_meta.get("migration_mode"),
                        "old_project_retired": merged_meta.get("old_project_retired"),
                    }
                    plan_card_id, plan_card_info = _spawn_or_reuse_planning_card(
                        conn,
                        topic=_extract_topic_from_title(task.title),
                        project_dir=project_dir,
                        resolved_board=resolved_board,
                        parent_task_id=task_id,
                        idea_link=idea_link,
                        spec_path=args.get("spec_path"),
                        plan_path=args.get("plan_path"),
                        spec_link=spec_link,
                        plan_link=plan_link,
                        extra_links=extra_links,
                        handoff_links=handoff_links,
                        handoff_inputs=handoff_inputs,
                    )
                    result["next_stage"] = "planning"
                    result["planning_task_id"] = plan_card_id
                    result["next_stage_card"] = plan_card_info
                return json.dumps(result)

            if action == "complete":
                label = _stage_label(stage)

                # --- Stage: brainstorming (supports designed / non-designed / unknown classification) ---
                if stage == "brainstorming":
                    stored_proj = state.get_project_metadata(project_dir)
                    classification = (
                        _normalize_classification(args.get("project_classification"))
                        or _normalize_classification(existing_meta.get("project_classification"))
                        or _normalize_classification(stored_proj.get("project_classification"))
                    )
                    if classification == "unknown":
                        merged_meta["project_classification"] = "unknown"
                        new_body = _render_stage_body(
                            stage="brainstorming",
                            idea_link=idea_link,
                            project_dir=project_dir,
                            design_ui_link=design_ui_link,
                            summary=summary or _extract_existing_summary(existing_body),
                            spec_link=spec_link,
                            plan_link=plan_link,
                            extra_links=extra_links,
                            handoff_links=handoff_links,
                            metadata=merged_meta,
                            completed=False,
                        )
                        _hermes.update_card(conn, task_id, body=new_body)
                        if task.status != "blocked":
                            _hermes.block_card(
                                conn,
                                task_id,
                                reason="Awaiting human confirmation of project_classification ('designed' or 'non-designed').",
                                kind="needs_input",
                            )
                        _sync_project_metadata(project_dir, merged_meta)
                        return json.dumps({
                            "ok": True,
                            "task_id": task_id,
                            "board": effective_board,
                            "stage": "brainstorming",
                            "status": "blocked",
                            "project_classification": "unknown",
                            "requires_human_confirmation": True,
                            "next_stage": None,
                            "message": (
                                "Project classification is 'unknown'. Confirm whether this project is 'designed' "
                                "(enters ohmygame-design) or 'non-designed' (goes directly to planning), then re-run complete."
                            ),
                        })

                    if classification is not None:
                        merged_meta["project_classification"] = classification
                        if classification == "non-designed":
                            merged_meta["ohmygame_stage_outcome"] = "not_applicable"

                    already_done = task.status == "done"
                    if not already_done:
                        new_body = _render_stage_body(
                            stage="brainstorming",
                            idea_link=idea_link,
                            project_dir=project_dir,
                            design_ui_link=design_ui_link,
                            summary=summary or _extract_existing_summary(existing_body) or f"{label} finished and approved.",
                            spec_link=spec_link,
                            plan_link=plan_link,
                            extra_links=extra_links,
                            handoff_links=handoff_links,
                            metadata=merged_meta or None,
                            completed=True,
                        )
                        _hermes.update_card(conn, task_id, body=new_body)
                        comment = f"{label} complete. {summary}" if summary else f"{label} complete."
                        _hermes.add_comment(conn, task_id, author="superpowers", body=comment)
                        _hermes.complete_card(conn, task_id, summary=comment)
                        if merged_meta:
                            _sync_project_metadata(project_dir, merged_meta)

                    result = {
                        "ok": True,
                        "task_id": task_id,
                        "board": effective_board,
                        "stage": "brainstorming",
                        "status": "done",
                        "idempotent": already_done,
                    }
                    if classification is not None:
                        result["project_classification"] = classification

                    want_next = args.get("next_stage")
                    should_spawn_next = want_next is True or (want_next is None and not args.get("plan_path"))
                    if should_spawn_next:
                        topic = _extract_topic_from_title(task.title)
                        if classification == "designed":
                            omg_card_id, omg_card_info = _spawn_or_reuse_ohmygame_card(
                                conn,
                                topic=topic,
                                project_dir=project_dir,
                                resolved_board=resolved_board,
                                parent_task_id=task_id,
                                idea_link=idea_link,
                                extra_links=extra_links,
                                handoff_links=handoff_links,
                                design_ui_path=args.get("design_ui_path"),
                                ohmygame_project_dir=args.get("ohmygame_project_dir"),
                            )
                            result["next_stage"] = "ohmygame-design"
                            result["ohmygame_task_id"] = omg_card_id
                            result["next_stage_card"] = omg_card_info
                        else:
                            plan_card_id, plan_card_info = _spawn_or_reuse_planning_card(
                                conn,
                                topic=topic,
                                project_dir=project_dir,
                                resolved_board=resolved_board,
                                parent_task_id=task_id,
                                idea_link=idea_link,
                                spec_path=args.get("spec_path"),
                                plan_path=args.get("plan_path"),
                                spec_link=spec_link,
                                plan_link=plan_link,
                                extra_links=extra_links,
                                handoff_links=handoff_links,
                                handoff_inputs={
                                    "project_classification": classification or "non-designed",
                                    "ohmygame_stage_outcome": "not_applicable",
                                },
                            )
                            result["next_stage"] = "planning"
                            result["planning_task_id"] = plan_card_id
                            result["next_stage_card"] = plan_card_info
                    return json.dumps(result)

                # --- Stage: ohmygame-design ---
                if stage == "ohmygame-design":
                    prev_status = str(existing_meta.get("design_status") or "").lower()
                    if task.status == "done" and prev_status == "skipped":
                        return json.dumps({
                            "ok": False,
                            "error": f"Stage card {task_id!r} was already skipped and cannot be completed as approved.",
                        })
                    already_approved = task.status == "done" and prev_status == "approved"
                    merged_meta["design_status"] = "approved"
                    merged_meta["approval_status"] = "approved"
                    merged_meta["ohmygame_stage_outcome"] = "approved"
                    merged_meta["ohmygame_card_id"] = task_id
                    if "design_ui_path" not in merged_meta:
                        merged_meta["design_ui_path"] = str((attachments_dir(project_dir) / "DESIGN_UI.MD").resolve())
                    if not design_ui_link:
                        design_ui_link = _file_link(merged_meta["design_ui_path"])

                    if not already_approved:
                        new_body = _render_stage_body(
                            stage="ohmygame-design",
                            idea_link=idea_link,
                            project_dir=project_dir,
                            design_ui_link=design_ui_link,
                            summary=summary or _extract_existing_summary(existing_body) or f"{label} finished and approved.",
                            spec_link=spec_link,
                            plan_link=plan_link,
                            extra_links=extra_links,
                            handoff_links=handoff_links,
                            metadata=merged_meta,
                            completed=True,
                        )
                        _hermes.update_card(conn, task_id, body=new_body)
                        comment = f"{label} complete. {summary}" if summary else f"{label} complete."
                        _hermes.add_comment(conn, task_id, author="superpowers", body=comment)
                        _hermes.complete_card(conn, task_id, summary=comment)
                        _sync_project_metadata(project_dir, merged_meta)

                    result = {
                        "ok": True,
                        "task_id": task_id,
                        "board": effective_board,
                        "stage": "ohmygame-design",
                        "status": "done",
                        "design_status": "approved",
                        "approval_status": "approved",
                        "idempotent": already_approved,
                        "metadata": merged_meta,
                    }
                    want_next = args.get("next_stage")
                    if want_next is not False:
                        handoff_inputs = {
                            "idea_path": merged_meta.get("idea_path") or str((attachments_dir(project_dir) / "IDEA.MD").resolve()),
                            "design_ui_path": merged_meta.get("design_ui_path"),
                            "ohmygame_stage_outcome": "approved",
                            "ohmygame_card_id": task_id,
                            "ohmygame_project_dir": merged_meta.get("ohmygame_project_dir") or project_dir,
                            "project_classification": merged_meta.get("project_classification") or "designed",
                            "old_project_dir": merged_meta.get("old_project_dir"),
                            "migration_mode": merged_meta.get("migration_mode"),
                            "old_project_retired": merged_meta.get("old_project_retired"),
                        }
                        plan_card_id, plan_card_info = _spawn_or_reuse_planning_card(
                            conn,
                            topic=_extract_topic_from_title(task.title),
                            project_dir=project_dir,
                            resolved_board=resolved_board,
                            parent_task_id=task_id,
                            idea_link=idea_link,
                            spec_path=args.get("spec_path"),
                            plan_path=args.get("plan_path"),
                            spec_link=spec_link,
                            plan_link=plan_link,
                            extra_links=extra_links,
                            handoff_links=handoff_links,
                            handoff_inputs=handoff_inputs,
                        )
                        result["next_stage"] = "planning"
                        result["planning_task_id"] = plan_card_id
                        result["next_stage_card"] = plan_card_info
                    return json.dumps(result)

                # --- Stage: planning ---
                already_done = task.status == "done"
                if not already_done:
                    new_body = _render_stage_body(
                        stage="planning",
                        idea_link=idea_link,
                        project_dir=project_dir,
                        design_ui_link=design_ui_link,
                        summary=summary or _extract_existing_summary(existing_body) or f"{label} finished and approved.",
                        spec_link=spec_link,
                        plan_link=plan_link,
                        extra_links=extra_links,
                        handoff_links=handoff_links,
                        metadata=merged_meta or None,
                        completed=True,
                    )
                    _hermes.update_card(conn, task_id, body=new_body)
                    comment = f"{label} complete. {summary}" if summary else f"{label} complete."
                    _hermes.add_comment(conn, task_id, author="superpowers", body=comment)
                    _hermes.complete_card(conn, task_id, summary=comment)
                return json.dumps({
                    "ok": True,
                    "task_id": task_id,
                    "board": effective_board,
                    "stage": "planning",
                    "status": "done",
                    "idempotent": already_done,
                })

        return json.dumps({"ok": False, "error": f"Unknown action: {action!r}"})
    except Exception as exc:
        return json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"})


def attach_handoff_to_card(
    *,
    project_dir: str | Path,
    handoff_path: str | Path,
    board: str | None = None,
    active_card_id: str = "",
    key_files: list[str] | tuple[str, ...] | None = None,
    summary: str = "",
    metadata: dict[str, Any] | None = None,
) -> str | None:
    """Attach a saved ``HANDOFF-*.md`` link (and any extra stage files/metadata) onto the active milestone card."""
    if not _hermes.has_kanban_db():
        return None
    proj = Path(project_dir).expanduser().resolve()
    resolved_board = (board or "").strip() or None
    if resolved_board is None:
        try:
            resolved_board, _ = _hermes.ensure_project_board(proj, explicit_board=None)
        except Exception:
            resolved_board = None
    try:
        with _hermes.connect_board(resolved_board) as conn:
            task = _hermes.get_task(conn, active_card_id) if active_card_id else None
            if task is None:
                task = (
                    _find_active_stage_card(conn, "planning")
                    or _find_active_stage_card(conn, "ohmygame-design")
                    or _find_active_stage_card(conn, "brainstorming")
                )
            if task is None:
                return None

            stage = _detect_stage_from_title(task.title)
            existing_body = task.body or ""
            existing_meta = _extract_stage_metadata(existing_body)
            incoming_meta = _collect_metadata_updates(dict(metadata or {}), project_dir=proj) if metadata else {}
            merged_meta = _merge_metadata(existing_meta, incoming_meta)
            if stage == "ohmygame-design" or merged_meta:
                effective_board = resolved_board or str(merged_meta.get("board") or "") or _hermes.current_board() or "default"
                merged_meta["board"] = effective_board
                merged_meta["project_dir"] = str(proj)

            idea_link = _extract_existing_link(existing_body, "Idea & Q/A Log") or _file_link(
                str(attachments_dir(proj) / "IDEA.MD")
            )
            design_ui_link = _extract_existing_link(existing_body, "Graphical Design (UI)")
            if not design_ui_link and merged_meta.get("design_ui_path"):
                design_ui_link = _file_link(str(merged_meta["design_ui_path"]))
            spec_link = _extract_existing_link(existing_body, "Design Spec")
            plan_link = _extract_existing_link(existing_body, "Implementation Plan")
            extra_links = _merge_links(
                _extract_existing_links(existing_body, "Additional Files"),
                _discover_extra_attachment_links(proj),
                _paths_to_extra_links(list(key_files or ()), proj, skip_inbox=True),
            )
            handoff_link = _file_link(str(handoff_path))
            handoff_links = _merge_links(
                [handoff_link],
                _discover_handoff_links(proj),
                _extract_existing_links(existing_body, "Session Handoffs"),
            )
            existing_summary = _extract_existing_summary(existing_body)
            new_body = _render_stage_body(
                stage=stage,
                idea_link=idea_link,
                project_dir=str(proj),
                design_ui_link=design_ui_link,
                summary=existing_summary or summary,
                spec_link=spec_link,
                plan_link=plan_link,
                extra_links=extra_links,
                handoff_links=handoff_links,
                metadata=merged_meta or None,
                completed=(task.status == "done"),
                skipped=(str(merged_meta.get("design_status") or "").lower() == "skipped"),
            )
            _hermes.update_card(conn, task.id, body=new_body)
            if merged_meta:
                _sync_project_metadata(proj, merged_meta)
            note = f"Session refreshed — handoff saved to {handoff_link}"
            if summary:
                note += f" ({summary})"
            _hermes.add_comment(conn, task.id, author="superpowers", body=note)
            return str(task.id)
    except Exception:
        return None


def _check_verify_command(cmd: str, allowlist: list[str]) -> str | None:
    if not cmd or not cmd.strip():
        return None
    try:
        argv = shlex.split(cmd)
    except ValueError:
        return f"verify command could not be parsed with shlex: {cmd!r}"
    if not argv:
        return None
    binary = os.path.basename(argv[0])
    if allowlist and binary not in allowlist:
        return (
            f"verify binary {binary!r} is not in calling_mom.verify.allow ({', '.join(allowlist)}); "
            "calling-mom will skip verify: unless allowlisted."
        )
    return None


def _validate_dag_nodes(tasks: list[dict[str, Any]], shared_worktree: str, workspace_mode: str) -> tuple[list[dict[str, Any]], str | None]:
    """Validate task list and resolve extensible workspace keys.

    Isolated parallel worktrees are explicitly deferred in v1 until a dedicated
    branch-integration stage exists before Final Whole-Branch Review.
    """
    if workspace_mode != "shared":
        return [], (
            "Isolated parallel worktrees are deferred in v1 until a branch-integration card "
            "stage is implemented before Final Whole-Branch Review; use workspace_mode='shared'."
        )
    if not isinstance(tasks, list) or not tasks:
        return [], "tasks must be a non-empty list"

    seen_keys: set[str] = set()
    nodes: list[dict[str, Any]] = []
    norm_shared = f"dir:{shared_worktree}"

    for idx, raw in enumerate(tasks, 1):
        if not isinstance(raw, dict):
            return [], f"task #{idx} must be an object"
        key = str(raw.get("key") or "").strip()
        title = str(raw.get("title") or "").strip()
        brief = str(raw.get("brief") or "").strip()
        if not key or not title or not brief:
            return [], f"task #{idx} requires non-empty key, title, and brief"
        if key in seen_keys:
            return [], f"duplicate task key: {key!r}"

        explicit_ws = str(raw.get("workspace") or "").strip()
        if explicit_ws and explicit_ws != norm_shared:
            return [], (
                f"task {key!r} requested workspace {explicit_ws!r}: isolated parallel worktrees "
                "are deferred in v1 until branch integration before Final Review is implemented."
            )

        deps = list(raw.get("depends_on") or [])
        for dep in deps:
            if dep not in seen_keys:
                return [], f"task {key!r} depends_on {dep!r}, which is unknown or not an earlier task (no cycles allowed)"

        seen_keys.add(key)
        nodes.append(
            {
                "key": key,
                "title": title,
                "brief": brief,
                "verify_command": str(raw.get("verify_command") or "").strip(),
                "depends_on": deps,
                "workspace_key": norm_shared,
                "critical": bool(raw.get("critical", False)),
                "design_ui_path": str(raw.get("design_ui_path") or "").strip(),
                "include_design_ui": raw.get("include_design_ui"),
            }
        )
    return nodes, None


def handle_publish_plan(args: dict[str, Any] | None, **_: Any) -> str:
    args = args or {}
    board = args.get("board") or None
    try:
        plan_title = str(args.get("plan_title") or "").strip()
        plan_path = str(args.get("plan_path") or "").strip()
        spec_path = str(args.get("spec_path") or "").strip()
        idea_path = str(args.get("idea_path") or "").strip()
        design_ui_path = str(args.get("design_ui_path") or "").strip()
        worktree_raw = str(args.get("worktree_path") or "").strip()
        assignee = str(args.get("assignee") or "").strip()
        workspace_mode = str(args.get("workspace_mode") or "shared").strip().lower()
        full_test_command = str(args.get("full_test_command") or "").strip()
        brainstorm_task_id = str(args.get("brainstorm_task_id") or "").strip()
        planning_task_id = str(args.get("planning_task_id") or "").strip()
        allow_missing_reviewer = bool(args.get("allow_missing_reviewer", False))

        if not plan_title or not plan_path or not spec_path or not worktree_raw or not assignee:
            return json.dumps({"ok": False, "error": "plan_title, plan_path, spec_path, worktree_path, and assignee are required"})

        worktree = Path(worktree_raw).expanduser().resolve()
        if not worktree.is_dir() or not (worktree / ".git").exists():
            return json.dumps({"ok": False, "error": f"worktree_path must be an existing git worktree containing .git: {worktree}"})

        routes = config.read_calling_mom_routes()
        reviewer = routes["reviewer_profile"]
        if not reviewer:
            return json.dumps({"ok": False, "error": "Independent review requires calling_mom.review.reviewer to be configured."})
        if assignee == reviewer:
            return json.dumps({
                "ok": False,
                "error": f"assignee ({assignee!r}) cannot equal reviewer profile ({reviewer!r}); independent review is required.",
            })
        if not allow_missing_reviewer and not _hermes.profile_exists(reviewer):
            return json.dumps({
                "ok": False,
                "error": f"Reviewer profile {reviewer!r} is not installed. Create it (`hermes profile create {reviewer}`) before publishing.",
            })

        nodes, err = _validate_dag_nodes(args.get("tasks") or [], str(worktree), workspace_mode)
        if err:
            return json.dumps({"ok": False, "error": err})

        plan_slug = _slugify(str(args.get("plan_slug") or plan_title))
        review_marker = routes["review_marker"] or "[review]"
        crit_marker = routes["crit_marker"] or "[crit]"
        human_marker = routes["human_marker"] or "[human]"
        local_marker = routes["local_only_marker"] or "[local-only]"
        allowlist = routes["verify_allow"]
        warnings: list[str] = []

        if allow_missing_reviewer and not _hermes.profile_exists(reviewer):
            warnings.append(f"Reviewer profile {reviewer!r} not found (published with allow_missing_reviewer=True).")

        spec_link = _file_link(spec_path)
        plan_link = _file_link(plan_path)
        idea_link = _file_link(idea_path) if idea_path else ""
        design_ui_resolved = str(Path(design_ui_path).expanduser().resolve()) if design_ui_path else ""
        design_ui_link = _file_link(design_ui_resolved) if design_ui_resolved else ""
        total = len(nodes)

        key_to_id: dict[str, str] = {}
        last_by_workspace: dict[str, str] = {}
        has_downstream: set[str] = set()
        task_ids: list[str] = []

        with _hermes.connect_board(board) as conn:
            if board and str(board).strip().lower() != "default":
                _hermes.register_board_in_calling_mom(str(board).strip())
            for idx, node in enumerate(nodes, 1):
                parent_set: list[str] = []
                for dep_key in node["depends_on"]:
                    pid = key_to_id[dep_key]
                    if pid not in parent_set:
                        parent_set.append(pid)
                # Shared-worktree strict sequential invariant
                ws_key = node["workspace_key"]
                if ws_key.startswith("dir:") and ws_key in last_by_workspace:
                    prev_id = last_by_workspace[ws_key]
                    if prev_id not in parent_set:
                        parent_set.append(prev_id)

                for pid in parent_set:
                    has_downstream.add(pid)

                warn = _check_verify_command(node["verify_command"], allowlist)
                if warn:
                    warnings.append(f"Task {idx}/{total} ({node['key']}): {warn}")

                markers = f"{crit_marker} {review_marker}" if node["critical"] else review_marker
                card_title = f"[plan:{plan_slug}] [Task {idx}/{total}] {node['title']} {markers}"
                body_lines = [
                    f"# Task {idx}/{total}: {node['title']}",
                    markers,
                    "",
                    f"- **Plan:** {plan_link}",
                    f"- **Spec (Binding Authority):** {spec_link}",
                    f"- **Shared Worktree:** `{worktree}`",
                ]
                if idea_link:
                    body_lines.append(f"- **Brainstorming Log:** {idea_link}")
                task_ui_link = (
                    _file_link(node["design_ui_path"])
                    if node.get("design_ui_path")
                    else (design_ui_link if design_ui_link and node.get("include_design_ui") is not False else "")
                )
                if task_ui_link:
                    body_lines.append(f"- **Graphical Design (UI):** {task_ui_link}")
                if node["depends_on"]:
                    body_lines.append(f"- **Logical Dependencies:** {', '.join(node['depends_on'])}")
                body_lines.extend([
                    "",
                    "## Requirements & Steps",
                    node["brief"],
                ])
                if node["verify_command"]:
                    body_lines.extend(["", f"verify: {node['verify_command']}"])

                tid = _hermes.create_card(
                    conn,
                    title=card_title,
                    body="\n".join(body_lines) + "\n",
                    assignee=assignee,
                    workspace=ws_key,
                    parents=parent_set,
                    created_by="user",
                    initial_status="running",
                    board=board,
                )
                key_to_id[node["key"]] = tid
                last_by_workspace[ws_key] = tid
                task_ids.append(tid)

            leaf_ids = [tid for tid in task_ids if tid not in has_downstream]
            if full_test_command:
                warn = _check_verify_command(full_test_command, allowlist)
                if warn:
                    warnings.append(f"Final Review: {warn}")

            final_title = f"[plan:{plan_slug}] [Final Review] Whole-branch spec & quality review {crit_marker}"
            final_lines = [
                f"# Final Whole-Branch Review — {plan_title}",
                f"{crit_marker}",
                "",
                f"- **Plan:** {plan_link}",
                f"- **Spec (Binding Authority):** {spec_link}",
                *(
                    [f"- **Graphical Design (UI):** {design_ui_link}"]
                    if design_ui_link
                    else []
                ),
                f"- **Shared Worktree:** `{worktree}`",
                "",
                "## Whole-Branch Verification Steps (Audit-Only Gate)",
                "1. Run the complete test suite across the shared worktree and confirm 0 failures.",
                "2. Inspect `git log` and `git diff` across all plan commits against the Design Spec and Implementation Plan.",
                "3. When all gates pass, call `kanban_complete` with the full-suite test output and whole-branch summary (this audit-only card stays on the worker profile and never switches to `reviewer`).",
                "4. If blockers remain, update the card text/comment in plain words explaining why it is blocked and the proposed solution(s) (omit any 'do nothing / leave blocked' option since that is the default), then call `kanban_block(kind='needs_input')`. A blocked `[Final Review]` card stays permanently blocked as audit evidence.",
                "5. Do NOT merge, push, open a PR, or delete the worktree — the human decides in the next card.",
            ]
            if full_test_command:
                final_lines.extend(["", f"verify: {full_test_command}"])

            final_review_id = _hermes.create_card(
                conn,
                title=final_title,
                body="\n".join(final_lines) + "\n",
                assignee=assignee,
                workspace=f"dir:{worktree}",
                parents=leaf_ids,
                created_by="user",
                initial_status="running",
                board=board,
            )

            decision_title = (
                f"[plan:{plan_slug}] [Decision] {human_marker} {local_marker} "
                "Implementation & Review Complete — Choose Branch Action"
            )
            decision_body = "\n".join([
                "**HUMAN DECISION REQUIRED — DO NOT PROCESS WITH WORKERS OR CALLING MOM**",
                f"Markers: `{human_marker}` `{local_marker}`",
                "",
                f"All tasks and the independent Final Whole-Branch Review for **{plan_title}** are wired ahead of this card.",
                f"- **Plan:** {plan_link}",
                f"- **Spec:** {spec_link}",
                *(
                    [f"- **Graphical Design (UI):** {design_ui_link}"]
                    if design_ui_link
                    else []
                ),
                f"- **Shared Worktree:** `{worktree}`",
                "",
                "When Final Whole-Branch Review reaches `done`, return to Hermes chat and choose one option (`superpowers:finishing-a-development-branch`):",
                "1. **Merge back to base branch locally**",
                "2. **Push and create a Pull Request**",
                "3. **Keep the branch as-is**",
                "4. **Discard this work**",
                "",
                "_No automatic merging, pushing, PR creation, or branch cleanup will happen without your explicit approval._",
            ]) + "\n"

            decision_id = _hermes.create_card(
                conn,
                title=decision_title,
                body=decision_body,
                assignee=None,
                workspace=f"dir:{worktree}",
                parents=[final_review_id],
                created_by="user",
                initial_status="blocked",
                block_kind="needs_input",
                block_reason="Awaiting Final Whole-Branch Review completion and human branch-finishing decision.",
                board=board,
            )

            if brainstorm_task_id:
                bs = _hermes.get_task(conn, brainstorm_task_id)
                if bs is not None and bs.status != "done":
                    _hermes.add_comment(
                        conn,
                        brainstorm_task_id,
                        author="superpowers",
                        body=f"Published plan `[plan:{plan_slug}]` ({len(task_ids)} tasks, final review `{final_review_id}`, decision `{decision_id}`).",
                    )
                    _hermes.complete_card(conn, brainstorm_task_id, summary=f"Published plan {plan_slug}.")

            # Auto-complete the active [planning] milestone card with plan + spec links
            target_planning = (
                _hermes.get_task(conn, planning_task_id)
                if planning_task_id
                else _find_active_stage_card(conn, "planning")
            )
            if target_planning is not None and target_planning.status != "done":
                existing_p_body = target_planning.body or ""
                existing_p_meta = _extract_stage_metadata(existing_p_body)
                p_idea_link = idea_link or _extract_existing_link(existing_p_body, "Idea & Q/A Log") or "`IDEA.MD`"
                p_design_ui_link = design_ui_link or _extract_existing_link(existing_p_body, "Graphical Design (UI)")
                p_proj_match = re.search(r"(?m)^- \*\*Project Root:\*\* `([^`]+)`$", existing_p_body)
                p_proj = p_proj_match.group(1) if p_proj_match else str(worktree)
                p_extra_links = _merge_links(
                    _extract_existing_links(existing_p_body, "Additional Files"),
                    _discover_extra_attachment_links(p_proj),
                )
                p_handoff_links = _merge_links(
                    _discover_handoff_links(p_proj),
                    _extract_existing_links(existing_p_body, "Session Handoffs"),
                )
                updated_p_body = _render_stage_body(
                    stage="planning",
                    idea_link=p_idea_link,
                    project_dir=p_proj,
                    design_ui_link=p_design_ui_link,
                    summary=f"Implementation plan approved and published as `[plan:{plan_slug}]`.",
                    spec_link=spec_link,
                    plan_link=plan_link,
                    extra_links=p_extra_links,
                    handoff_links=p_handoff_links,
                    metadata=existing_p_meta or None,
                    completed=True,
                )
                _hermes.update_card(conn, target_planning.id, body=updated_p_body)
                _hermes.add_comment(
                    conn,
                    target_planning.id,
                    author="superpowers",
                    body=f"Published plan `[plan:{plan_slug}]` ({len(task_ids)} tasks, final review `{final_review_id}`, decision `{decision_id}`).",
                )
                _hermes.complete_card(conn, target_planning.id, summary=f"Published plan {plan_slug}.")

            log_res = activity.record_event(
                conn,
                task_id=task_ids[0] if task_ids else None,
                event="plan_published",
                actor="superpowers",
                model=activity.default_profile_model() or "(chat)",
                summary=f"Published plan '{plan_title}' ({len(task_ids)} tasks, final review {final_review_id})",
                board=board,
                project_dir=activity.resolve_project_dir(conn, explicit_project_dir=worktree),
            )

        pub_out: dict[str, Any] = {
            "ok": True,
            "plan_slug": plan_slug,
            "worktree_path": str(worktree),
            "task_ids": task_ids,
            "final_review_id": final_review_id,
            "decision_id": decision_id,
            "execution_log_card_id": log_res.get("log_card_id"),
            "execution_log_path": log_res.get("log_path"),
            "warnings": warnings,
        }
        if design_ui_resolved:
            pub_out["design_ui_path"] = design_ui_resolved
        return json.dumps(pub_out)
    except Exception as exc:
        return json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"})


def handle_plan_status(args: dict[str, Any] | None, **_: Any) -> str:
    args = args or {}
    plan_slug = _slugify(str(args.get("plan_slug") or ""))
    board = args.get("board") or None
    if not str(args.get("plan_slug") or "").strip():
        return json.dumps({"ok": False, "error": "plan_slug is required"})
    tag = f"[plan:{plan_slug}]"
    try:
        with _hermes.connect_board(board) as conn:
            if board and str(board).strip().lower() != "default":
                _hermes.register_board_in_calling_mom(str(board).strip())
            tasks = [t for t in _hermes.list_tasks(conn) if tag in (t.title or "")]
            cards = []
            final_done = False
            decision_card_id = None
            for t in tasks:
                events = _hermes.list_events(conn, t.id)
                rejections = sum(1 for e in events if e.kind == "changes_requested")
                if "[Final Review]" in (t.title or "") and t.status == "done":
                    final_done = True
                if "[Decision]" in (t.title or ""):
                    decision_card_id = t.id
                cards.append({
                    "id": t.id,
                    "title": t.title,
                    "status": t.status,
                    "assignee": t.assignee,
                    "model_override": t.model_override,
                    "provider_override": t.provider_override,
                    "total_review_rejections": rejections,
                })
        return json.dumps({
            "ok": True,
            "plan_slug": plan_slug,
            "cards": cards,
            "decision_card_id": decision_card_id,
            "ready_for_decision": final_done,
        })
    except Exception as exc:
        return json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"})
