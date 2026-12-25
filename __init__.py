"""Hermes-native Superpowers plugin entry point."""

from __future__ import annotations

import importlib
import importlib.util
import logging
import os
import sys
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_HERE = Path(__file__).resolve().parent


def _load_local(name: str):
    """Import sibling module from this plugin package (never colliding with Hermes top-level packages)."""
    if __package__ and __package__ in sys.modules:
        return importlib.import_module(f".{name}", __package__)
    target = (_HERE / f"{name}.py").resolve()
    existing = sys.modules.get(name)
    if existing is not None and getattr(existing, "__file__", None):
        try:
            if Path(existing.__file__).resolve() == target:
                return existing
        except OSError:
            pass
    if str(_HERE) not in sys.path:
        sys.path.insert(0, str(_HERE))
    spec = importlib.util.spec_from_file_location(name, target)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load local plugin module {name!r} from {_HERE}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _skills_dir() -> str:
    candidate = _HERE / "skills"
    if (candidate / "using-superpowers" / "SKILL.md").is_file():
        return str(candidate)
    raise RuntimeError(
        f"superpowers plugin: cannot find skills/ tree at {candidate}. "
        "Reinstall the Hermes Superpowers plugin."
    )


def _is_chat_session() -> bool:
    return not bool(os.environ.get("HERMES_KANBAN_TASK", "").strip())


def register(ctx: Any) -> None:
    _hermes = _load_local("_hermes")
    activity = _load_local("activity")
    bootstrap = _load_local("bootstrap")
    cli = _load_local("cli")
    config = _load_local("config")
    escalation = _load_local("escalation")
    handoff = _load_local("handoff")
    tools = _load_local("tools")

    skills_dir = _skills_dir()

    # 1. Register every Hermes-native skill with pathlib.Path + frontmatter description
    for name in sorted(os.listdir(skills_dir)):
        skill_md = Path(skills_dir) / name / "SKILL.md"
        if skill_md.is_file():
            desc = bootstrap.frontmatter_value(skill_md.read_text(encoding="utf-8"), "description")
            ctx.register_skill(name, skill_md, description=desc)

    # 2. Register deterministic Kanban tools
    ctx.register_tool(
        name="superpowers_brainstorm_card",
        toolset="superpowers",
        schema=tools.BRAINSTORM_CARD_SCHEMA,
        handler=tools.handle_brainstorm_card,
        check_fn=_is_chat_session,
        description="Start, update, complete, or skip protected [brainstorming], [ohmygame-design], and [planning] [human] [local-only] Kanban milestone cards.",
    )
    ctx.register_tool(
        name="superpowers_publish_plan",
        toolset="superpowers",
        schema=tools.PUBLISH_PLAN_SCHEMA,
        handler=tools.handle_publish_plan,
        check_fn=_is_chat_session,
        description="Publish an approved plan to Hermes Kanban as strictly sequential [review] cards on one shared git worktree, ending in an independent [crit] [review] Final Review and a protected [Decision] human card.",
    )
    ctx.register_tool(
        name="superpowers_plan_status",
        toolset="superpowers",
        schema=tools.PLAN_STATUS_SCHEMA,
        handler=tools.handle_plan_status,
        description="Inspect card statuses, model overrides, review rejection counts, and branch-decision readiness for a published Superpowers plan.",
    )
    ctx.register_tool(
        name="superpowers_session_handoff",
        toolset="superpowers",
        schema=handoff.SESSION_HANDOFF_SCHEMA,
        handler=handoff.handle_session_handoff,
        check_fn=_is_chat_session,
        description="Create a timestamped .superpowers/handoffs/HANDOFF-*.md snapshot (locking the current session), list available handoffs, or explicitly load a handoff.",
    )

    # 3. Register lifecycle hooks (role-aware bootstrap, session handoff locking, + non-intrusive Calling Mom review escalation)
    ctx.register_hook("pre_llm_call", bootstrap.make_pre_llm_hook(skills_dir, ctx=ctx))
    ctx.register_hook("kanban_task_claimed", lambda **kw: escalation.on_task_claimed(ctx, **kw))
    ctx.register_hook("on_kanban_dispatch_tick", lambda **kw: escalation.on_dispatch_tick(ctx, **kw))
    ctx.register_hook("pre_tool_call", lambda **kw: escalation.on_pre_tool(ctx, **kw))
    def _on_post_tool(**kw: Any) -> None:
        handoff.on_post_tool_call(**kw)
        activity.on_post_tool_call(**kw)

    ctx.register_hook("post_tool_call", _on_post_tool)
    ctx.register_hook("transform_tool_result", lambda **kw: escalation.on_tool_result(ctx, **kw))

    # 4. Register non-shadowing /superpowers status & diagnose command (deliberately do NOT shadow /using-superpowers!)
    register_cmd = getattr(ctx, "register_command", None)
    if callable(register_cmd):
        def _slash_status(user_args: str = "", *_args: Any, **_kwargs: Any) -> str:
            text = str(user_args or "").strip() if isinstance(user_args, str) else ""
            parts = text.split(None, 1)
            if parts and parts[0].lower() in {"diagnose", "diag"}:
                spec = parts[1].strip() if len(parts) > 1 else None
                report = activity.diagnose_board(cards=spec)
                return activity.format_diagnose_report(report)
            raw = _hermes.load_config()
            sp = config.load_superpowers_config(raw)
            routes = config.resolve_effective_mom_routes(raw)
            return (
                f"Superpowers for Hermes active | Kanban DB: {'ok' if _hermes.has_kanban_db() else 'unavailable'} | "
                f"Mom takeover: {routes['mom_provider'] or '?'}/{routes['mom_model'] or '?'} | "
                f"Reviewer: {routes['reviewer_profile'] or '?'} | "
                f"Takeover after {sp['worker_review_failures_before_mom']} failed reviews. "
                "Start a session with `/using-superpowers <topic>` or run `/superpowers diagnose [1-15]`."
            )

        register_cmd(
            "superpowers",
            _slash_status,
            description="Show Superpowers status or run zero-LLM board diagnostics (`/superpowers diagnose [1 | 1-15]`)",
        )

    # 5. Register `hermes superpowers` CLI command
    register_cli = getattr(ctx, "register_cli_command", None)
    if callable(register_cli):
        register_cli(
            name="superpowers",
            help="Inspect, verify, and configure Superpowers for Hermes",
            setup_fn=cli.setup_parser,
            handler_fn=cli.handle_cli,
            description="status: show settings and bootstrap sizes. doctor: verify Kanban/Calling Mom/skills. setup: configure review-failure Mom takeover and thresholds. log: sync and view execution log. diagnose: run zero-LLM card and error-log diagnostics.",
        )

    logger.info("superpowers: registered Hermes-native plugin (%s)", skills_dir)
