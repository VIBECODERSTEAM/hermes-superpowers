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


def child_ids(conn: Any, task_id: str) -> list[str]:
    if not hasattr(kb, "child_ids"):
        return []
    return list(kb.child_ids(conn, task_id))


def schedule_task(conn: Any, task_id: str, *, until: str, reason: str = "") -> bool:
    if not hasattr(kb, "schedule_task"):
        return False
    return bool(kb.schedule_task(conn, task_id, reason=reason, until=until))


def current_board() -> str:
    if kb is not None and hasattr(kb, "get_current_board"):
        try:
            return str(kb.get_current_board() or "default")
        except Exception:
            pass
    return "default"


def assign_task(conn: Any, task_id: str, profile: str | None) -> bool:
    if not hasattr(kb, "assign_task"):
        return False
    return bool(kb.assign_task(conn, task_id, profile))


def set_model_override(
    conn: Any,
    task_id: str,
    model: str | None,
    provider: str | None = None,
) -> bool:
    return bool(kb.set_model_override(conn, task_id, model, provider=provider))


def _self_reclaim_noop_signal(_pid: int, _sig: int) -> None:
    """Signal stub for self-reclaim: avoids signalling the current worker PID or blocking on exit poll."""
    raise ProcessLookupError("self-reclaim handoff")


def reclaim_task_self(conn: Any, task_id: str, *, reason: str = "") -> bool:
    """Release the current worker's claim back to ``ready`` without signalling our own PID.

    Used when a running worker escalates its card to Mom in ``pre_llm_call`` (before spending
    any tokens) so the dispatcher immediately re-dispatches the card with the Mom model override.
    """
    if not hasattr(kb, "reclaim_task"):
        return False
    return bool(
        kb.reclaim_task(
            conn,
            task_id,
            reason=reason or "superpowers model escalation handoff",
            signal_fn=_self_reclaim_noop_signal,
        )
    )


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


def set_current_board(slug: str) -> bool:
    """Switch Hermes Kanban's active board to ``slug`` when supported."""
    if not has_kanban_db() or not slug or not hasattr(kb, "set_current_board"):
        return False
    try:
        kb.set_current_board(str(slug))
        return True
    except Exception as exc:
        logger.debug("superpowers: could not switch active board to %r: %s", slug, exc)
        return False


def register_board_in_calling_mom(slug: str) -> bool:
    """Append ``slug`` to enabled ``calling_mom.{advisor,answer}.boards`` lists in config.yaml (idempotent).

    Only updates sections that are not explicitly disabled and already use a ``boards`` list;
    never alters Mom/Alt-Mom/Olymp models or disabled sections.
    """
    clean = str(slug or "").strip()
    if not clean or clean.lower() == "default":
        return False
    try:
        raw = load_config()
        if not isinstance(raw, dict):
            return False
        import copy

        cfg = copy.deepcopy(raw)
        cm = cfg.get("calling_mom")
        if not isinstance(cm, dict):
            return False
        changed = False
        for section_name in ("advisor", "answer"):
            sec = cm.get(section_name)
            if not isinstance(sec, dict):
                continue
            if sec.get("enabled") is False:
                continue
            boards = sec.get("boards")
            if not isinstance(boards, list):
                continue
            if clean not in boards:
                sec["boards"] = [*boards, clean]
                changed = True
        if changed:
            save_config(cfg)
            return True
        return False
    except Exception as exc:
        logger.debug("superpowers: could not register board %r in calling_mom config: %s", clean, exc)
        return False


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
            set_current_board(req)
            register_board_in_calling_mom(req)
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
        set_current_board(proj_slug)
        register_board_in_calling_mom(proj_slug)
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
    footer: str | None = None,
) -> int | None:
    """Hermes's curses selector (arrow keys + `/` filter) with optional bottom footer.

    Returns row index or None if cancelled.
    """
    import sys
    import textwrap
    from hermes_cli import curses_ui

    try:
        sys.stdout.flush()
    except Exception:
        pass

    index: int
    footer_text = (footer or "").strip()
    if footer_text and all(
        hasattr(curses_ui, attr)
        for attr in (
            "_run_curses_menu",
            "_draw_title_and_hint",
            "_draw_plain_row",
            "_draw_radio_item",
            "_search_hint",
            "_addnstr",
            "_radio_numbered_fallback",
            "NAV_SELECT",
            "NAV_TOGGLE",
        )
    ):
        raw_lines = [line.strip() for line in footer_text.splitlines() if line.strip()]
        search_list = list(search) if search is not None else list(labels)

        def _wrapped_footer(max_x: int) -> list[str]:
            width = max(20, max_x - 4)
            wrapped: list[str] = []
            for line in raw_lines:
                wrapped.extend(textwrap.wrap(line, width=width) or [""])
            return wrapped

        def _draw_header(stdscr, max_y, max_x, search=None, back_enabled=False):
            hint = curses_ui._search_hint(search, True, "ENTER/SPACE select", "ESC cancel", back_enabled)
            curses_ui._draw_title_and_hint(stdscr, title, hint, max_x, hint_row=1)
            return 3

        def _draw_row(stdscr, y, i, is_cursor, max_x):
            radio = "●" if i == default else "○"
            arrow = "→" if is_cursor else " "
            prefix = f" {arrow} ({radio}) "
            curses_ui._draw_plain_row(stdscr, y, prefix, max_x, is_cursor=is_cursor)
            curses_ui._draw_radio_item(stdscr, y, len(prefix), labels[i], max_x, is_cursor=is_cursor)

        def _draw_footer(stdscr, max_y, max_x):
            import curses

            lines = _wrapped_footer(max_x)
            # Keep at least 6 rows for header + options; show footer right below the list / at bottom
            max_footer = max(0, max_y - 7)
            visible = lines[:max_footer]
            if not visible:
                return
            start_y = max(4, max_y - len(visible) - 1)
            for offset, line in enumerate(visible):
                y = start_y + offset
                if y < max_y - 1:
                    curses_ui._addnstr(stdscr, y, 2, line, max_x - 3, curses.A_DIM)

        def _on_action(action, cursor):
            return cursor if action in (curses_ui.NAV_SELECT, curses_ui.NAV_TOGGLE) else -1

        def _fallback():
            print(f"\n  {footer_text}\n")
            return curses_ui._radio_numbered_fallback(title, labels, default, -1)

        reserve_rows = min(8, len(raw_lines) + 3)
        index = curses_ui._run_curses_menu(
            initial_cursor=default,
            item_count=len(labels),
            draw_header=_draw_header,
            draw_row=_draw_row,
            on_action=_on_action,
            reserve_bottom=reserve_rows,
            draw_footer=_draw_footer,
            extra_color_pairs=True,
            fallback=_fallback,
            cancel_value=-1,
            searchable=True,
            search_labels=search_list,
        )
    else:
        index = curses_ui.curses_radiolist(
            title,
            labels,
            default,
            description=footer_text or None,
            searchable=True,
            search_labels=search,
            cancel_returns=-1,
        )

    curses_ui.flush_stdin()
    try:
        sys.stdout.flush()
    except Exception:
        pass
    return None if index < 0 else int(index)


def checkbox_menu(
    title: str,
    labels: list[str],
    selected_indices: list[int] | set[int] = (),
    search: list[str] | None = None,
    footer: str | None = None,
) -> list[int] | None:
    """Hermes's curses multi-select checkbox page (SPACE toggle, ENTER done, `/` filter) with bottom footer.

    Returns sorted selected indices, or ``None`` if cancelled (or if curses helpers are unavailable).
    """
    import sys
    import textwrap
    from hermes_cli import curses_ui

    required = (
        "_run_curses_menu",
        "_draw_title_and_hint",
        "_draw_plain_row",
        "_draw_radio_item",
        "_search_hint",
        "_addnstr",
        "_KEEP",
        "NAV_SELECT",
        "NAV_TOGGLE",
        "NAV_CANCEL",
        "NAV_INTERRUPT",
    )
    if not all(hasattr(curses_ui, attr) for attr in required):
        return None

    try:
        sys.stdout.flush()
    except Exception:
        pass

    n = len(labels)
    if n == 0:
        return []
    selected: set[int] = {int(i) for i in selected_indices if 0 <= int(i) < n}
    all_idx = n
    none_idx = n + 1
    row_labels = [*labels, "Select all", "Deselect all"]
    search_list = [*(list(search) if search is not None else list(labels)), "select all", "deselect all"]
    footer_text = (footer or "").strip()
    raw_lines = [line.strip() for line in footer_text.splitlines() if line.strip()]

    def _wrapped_footer(max_x: int) -> list[str]:
        width = max(20, max_x - 4)
        wrapped: list[str] = []
        for line in raw_lines:
            wrapped.extend(textwrap.wrap(line, width=width) or [""])
        return wrapped

    def _draw_header(stdscr, max_y, max_x, search=None, back_enabled=False):
        hint = curses_ui._search_hint(search, True, "SPACE toggle • ENTER done", "ESC cancel", back_enabled)
        header_title = f"{title} ({len(selected)}/{n} selected)"
        curses_ui._draw_title_and_hint(stdscr, header_title, hint, max_x, hint_row=1)
        return 3

    def _draw_row(stdscr, y, i, is_cursor, max_x):
        arrow = "→" if is_cursor else " "
        if i == all_idx:
            prefix = f" {arrow} [+] "
        elif i == none_idx:
            prefix = f" {arrow} [-] "
        else:
            box = "x" if i in selected else " "
            prefix = f" {arrow} [{box}] "
        curses_ui._draw_plain_row(stdscr, y, prefix, max_x, is_cursor=is_cursor)
        curses_ui._draw_radio_item(stdscr, y, len(prefix), row_labels[i], max_x, is_cursor=is_cursor)

    def _draw_footer(stdscr, max_y, max_x):
        import curses

        if not raw_lines:
            return
        lines = _wrapped_footer(max_x)
        max_footer = max(0, max_y - 7)
        visible = lines[:max_footer]
        if not visible:
            return
        start_y = max(4, max_y - len(visible) - 1)
        for offset, line in enumerate(visible):
            y = start_y + offset
            if y < max_y - 1:
                curses_ui._addnstr(stdscr, y, 2, line, max_x - 3, curses.A_DIM)

    def _on_action(action, cursor):
        if action in (curses_ui.NAV_CANCEL, curses_ui.NAV_INTERRUPT):
            return None
        if action == curses_ui.NAV_TOGGLE:
            if cursor == all_idx:
                selected.update(range(n))
            elif cursor == none_idx:
                selected.clear()
            elif 0 <= cursor < n:
                if cursor in selected:
                    selected.remove(cursor)
                else:
                    selected.add(cursor)
            return curses_ui._KEEP
        if action == curses_ui.NAV_SELECT:
            if cursor == all_idx:
                selected.update(range(n))
                return curses_ui._KEEP
            if cursor == none_idx:
                selected.clear()
                return curses_ui._KEEP
            return sorted(selected)
        return curses_ui._KEEP

    reserve_rows = min(8, len(raw_lines) + 3) if raw_lines else 2
    result = curses_ui._run_curses_menu(
        initial_cursor=0,
        item_count=len(row_labels),
        draw_header=_draw_header,
        draw_row=_draw_row,
        on_action=_on_action,
        reserve_bottom=reserve_rows,
        draw_footer=_draw_footer,
        extra_color_pairs=True,
        fallback=lambda: None,
        cancel_value=None,
        searchable=True,
        search_labels=search_list,
    )
    curses_ui.flush_stdin()
    try:
        sys.stdout.flush()
    except Exception:
        pass
    if result is None:
        return None
    return sorted({int(i) for i in result if 0 <= int(i) < n})


def text_prompt(
    title: str,
    default: str = "",
    footer: str | None = None,
) -> str | None:
    """Dedicated curses single-line visible text input page with bottom summary footer.

    Returns the entered string (stripped), or ``None`` if cancelled (ESC / Ctrl+C / non-TTY).
    """
    import sys
    import textwrap

    if not sys.stdin.isatty():
        return None
    try:
        import curses
        from hermes_cli import curses_ui
    except Exception:
        return None

    try:
        sys.stdout.flush()
    except Exception:
        pass

    footer_text = (footer or "").strip()
    raw_lines = [line.strip() for line in footer_text.splitlines() if line.strip()]
    buf = list(str(default or ""))
    result_holder: list[str | None] = [None]

    def _draw(stdscr):
        curses.curs_set(1)
        try:
            curses_ui._init_colors(curses, True)
        except Exception:
            pass
        while True:
            stdscr.clear()
            max_y, max_x = stdscr.getmaxyx()
            title_attr = curses.A_BOLD
            curses_ui._addnstr(stdscr, 0, 2, title, max(1, max_x - 3), title_attr)
            curses_ui._addnstr(stdscr, 1, 2, "Type value • ENTER confirm • CTRL+U clear • ESC cancel", max(1, max_x - 3), curses.A_DIM)
            text = "".join(buf)
            prompt_prefix = "> "
            avail = max(1, max_x - 4 - len(prompt_prefix))
            visible_text = text[-avail:] if len(text) > avail else text
            curses_ui._addnstr(stdscr, 3, 2, f"{prompt_prefix}{visible_text}", max(1, max_x - 3), curses.A_NORMAL)
            if raw_lines:
                width = max(20, max_x - 4)
                wrapped: list[str] = []
                for line in raw_lines:
                    wrapped.extend(textwrap.wrap(line, width=width) or [""])
                max_footer = max(0, max_y - 6)
                vis_footer = wrapped[:max_footer]
                start_y = max(5, max_y - len(vis_footer) - 1)
                for offset, line in enumerate(vis_footer):
                    y = start_y + offset
                    if y < max_y - 1:
                        curses_ui._addnstr(stdscr, y, 2, line, max(1, max_x - 3), curses.A_DIM)
            try:
                stdscr.move(3, min(max_x - 1, 2 + len(prompt_prefix) + len(visible_text)))
            except curses.error:
                pass
            stdscr.refresh()
            ch = stdscr.getch()
            if ch == 27:  # ESC
                result_holder[0] = None
                return
            if ch in (curses.KEY_ENTER, 10, 13):
                result_holder[0] = "".join(buf).strip()
                return
            if ch in (curses.KEY_BACKSPACE, 127, 8):
                if buf:
                    buf.pop()
            elif ch == 21:  # Ctrl+U
                buf.clear()
            elif ch == 3:  # Ctrl+C
                result_holder[0] = None
                return
            elif 32 <= ch < 127:
                buf.append(chr(ch))

    try:
        curses.wrapper(_draw)
    except (KeyboardInterrupt, curses.error):
        return None
    finally:
        try:
            curses_ui.flush_stdin()
            sys.stdout.flush()
        except Exception:
            pass
    return result_holder[0]


def summary_menu(
    title: str,
    summary_lines: list[str],
    options: list[str],
    default: int = 0,
    footer: str | None = None,
) -> int | None:
    """Dedicated curses summary screen showing grouped lines above selectable action rows."""
    import sys
    import textwrap

    if not sys.stdin.isatty():
        return None
    try:
        import curses
        from hermes_cli import curses_ui
    except Exception:
        return None

    try:
        sys.stdout.flush()
    except Exception:
        pass

    if not options:
        return None
    cursor = max(0, min(default, len(options) - 1))
    footer_text = (footer or "").strip()
    footer_lines = [line.strip() for line in footer_text.splitlines() if line.strip()]
    result_holder: list[int | None] = [None]

    def _draw(stdscr):
        nonlocal cursor
        try:
            curses.curs_set(0)
        except curses.error:
            pass
        try:
            curses_ui._init_colors(curses, True)
        except Exception:
            pass
        scroll = 0
        while True:
            stdscr.clear()
            max_y, max_x = stdscr.getmaxyx()
            width = max(20, max_x - 4)
            curses_ui._addnstr(stdscr, 0, 2, title, max(1, max_x - 3), curses.A_BOLD)
            curses_ui._addnstr(
                stdscr, 1, 2, "↑/↓ move • PgUp/PgDn scroll summary • ENTER select • ESC cancel",
                max(1, max_x - 3), curses.A_DIM,
            )

            wrapped_summary: list[str] = []
            for raw in summary_lines:
                if not raw.strip():
                    wrapped_summary.append("")
                else:
                    wrapped_summary.extend(textwrap.wrap(raw, width=width) or [""])

            wrapped_footer: list[str] = []
            for raw in footer_lines:
                wrapped_footer.extend(textwrap.wrap(raw, width=width) or [""])

            reserve_bottom = len(options) + 2 + (len(wrapped_footer) + 1 if wrapped_footer else 0)
            body_start = 3
            body_height = max(1, max_y - body_start - reserve_bottom)
            max_scroll = max(0, len(wrapped_summary) - body_height)
            scroll = max(0, min(scroll, max_scroll))

            for offset in range(body_height):
                idx = scroll + offset
                if idx >= len(wrapped_summary):
                    break
                line = wrapped_summary[idx]
                attr = curses.A_BOLD if (line and not line.startswith(" ")) else curses.A_NORMAL
                curses_ui._addnstr(stdscr, body_start + offset, 2, line, max(1, max_x - 3), attr)

            opt_start = body_start + body_height + 1
            for i, label in enumerate(options):
                y = opt_start + i
                if y >= max_y - 1:
                    break
                is_cur = (i == cursor)
                arrow = "→" if is_cur else " "
                radio = "●" if i == default else "○"
                prefix = f" {arrow} ({radio}) {label}"
                attr = curses.A_REVERSE if is_cur else curses.A_NORMAL
                curses_ui._addnstr(stdscr, y, 1, prefix, max(1, max_x - 2), attr)

            if wrapped_footer:
                fstart = opt_start + len(options) + 1
                for offset, line in enumerate(wrapped_footer):
                    y = fstart + offset
                    if y < max_y - 1:
                        curses_ui._addnstr(stdscr, y, 2, line, max(1, max_x - 3), curses.A_DIM)

            stdscr.refresh()
            ch = stdscr.getch()
            if ch in (27, 3):  # ESC / Ctrl+C
                result_holder[0] = None
                return
            if ch in (curses.KEY_UP, ord("k")):
                cursor = (cursor - 1) % len(options)
            elif ch in (curses.KEY_DOWN, ord("j")):
                cursor = (cursor + 1) % len(options)
            elif ch == curses.KEY_PPAGE:
                scroll = max(0, scroll - max(1, body_height // 2))
            elif ch == curses.KEY_NPAGE:
                scroll = min(max_scroll, scroll + max(1, body_height // 2))
            elif ch in (curses.KEY_ENTER, 10, 13):
                result_holder[0] = cursor
                return

    try:
        curses.wrapper(_draw)
    except (KeyboardInterrupt, curses.error):
        return None
    finally:
        try:
            curses_ui.flush_stdin()
            sys.stdout.flush()
        except Exception:
            pass
    return result_holder[0]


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


def _has_frozen_worker_config() -> bool:
    """True when running inside a Hermes managed worker whose ``load_config()`` is frozen."""
    try:
        from agent.safe_worker_policy import worker_config_snapshot

        if worker_config_snapshot() is not None:
            return True
    except Exception:
        pass
    try:
        from hermes_cli.config import _worker_config_snapshot

        return _worker_config_snapshot() is not None
    except Exception:
        return False


def load_profile_config(profile: str | None = None) -> dict[str, Any]:
    """Load config.yaml for a specific Hermes profile (or the active profile when None).

    Inside a managed worker, Hermes binds a process-wide frozen config snapshot so
    ``load_config()`` always returns the active worker's config even under ``scope_profile``.
    For cross-profile reads in that environment (e.g., ``reviewer`` inspecting the assignee's
    ``deepseek_offpeak_only`` and default model), read the target profile's ``config.yaml``
    directly via ``read_user_config_raw``.
    """
    requested = (profile or "").strip()
    if requested and requested.lower() != current_profile().lower() and _has_frozen_worker_config():
        try:
            from hermes_cli.config import read_user_config_raw
            from hermes_cli.profiles import get_profile_dir

            cfg_path = Path(get_profile_dir(requested)) / "config.yaml"
            data = read_user_config_raw(cfg_path)
            return data if isinstance(data, dict) else {}
        except Exception:
            pass
    with scope_profile(requested or None):
        return load_config()


def save_profile_config(cfg: dict[str, Any], profile: str | None = None) -> None:
    """Save config.yaml for a specific Hermes profile (or the active profile when None)."""
    with scope_profile(profile):
        save_config(cfg)


def profile_dir(profile: str | None = None) -> Path:
    """Return the HERMES_HOME directory for ``profile`` (or the active profile when None)."""
    target_profile = (profile or "").strip() or current_profile()
    try:
        from hermes_cli.profiles import get_profile_dir

        return Path(get_profile_dir(target_profile))
    except Exception:
        if target_profile != "default":
            home = os.environ.get("HERMES_HOME", "").strip()
            if home and target_profile == current_profile():
                return Path(home)
            return Path.home() / ".hermes" / "profiles" / target_profile
        try:
            from hermes_constants import get_default_hermes_root

            return Path(get_default_hermes_root())
        except Exception:
            return Path.home() / ".hermes"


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


def get_current_session_id() -> str:
    """Return the active Hermes session id when executing inside a turn, else empty string."""
    try:
        from gateway.session_context import get_current_session_id as _get_sid

        return str(_get_sid() or "").strip()
    except Exception:
        return ""
