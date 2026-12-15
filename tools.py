"""Deterministic Hermes plugin tools for Superpowers Kanban lifecycle management."""

from __future__ import annotations

import json
import os
import re
import shlex
from pathlib import Path
from typing import Any

try:
    from . import _hermes, config
except ImportError:
    import _hermes
    import config

_SLUG_RE = re.compile(r"[^a-z0-9]+")

BRAINSTORM_CARD_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "action": {
            "type": "string",
            "enum": ["start", "update", "complete"],
            "description": "Lifecycle action for the special protected Brainstorming card.",
        },
        "topic": {"type": "string", "description": "Short topic title (required for 'start')."},
        "task_id": {"type": "string", "description": "Existing brainstorming card ID (required for 'update'/'complete')."},
        "project_dir": {"type": "string", "description": "Project root directory (defaults to current working directory)."},
        "idea_path": {"type": "string", "description": "Explicit path for IDEA.MD (defaults to <project_dir>/brainstorming/IDEA.MD)."},
        "summary": {"type": "string", "description": "Current understanding or final summary of brainstorming decisions."},
        "spec_path": {"type": "string", "description": "Path to the approved design specification markdown file."},
        "plan_path": {"type": "string", "description": "Path to the approved implementation plan markdown file."},
        "board": {"type": "string", "description": "Optional Kanban board slug (defaults to active board)."},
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


def _extract_existing_link(body: str, label: str) -> str:
    m = re.search(rf"(?m)^- \*\*{re.escape(label)}:\*\* (.+)$", body or "")
    return m.group(1).strip() if m else ""


def _render_brainstorm_body(
    *,
    idea_link: str,
    project_dir: str,
    summary: str,
    spec_link: str = "",
    plan_link: str = "",
    completed: bool = False,
) -> str:
    status_line = (
        "Interactive brainstorming completed in Hermes chat. Full brainstorming log and approved artifacts are linked below for human review."
        if completed
        else "Interactive brainstorming session running in regular Hermes chat."
    )
    lines = [
        "**SPECIAL BRAINSTORMING CARD — DO NOT PROCESS WITH WORKERS OR CALLING MOM**",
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
    lines.extend(["", "### Task Understanding & Decisions", summary.strip() or "_Brainstorming in progress._"])
    return "\n".join(lines) + "\n"


def start_brainstorm_card(
    *,
    topic: str,
    project_dir: str | None = None,
    idea_path: str | None = None,
    summary: str = "",
    board: str | None = None,
) -> dict[str, Any]:
    """Create the special protected Brainstorming card and initialize IDEA.MD."""
    clean_topic = (topic or "").strip() or "New Superpowers Session"
    sp_cfg = config.load_superpowers_config()
    routes = config.read_calling_mom_routes()
    proj = Path(project_dir).expanduser().resolve() if project_dir else Path.cwd().resolve()
    target_idea = (
        Path(idea_path).expanduser().resolve()
        if idea_path
        else (proj / sp_cfg["brainstorming_dir"] / "IDEA.MD").resolve()
    )
    ensure_idea_file(target_idea, clean_topic, summary)

    human_marker = routes["human_marker"] or "[human]"
    local_marker = routes["local_only_marker"] or "[local-only]"
    title = f"[brainstorming] {human_marker} {local_marker} {clean_topic}"
    body = _render_brainstorm_body(
        idea_link=_file_link(str(target_idea)),
        project_dir=str(proj),
        summary=summary,
        completed=False,
    )
    with _hermes.connect_board(board) as conn:
        task_id = _hermes.create_card(
            conn,
            title=title,
            body=body,
            assignee=None,
            created_by="user",
            initial_status="blocked",
            block_kind="needs_input",
            block_reason="Interactive brainstorming in progress in Hermes chat — do NOT dispatch to workers or Calling Mom.",
            board=board,
        )
    return {
        "ok": True,
        "task_id": task_id,
        "board": board or "default",
        "idea_path": str(target_idea),
        "title": title,
    }


def handle_brainstorm_card(args: dict[str, Any] | None, **_: Any) -> str:
    args = args or {}
    action = str(args.get("action") or "").strip().lower()
    board = args.get("board") or None
    try:
        if action == "start":
            res = start_brainstorm_card(
                topic=str(args.get("topic") or "New Superpowers Session"),
                project_dir=args.get("project_dir"),
                idea_path=args.get("idea_path"),
                summary=str(args.get("summary") or ""),
                board=board,
            )
            return json.dumps(res)

        task_id = str(args.get("task_id") or "").strip()
        if not task_id:
            return json.dumps({"ok": False, "error": f"task_id is required for action='{action}'"})

        with _hermes.connect_board(board) as conn:
            task = _hermes.get_task(conn, task_id)
            if task is None:
                return json.dumps({"ok": False, "error": f"Brainstorming card {task_id!r} not found"})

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
            summary = str(args.get("summary") or "").strip()

            if action == "update":
                new_body = _render_brainstorm_body(
                    idea_link=idea_link,
                    project_dir=project_dir,
                    summary=summary,
                    spec_link=spec_link,
                    plan_link=plan_link,
                    completed=False,
                )
                _hermes.update_card(conn, task_id, body=new_body)
                if task.status != "blocked":
                    _hermes.block_card(
                        conn,
                        task_id,
                        reason="Interactive brainstorming in progress in Hermes chat — do NOT dispatch to workers or Calling Mom.",
                        kind="needs_input",
                    )
                return json.dumps({"ok": True, "task_id": task_id, "status": "blocked"})

            if action == "complete":
                new_body = _render_brainstorm_body(
                    idea_link=idea_link,
                    project_dir=project_dir,
                    summary=summary or "Brainstorming finished and approved.",
                    spec_link=spec_link,
                    plan_link=plan_link,
                    completed=True,
                )
                _hermes.update_card(conn, task_id, body=new_body)
                comment = f"Brainstorming complete. {summary}" if summary else "Brainstorming complete."
                _hermes.add_comment(conn, task_id, author="superpowers", body=comment)
                _hermes.complete_card(conn, task_id, summary=comment)
                return json.dumps({"ok": True, "task_id": task_id, "status": "done"})

        return json.dumps({"ok": False, "error": f"Unknown action: {action!r}"})
    except Exception as exc:
        return json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"})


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

        return json.dumps({
            "ok": True,
            "plan_slug": plan_slug,
            "worktree_path": str(worktree),
            "task_ids": task_ids,
            "final_review_id": final_review_id,
            "decision_id": decision_id,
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
