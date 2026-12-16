"""Tests for zero-LLM execution logger and live [execution-log] blocked Kanban card."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace


def _make_plan_card(env, *, title: str, project_dir: Path, worktree_dir: Path, status: str = "ready"):
    conn = env.db.connection("default")
    body = (
        f"# {title}\n[review]\n\n"
        f"- **Plan:** [PLAN.MD](file://{(project_dir / '.superpowers/attachments/PLAN.MD').as_posix()})\n"
        f"- **Shared Worktree:** `{worktree_dir}`\n"
    )
    tid = env.db.create_task(
        conn,
        title=title,
        body=body,
        assignee="coder",
        created_by="user",
        workspace_kind="dir",
        workspace_path=str(worktree_dir),
    )
    if status != "ready":
        conn.execute("UPDATE tasks SET status = ? WHERE id = ?", (status, tid))
        conn.commit()
    return conn, tid


def test_activity_logger_writes_markdown_log_and_updates_blocked_card(fake_hermes_env, tmp_path):
    import activity

    project_dir = tmp_path / "demo_proj"
    worktree_dir = tmp_path / "demo_proj.worktrees" / "feat"
    project_dir.mkdir()
    worktree_dir.mkdir(parents=True)

    conn, tid = _make_plan_card(
        fake_hermes_env,
        title="[plan:demo] [Task 1/2] 01 Isolation [review]",
        project_dir=project_dir,
        worktree_dir=worktree_dir,
        status="running",
    )
    _make_plan_card(
        fake_hermes_env,
        title="[plan:demo] [Task 2/2] 02 Containment [review]",
        project_dir=project_dir,
        worktree_dir=worktree_dir,
        status="todo",
    )

    activity.record_event(
        conn,
        task_id=tid,
        event="worker_started",
        actor="coder",
        model="deepseek/deepseek-flash",
        summary="Starting implementation run",
        board="default",
    )
    activity.record_event(
        conn,
        task_id=tid,
        event="changes_requested",
        actor="reviewer",
        model="openai-codex/gpt-6.3-astra",
        summary="Fix ownership race before writes",
        board="default",
    )
    activity.record_event(
        conn,
        task_id=tid,
        event="mom_takeover",
        actor="superpowers",
        model="openai-codex/gpt-6.3-astra",
        summary="Escalated to Mom after 2 failed reviews",
        board="default",
    )

    # Complete markdown log file written under main project root (NOT worktree!)
    log_path = project_dir / ".superpowers" / "logs" / "execution-log.md"
    assert log_path.is_file()
    log_text = log_path.read_text(encoding="utf-8")
    assert "worker_started" in log_text
    assert "deepseek/deepseek-flash" in log_text
    assert "changes_requested" in log_text
    assert "openai-codex/gpt-6.3-astra" in log_text
    assert "mom_takeover" in log_text

    # Exactly one protected [execution-log] blocked card created & updated on the board
    tasks = fake_hermes_env.db.list_tasks(conn)
    log_cards = [t for t in tasks if "[execution-log]" in t.title]
    assert len(log_cards) == 1
    lc = log_cards[0]
    assert lc.status == "blocked"
    assert lc.block_kind == "needs_input"
    assert "[human]" in lc.title.lower()
    assert "[local-only]" in lc.title.lower()
    assert lc.assignee is None

    # Card body links to complete log, shows plan progress, latest card overview, and all steps/models
    body = lc.body or ""
    assert "execution-log.md" in body
    assert "file://" in body
    assert tid in body
    assert "01 Isolation" in body
    assert "deepseek/deepseek-flash" in body
    assert "openai-codex/gpt-6.3-astra" in body
    assert "mom_takeover" in body
    assert "Running `1`" in body
    assert "Todo `1`" in body


def test_hooks_log_worker_reviewer_and_escalation_models_automatically(
    fake_hermes_env, mock_ctx, tmp_path, monkeypatch
):
    import activity
    import bootstrap
    import escalation

    project_dir = tmp_path / "live_proj"
    worktree_dir = tmp_path / "live_proj.worktrees" / "v1"
    project_dir.mkdir()
    worktree_dir.mkdir(parents=True)
    conn, tid = _make_plan_card(
        fake_hermes_env,
        title="[plan:live] [Task 1/1] 01 Core [review]",
        project_dir=project_dir,
        worktree_dir=worktree_dir,
        status="running",
    )

    skills_dir = str(Path(__file__).resolve().parent.parent / "skills")
    pre_llm = bootstrap.make_pre_llm_hook(skills_dir, ctx=mock_ctx)

    # 1. Worker starts (DeepSeek)
    monkeypatch.setenv("HERMES_KANBAN_TASK", tid)
    monkeypatch.setenv("HERMES_KANBAN_BOARD", "default")
    monkeypatch.setenv("HERMES_PROFILE", "coder")
    pre_llm(session_id="w1", is_first_turn=True, model="deepseek-flash")

    # 2. Worker calls kanban_complete -> logs review_requested with remembered model
    activity.on_post_tool_call(
        tool_name="kanban_complete",
        args={"task_id": tid, "summary": "Implemented commit abc1234"},
        result='{"ok": true}',
        status="ok",
    )

    # 3. Reviewer starts (Astra) and requests changes
    conn.execute("UPDATE tasks SET status = 'review' WHERE id = ?", (tid,))
    conn.commit()
    monkeypatch.setenv("HERMES_PROFILE", "reviewer")
    pre_llm(session_id="r1", is_first_turn=True, model="gpt-6.3-astra")
    fake_hermes_env.db.request_changes(conn, tid, reason="Missing edge case test")
    activity.on_post_tool_call(
        tool_name="kanban_request_changes",
        args={"task_id": tid, "reason": "Missing edge case test"},
        result='{"ok": true}',
        status="ok",
    )

    # 4. Superpowers posts 1st-review Mom advice
    monkeypatch.setenv("HERMES_PROFILE", "coder")
    res = escalation.process_card_escalation(mock_ctx, conn, tid, board="default", in_hook=True)
    assert res["action"] == "mom_advice_posted"

    log_path = project_dir / ".superpowers" / "logs" / "execution-log.md"
    assert log_path.is_file()
    text = log_path.read_text(encoding="utf-8")
    assert "worker_started" in text
    assert "deepseek-flash" in text
    assert "review_requested" in text
    assert "review_started" in text
    assert "gpt-6.3-astra" in text
    assert "changes_requested" in text
    assert "mom_advice" in text
    assert "openrouter/deepseek/deepseek-v4.1-flash" in text


def test_sync_board_backfills_existing_cards_and_calling_mom_comments(fake_hermes_env, tmp_path):
    import activity

    project_dir = tmp_path / "bf_proj"
    worktree_dir = tmp_path / "bf_proj.worktrees" / "v64"
    project_dir.mkdir()
    worktree_dir.mkdir(parents=True)

    conn, tid = _make_plan_card(
        fake_hermes_env,
        title="[plan:v64] [Task 1/2] 01 Isolation [review]",
        project_dir=project_dir,
        worktree_dir=worktree_dir,
        status="ready",
    )
    fake_hermes_env.db.add_comment(
        conn,
        tid,
        "coder",
        "[architecture/critical_change] run 3 · gpt-6.3-astra (openai-codex): 1881 in / 119 out\nVerify cleanup.",
    )
    fake_hermes_env.db.request_changes(conn, tid, reason="Two ownership gaps remain")
    fake_hermes_env.db.set_model_override(conn, tid, "gpt-6.3-astra", provider="openai-codex")
    fake_hermes_env.db.complete_task(conn, tid, summary="Approved at 5d55e6a")

    out = activity.sync_board_log(board="default", project_dir=str(project_dir))
    assert out["ok"] is True
    assert out["events_synced"] >= 3
    log_path = Path(out["log_path"])
    assert log_path.is_file()
    text = log_path.read_text(encoding="utf-8")
    assert "calling_mom_advice" in text
    assert "gpt-6.3-astra" in text
    assert "changes_requested" in text
    assert "completed" in text

    # Running sync twice is idempotent (no duplicate events)
    out2 = activity.sync_board_log(board="default", project_dir=str(project_dir))
    assert out2["events_synced"] == 0
    assert out2["log_card_id"] == out["log_card_id"]
