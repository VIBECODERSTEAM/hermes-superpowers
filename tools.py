"""Deterministic Hermes plugin tools for Superpowers Kanban lifecycle management."""

from __future__ import annotations

import json
import os
import re
import shlex
from pathlib import Path
from typing import Any

try:
    from . import _hermes, activity, config
except ImportError:
    import _hermes
    import activity
    import config

_SLUG_RE = re.compile(r"[^a-z0-9]+")

ATTACHMENTS_REL_DIR = Path(".superpowers") / "attachments"
HANDOFFS_REL_DIR = Path(".superpowers") / "handoffs"
INBOX_REL_DIR = Path(".superpowers") / "inbox"


def attachments_dir(project_dir: Path | str) -> Path:
    """Hardcoded project directory for Kanban card attachment files (IDEA.MD, DESIGN.MD, PLAN.MD)."""
    return (Path(project_dir).expanduser().resolve() / ATTACHMENTS_REL_DIR).resolve()


def handoffs_dir(project_dir: Path | str) -> Path:
    """Hardcoded project directory for timestamped session handoff snapshots."""
    return (Path(project_dir).expanduser().resolve() / HANDOFFS_REL_DIR).resolve()


def inbox_dir(project_dir: Path | str) -> Path:
    """Hardcoded project inbox directory for initial specs, attachments, or starter .zip archives."""
    return (Path(project_dir).expanduser().resolve() / INBOX_REL_DIR).resolve()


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
            "enum": ["start", "update", "complete"],
            "description": "Lifecycle action for a protected interactive stage milestone card (brainstorming or planning).",
        },
        "stage": {
            "type": "string",
            "enum": ["brainstorming", "planning"],
            "description": "Interactive chat milestone stage (default: 'brainstorming').",
        },
        "topic": {"type": "string", "description": "Short topic title (required for 'start')."},
        "task_id": {"type": "string", "description": "Existing stage card ID (required for 'update'/'complete')."},
        "parent_task_id": {"type": "string", "description": "Optional parent milestone card ID (e.g. link planning card to brainstorming card)."},
        "next_stage": {
            "type": "boolean",
            "description": "When completing a brainstorming card without plan_path, automatically create the protected [planning] milestone card (default: true).",
        },
        "project_dir": {"type": "string", "description": "Project root directory (defaults to current working directory)."},
        "idea_path": {"type": "string", "description": "Explicit path for IDEA.MD (defaults to <project_dir>/.superpowers/attachments/IDEA.MD)."},
        "summary": {"type": "string", "description": "Current understanding or final summary of stage decisions."},
        "spec_path": {"type": "string", "description": "Path to the Design Spec markdown file (defaults to <project_dir>/.superpowers/attachments/DESIGN.MD for planning)."},
        "plan_path": {"type": "string", "description": "Path to the Implementation Plan markdown file (defaults to <project_dir>/.superpowers/attachments/PLAN.MD for planning)."},
        "attachments": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Optional extra file paths created during this stage (e.g. AUDIT.md, notes, diagrams) to link on the card.",
        },
        "board": {"type": "string", "description": "Optional Kanban board slug (auto-resolves or creates project board if omitted)."},
    },
    "required": ["action"],
}

PUBLISH_PLAN_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "plan_title": {"type": "string", "description": "Human-readable plan title."},
        "plan_slug": {"type": "string", "description": "Optional short slug (derived from plan_title if omitted)."},
        "plan_path": {"type": "string", "description": "Path to the implementation plan markdown file."},
        "spec_path": {"type": "string", "description": "Path to the design spec markdown file."},
        "idea_path": {"type": "string", "description": "Optional path to IDEA.MD brainstorming log."},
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
                    "brief": {"type": "string"},
                    "verify_command": {"type": "string"},
                    "depends_on": {"type": "array", "items": {"type": "string"}},
                    "workspace": {"type": "string"},
                    "critical": {"type": "boolean"},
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


_PRIMARY_STAGE_FILES = frozenset({"IDEA.MD", "DESIGN.MD", "PLAN.MD"})
_MD_LINK_RE = re.compile(r"\[[^\]]+\]\([^)]+\)")


def _extract_existing_link(body: str, label: str) -> str:
    m = re.search(rf"(?m)^- \*\*{re.escape(label)}:\*\* (.+)$", body or "")
    return m.group(1).strip() if m else ""


def _extract_existing_links(body: str, label: str) -> list[str]:
    raw = _extract_existing_link(body, label)
    return _MD_LINK_RE.findall(raw) if raw else []


def _extract_existing_summary(body: str) -> str:
    m = re.search(r"(?ms)^### Task Understanding & Decisions\s*\n([\s\S]*)$", body or "")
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
    spec_link: str = "",
    plan_link: str = "",
    extra_links: list[str] | None = None,
    handoff_links: list[str] | None = None,
    completed: bool = False,
) -> str:
    stage_norm = "planning" if stage == "planning" else "brainstorming"
    if stage_norm == "planning":
        banner = "**SPECIAL PLANNING MILESTONE CARD — DO NOT PROCESS WITH WORKERS OR CALLING MOM**"
        status_line = (
            "Interactive planning completed in Hermes chat. Approved spec and implementation plan are linked below."
            if completed
            else "Interactive planning session running in regular Hermes chat (human milestone only — not processed by workers)."
        )
        default_summary = "_Interactive planning in progress in Hermes chat._"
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
    if spec_link:
        lines.append(f"- **Design Spec:** {spec_link}")
    if plan_link:
        lines.append(f"- **Implementation Plan:** {plan_link}")
    if extra_links:
        lines.append(f"- **Additional Files:** {', '.join(extra_links)}")
    if handoff_links:
        lines.append(f"- **Session Handoffs:** {', '.join(handoff_links)}")
    lines.extend(["", "### Task Understanding & Decisions", summary.strip() or default_summary])
    return "\n".join(lines) + "\n"


def _detect_stage_from_title(title: str | None) -> str:
    return "planning" if "[planning]" in (title or "").lower() else "brainstorming"


def _extract_topic_from_title(title: str | None) -> str:
    cleaned = re.sub(r"\[[^\]]+\]", "", title or "").strip()
    return cleaned or "Superpowers Session"


def _find_active_stage_card(conn: Any, stage: str) -> Any | None:
    tag = f"[{stage.lower()}]"
    for task in _hermes.list_tasks(conn):
        if task.status in {"done", "archived"}:
            continue
        if tag in (task.title or "").lower():
            return task
    return None


def start_brainstorm_card(
    *,
    topic: str,
    stage: str = "brainstorming",
    project_dir: str | None = None,
    idea_path: str | None = None,
    spec_path: str | None = None,
    plan_path: str | None = None,
    attachments: list[str] | None = None,
    summary: str = "",
    parent_task_id: str | None = None,
    board: str | None = None,
) -> dict[str, Any]:
    """Ensure the project Kanban board exists and create (or reuse) a protected chat milestone card."""
    stage_norm = "planning" if str(stage or "").strip().lower() == "planning" else "brainstorming"
    clean_topic = (topic or "").strip() or "New Superpowers Session"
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

    target_design: Path | None = None
    target_plan: Path | None = None
    if stage_norm == "planning":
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
    elif spec_path:
        target_design = Path(spec_path).expanduser().resolve()
    if stage_norm != "planning" and plan_path:
        target_plan = Path(plan_path).expanduser().resolve()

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
        summary=summary,
        spec_link=_file_link(str(target_design)) if target_design else "",
        plan_link=_file_link(str(target_plan)) if target_plan else "",
        extra_links=extra_links,
        handoff_links=handoff_links,
        completed=False,
    )
    block_reason = (
        "Interactive design & planning in progress in Hermes chat — do NOT dispatch to workers or Calling Mom."
        if stage_norm == "planning"
        else "Interactive brainstorming in progress in Hermes chat — do NOT dispatch to workers or Calling Mom."
    )
    with _hermes.connect_board(resolved_board) as conn:
        existing = _find_active_stage_card(conn, stage_norm)
        if existing is not None:
            out: dict[str, Any] = {
                "ok": True,
                "task_id": existing.id,
                "board": resolved_board,
                "board_created": board_created,
                "reused": True,
                "stage": stage_norm,
                "idea_path": str(target_idea),
                "inbox_path": str(inbox_path),
                "inbox_files": inbox_files,
                "title": existing.title,
            }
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
    out = {
        "ok": True,
        "task_id": task_id,
        "board": resolved_board,
        "board_created": board_created,
        "reused": False,
        "stage": stage_norm,
        "idea_path": str(target_idea),
        "inbox_path": str(inbox_path),
        "inbox_files": inbox_files,
        "title": title,
    }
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
            res = start_brainstorm_card(
                topic=str(args.get("topic") or "New Superpowers Session"),
                stage=str(args.get("stage") or "brainstorming"),
                project_dir=args.get("project_dir"),
                idea_path=args.get("idea_path"),
                spec_path=args.get("spec_path"),
                plan_path=args.get("plan_path"),
                attachments=args.get("attachments"),
                summary=str(args.get("summary") or ""),
                parent_task_id=args.get("parent_task_id"),
                board=board,
            )
            return json.dumps(res)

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
            idea_link = (
                _file_link(args["idea_path"])
                if args.get("idea_path")
                else _extract_existing_link(existing_body, "Idea & Q/A Log") or "`IDEA.MD`"
            )
            project_match = re.search(r"(?m)^- \*\*Project Root:\*\* `([^`]+)`$", existing_body)
            project_dir = str(args.get("project_dir") or (project_match.group(1) if project_match else Path.cwd()))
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
                new_body = _render_stage_body(
                    stage=stage,
                    idea_link=idea_link,
                    project_dir=project_dir,
                    summary=summary or _extract_existing_summary(existing_body),
                    spec_link=spec_link,
                    plan_link=plan_link,
                    extra_links=extra_links,
                    handoff_links=handoff_links,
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
                return json.dumps({"ok": True, "task_id": task_id, "stage": stage, "status": "blocked"})

            if action == "complete":
                label = "Planning" if stage == "planning" else "Brainstorming"
                new_body = _render_stage_body(
                    stage=stage,
                    idea_link=idea_link,
                    project_dir=project_dir,
                    summary=summary or _extract_existing_summary(existing_body) or f"{label} finished and approved.",
                    spec_link=spec_link,
                    plan_link=plan_link,
                    extra_links=extra_links,
                    handoff_links=handoff_links,
                    completed=True,
                )
                _hermes.update_card(conn, task_id, body=new_body)
                comment = f"{label} complete. {summary}" if summary else f"{label} complete."
                _hermes.add_comment(conn, task_id, author="superpowers", body=comment)
                _hermes.complete_card(conn, task_id, summary=comment)

                result: dict[str, Any] = {
                    "ok": True,
                    "task_id": task_id,
                    "stage": stage,
                    "status": "done",
                }
                want_next = args.get("next_stage")
                should_spawn_planning = (
                    stage == "brainstorming"
                    and (want_next is True or (want_next is None and not args.get("plan_path")))
                )
                if should_spawn_planning:
                    topic = _extract_topic_from_title(task.title)
                    routes = config.read_calling_mom_routes()
                    human_marker = routes["human_marker"] or "[human]"
                    local_marker = routes["local_only_marker"] or "[local-only]"
                    att_dir = attachments_dir(project_dir)
                    next_design_path = (
                        Path(args["spec_path"]).expanduser().resolve()
                        if args.get("spec_path")
                        else (att_dir / "DESIGN.MD").resolve()
                    )
                    next_plan_path = (
                        Path(args["plan_path"]).expanduser().resolve()
                        if args.get("plan_path")
                        else (att_dir / "PLAN.MD").resolve()
                    )
                    ensure_design_file(next_design_path, topic)
                    ensure_plan_file(next_plan_path, topic)
                    next_spec_link = spec_link or _file_link(str(next_design_path))
                    next_plan_link = plan_link or _file_link(str(next_plan_path))

                    existing_plan = _find_active_stage_card(conn, "planning")
                    if existing_plan is not None:
                        plan_card_id = existing_plan.id
                        plan_title = existing_plan.title
                    else:
                        plan_title = f"[planning] {human_marker} {local_marker} {topic}"
                        plan_body = _render_stage_body(
                            stage="planning",
                            idea_link=idea_link,
                            project_dir=project_dir,
                            summary="Brainstorming approved. Interactive design & planning session in progress in Hermes chat.",
                            spec_link=next_spec_link,
                            plan_link=next_plan_link,
                            extra_links=extra_links,
                            handoff_links=handoff_links,
                            completed=False,
                        )
                        plan_card_id = _hermes.create_card(
                            conn,
                            title=plan_title,
                            body=plan_body,
                            assignee=None,
                            parents=[task_id],
                            created_by="user",
                            initial_status="blocked",
                            block_kind="needs_input",
                            block_reason="Interactive design & planning in progress in Hermes chat — do NOT dispatch to workers or Calling Mom.",
                            board=resolved_board,
                        )
                    result["planning_task_id"] = plan_card_id
                    result["next_stage_card"] = {
                        "task_id": plan_card_id,
                        "stage": "planning",
                        "title": plan_title,
                        "design_path": str(next_design_path),
                        "plan_path": str(next_plan_path),
                    }
                return json.dumps(result)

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
) -> str | None:
    """Attach a saved ``HANDOFF-*.md`` link (and any extra stage files like AUDIT.md) onto the active milestone card."""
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
                task = _find_active_stage_card(conn, "planning") or _find_active_stage_card(conn, "brainstorming")
            if task is None:
                return None

            stage = _detect_stage_from_title(task.title)
            existing_body = task.body or ""
            idea_link = _extract_existing_link(existing_body, "Idea & Q/A Log") or _file_link(
                str(attachments_dir(proj) / "IDEA.MD")
            )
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
                summary=existing_summary or summary,
                spec_link=spec_link,
                plan_link=plan_link,
                extra_links=extra_links,
                handoff_links=handoff_links,
                completed=(task.status == "done"),
            )
            _hermes.update_card(conn, task.id, body=new_body)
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
                if node["depends_on"]:
                    body_lines.append(f"- **Logical Dependencies:** {', '.join(node['depends_on'])}")
                body_lines.extend([
                    "",
                    "## Requirements & Steps",
                    node["brief"],
                    "",
                    "## Execution & Review Contract",
                    "1. Read all card comments first (`kanban_show`) — check for reviewer findings, Mom advice, or Olymp advice.",
                    "2. Recall relevant project conventions from Mnemosyne if available (store only durable architectural lessons, never routine task logs).",
                    "3. Follow strict TDD (`RED -> watch fail -> minimal GREEN -> watch pass`) and commit cleanly to this worktree's branch.",
                    "4. Call `kanban_complete` with commit hashes and test output summary (`calling-mom` will run `verify:` and route to the independent reviewer profile).",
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

            final_title = f"[plan:{plan_slug}] [Final Review] Whole-branch spec & quality review {crit_marker} {review_marker}"
            final_lines = [
                f"# Final Whole-Branch Review — {plan_title}",
                f"{crit_marker} {review_marker}",
                "",
                f"- **Plan:** {plan_link}",
                f"- **Spec (Binding Authority):** {spec_link}",
                f"- **Shared Worktree:** `{worktree}`",
                f"- **Independent Reviewer Profile:** `{reviewer}`",
                "",
                "## Whole-Branch Verification Steps",
                "1. Run the complete test suite across the shared worktree and confirm 0 failures.",
                "2. Inspect `git log` and `git diff` across all plan commits against the Design Spec and Implementation Plan.",
                f"3. Call `kanban_complete` with the full-suite test output and whole-branch summary; `calling-mom` will enforce `verify:` and redirect this card to the independent reviewer profile (`{reviewer}`) for final whole-branch sign-off.",
                "4. Do NOT merge, push, open a PR, or delete the worktree — the human decides in the next card.",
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
                p_idea_link = idea_link or _extract_existing_link(existing_p_body, "Idea & Q/A Log") or "`IDEA.MD`"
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
                    summary=f"Implementation plan approved and published as `[plan:{plan_slug}]`.",
                    spec_link=spec_link,
                    plan_link=plan_link,
                    extra_links=p_extra_links,
                    handoff_links=p_handoff_links,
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

        return json.dumps({
            "ok": True,
            "plan_slug": plan_slug,
            "worktree_path": str(worktree),
            "task_ids": task_ids,
            "final_review_id": final_review_id,
            "decision_id": decision_id,
            "execution_log_card_id": log_res.get("log_card_id"),
            "execution_log_path": log_res.get("log_path"),
            "warnings": warnings,
        })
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
