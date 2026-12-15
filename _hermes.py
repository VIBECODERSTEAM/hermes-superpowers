"""Isolated Hermes Agent API boundary.

Every unavoidable private Hermes import (``hermes_cli.*``, ``agent.*``) is
strictly confined to this module so upstream Hermes changes only ever affect one
file and degrade cleanly instead of crashing the host.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import re
from pathlib import Path
from typing import Any, Iterable, Optional

logger = logging.getLogger(__name__)

try:
    from agent.redact import redact_for_egress
except Exception:  # pragma: no cover - optional on minimal test hosts
    redact_for_egress = None

try:
    from hermes_cli import kanban_db as kb
    from hermes_cli import kanban_db_connect as kbc
    ERROR: str | None = None
except Exception as exc:  # pragma: no cover - degraded mode when run outside Hermes venv
    kb = None
    kbc = None
    ERROR = f"{type(exc).__name__}: {exc}"

_URL_CREDS = re.compile(r"(\b[a-z][a-z0-9+.-]*://[^/\s:@]+:)[^@\s/]+@", re.I)
_BEARER_TOKEN = re.compile(r"(?i)\b(Bearer\s+)[A-Za-z0-9._\-]{12,}")
_API_KEY_LIKE = re.compile(r"\b(sk-[A-Za-z0-9_\-]{12,}|ghp_[A-Za-z0-9]{12,}|AIza[A-Za-z0-9_\-]{12,})")


def has_kanban_db() -> bool:
    return kb is not None and kbc is not None


def hermes_data_dir() -> Path:
    """Persistent plugin data directory under the active Hermes root."""
    home = os.environ.get("HERMES_HOME", "").strip()
    if home:
        base = Path(home)
    else:
        try:
            from hermes_constants import get_default_hermes_root

            base = Path(get_default_hermes_root())
        except Exception:
            base = Path.home() / ".hermes"
    return base / "plugin-data" / "superpowers"


def load_config() -> dict[str, Any]:
    try:
        from hermes_cli.config import load_config as _load

        data = _load()
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_config(cfg: dict[str, Any]) -> None:
    from hermes_cli.config import save_config as _save

    _save(cfg)


def hook_budget(raw_config: dict[str, Any] | None = None) -> float:
    """Seconds Hermes allows a bounded hook (``plugins.hook_callback_timeout``, default 30)."""
    cfg = load_config() if raw_config is None else raw_config
    plugins = cfg.get("plugins") if isinstance(cfg, dict) else None
    try:
        raw = plugins.get("hook_callback_timeout") if isinstance(plugins, dict) else None
        value = float(raw) if raw is not None else 30.0
    except (TypeError, ValueError):
        value = 30.0
    return min(600.0, max(0.1, value)) if value > 0 else 30.0


def effective_hook_timeout(
    configured_timeout_s: float,
    *,
    in_hook: bool,
    raw_config: dict[str, Any] | None = None,
) -> float:
    """Return bounded timeout: clamped to ``<= 0.35 * hook_budget`` inside hooks."""
    timeout = max(0.05, float(configured_timeout_s))
    if not in_hook:
        return timeout
    return round(min(timeout, 0.35 * hook_budget(raw_config)), 4)


def redact_text(text: str) -> str:
    """Scrub credentials/secrets before any remote LLM egress."""
    cleaned = str(text or "")
    if redact_for_egress is not None:
        try:
            cleaned = str(redact_for_egress(cleaned))
        except Exception:
            pass
    cleaned = _URL_CREDS.sub(r"\1***@", cleaned)
    cleaned = _BEARER_TOKEN.sub(r"\1***", cleaned)
    cleaned = _API_KEY_LIKE.sub("***", cleaned)
    return cleaned


def profile_exists(name: str) -> bool:
    if not name or not str(name).strip():
        return False
    try:
        from hermes_cli.profiles import profile_exists as _exists

        return bool(_exists(name))
    except Exception:
        return False


def current_profile() -> str:
    env_profile = os.environ.get("HERMES_PROFILE", "").strip()
    if env_profile:
        return env_profile
    try:
        from hermes_cli.profiles import current_profile_name

        return str(current_profile_name("default") or "default")
    except Exception:
        return "default"


def hermes_version() -> str:
    try:
        from hermes_cli import __version__

        return str(__version__)
    except Exception:
        return "unknown"


@contextlib.contextmanager
def connect_board(board: str | None = None):
    """Open a board-scoped SQLite connection through Hermes's Kanban connector."""
    if not has_kanban_db():
        raise RuntimeError(f"Hermes Kanban DB unavailable: {ERROR}")
    with contextlib.ExitStack() as stack:
        if board and hasattr(kb, "scoped_current_board"):
            stack.enter_context(kb.scoped_current_board(board))
        conn = stack.enter_context(kbc.connect_closing())
        yield conn


def _split_workspace(workspace: str | None) -> tuple[Optional[str], Optional[str]]:
    if not workspace:
        return None, None
    ws = str(workspace).strip()
    if ws.startswith("dir:"):
        return "dir", ws[4:]
    if ws in {"scratch", "worktree"}:
        return ws, None
    return "dir", ws


def create_card(
    conn: Any,
    *,
    title: str,
    body: str,
    assignee: str | None = None,
    workspace: str | None = None,
    parents: Iterable[str] = (),
    created_by: str = "user",
    initial_status: str = "running",
    block_kind: str | None = None,
    block_reason: str | None = None,
    model_override: str | None = None,
    provider_override: str | None = None,
    board: str | None = None,
) -> str:
    ws_kind, ws_path = _split_workspace(workspace)
    kwargs: dict[str, Any] = {
        "title": title,
        "body": body,
        "assignee": assignee,
        "created_by": created_by,
        "workspace_kind": ws_kind,
        "workspace_path": ws_path,
        "parents": list(parents or ()),
        "initial_status": initial_status,
        "model_override": model_override,
        "provider_override": provider_override,
    }
    if board is not None:
        kwargs["board"] = board
    task_id = kb.create_task(conn, **kwargs)
    if initial_status == "blocked" and (block_kind or block_reason):
        kb.block_task(conn, task_id, reason=block_reason or "", kind=block_kind or "needs_input")
    return str(task_id)


def update_card(
    conn: Any,
    task_id: str,
    *,
    title: str | None = None,
    body: str | None = None,
    summary: str | None = None,
) -> bool:
    if hasattr(kb, "edit_task"):
        return bool(kb.edit_task(conn, task_id, title=title, body=body, summary=summary))
    return bool(kb.update_task(conn, task_id, title=title, body=body, summary=summary))


def complete_card(conn: Any, task_id: str, *, summary: str = "") -> bool:
    return bool(kb.complete_task(conn, task_id, summary=summary))


def block_card(conn: Any, task_id: str, *, reason: str, kind: str = "needs_input") -> bool:
    return bool(kb.block_task(conn, task_id, reason=reason, kind=kind))


def add_comment(
    conn: Any,
    task_id: str,
    *,
    author: str,
    body: str,
    ctx: Any = None,
    prefer_public_tool: bool = False,
) -> bool:
    """Add a comment, preferring Hermes's public ``kanban_comment`` tool when appropriate."""
    if prefer_public_tool and ctx is not None:
        dispatch = getattr(ctx, "dispatch_tool", None)
        if callable(dispatch):
            try:
                raw = dispatch("kanban_comment", {"task_id": task_id, "body": body})
                parsed = json.loads(raw or "{}") if isinstance(raw, str) else {}
                if not (isinstance(parsed, dict) and parsed.get("error")):
                    return True
            except Exception as exc:
                logger.warning("superpowers: public kanban_comment fallback triggered: %s", exc)
    kb.add_comment(conn, task_id, author, body)
    return True


def get_task(conn: Any, task_id: str) -> Any:
    return kb.get_task(conn, task_id)


def list_tasks(conn: Any, *, status: str | None = None, include_archived: bool = False) -> list[Any]:
    return list(kb.list_tasks(conn, status=status, include_archived=include_archived))


def list_comments(conn: Any, task_id: str) -> list[Any]:
    return list(kb.list_comments(conn, task_id))


def list_events(conn: Any, task_id: str) -> list[Any]:
    return list(kb.list_events(conn, task_id))


def parent_ids(conn: Any, task_id: str) -> list[str]:
    return list(kb.parent_ids(conn, task_id))


def set_model_override(
    conn: Any,
    task_id: str,
    model: str | None,
    provider: str | None = None,
) -> bool:
    return bool(kb.set_model_override(conn, task_id, model, provider=provider))


def link_tasks(conn: Any, parent_id: str, child_id: str) -> None:
    kb.link_tasks(conn, parent_id, child_id)


def list_boards(*, include_archived: bool = False) -> list[dict[str, Any]]:
    """List Hermes Kanban boards (returns [] if board API is unavailable)."""
    try:
        from hermes_cli.kanban_db_boards import list_boards as _list_boards

        rows = _list_boards(include_archived=include_archived)
        return [dict(r) for r in rows if isinstance(r, dict)]
    except Exception:
        return []


def create_board(
    slug: str,
    *,
    name: str | None = None,
    description: str = "",
    default_workdir: str | None = None,
) -> dict[str, Any]:
    """Create (or return existing) Kanban board via Hermes's board lifecycle API."""
    from hermes_cli.kanban_db_boards import create_board as _create_board

    return dict(
        _create_board(
            slug,
            name=name,
            description=description,
            default_workdir=default_workdir,
        )
    )


def _normalize_slug(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (text or "").strip().lower()).strip("-")
    return slug[:48] or "project"


def ensure_project_board(
    project_dir: str | Path | None = None,
    *,
    explicit_board: str | None = None,
) -> tuple[str, bool]:
    """Resolve the Kanban board for ``project_dir``, creating one with the project name if missing.

    Returns ``(board_slug, created)``. Degrades cleanly to ``(explicit_board or "default", False)``
    when Hermes's board registry is unavailable.
    """
    proj = Path(project_dir).expanduser().resolve() if project_dir else Path.cwd().resolve()
    boards = list_boards(include_archived=False)
    if not boards:
        return (explicit_board or "default", False)

    by_slug = {str(b.get("slug") or "").strip().lower(): b for b in boards if b.get("slug")}

    if explicit_board and str(explicit_board).strip():
        req = str(explicit_board).strip()
        if req.lower() == "default" or req.lower() in by_slug:
            return (req, False)
        try:
            create_board(req, name=req, default_workdir=str(proj))
            return (req, True)
        except Exception as exc:
            logger.warning("superpowers: could not create explicit board %r: %s", req, exc)
            return (req, False)

    # 1. Match an existing non-default board bound to this project's workdir
    for b in boards:
        slug = str(b.get("slug") or "").strip()
        if not slug or slug.lower() == "default":
            continue
        wd = b.get("default_workdir")
        if wd:
            try:
                if Path(str(wd)).expanduser().resolve() == proj:
                    return (slug, False)
            except Exception:
                pass

    # 2. Match by normalized project directory name
    proj_slug = _normalize_slug(proj.name)
    proj_compact = proj_slug.replace("-", "")
    for b in boards:
        slug = str(b.get("slug") or "").strip()
        if not slug or slug.lower() == "default":
            continue
        norm_slug = slug.replace("_", "-").lower()
        if norm_slug == proj_slug or norm_slug.replace("-", "") == proj_compact:
            return (slug, False)

    # 3. Respect an explicit non-default HERMES_KANBAN_BOARD if it exists
    env_board = os.environ.get("HERMES_KANBAN_BOARD", "").strip()
    if env_board and env_board.lower() != "default" and env_board.lower() in by_slug:
        return (env_board, False)

    # 4. No board assigned to this project yet -> create one with the project name
    try:
        create_board(
            proj_slug,
            name=proj.name or proj_slug,
            description=f"Superpowers project board for {proj.name or proj_slug}",
            default_workdir=str(proj),
        )
        return (proj_slug, True)
    except Exception as exc:
        logger.warning("superpowers: could not auto-create project board %r: %s", proj_slug, exc)
        return ("default", False)


def _refresh_live_codex_models() -> list[str]:
    """Refresh an expiring Codex OAuth token via Hermes's locked auth store and fetch live Codex models."""
    try:
        from hermes_cli.auth import resolve_codex_runtime_credentials
        from hermes_cli.codex_models import get_codex_model_ids

        creds = resolve_codex_runtime_credentials(refresh_if_expiring=True, read_only=False)
        token = str((creds or {}).get("api_key") or "").strip()
        base_url = str((creds or {}).get("base_url") or "").strip() or None
        if not token:
            return []
        models = get_codex_model_ids(access_token=token, base_url=base_url)
        return [str(m) for m in (models or []) if str(m).strip()]
    except Exception:
        return []


def list_providers(cfg: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Authenticated providers and their full (uncapped) model catalogs for interactive setup.

    If ``openai-codex`` is detected, refreshes an expiring Codex OAuth token through Hermes's
    locked auth store and fetches the live account model catalog from OpenAI Codex so
    account-gated models (e.g. ``gpt-6.2-sol``) appear instead of the 10-item offline fallback.
    """
    try:
        from hermes_cli import model_switch_providers as msp

        data = cfg if isinstance(cfg, dict) else load_config()
        model = data.get("model") if isinstance(data.get("model"), dict) else {}
        custom_providers = data.get("custom_providers")
        kwargs: dict[str, Any] = {
            "current_provider": model.get("provider", ""),
            "current_base_url": model.get("base_url", ""),
            "current_model": model.get("default", ""),
            "user_providers": data.get("providers"),
            "custom_providers": custom_providers if isinstance(custom_providers, list) else None,
            "max_models": None,
        }
        if hasattr(msp, "list_picker_providers"):
            rows = msp.list_picker_providers(**kwargs)
        else:
            rows = msp.list_authenticated_providers(**kwargs, for_picker=True)
        out: list[dict[str, Any]] = []
        for r in rows:
            if not (isinstance(r, dict) and r.get("slug")):
                continue
            slug = str(r["slug"])
            models = list(r.get("models") or [])
            if slug.lower() == "openai-codex":
                live_codex = _refresh_live_codex_models()
                if live_codex:
                    models = live_codex
            out.append(
                {
                    "slug": slug,
                    "name": str(r.get("name") or slug),
                    "models": models,
                }
            )
        return out
    except Exception:
        return []


def has_menu() -> bool:
    try:
        from hermes_cli.curses_ui import curses_radiolist  # noqa: F401

        return True
    except Exception:
        return False


def menu(
    title: str,
    labels: list[str],
    default: int = 0,
    search: list[str] | None = None,
) -> int | None:
    """Hermes's curses selector (arrow keys + `/` filter). Returns row index or None if cancelled."""
    from hermes_cli.curses_ui import curses_radiolist

    index = curses_radiolist(
        title,
        labels,
        default,
        searchable=True,
        search_labels=search,
        cancel_returns=-1,
    )
    return None if index < 0 else int(index)


def has_checklist() -> bool:
    try:
        from hermes_cli.curses_ui import curses_checklist  # noqa: F401

        return True
    except Exception:
        return False


def checklist(
    title: str,
    items: list[str],
    selected: set[int] | None = None,
) -> list[int] | None:
    """Hermes's curses multi-select checklist (SPACE toggle, ENTER confirm). Returns sorted indices or None if cancelled."""
    from hermes_cli.curses_ui import curses_checklist

    res = curses_checklist(title, items, set(selected or ()), cancel_returns={-1})
    if res == {-1}:
        return None
    return sorted(int(i) for i in res if 0 <= int(i) < len(items))


def explicit_cli_profile() -> str | None:
    """Return profile explicitly requested via ``-p`` / ``--profile``, or None when omitted."""
    try:
        from hermes_cli.main import explicit_cli_profile as _explicit

        val = _explicit()
        return str(val).strip() if val else None
    except Exception:
        return None


def list_profiles() -> list[str]:
    """Return all installed Hermes profile names (default + named profiles)."""
    try:
        from hermes_cli.profiles import list_profiles as _list

        names = [str(p.name) for p in _list(lazy_skill_count=True) if getattr(p, "name", None)]
        return names if names else [current_profile()]
    except Exception:
        return [current_profile()]


@contextlib.contextmanager
def scope_profile(profile: str | None):
    """Temporarily scope Hermes config/provider calls to ``profile`` without mutating os.environ."""
    requested = (profile or "").strip()
    if not requested:
        yield
        return
    try:
        from hermes_cli.profiles import get_profile_dir
        from hermes_constants import reset_hermes_home_override, set_hermes_home_override

        profile_dir = get_profile_dir(requested)
        token = set_hermes_home_override(str(profile_dir))
    except Exception:
        yield
        return
    try:
        yield
    finally:
        reset_hermes_home_override(token)


def load_profile_config(profile: str | None = None) -> dict[str, Any]:
    """Load config.yaml for a specific Hermes profile (or the active profile when None)."""
    with scope_profile(profile):
        return load_config()


def save_profile_config(cfg: dict[str, Any], profile: str | None = None) -> None:
    """Save config.yaml for a specific Hermes profile (or the active profile when None)."""
    with scope_profile(profile):
        save_config(cfg)


def create_profile(name: str, *, no_alias: bool = True, seed_model: bool = False) -> Path:
    """Create a clean, non-cloned Hermes profile via Hermes's official profile manager."""
    from hermes_cli.profiles import create_profile as _create

    return Path(_create(name, no_alias=no_alias, seed_model=seed_model))


def plugin_installed(slug: str, *, profile: str | None = None) -> bool:
    """Check whether directory plugin ``slug`` is installed in ``profile``'s own plugins directory."""
    clean = str(slug or "").strip()
    if not clean:
        return False
    target_profile = (profile or "").strip() or current_profile()
    try:
        from hermes_cli.profiles import get_profile_dir

        base = Path(get_profile_dir(target_profile))
    except Exception:
        if target_profile != "default":
            return False
        try:
            from hermes_constants import get_default_hermes_root

            base = Path(get_default_hermes_root())
        except Exception:
            base = Path.home() / ".hermes"
    return (base / "plugins" / clean / "plugin.yaml").is_file()


def enable_plugin(slug: str, *, profile: str | None = None) -> bool:
    """Enable plugin ``slug`` on ``profile`` via Hermes's native plugins CLI (with config fallback)."""
    try:
        from hermes_cli.plugins_cmd import cmd_enable

        with scope_profile(profile):
            cmd_enable(slug)
        return True
    except SystemExit as exc:
        return exc.code in (0, None)
    except Exception:
        try:
            cfg = dict(load_profile_config(profile) or {})
            plugins = dict(cfg.get("plugins") or {})
            enabled = list(plugins.get("enabled") or [])
            if slug not in enabled:
                enabled.append(slug)
            disabled = [p for p in (plugins.get("disabled") or []) if p != slug]
            plugins["enabled"] = enabled
            if disabled:
                plugins["disabled"] = disabled
            else:
                plugins.pop("disabled", None)
            cfg["plugins"] = plugins
            save_profile_config(cfg, profile=profile)
            return True
        except Exception as exc:
            logger.warning("superpowers: enable_plugin(%s, profile=%s) failed: %s", slug, profile, exc)
            return False


def disable_plugin(slug: str, *, profile: str | None = None) -> bool:
    """Disable plugin ``slug`` on ``profile`` via Hermes's native plugins CLI (with config fallback)."""
    try:
        from hermes_cli.plugins_cmd import cmd_disable

        with scope_profile(profile):
            cmd_disable(slug)
        return True
    except SystemExit as exc:
        return exc.code in (0, None)
    except Exception:
        try:
            cfg = dict(load_profile_config(profile) or {})
            plugins = dict(cfg.get("plugins") or {})
            enabled = [p for p in (plugins.get("enabled") or []) if p != slug]
            disabled = list(plugins.get("disabled") or [])
            if slug not in disabled:
                disabled.append(slug)
            plugins["enabled"] = enabled
            plugins["disabled"] = disabled
            cfg["plugins"] = plugins
            save_profile_config(cfg, profile=profile)
            return True
        except Exception as exc:
            logger.warning("superpowers: disable_plugin(%s, profile=%s) failed: %s", slug, profile, exc)
            return False


def install_plugin(source: str, *, profile: str | None = None) -> bool:
    """Install a Hermes plugin in-process via Hermes's native installer (runs scan + consent)."""
    try:
        from hermes_cli.plugins_cmd import cmd_install

        with scope_profile(profile):
            cmd_install(source, force=False, enable=True)
        return True
    except SystemExit as exc:
        return exc.code in (0, None)
    except Exception as exc:
        logger.warning("superpowers: install_plugin(%s) failed: %s", source, exc)
        return False


def run_calling_mom_setup(
    profile: str,
    *,
    mom: tuple[str, str] | None = None,
    fallback: tuple[str, str] | None = None,
    interactive: bool = False,
) -> bool:
    """Invoke ``calling-mom``'s own ``setup`` subcommand in-process scoped to ``profile``."""
    try:
        import argparse
        from hermes_cli.plugins import discover_plugins, get_plugin_manager

        with scope_profile(profile):
            discover_plugins(force=True)
            mgr = get_plugin_manager()
            cmd_info = mgr._cli_commands.get("calling-mom")
            if not cmd_info or not callable(cmd_info.get("handler_fn")):
                return False
            parser = argparse.ArgumentParser(prog="hermes calling-mom")
            if callable(cmd_info.get("setup_fn")):
                cmd_info["setup_fn"](parser)
            argv = ["setup"]
            if not interactive and mom and all(mom):
                argv.extend(["--mom", f"{mom[0]}/{mom[1]}"])
                if fallback and all(fallback):
                    argv.extend(["--fallback", f"{fallback[0]}/{fallback[1]}"])
                argv.append("--yes")
            parsed = parser.parse_args(argv)
            rc = cmd_info["handler_fn"](parsed)
            return rc in (0, None)
    except SystemExit as exc:
        return exc.code in (0, None)
    except Exception as exc:
        logger.warning("superpowers: run_calling_mom_setup(%s) failed: %s", profile, exc)
        return False
