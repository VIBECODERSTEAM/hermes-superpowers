"""Shared test fixtures mirroring Hermes Agent's Kanban SQLite schema and PluginContext."""

from __future__ import annotations

import contextlib
import json
import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Iterable, Optional

import pytest


@dataclass
class FakeTask:
    id: str
    title: str
    body: Optional[str] = None
    status: str = "ready"
    assignee: Optional[str] = None
    created_by: Optional[str] = None
    workspace_kind: Optional[str] = None
    workspace_path: Optional[str] = None
    model_override: Optional[str] = None
    provider_override: Optional[str] = None
    block_kind: Optional[str] = None
    block_reason: Optional[str] = None
    summary: Optional[str] = None
    current_run_id: int = 1
    created_at: int = 0
    updated_at: int = 0

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> "FakeTask":
        return cls(**{k: row[k] for k in cls.__dataclass_fields__ if k in row.keys()})


@dataclass
class FakeComment:
    id: int
    task_id: str
    author: str
    body: str
    created_at: int

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> "FakeComment":
        return cls(
            id=row["id"],
            task_id=row["task_id"],
            author=row["author"],
            body=row["body"],
            created_at=row["created_at"],
        )


@dataclass
class FakeEvent:
    id: int
    task_id: str
    kind: str
    payload: dict
    created_at: int
    run_id: Optional[int] = None

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> "FakeEvent":
        raw = row["payload"]
        payload = json.loads(raw) if raw else {}
        return cls(
            id=row["id"],
            task_id=row["task_id"],
            kind=row["kind"],
            payload=payload,
            created_at=row["created_at"],
            run_id=row["run_id"] if "run_id" in row.keys() else None,
        )


class FakeKanbanModule:
    """In-memory SQLite implementation matching real hermes_cli.kanban_db signatures."""

    def __init__(self) -> None:
        self._boards: dict[str, sqlite3.Connection] = {}
        self._current_board: str = "default"
        self._counter = 0
        self._clock = 1_700_000_000

    def _now(self) -> int:
        self._clock += 1
        return self._clock

    def _init_conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(":memory:", check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.executescript(
            """
            CREATE TABLE tasks (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                body TEXT,
                status TEXT NOT NULL,
                assignee TEXT,
                created_by TEXT,
                workspace_kind TEXT,
                workspace_path TEXT,
                model_override TEXT,
                provider_override TEXT,
                block_kind TEXT,
                block_reason TEXT,
                summary TEXT,
                current_run_id INTEGER DEFAULT 1,
                created_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL
            );
            CREATE TABLE task_links (
                parent_id TEXT NOT NULL,
                child_id TEXT NOT NULL,
                PRIMARY KEY (parent_id, child_id)
            );
            CREATE TABLE task_comments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_id TEXT NOT NULL,
                author TEXT NOT NULL,
                body TEXT NOT NULL,
                created_at INTEGER NOT NULL
            );
            CREATE TABLE task_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_id TEXT NOT NULL,
                kind TEXT NOT NULL,
                payload TEXT,
                created_at INTEGER NOT NULL,
                run_id INTEGER
            );
            CREATE TABLE task_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_id TEXT NOT NULL,
                summary TEXT,
                started_at INTEGER NOT NULL
            );
            """
        )
        return conn

    def connection(self, board: Optional[str] = None) -> sqlite3.Connection:
        slug = board or self._current_board or "default"
        if slug not in self._boards:
            self._boards[slug] = self._init_conn()
        return self._boards[slug]

    @contextlib.contextmanager
    def scoped_current_board(self, slug: str):
        prev = self._current_board
        self._current_board = slug or "default"
        try:
            yield
        finally:
            self._current_board = prev

    @contextlib.contextmanager
    def connect_closing(self, board: Optional[str] = None):
        # Keep in-memory DB alive across context exits during tests
        yield self.connection(board)

    def _record_event(
        self,
        conn: sqlite3.Connection,
        task_id: str,
        kind: str,
        payload: Optional[dict] = None,
        *,
        run_id: Optional[int] = None,
    ) -> int:
        cur = conn.execute(
            "INSERT INTO task_events (task_id, kind, payload, created_at, run_id) VALUES (?, ?, ?, ?, ?)",
            (task_id, kind, json.dumps(payload or {}), self._now(), run_id),
        )
        conn.commit()
        return int(cur.lastrowid)

    def create_task(
        self,
        conn: sqlite3.Connection,
        *,
        title: str,
        body: Optional[str] = None,
        assignee: Optional[str] = None,
        created_by: Optional[str] = None,
        workspace_kind: Optional[str] = None,
        workspace_path: Optional[str] = None,
        parents: Iterable[str] = (),
        model_override: Optional[str] = None,
        provider_override: Optional[str] = None,
        initial_status: str = "running",
        **kwargs: Any,
    ) -> str:
        if not title or not title.strip():
            raise ValueError("title is required")
        if initial_status not in {"running", "blocked"}:
            raise ValueError(f"invalid initial_status: {initial_status}")
        self._counter += 1
        task_id = f"t_{self._counter:04d}"
        parent_list = list(parents or ())
        if initial_status == "blocked":
            status = "blocked"
        else:
            incomplete_parents = [
                pid for pid in parent_list
                if (p := self.get_task(conn, pid)) is None or p.status not in {"done", "archived"}
            ]
            status = "todo" if incomplete_parents else "ready"
        now = self._now()
        conn.execute(
            """
            INSERT INTO tasks (
                id, title, body, status, assignee, created_by,
                workspace_kind, workspace_path, model_override, provider_override,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                task_id, title, body, status, assignee, created_by,
                workspace_kind, workspace_path, model_override, provider_override,
                now, now,
            ),
        )
        for pid in parent_list:
            conn.execute(
                "INSERT OR IGNORE INTO task_links (parent_id, child_id) VALUES (?, ?)",
                (pid, task_id),
            )
        conn.commit()
        self._record_event(conn, task_id, "created", {"status": status})
        return task_id

    def get_task(self, conn: sqlite3.Connection, task_id: str) -> Optional[FakeTask]:
        row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        return FakeTask.from_row(row) if row else None

    def list_tasks(
        self,
        conn: sqlite3.Connection,
        *,
        assignee: Optional[str] = None,
        status: Optional[str] = None,
        include_archived: bool = False,
        **kwargs: Any,
    ) -> list[FakeTask]:
        clauses: list[str] = []
        params: list[Any] = []
        if not include_archived:
            clauses.append("status != 'archived'")
        if assignee is not None:
            clauses.append("assignee = ?")
            params.append(assignee)
        if status is not None:
            clauses.append("status = ?")
            params.append(status)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = conn.execute(f"SELECT * FROM tasks {where} ORDER BY created_at ASC, id ASC", params).fetchall()
        return [FakeTask.from_row(r) for r in rows]

    def edit_task(
        self,
        conn: sqlite3.Connection,
        task_id: str,
        *,
        title: Optional[str] = None,
        body: Optional[str] = None,
        summary: Optional[str] = None,
        **kwargs: Any,
    ) -> bool:
        task = self.get_task(conn, task_id)
        if task is None:
            return False
        conn.execute(
            "UPDATE tasks SET title = ?, body = ?, summary = ?, updated_at = ? WHERE id = ?",
            (
                title if title is not None else task.title,
                body if body is not None else task.body,
                summary if summary is not None else task.summary,
                self._now(),
                task_id,
            ),
        )
        conn.commit()
        self._record_event(conn, task_id, "edited", {})
        return True

    def complete_task(
        self,
        conn: sqlite3.Connection,
        task_id: str,
        *,
        summary: Optional[str] = None,
        **kwargs: Any,
    ) -> bool:
        task = self.get_task(conn, task_id)
        if task is None:
            return False
        conn.execute(
            "UPDATE tasks SET status = 'done', block_kind = NULL, block_reason = NULL, summary = ?, updated_at = ? WHERE id = ?",
            (summary if summary is not None else task.summary, self._now(), task_id),
        )
        conn.commit()
        self._record_event(conn, task_id, "completed", {"summary": summary or ""})
        self.recompute_ready(conn)
        return True

    def block_task(
        self,
        conn: sqlite3.Connection,
        task_id: str,
        *,
        reason: Optional[str] = None,
        kind: Optional[str] = None,
        **kwargs: Any,
    ) -> bool:
        task = self.get_task(conn, task_id)
        if task is None:
            return False
        conn.execute(
            "UPDATE tasks SET status = 'blocked', block_kind = ?, block_reason = ?, updated_at = ? WHERE id = ?",
            (kind, reason, self._now(), task_id),
        )
        conn.commit()
        self._record_event(conn, task_id, "blocked", {"kind": kind, "reason": reason or ""})
        return True

    def unblock_task(self, conn: sqlite3.Connection, task_id: str) -> bool:
        task = self.get_task(conn, task_id)
        if task is None or task.status != "blocked":
            return False
        parents = self.parent_ids(conn, task_id)
        incomplete = [
            pid for pid in parents
            if (p := self.get_task(conn, pid)) is None or p.status not in {"done", "archived"}
        ]
        new_status = "todo" if incomplete else "ready"
        conn.execute(
            "UPDATE tasks SET status = ?, block_kind = NULL, block_reason = NULL, updated_at = ? WHERE id = ?",
            (new_status, self._now(), task_id),
        )
        conn.commit()
        self._record_event(conn, task_id, "unblocked", {"status": new_status})
        return True

    def set_model_override(
        self,
        conn: sqlite3.Connection,
        task_id: str,
        model: Optional[str],
        provider: Optional[str] = None,
    ) -> bool:
        task = self.get_task(conn, task_id)
        if task is None:
            return False
        if not model:
            model = None
            provider = None
        conn.execute(
            "UPDATE tasks SET model_override = ?, provider_override = ?, updated_at = ? WHERE id = ?",
            (model, provider, self._now(), task_id),
        )
        conn.commit()
        self._record_event(conn, task_id, "model_override_set", {"model": model, "provider": provider})
        return True

    def assign_task(
        self,
        conn: sqlite3.Connection,
        task_id: str,
        profile: Optional[str],
    ) -> bool:
        task = self.get_task(conn, task_id)
        if task is None:
            return False
        if task.status == "running":
            raise RuntimeError(f"cannot reassign {task_id}: currently running")
        conn.execute(
            "UPDATE tasks SET assignee = ?, updated_at = ? WHERE id = ?",
            (profile, self._now(), task_id),
        )
        conn.commit()
        self._record_event(conn, task_id, "assigned", {"assignee": profile})
        return True

    def reclaim_task(
        self,
        conn: sqlite3.Connection,
        task_id: str,
        *,
        reason: Optional[str] = None,
        signal_fn: Any = None,
    ) -> bool:
        task = self.get_task(conn, task_id)
        if task is None or task.status != "running":
            return False
        events = self.list_events(conn, task_id)
        claimed = [ev for ev in events if ev.kind == "claimed"]
        retry_status = (
            "review"
            if claimed and (claimed[-1].payload or {}).get("source_status") == "review"
            else "ready"
        )
        conn.execute(
            "UPDATE tasks SET status = ?, updated_at = ? WHERE id = ?",
            (retry_status, self._now(), task_id),
        )
        conn.commit()
        self._record_event(conn, task_id, "reclaimed", {"manual": True, "reason": reason or "", "retry_status": retry_status})
        return True

    def link_tasks(self, conn: sqlite3.Connection, parent_id: str, child_id: str) -> None:
        if parent_id == child_id:
            raise ValueError("cycle detected")
        conn.execute(
            "INSERT OR IGNORE INTO task_links (parent_id, child_id) VALUES (?, ?)",
            (parent_id, child_id),
        )
        conn.commit()
        self._record_event(conn, child_id, "linked", {"parent_id": parent_id})

    def parent_ids(self, conn: sqlite3.Connection, task_id: str) -> list[str]:
        rows = conn.execute(
            "SELECT parent_id FROM task_links WHERE child_id = ? ORDER BY parent_id ASC",
            (task_id,),
        ).fetchall()
        return [r["parent_id"] for r in rows]

    def child_ids(self, conn: sqlite3.Connection, task_id: str) -> list[str]:
        rows = conn.execute(
            "SELECT child_id FROM task_links WHERE parent_id = ? ORDER BY child_id ASC",
            (task_id,),
        ).fetchall()
        return [r["child_id"] for r in rows]

    def schedule_task(
        self,
        conn: sqlite3.Connection,
        task_id: str,
        *,
        reason: Optional[str] = None,
        until: Optional[str] = None,
        **kwargs: Any,
    ) -> bool:
        task = self.get_task(conn, task_id)
        if task is None or task.status not in {"todo", "ready", "running", "blocked"}:
            return False
        conn.execute(
            "UPDATE tasks SET status = 'scheduled', block_reason = ?, updated_at = ? WHERE id = ?",
            (reason, self._now(), task_id),
        )
        conn.commit()
        self._record_event(conn, task_id, "scheduled", {"reason": reason or "", "until": until or ""})
        return True

    def add_comment(self, conn: sqlite3.Connection, task_id: str, author: str, body: str) -> int:
        if not body or not body.strip():
            raise ValueError("comment body is required")
        cur = conn.execute(
            "INSERT INTO task_comments (task_id, author, body, created_at) VALUES (?, ?, ?, ?)",
            (task_id, author, body, self._now()),
        )
        conn.commit()
        self._record_event(conn, task_id, "commented", {"author": author})
        return int(cur.lastrowid)

    def list_comments(self, conn: sqlite3.Connection, task_id: str) -> list[FakeComment]:
        rows = conn.execute(
            "SELECT * FROM task_comments WHERE task_id = ? ORDER BY created_at ASC, id ASC",
            (task_id,),
        ).fetchall()
        return [FakeComment.from_row(r) for r in rows]

    def list_events(self, conn: sqlite3.Connection, task_id: str) -> list[FakeEvent]:
        rows = conn.execute(
            "SELECT * FROM task_events WHERE task_id = ? ORDER BY created_at ASC, id ASC",
            (task_id,),
        ).fetchall()
        return [FakeEvent.from_row(r) for r in rows]

    def request_changes(
        self,
        conn: sqlite3.Connection,
        task_id: str,
        *,
        reason: str,
        reviewer: str = "reviewer",
    ) -> tuple[bool, Optional[str]]:
        task = self.get_task(conn, task_id)
        if task is None:
            return False, "not found"
        self.add_comment(conn, task_id, reviewer, f"[review] Changes requested: {reason}")
        conn.execute(
            "UPDATE tasks SET status = 'ready', current_run_id = current_run_id + 1, updated_at = ? WHERE id = ?",
            (self._now(), task_id),
        )
        conn.commit()
        self._record_event(conn, task_id, "changes_requested", {"reason": reason})
        return True, None

    def recompute_ready(self, conn: sqlite3.Connection) -> int:
        promoted = 0
        rows = conn.execute("SELECT * FROM tasks WHERE status = 'todo'").fetchall()
        for row in rows:
            task = FakeTask.from_row(row)
            parents = self.parent_ids(conn, task.id)
            if all(
                (p := self.get_task(conn, pid)) is not None and p.status in {"done", "archived"}
                for pid in parents
            ):
                conn.execute(
                    "UPDATE tasks SET status = 'ready', updated_at = ? WHERE id = ?",
                    (self._now(), task.id),
                )
                conn.commit()
                self._record_event(conn, task.id, "promoted", {"status": "ready"})
                promoted += 1
        return promoted


class MockLlm:
    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.handler: Any = None
        self.default_text: str = "Fix the edge case noted by the reviewer and re-run pytest."

    def complete(self, messages, *, provider=None, model=None, max_tokens=None, timeout=None, purpose=None, **kwargs):
        call = {
            "messages": messages,
            "provider": provider,
            "model": model,
            "max_tokens": max_tokens,
            "timeout": timeout,
            "purpose": purpose,
        }
        self.calls.append(call)
        if self.handler is not None:
            return self.handler(**call)
        return SimpleNamespace(
            text=self.default_text,
            model=model or "mom-model",
            usage=SimpleNamespace(input_tokens=120, output_tokens=45, cost_usd=0.001),
        )


class MockPluginContext:
    """Mimics Hermes PluginContext (including strict Path checks on register_skill)."""

    def __init__(self) -> None:
        self._skills: dict[str, Path] = {}
        self._descriptions: dict[str, str] = {}
        self._tools: dict[str, dict] = {}
        self._hooks: dict[str, list] = {}
        self._commands: dict[str, dict] = {}
        self._cli_commands: dict[str, dict] = {}
        self.llm = MockLlm()
        self.dispatched_tools: list[tuple[str, dict]] = []
        self.dispatch_tool_handler: Any = None

    def register_skill(self, name: str, path: Path, description: str = "") -> None:
        if not isinstance(path, Path):
            raise AttributeError("register_skill requires a pathlib.Path")
        self._skills[name] = path
        self._descriptions[name] = description

    def register_tool(self, *, name: str, toolset: str, schema: dict, handler: Any, check_fn: Any = None, emoji: str = "", description: str = "") -> None:
        self._tools[name] = {
            "toolset": toolset,
            "schema": schema,
            "handler": handler,
            "check_fn": check_fn,
            "emoji": emoji,
            "description": description,
        }

    def register_hook(self, name: str, handler: Any) -> None:
        self._hooks.setdefault(name, []).append(handler)

    def register_command(self, name: str, handler: Any, *, description: str = "", args_hint: str = "") -> None:
        self._commands[name] = {
            "handler": handler,
            "description": description,
            "args_hint": args_hint,
        }

    def register_cli_command(self, *, name: str, help: str = "", setup_fn: Any = None, handler_fn: Any = None, description: str = "") -> None:
        self._cli_commands[name] = {
            "help": help,
            "setup_fn": setup_fn,
            "handler_fn": handler_fn,
            "description": description,
        }

    def dispatch_tool(self, name: str, args: dict) -> str:
        self.dispatched_tools.append((name, args))
        if self.dispatch_tool_handler is not None:
            return self.dispatch_tool_handler(name, args)
        return json.dumps({"ok": True})


@pytest.fixture
def fake_kanban_db() -> FakeKanbanModule:
    return FakeKanbanModule()


@pytest.fixture
def mock_ctx() -> MockPluginContext:
    return MockPluginContext()


@pytest.fixture
def sample_config() -> dict:
    return {
        "calling_mom": {
            "mom": {"provider": "openrouter", "model": "deepseek/deepseek-v4.1-flash"},
            "olymp": {"provider": "anthropic", "model": "claude-opus-5", "categories": ["architecture"]},
            "advisor": {"enabled": True, "boards": ["default", "coding"]},
            "review": {"marker": "[review]", "reviewer": "reviewer"},
            "verify": {"trusted_creators": ["user"], "allow": ["pytest", "python", "python3", "npm", "go", "cargo"]},
            "human_marker": "[human]",
            "local_only_marker": "[local-only]",
        },
        "plugins": {"hook_callback_timeout": 30.0},
        "superpowers": {},
    }


@pytest.fixture
def fake_hermes_env(monkeypatch, tmp_path, fake_kanban_db, sample_config):
    """Patch _hermes to run cleanly against in-memory SQLite + isolated state file."""
    import _hermes

    state_file = tmp_path / "superpowers-state.json"
    monkeypatch.setenv("SUPERPOWERS_STATE", str(state_file))
    profiles = {"coder", "reviewer", "default"}
    saved_configs: list[dict] = []

    monkeypatch.setattr(_hermes, "kb", fake_kanban_db)
    monkeypatch.setattr(_hermes, "kbc", fake_kanban_db)
    monkeypatch.setattr(_hermes, "ERROR", None)
    profile_configs: dict[str, dict] = {}
    monkeypatch.setattr(_hermes, "load_config", lambda: sample_config)
    monkeypatch.setattr(
        _hermes,
        "load_profile_config",
        lambda profile=None: profile_configs.get(profile, sample_config) if profile else sample_config,
    )

    def _save(cfg: dict) -> None:
        saved_configs.append(cfg)
        sample_config.clear()
        sample_config.update(cfg)

    monkeypatch.setattr(_hermes, "save_config", _save)
    monkeypatch.setattr(_hermes, "profile_exists", lambda name: name in profiles)
    monkeypatch.setattr(_hermes, "plugin_installed", lambda slug, profile=None: slug in {"superpowers", "calling-mom"})
    monkeypatch.setattr(_hermes, "hermes_data_dir", lambda: tmp_path)

    return SimpleNamespace(
        db=fake_kanban_db,
        config=sample_config,
        profile_configs=profile_configs,
        profiles=profiles,
        saved_configs=saved_configs,
        state_file=state_file,
        tmp_path=tmp_path,
    )
