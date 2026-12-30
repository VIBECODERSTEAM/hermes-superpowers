"""Cache-friendly role-aware pre_llm_call bootstraps for Hermes Superpowers."""

from __future__ import annotations

import logging
import os
import re
from pathlib import Path
from typing import Any, Mapping

try:
    from . import _hermes, activity, config, escalation, handoff, state, tools
except ImportError:
    import _hermes
    import activity
    import config
    import escalation
    import handoff
    import state
    import tools

logger = logging.getLogger(__name__)

HERMES_CONTEXT_SPILL_LIMIT = 10_000
MAX_BOOTSTRAP_CHARS = 9_000

BOOTSTRAP_MARKER = "superpowers:using-superpowers bootstrap for hermes"

_USING_SUPERPOWERS_CMD_RE = re.compile(
    r"(?im)^\s*(?:/(?:superpowers:)?|superpowers:)using-superpowers(?:\s+(.*))?$"
)
_USING_SUPERPOWERS_HEADER_RE = re.compile(
    r"(?is)<skill[^>]*name=['\"](?:superpowers:)?using-superpowers['\"][^>]*>"
)
_EXPLICIT_PATH_HINT_RE = re.compile(
    r"(?i)(?:project[_\s-]+(?:dir(?:ectory)?|path|root|folder)|(?<![A-Za-z0-9_])(?:~?/(?:home|Users|srv|opt|var|mnt|workspace|projects)/|[A-Za-z]:\\))"
)


def _can_autostart_in_cwd(cwd: Path, user_message: str | None) -> bool:
    """Return True only when ``cwd`` is a real project directory and the prompt doesn't name another path."""
    resolved = cwd.expanduser().resolve()
    if tools.is_hermes_internal_dir(resolved):
        return False
    try:
        if resolved == Path.home().resolve():
            return False
    except Exception:
        pass
    if _EXPLICIT_PATH_HINT_RE.search(user_message or ""):
        return False
    return True


def strip_frontmatter(content: str) -> str:
    match = re.match(r"^---\r?\n[\s\S]*?\r?\n---\r?\n([\s\S]*)$", content)
    return (match.group(1) if match else content).strip()


def frontmatter_value(content: str, key: str) -> str:
    match = re.match(r"^---\r?\n([\s\S]*?)\r?\n---\r?\n", content)
    if not match:
        return ""
    for line in match.group(1).splitlines():
        name, sep, value = line.partition(":")
        if sep and name.strip() == key:
            return value.strip().strip("\"'")
    return ""


def detect_role(
    *,
    platform: str | None,
    env: Mapping[str, str],
    reviewer_profile: str,
    task_status: str | None = None,
) -> str:
    if platform == "subagent":
        return "subagent"
    task_id = (env.get("HERMES_KANBAN_TASK") or "").strip()
    if not task_id:
        return "chat"
    profile = (env.get("HERMES_PROFILE") or "").strip()
    if (reviewer_profile and profile == reviewer_profile) or task_status == "review":
        return "reviewer"
    return "implementer"


def detect_using_superpowers_invocation(user_message: str | None) -> str | None:
    """Return topic text if ``user_message`` invokes ``/using-superpowers``, else None."""
    text = (user_message or "").strip()
    if not text:
        return None
    m = _USING_SUPERPOWERS_CMD_RE.search(text)
    if m:
        topic = (m.group(1) or "").strip()
        return topic or "New Superpowers Session"
    if _USING_SUPERPOWERS_HEADER_RE.search(text):
        cleaned = _USING_SUPERPOWERS_HEADER_RE.sub("", text).strip()
        first_line = cleaned.splitlines()[0].strip() if cleaned else ""
        return first_line[:120] or "New Superpowers Session"
    return None


def _build_chat_bootstrap(skills_dir: str) -> str:
    us_path = Path(skills_dir) / "using-superpowers" / "SKILL.md"
    ref_path = Path(skills_dir) / "using-superpowers" / "references" / "hermes-tools.md"
    body = strip_frontmatter(us_path.read_text(encoding="utf-8"))
    tool_mapping = ref_path.read_text(encoding="utf-8").strip() if ref_path.is_file() else ""
    parts = [
        "<EXTREMELY_IMPORTANT>",
        BOOTSTRAP_MARKER,
        "",
        "You are the **Interactive Chat Controller** for Superpowers on Hermes Agent.",
        "The `using-superpowers` skill is already loaded below — follow it now and do not reload `using-superpowers`.",
        "",
        body,
        "",
        "## Loading Superpowers Skills on Hermes",
        'Invoke skills via `skill_view("superpowers:skill-name")` (for example `skill_view("superpowers:brainstorming")`, '
        '`skill_view("superpowers:ohmygame-design")`, `skill_view("superpowers:writing-plans")`, `skill_view("superpowers:kanban-driven-development")`).',
        f'Fallback if namespaced lookup misses: `read_file("{skills_dir}/<skill-name>/SKILL.md")`.',
        "",
        "## Hermes Ecosystem Rules (Chat Controller)",
        "- **Interactive Stages ALWAYS Happen in This Chat Session:** Brainstorming, optional OhMyGame graphical design, planning, and final branch decision ALWAYS take place interactively with the human right here in chat. NEVER ask where brainstorming or planning should live, and NEVER propose autonomous planner cards.",
        "- **Project Board + Per-Stage Milestone Cards (`superpowers_brainstorm_card`):** Ensure a project Kanban board and protected `[brainstorming] [human] [local-only]` card exist (`IDEA.MD`). On completion, route `designed` projects to `[ohmygame-design]` (`DESIGN_UI.MD`, skipping `DESIGN.MD` until planning) and `non-designed` projects directly to `[planning]` (`DESIGN.MD` + `PLAN.MD`). Workers and `calling-mom` never process chat milestone cards.",
        "- **Fresh-Session Handoffs (`superpowers:refresh-session`):** When moving from Brainstorming to Planning in a fresh session (or refreshing a long polishing chat), load `skill_view(\"superpowers:refresh-session\")` to write a timestamped `.superpowers/handoffs/HANDOFF-*.md` via `superpowers_session_handoff`.",
        "- **Kanban Plan Factory:** After plan approval, create ONE shared git worktree (`superpowers:using-git-worktrees`) and publish strictly sequential cards via `superpowers_publish_plan` (`superpowers:kanban-driven-development`), which also marks the `[planning]` milestone card `done`.",
        "- **No Privilege Escalation & Clean Foreground Commands:** Never run root/superuser elevation commands (use user-space tools or ask the human). Never start `background=True` terminal daemons in chat; run checks in the foreground and start/stop any temporary service (e.g. embedded DB) inside one self-cleaning command so no orphan background tasks remain.",
        "- **Human Branch Finishing Gate:** Never auto-merge, auto-push, auto-PR, or delete the worktree; wait for the human to choose via `superpowers:finishing-a-development-branch` after Final Whole-Branch Review passes.",
    ]
    if tool_mapping:
        parts.extend(["", tool_mapping])
    parts.append("</EXTREMELY_IMPORTANT>")
    return "\n".join(parts)


def _build_implementer_bootstrap(skills_dir: str, *, calling_mom_verify_gate: bool = False) -> str:
    verify_step = (
        '3. **Verify & Handoff:** Limit regression checks to targeted tests for directly modified modules, '
        'reserving cross-card and whole-repository suites for `[Final Review]`. When the card has a `verify:` line, '
        'commit in `HERMES_KANBAN_WORKSPACE` after targeted tests pass and call `kanban_complete` with commit SHAs '
        'so `calling-mom` executes the `verify:` gate once; run this card\'s verification command once directly '
        'only when the card lacks a `verify:` line (`skill_view("superpowers:verification-before-completion")`).'
        if calling_mom_verify_gate
        else '3. **Verify & Handoff:** Limit regression checks to targeted tests for directly modified modules, '
        'reserving cross-card and whole-repository suites for `[Final Review]`. Run this card\'s verification '
        'command once after targeted tests pass (`skill_view("superpowers:verification-before-completion")`), '
        'then commit in `HERMES_KANBAN_WORKSPACE` and call `kanban_complete` with commit SHAs and test results.'
    )
    return "\n".join([
        "<EXTREMELY_IMPORTANT>",
        f"{BOOTSTRAP_MARKER} (role: kanban-implementer)",
        "",
        "Role: **Kanban Implementer**. Complete only this card inside `HERMES_KANBAN_WORKSPACE`. Keep all retries on this card.",
        "",
        "## Workflow",
        "1. **Context & Batch Reads:** Use the brief and prior comments already in the initial prompt. Call `kanban_show(task_id=...)` only to inspect a different card. Read only cited line ranges of large spec or plan files. Prefer `read_file` (with line ranges) and `search_files`, batching independent read-only calls in one turn before editing files in a subsequent turn.",
        '2. **TDD:** Follow `skill_view("superpowers:test-driven-development")` (RED -> fail -> minimal GREEN -> pass) and `skill_view("superpowers:systematic-debugging")` on failures. During inner RED/GREEN edits, run the underlying test runner directly on the specific test file or case (e.g. `pytest -q <file> -k <test>`) rather than invoking heavy full-stack `verify:` harnesses on every edit.',
        verify_step,
        "4. **Calling Mom:** Follow pre-flight `HOLD`, `verify:` results, and Mom advice. Call `second_opinion` or `kanban_block(kind='needs_input')` when blocked on a design or review conflict.",
        "5. **`[Final Review]` Audit-Only Gate:** On `[Final Review]` cards, run full verification on this worker profile; on blockers, update the card text/comment in plain words explaining why it is blocked and the proposed solution(s) (omitting any 'do nothing / leave blocked' option since that is the default) and call `kanban_block(kind='needs_input')`; approve via `kanban_complete` only on zero blockers.",
        "6. **Runtime:** Run commands unprivileged in user space (privilege escalation commands are blocked by the runtime hook) and stop temporary processes before exit.",
        "</EXTREMELY_IMPORTANT>",
    ])


def _build_reviewer_bootstrap(skills_dir: str) -> str:
    return "\n".join([
        "<EXTREMELY_IMPORTANT>",
        f"{BOOTSTRAP_MARKER} (role: kanban-reviewer)",
        "",
        "Role: independent **Kanban Code Reviewer**. Audit this card or `[Final Review]` read-only inside `HERMES_KANBAN_WORKSPACE`.",
        "",
        "## Workflow",
        "1. **Context & Batch Reads:** Use the brief, prior review findings, and handoff already in the initial prompt. Call `kanban_show(task_id=...)` only to inspect a different card. Read only cited line ranges of large spec or plan files. Prefer batched read-only `read_file`/`search_files` calls over repeated one-line shell reads.",
        "2. **Diff & Scope:**",
        "   - **Full Card Review:** Inspect full card commits on every pass (`git log`, `git diff --stat` with `--stat` before `--`, then `git diff -U3` on changed files; `<base>..HEAD` on `[Final Review]`).",
        "   - **Compatibility & Prior Findings:** Verify every prior `changes_requested` finding and trace callers, DTOs, and consumers of modified symbols for cross-file compatibility. On re-reviews, restrict new findings on previously approved code to genuine Critical or Important spec, security, data, financial, or contract bugs.",
        "   - **Verification Reuse:** When `calling-mom` stamped a passing `verified` result for the same unchanged code (clean `HEAD`) and the same `verify:` scope, rely on that pass without repeating the full suite; cite it in your verdict and independently inspect the diff, callers, and test assertions. Run targeted checks to investigate weak assertions or specific gaps. Run or require fresh full verification on `[Final Review]`, when explicitly required, or when prior results are missing, stale, unreliable, or cover a different commit or scope.",
        "3. **Two-Stage Gate:**",
        "   - **Stage 1 (Spec):** Confirm every required behavior, constraint, and edge case is implemented and tested.",
        "   - **Stage 2 (Quality):** Verify modularity, security, error handling, wire/DTO compatibility, and real test assertions.",
        "   - **Severity:** `Critical` = security/data/financial bug or missing requirement; `Important` = spec gap, weak test, or contract mismatch; `Minor` = non-blocking.",
        "4. **Verdict (Same Card):**",
        "   - **Approved (0 Critical, 0 Important):** Call `kanban_complete` with reviewed `HEAD` SHA and concise summary.",
        "   - **Changes Required:** Call `kanban_request_changes` starting with reviewed `HEAD` SHA, exact `file:line` findings, and concrete fixes.",
        "   - **`[Final Review]` Audit-Only Gate:** On blockers, post complete `file:line` findings and reproduction in `kanban_comment`, then call `kanban_block(kind='needs_input')` with a one-line summary for human decision instead of `kanban_request_changes`; approve only via `kanban_complete` with reviewed `HEAD` SHA when zero blockers remain.",
        "5. **Runtime:** Run foreground commands unprivileged in user space (privilege escalation commands are blocked by the runtime hook).",
        "</EXTREMELY_IMPORTANT>",
    ])


def build_role_bootstraps(skills_dir: str) -> dict[str, str]:
    """Build deterministic, static, cache-friendly bootstraps for all three roles."""
    bootstraps = {
        "chat": _build_chat_bootstrap(skills_dir),
        "implementer": _build_implementer_bootstrap(skills_dir),
        "reviewer": _build_reviewer_bootstrap(skills_dir),
    }
    for role, text in bootstraps.items():
        if len(text) >= MAX_BOOTSTRAP_CHARS:
            raise RuntimeError(
                f"superpowers bootstrap for role {role!r} is {len(text)} chars "
                f"(must stay under {MAX_BOOTSTRAP_CHARS} to avoid Hermes's {HERMES_CONTEXT_SPILL_LIMIT}-char spill)"
            )
    return bootstraps


def make_pre_llm_hook(skills_dir: str, *, ctx: Any = None):
    """Create the ``pre_llm_call`` hook with module-cached static role prefixes."""
    cached = build_role_bootstraps(skills_dir)
    cached_impl_cm = _build_implementer_bootstrap(skills_dir, calling_mom_verify_gate=True)
    started_sessions: set[str] = set()

    def pre_llm_call(
        session_id: str | None = None,
        user_message: str | None = None,
        conversation_history: Any = None,
        is_first_turn: bool | None = None,
        model: str | None = None,
        platform: str | None = None,
        **kwargs: Any,
    ) -> dict[str, str] | None:
        raw_cfg = _hermes.load_config()
        routes = config.read_calling_mom_routes(raw_cfg)
        task_id = os.environ.get("HERMES_KANBAN_TASK", "").strip()
        board = os.environ.get("HERMES_KANBAN_BOARD", "").strip() or None
        task_status = None
        if task_id and _hermes.has_kanban_db():
            try:
                with _hermes.connect_board(board) as conn:
                    t = _hermes.get_task(conn, task_id)
                    task_status = getattr(t, "status", None) if t is not None else None
            except Exception:
                task_status = None

        role = detect_role(
            platform=platform,
            env={
                "HERMES_KANBAN_TASK": os.environ.get("HERMES_KANBAN_TASK", ""),
                "HERMES_PROFILE": os.environ.get("HERMES_PROFILE", ""),
            },
            reviewer_profile=routes["reviewer_profile"],
            task_status=task_status,
        )
        if role == "subagent":
            return None

        if role == "implementer" and is_first_turn and task_id:
            veto = escalation.check_worker_pre_llm(ctx, task_id=task_id, board=board)
            if veto is not None:
                return veto

        if role == "reviewer" and is_first_turn and task_id:
            veto = escalation.check_reviewer_pre_llm(task_id=task_id, board=board)
            if veto is not None:
                return veto

        if role in {"implementer", "reviewer"}:
            if is_first_turn and task_id and _hermes.has_kanban_db():
                try:
                    with _hermes.connect_board(board) as conn:
                        t = _hermes.get_task(conn, task_id)
                        prov_hint = getattr(t, "provider_override", None) if (t is not None and getattr(t, "model_override", None)) else None
                        if not prov_hint:
                            m_cfg = raw_cfg.get("model") if isinstance(raw_cfg, dict) else None
                            if isinstance(m_cfg, dict) and (not model or model == m_cfg.get("default") or model == m_cfg.get("model")):
                                prov_hint = str(m_cfg.get("provider") or "") or None
                        activity.remember_run_model(task_id, model, provider=prov_hint)
                        model_label = activity.get_run_model(task_id, task=t, raw_config=raw_cfg)
                        ev_name = "review_started" if role == "reviewer" else "worker_started"
                        summary_txt = (
                            "Independent review run started"
                            if role == "reviewer"
                            else "Worker execution run started"
                        )
                        activity.record_event(
                            conn,
                            task_id=task_id,
                            event=ev_name,
                            actor=_hermes.current_profile(),
                            model=model_label,
                            summary=summary_txt,
                            board=board,
                        )
                except Exception as exc:
                    logger.warning("superpowers: activity pre_llm logging failed for %s: %s", task_id, exc)
            if not is_first_turn:
                return None
            if role == "implementer":
                cm_verify, _ = config.resolve_calling_mom_verify_gate(raw_cfg)
                return {"context": cached_impl_cm if cm_verify else cached["implementer"]}
            return {"context": cached[role]}

        # Interactive Chat Controller
        sid = str(session_id or "").strip()
        if sid:
            closed = state.get_closed_session(sid)
            if closed is not None:
                return {"action": "block", "message": handoff.format_closed_session_message(closed)}

        sid_key = sid or "__default__"
        refresh_mode, refresh_arg = handoff.detect_refresh_session_invocation(user_message)
        topic = detect_using_superpowers_invocation(user_message)
        addon = ""

        if refresh_mode == "resume":
            if refresh_arg:
                addon = (
                    "\n\n<SUPERPOWERS_HANDOFF_RESUME>\n"
                    f"The user explicitly requested resuming handoff `{refresh_arg}`.\n"
                    f'Call `superpowers_session_handoff(action="load", handoff="{refresh_arg}")` now, '
                    "load the returned `skills_to_load`, and confirm context is restored.\n"
                    "</SUPERPOWERS_HANDOFF_RESUME>"
                )
            else:
                addon = (
                    "\n\n<SUPERPOWERS_HANDOFF_RESUME>\n"
                    "The user explicitly invoked `superpowers:refresh-session resume`.\n"
                    'Call `superpowers_session_handoff(action="list")` right now, present the timestamped '
                    "handoff files (date/time, stage, status, summary), and ask which one to load via "
                    '`superpowers_session_handoff(action="load", handoff=...)`.\n'
                    "</SUPERPOWERS_HANDOFF_RESUME>"
                )
        elif refresh_mode == "refresh":
            addon = (
                "\n\n<SUPERPOWERS_REFRESH_SESSION>\n"
                "The user invoked `/refresh-session`.\n"
                'Load `skill_view("superpowers:refresh-session")` immediately and call '
                "`superpowers_session_handoff(action='create', ...)` "
                "to write the timestamped handoff file and lock this session.\n"
                "</SUPERPOWERS_REFRESH_SESSION>"
            )
        elif topic and sid_key not in started_sessions and _hermes.has_kanban_db():
            if _can_autostart_in_cwd(Path.cwd(), user_message):
                try:
                    res = tools.start_brainstorm_card(topic=topic)
                    if res.get("ok"):
                        started_sessions.add(sid_key)
                        board_verb = "Created" if res.get("board_created") else "Using existing"
                        card_verb = "Reusing active" if res.get("reused") else "Created"
                        inbox_path = res.get("inbox_path") or ""
                        inbox_files = res.get("inbox_files") or []
                        if inbox_files:
                            inbox_note = (
                                f"Project inbox `{inbox_path}` contains files: {', '.join(f'`{f}`' for f in inbox_files[:12])}. "
                                "Analyze them (and safely unzip any project `.zip` archives into the repo after confirming) during Step 0.\n"
                            )
                        elif inbox_path:
                            inbox_note = (
                                f"Project inbox `{inbox_path}` is ready and currently empty — during Step 0, if the user has not "
                                "attached files yet, ask whether they want to drop files/zips into the inbox or attach them in chat before starting.\n"
                            )
                        else:
                            inbox_note = ""
                        addon = (
                            "\n\n<SUPERPOWERS_BRAINSTORM_SESSION>\n"
                            f"{board_verb} project board `{res['board']}`. "
                            f"{card_verb} protected Brainstorming milestone card `{res['task_id']}` "
                            f"(`{res['title']}`) linked to `{res['idea_path']}`.\n"
                            f"{inbox_note}"
                            "Interactive stages (brainstorming, design, planning) ALWAYS happen here in chat — "
                            "NEVER ask where design or planning should live.\n"
                            'Load `skill_view("superpowers:brainstorming")` immediately, run Step 0 (Inbox + Git Preflight), '
                            "keep `IDEA.MD` updated on every Q&A turn, and when brainstorming is approved call "
                            "`superpowers_brainstorm_card(action='complete', task_id=...)` to mark "
                            "Brainstorming `done` and open the `[planning]` milestone card (with `DESIGN.MD` and `PLAN.MD`).\n"
                            "</SUPERPOWERS_BRAINSTORM_SESSION>"
                        )
                except Exception as exc:
                    logger.warning("superpowers: failed to auto-create brainstorming card: %s", exc)
            else:
                started_sessions.add(sid_key)
                addon = (
                    "\n\n<SUPERPOWERS_BRAINSTORM_SESSION>\n"
                    "Interactive stages (brainstorming, design, planning) ALWAYS happen here in chat — "
                    "NEVER ask where design or planning should live.\n"
                    'Load `skill_view("superpowers:brainstorming")` immediately and run Step 0:\n'
                    "1. Resolve the real project directory from the user's message (or ask if not given — NEVER use `~/.hermes` or `$HOME`).\n"
                    '2. Call `superpowers_brainstorm_card(action="start", topic=..., project_dir="<real project_dir>")` '
                    "to create/reuse the project Kanban board, `<project_dir>/.superpowers/inbox/`, and the protected "
                    "`[brainstorming]` card linked to `<project_dir>/.superpowers/attachments/IDEA.MD`.\n"
                    "3. Complete Inbox check (move/analyze ready files and safely unzip any project `.zip` archive) + Git preflight before brainstorming questions.\n"
                    "</SUPERPOWERS_BRAINSTORM_SESSION>"
                )
        elif is_first_turn and not topic:
            try:
                cwd_path = Path.cwd().resolve()
                cwd_str = str(cwd_path)
                pending = state.get_pending_handoff(cwd_str)
                if pending is None:
                    is_non_project = tools.is_hermes_internal_dir(cwd_path)
                    if not is_non_project:
                        try:
                            is_non_project = cwd_path == Path.home().resolve()
                        except Exception:
                            pass
                    if is_non_project:
                        pending = state.get_latest_pending_handoff()
                if pending and pending.get("handoff_path") and Path(pending["handoff_path"]).is_file():
                    target_proj = str(pending.get("project_dir") or cwd_str)
                    consumed = state.consume_pending_handoff(
                        target_proj, session_id=sid, handoff_path=str(pending["handoff_path"])
                    )
                    if consumed is not None:
                        addon = "\n\n" + handoff.format_auto_load_pointer(consumed)
            except Exception as exc:
                logger.warning("superpowers: failed to check pending handoff: %s", exc)

        if is_first_turn:
            return {"context": cached["chat"] + addon}
        if addon:
            return {"context": addon.strip()}
        return None

    return pre_llm_call
