"""Tests for Superpowers review-failure escalation, Mom takeover, and zero-LLM activity logging."""

from __future__ import annotations

from pathlib import Path


def _create_impl_card(env, title="[plan:demo] [Task 1/2] Build auth [review]", body="Build auth\nverify: pytest"):
    conn = env.db.connection("default")
    tid = env.db.create_task(
        conn,
        title=title,
        body=body,
        assignee="coder",
        created_by="user",
        workspace_kind="dir",
        workspace_path="/tmp/wt",
    )
    return conn, tid


def test_first_failed_review_returns_directly_to_worker_with_zero_llm_calls(fake_hermes_env, mock_ctx):
    import escalation

    conn, tid = _create_impl_card(fake_hermes_env)
    fake_hermes_env.db.request_changes(conn, tid, reason="Missing edge case for empty token")

    result = escalation.process_card_escalation(mock_ctx, conn, tid, board="default", in_hook=True)
    assert result["action"] == "worker_retry_allowed"
    assert result["active_rejections"] == 1
    assert mock_ctx.llm.calls == []

    # Worker keeps execution (no model_override takeover, no redundant Mom advice comment)
    task = fake_hermes_env.db.get_task(conn, tid)
    assert task.model_override is None
    comments = fake_hermes_env.db.list_comments(conn, tid)
    assert not any("[superpowers/mom-advice:" in c.body for c in comments)


def test_second_failed_review_pins_mom_model_on_same_card(fake_hermes_env, mock_ctx):
    import escalation

    conn, tid = _create_impl_card(fake_hermes_env)
    fake_hermes_env.db.request_changes(conn, tid, reason="Attempt 1 bug")
    res1 = escalation.process_card_escalation(mock_ctx, conn, tid, board="default")
    assert res1["action"] == "worker_retry_allowed"
    assert fake_hermes_env.db.get_task(conn, tid).model_override is None

    fake_hermes_env.db.request_changes(conn, tid, reason="Attempt 2 still buggy")
    res2 = escalation.process_card_escalation(mock_ctx, conn, tid, board="default")
    assert res2["action"] == "escalated_to_mom"
    assert mock_ctx.llm.calls == []

    task = fake_hermes_env.db.get_task(conn, tid)
    assert task.model_override == "deepseek/deepseek-v4.1-flash"
    assert task.provider_override == "openrouter"
    assert len(fake_hermes_env.db.list_tasks(conn)) == 1  # single card, zero duplicates
    assert any("[superpowers/review-escalation:" in c.body for c in fake_hermes_env.db.list_comments(conn, tid))


def test_existing_model_override_is_never_overwritten(fake_hermes_env, mock_ctx):
    import escalation

    conn, tid = _create_impl_card(fake_hermes_env, title="[plan:demo] [Task 1/1] Critical [crit] [review]")
    fake_hermes_env.db.set_model_override(conn, tid, "custom/override-model", provider="anthropic")
    fake_hermes_env.db.request_changes(conn, tid, reason="Reject 1")
    fake_hermes_env.db.request_changes(conn, tid, reason="Reject 2")

    res = escalation.process_card_escalation(mock_ctx, conn, tid, board="default")
    assert res["action"] != "escalated_to_mom"
    task = fake_hermes_env.db.get_task(conn, tid)
    assert task.model_override == "custom/override-model"
    assert task.provider_override == "anthropic"


def test_mom_first_review_failure_does_not_auto_block_and_nudges_native_second_opinion(
    fake_hermes_env, mock_ctx, monkeypatch
):
    import escalation

    conn, tid = _create_impl_card(fake_hermes_env)
    fake_hermes_env.db.request_changes(conn, tid, reason="W1")
    fake_hermes_env.db.request_changes(conn, tid, reason="W2")
    escalation.process_card_escalation(mock_ctx, conn, tid, board="default")

    # Mom fails first review -> MUST NOT auto-block!
    fake_hermes_env.db.request_changes(conn, tid, reason="Mom attempt 1 gap")
    res = escalation.process_card_escalation(mock_ctx, conn, tid, board="default")
    assert res["action"] == "awaiting_native_advisory"
    assert fake_hermes_env.db.get_task(conn, tid).status == "ready"

    monkeypatch.setenv("HERMES_KANBAN_TASK", tid)
    monkeypatch.setenv("HERMES_KANBAN_BOARD", "default")
    monkeypatch.setenv("HERMES_PROFILE", "coder")
    patched = escalation.on_tool_result(mock_ctx, tool_name="kanban_show", args={}, result='{"id": "t_0001"}', status="ok")
    assert patched is not None
    assert "second_opinion" in patched


def test_mom_blocks_for_human_only_after_advisory_escalation_and_cap(fake_hermes_env, mock_ctx):
    import escalation

    conn, tid = _create_impl_card(fake_hermes_env)
    fake_hermes_env.db.request_changes(conn, tid, reason="W1")
    fake_hermes_env.db.request_changes(conn, tid, reason="W2")
    escalation.process_card_escalation(mock_ctx, conn, tid, board="default")

    # Mom fails 2 reviews WITHOUT native advisory yet -> still waits for advisory!
    fake_hermes_env.db.request_changes(conn, tid, reason="M1")
    fake_hermes_env.db.request_changes(conn, tid, reason="M2")
    res_before = escalation.process_card_escalation(mock_ctx, conn, tid, board="default")
    assert res_before["action"] == "awaiting_native_advisory"
    assert fake_hermes_env.db.get_task(conn, tid).status == "ready"

    # Now calling-mom's native second_opinion / Olymp advisory comment lands
    fake_hermes_env.db.add_comment(
        conn, tid, "coder", "[architecture/second_opinion] run 4 · claude-opus-5 (anthropic, olymp): use transactional lock"
    )
    res_after = escalation.process_card_escalation(mock_ctx, conn, tid, board="default")
    assert res_after["action"] == "blocked_for_human"
    task = fake_hermes_env.db.get_task(conn, tid)
    assert task.status == "blocked"
    assert task.block_kind == "needs_input"


def test_routine_human_comments_do_not_reset_but_explicit_human_resume_resets_counters_preserving_history(
    fake_hermes_env, mock_ctx
):
    import escalation

    conn, tid = _create_impl_card(fake_hermes_env)
    fake_hermes_env.db.request_changes(conn, tid, reason="Reject 1")
    # Automated comments AND routine human questions/comments MUST NOT reset active_rejections
    fake_hermes_env.db.add_comment(conn, tid, "advisor", "bot note")
    fake_hermes_env.db.add_comment(conn, tid, "calling-mom", "[stalled] check")
    fake_hermes_env.db.add_comment(conn, tid, "user", "Quick question: did we check Safari?")

    info = escalation.analyze_card_reviews(
        fake_hermes_env.db.get_task(conn, tid),
        fake_hermes_env.db.list_comments(conn, tid),
        fake_hermes_env.db.list_events(conn, tid),
        mom_model="deepseek/deepseek-v4.1-flash",
        reviewer_profile="reviewer",
    )
    assert info["active_rejections"] == 1

    # Explicit human resume/retry intervention (manual unblock OR /retry directive) resets counters while keeping history
    fake_hermes_env.db.block_task(conn, tid, reason="paused for human", kind="needs_input")
    fake_hermes_env.db.unblock_task(conn, tid)

    info_after_unblock = escalation.analyze_card_reviews(
        fake_hermes_env.db.get_task(conn, tid),
        fake_hermes_env.db.list_comments(conn, tid),
        fake_hermes_env.db.list_events(conn, tid),
        mom_model="deepseek/deepseek-v4.1-flash",
        reviewer_profile="reviewer",
    )
    assert info_after_unblock["active_rejections"] == 0
    assert len(fake_hermes_env.db.list_comments(conn, tid)) >= 4  # full history preserved!

    # Also verify explicit human /retry comment resets after another rejection
    fake_hermes_env.db.request_changes(conn, tid, reason="Reject 2")
    fake_hermes_env.db.add_comment(conn, tid, "user", "/retry Please use the v2 schema now.")
    info_after_retry_cmd = escalation.analyze_card_reviews(
        fake_hermes_env.db.get_task(conn, tid),
        fake_hermes_env.db.list_comments(conn, tid),
        fake_hermes_env.db.list_events(conn, tid),
        mom_model="deepseek/deepseek-v4.1-flash",
        reviewer_profile="reviewer",
    )
    assert info_after_retry_cmd["active_rejections"] == 0


def test_human_and_local_only_cards_are_never_escalated_and_decision_card_stays_held(fake_hermes_env, mock_ctx):
    import escalation

    conn = fake_hermes_env.db.connection("default")
    final_id = fake_hermes_env.db.create_task(
        conn, title="[plan:p1] [Final Review] Review [crit] [review]", body="Review", assignee="coder"
    )
    dec_id = fake_hermes_env.db.create_task(
        conn,
        title="[plan:p1] [Decision] [human] [local-only] Implementation & Review Complete",
        body="Choose branch action",
        assignee=None,
        parents=[final_id],
        initial_status="blocked",
    )
    fake_hermes_env.db.block_task(conn, dec_id, reason="waiting", kind="needs_input")

    # Complete Final Review -> enforce_human_decision_cards keeps Decision blocked with clear ready notice
    fake_hermes_env.db.complete_task(conn, final_id, summary="all clean")
    held = escalation.enforce_human_decision_cards(conn, board="default")
    assert dec_id in held
    dec = fake_hermes_env.db.get_task(conn, dec_id)
    assert dec.status == "blocked"
    assert dec.block_kind == "needs_input"
    assert any("ready for your final branch decision" in c.body.lower() for c in fake_hermes_env.db.list_comments(conn, dec_id))

    # Protected card never triggers model override
    res = escalation.process_card_escalation(mock_ctx, conn, dec_id, board="default")
    assert res["action"] == "skipped_protected"
    assert mock_ctx.llm.calls == []


def test_calling_mom_automated_unblock_with_intervening_comment_does_not_reset_but_you_via_calling_mom_does(
    fake_hermes_env, mock_ctx
):
    import escalation

    conn, tid = _create_impl_card(fake_hermes_env)
    fake_hermes_env.db.request_changes(conn, tid, reason="Reject 1")
    fake_hermes_env.db.block_task(conn, tid, reason="worker capability", kind="capability")
    # calling-mom pins model, adds escalation comment, THEN unblocks -> automated unblock must NOT reset!
    fake_hermes_env.db.set_model_override(conn, tid, "deepseek/deepseek-v4.1-flash", provider="openrouter")
    fake_hermes_env.db.add_comment(conn, tid, "escalation", "Escalated to deepseek/deepseek-v4.1-flash — blocked.")
    fake_hermes_env.db.unblock_task(conn, tid)

    info = escalation.analyze_card_reviews(
        fake_hermes_env.db.get_task(conn, tid),
        fake_hermes_env.db.list_comments(conn, tid),
        fake_hermes_env.db.list_events(conn, tid),
        mom_model="deepseek/deepseek-v4.1-flash",
        reviewer_profile="reviewer",
    )
    assert info["active_rejections"] == 1

    # Explicit [you via calling-mom] brief answer DOES reset counters while preserving history
    fake_hermes_env.db.add_comment(conn, tid, "calling-mom", "[you via calling-mom] Proceed with schema v2.")
    info2 = escalation.analyze_card_reviews(
        fake_hermes_env.db.get_task(conn, tid),
        fake_hermes_env.db.list_comments(conn, tid),
        fake_hermes_env.db.list_events(conn, tid),
        mom_model="deepseek/deepseek-v4.1-flash",
        reviewer_profile="reviewer",
    )
    assert info2["active_rejections"] == 0


def test_enforce_human_decision_cards_uses_configured_human_marker(fake_hermes_env):
    import escalation

    fake_hermes_env.config["calling_mom"]["human_marker"] = "[owner]"
    conn = fake_hermes_env.db.connection("default")
    final_id = fake_hermes_env.db.create_task(
        conn, title="[plan:p2] [Final Review] Review [crit] [review]", body="Review", assignee="coder"
    )
    dec_id = fake_hermes_env.db.create_task(
        conn,
        title="[plan:p2] [Decision] [owner] [local-only] Choose Branch Action",
        body="Choose",
        assignee=None,
        parents=[final_id],
        initial_status="blocked",
    )
    fake_hermes_env.db.block_task(conn, dec_id, reason="waiting", kind="needs_input")
    fake_hermes_env.db.complete_task(conn, final_id, summary="clean")

    held = escalation.enforce_human_decision_cards(conn, board="default")
    assert dec_id in held


def test_worker_pre_llm_escalates_to_mom_and_reclaims_on_second_review_failure(
    fake_hermes_env, mock_ctx, monkeypatch
):
    import bootstrap

    conn, tid = _create_impl_card(fake_hermes_env, title="[plan:mp] [Task 1/2] Build [review]")
    # Simulate two review rejections where gateway dispatcher did not run superpowers hooks
    fake_hermes_env.db.request_changes(conn, tid, reason="First rejection")
    fake_hermes_env.db.request_changes(conn, tid, reason="Second rejection")
    # Dispatcher claimed the card as running under the regular worker model (no override yet)
    conn.execute("UPDATE tasks SET status = 'running' WHERE id = ?", (tid,))
    conn.commit()

    monkeypatch.setenv("HERMES_KANBAN_TASK", tid)
    monkeypatch.setenv("HERMES_KANBAN_BOARD", "default")
    monkeypatch.setenv("HERMES_PROFILE", "coder")

    skills_dir = str(Path(__file__).resolve().parent.parent / "skills")
    hook = bootstrap.make_pre_llm_hook(skills_dir, ctx=mock_ctx)
    verdict = hook(session_id="run-7", is_first_turn=True)
    assert isinstance(verdict, dict)
    assert verdict.get("action") == "block"
    assert "Mom" in verdict.get("message", "")

    task = fake_hermes_env.db.get_task(conn, tid)
    assert task.model_override == "deepseek/deepseek-v4.1-flash"
    assert task.provider_override == "openrouter"
    assert task.status == "ready"
    comments = fake_hermes_env.db.list_comments(conn, tid)
    assert any("[superpowers/review-escalation:rev-" in c.body for c in comments)

    # Next tick dispatches Mom on the same card (status=running, model_override=mom) -> proceeds normally
    conn.execute("UPDATE tasks SET status = 'running' WHERE id = ?", (tid,))
    conn.commit()
    verdict_mom = hook(session_id="run-8", is_first_turn=True)
    assert isinstance(verdict_mom, dict)
    assert "context" in verdict_mom
    assert verdict_mom.get("action") != "block"
    assert fake_hermes_env.db.get_task(conn, tid).status == "running"


def test_worker_pre_llm_blocks_for_human_after_repeated_mom_failures(
    fake_hermes_env, mock_ctx, monkeypatch
):
    import bootstrap

    fake_hermes_env.config["calling_mom"]["advisor"]["enabled"] = False
    conn, tid = _create_impl_card(fake_hermes_env, title="[plan:mp] [Task 2/2] Hard [review]")
    fake_hermes_env.db.set_model_override(conn, tid, "deepseek/deepseek-v4.1-flash", provider="openrouter")
    fake_hermes_env.db.request_changes(conn, tid, reason="Mom rejection 1")
    fake_hermes_env.db.request_changes(conn, tid, reason="Mom rejection 2")
    conn.execute("UPDATE tasks SET status = 'running' WHERE id = ?", (tid,))
    conn.commit()

    monkeypatch.setenv("HERMES_KANBAN_TASK", tid)
    monkeypatch.setenv("HERMES_KANBAN_BOARD", "default")
    monkeypatch.setenv("HERMES_PROFILE", "coder")

    skills_dir = str(Path(__file__).resolve().parent.parent / "skills")
    hook = bootstrap.make_pre_llm_hook(skills_dir, ctx=mock_ctx)
    verdict = hook(session_id="run-10", is_first_turn=True)
    assert isinstance(verdict, dict)
    assert verdict.get("action") == "block"
    task = fake_hermes_env.db.get_task(conn, tid)
    assert task.status == "blocked"
    assert task.block_kind == "needs_input"


def _make_plan_card_for_log(env, *, title: str, project_dir, worktree_dir, status: str = "ready"):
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

    conn, tid = _make_plan_card_for_log(
        fake_hermes_env,
        title="[plan:demo] [Task 1/2] 01 Isolation [review]",
        project_dir=project_dir,
        worktree_dir=worktree_dir,
        status="running",
    )
    _make_plan_card_for_log(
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
        event="review_finished [CHANGES_REQUESTED]",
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

    log_path = project_dir / ".superpowers" / "logs" / "execution-log.md"
    assert log_path.is_file()
    log_text = log_path.read_text(encoding="utf-8")
    assert "worker_started" in log_text
    assert "deepseek/deepseek-flash" in log_text
    assert "review_finished [CHANGES_REQUESTED]" in log_text
    assert "openai-codex/gpt-6.3-astra" in log_text
    assert "mom_takeover" in log_text

    tasks = fake_hermes_env.db.list_tasks(conn)
    log_cards = [t for t in tasks if "[execution-log]" in t.title]
    assert len(log_cards) == 1
    lc = log_cards[0]
    assert lc.status == "blocked"
    assert lc.block_kind == "needs_input"
    assert "[human]" in lc.title.lower()
    assert "[local-only]" in lc.title.lower()
    assert lc.assignee is None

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


def test_hooks_log_worker_reviewer_and_mom_takeover_models_automatically(
    fake_hermes_env, mock_ctx, tmp_path, monkeypatch
):
    import activity
    import bootstrap
    import escalation

    project_dir = tmp_path / "live_proj"
    worktree_dir = tmp_path / "live_proj.worktrees" / "v1"
    project_dir.mkdir()
    worktree_dir.mkdir(parents=True)
    conn, tid = _make_plan_card_for_log(
        fake_hermes_env,
        title="[plan:live] [Task 1/1] 01 Core [review]",
        project_dir=project_dir,
        worktree_dir=worktree_dir,
        status="running",
    )

    skills_dir = str(Path(__file__).resolve().parent.parent / "skills")
    pre_llm = bootstrap.make_pre_llm_hook(skills_dir, ctx=mock_ctx)

    monkeypatch.setenv("HERMES_KANBAN_TASK", tid)
    monkeypatch.setenv("HERMES_KANBAN_BOARD", "default")
    monkeypatch.setenv("HERMES_PROFILE", "coder")
    pre_llm(session_id="w1", is_first_turn=True, model="deepseek-flash")

    activity.on_post_tool_call(
        tool_name="kanban_complete",
        args={"task_id": tid, "summary": "Implemented commit abc1234"},
        result='{"ok": true}',
        status="ok",
    )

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

    # After 1st rejection -> worker retries directly; after 2nd rejection -> Mom takeover logged!
    monkeypatch.setenv("HERMES_PROFILE", "coder")
    res1 = escalation.process_card_escalation(mock_ctx, conn, tid, board="default", in_hook=True)
    assert res1["action"] == "worker_retry_allowed"
    fake_hermes_env.db.request_changes(conn, tid, reason="Still missing test")
    res2 = escalation.process_card_escalation(mock_ctx, conn, tid, board="default", in_hook=True)
    assert res2["action"] == "escalated_to_mom"

    log_path = project_dir / ".superpowers" / "logs" / "execution-log.md"
    assert log_path.is_file()
    text = log_path.read_text(encoding="utf-8")
    assert "worker_started" in text
    assert "deepseek-flash" in text
    assert "worker_finished [OK -> review]" in text
    assert "review_started" in text
    assert "gpt-6.3-astra" in text
    assert "review_finished [CHANGES_REQUESTED]" in text
    assert "mom_takeover" in text
    assert "openrouter/deepseek/deepseek-v4.1-flash" in text


def test_sync_board_backfills_existing_cards_and_calling_mom_comments(fake_hermes_env, tmp_path):
    import activity

    project_dir = tmp_path / "bf_proj"
    worktree_dir = tmp_path / "bf_proj.worktrees" / "v64"
    project_dir.mkdir()
    worktree_dir.mkdir(parents=True)

    conn, tid = _make_plan_card_for_log(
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
    assert "calling_mom_advice (mid-run)" in text
    assert "gpt-6.3-astra" in text
    assert "review_finished [CHANGES_REQUESTED]" in text
    assert "review_finished [APPROVED]" in text

    out2 = activity.sync_board_log(board="default", project_dir=str(project_dir))
    assert out2["events_synced"] == 0
    assert out2["log_card_id"] == out["log_card_id"]


def test_sync_board_backfills_claimed_runs_as_worker_started_and_review_started(fake_hermes_env, tmp_path):
    import activity

    project_dir = tmp_path / "claim_proj"
    worktree_dir = tmp_path / "claim_proj.worktrees" / "v64"
    project_dir.mkdir()
    worktree_dir.mkdir(parents=True)

    conn, tid = _make_plan_card_for_log(
        fake_hermes_env,
        title="[plan:v64] [Task 2/2] 02 Containment [review]",
        project_dir=project_dir,
        worktree_dir=worktree_dir,
        status="running",
    )
    fake_hermes_env.db._record_event(conn, tid, "claimed", {"run_id": 12})
    fake_hermes_env.db._record_event(conn, tid, "crashed", {"error": "worker process exited 1"})
    fake_hermes_env.db._record_event(conn, tid, "claimed", {"run_id": 13, "source_status": "review"})

    out = activity.sync_board_log(board="default", project_dir=str(project_dir))
    assert out["ok"] is True
    text = Path(out["log_path"]).read_text(encoding="utf-8")
    assert "worker_started" in text
    assert "run #12" in text
    assert "worker_finished [ERROR: crashed]" in text
    assert "review_started" in text
    assert "run #13" in text



def test_blocked_kanban_complete_logs_mid_run_rejection_and_card_body_sorts_chronologically(
    fake_hermes_env, tmp_path, monkeypatch
):
    import activity

    project_dir = tmp_path / "rej_proj"
    worktree_dir = tmp_path / "rej_proj.worktrees" / "v64"
    project_dir.mkdir()
    worktree_dir.mkdir(parents=True)
    conn, tid = _make_plan_card_for_log(
        fake_hermes_env,
        title="[plan:v64] [Task 2/2] 02 Containment [review]",
        project_dir=project_dir,
        worktree_dir=worktree_dir,
        status="running",
    )

    # Record events out of timestamp order -> card overview must sort chronologically
    activity.record_event(conn, task_id=tid, event="calling_mom_advice (mid-run)", actor="coder", model="m", summary="later", board="default", ts=2000)
    activity.record_event(conn, task_id=tid, event="worker_started", actor="coder", model="m", summary="earlier", board="default", ts=1000)

    monkeypatch.setenv("HERMES_KANBAN_TASK", tid)
    monkeypatch.setenv("HERMES_KANBAN_BOARD", "default")
    monkeypatch.setenv("HERMES_PROFILE", "coder")

    # 1. Async verify polling wait -> ignored (no log spam!)
    activity.on_post_tool_call(
        tool_name="kanban_complete",
        args={"task_id": tid, "summary": "done"},
        result='{"error": "verify running: python3 scripts/verify64.py cashin. Do not edit files. Call kanban_complete again"}',
        status="error",
    )
    # 2. Genuine verify failure -> logged as blocked
    activity.on_post_tool_call(
        tool_name="kanban_complete",
        args={"task_id": tid, "summary": "done"},
        result='{"error": "verify failed: dirty worktree"}',
        status="ok",
    )
    # 3. Calling Mom [review] handoff message -> logged cleanly as worker_finished [OK -> review]!
    activity.on_post_tool_call(
        tool_name="kanban_complete",
        args={"task_id": tid, "summary": "Cashin complete at 25aaedb"},
        result='{"blocked": "This card is marked for review. Your result was handed to the reviewer profile \'reviewer\' (kanban_request_review)."}',
        status="error",
    )

    log_card = [t for t in fake_hermes_env.db.list_tasks(conn) if "[execution-log]" in t.title][0]
    body = log_card.body or ""
    assert "verify running:" not in body
    assert "kanban_complete_blocked (mid-run)" in body
    assert "verify failed: dirty worktree" in body
    assert "worker_finished [OK -> review]" in body
    assert "Cashin complete at 25aaedb" in body
    assert body.index("worker_started") < body.index("calling_mom_advice (mid-run)")



def test_mom_fails_before_human_one_pauses_immediately_after_single_takeover_failure(
    fake_hermes_env, mock_ctx
):
    import escalation

    # Even with calling-mom advisor enabled, threshold=1 means strictly ONE takeover attempt -> human pause
    fake_hermes_env.config["calling_mom"]["advisor"]["enabled"] = True
    fake_hermes_env.config["superpowers"]["mom_failures_after_advice_before_human"] = 1
    conn, tid = _create_impl_card(fake_hermes_env)
    fake_hermes_env.db.request_changes(conn, tid, reason="W1")
    fake_hermes_env.db.request_changes(conn, tid, reason="W2")
    res_esc = escalation.process_card_escalation(mock_ctx, conn, tid, board="default")
    assert res_esc["action"] == "escalated_to_mom"

    # Terra/Mom fails its single allowed review -> must block immediately for human!
    fake_hermes_env.db.request_changes(conn, tid, reason="Takeover attempt failed review")
    res = escalation.process_card_escalation(mock_ctx, conn, tid, board="default")
    assert res["action"] == "blocked_for_human"
    task = fake_hermes_env.db.get_task(conn, tid)
    assert task.status == "blocked"
    assert task.block_kind == "needs_input"


def test_execution_log_card_renders_token_usage_summary_by_role(fake_hermes_env, tmp_path):
    import sqlite3
    import activity

    project_dir = tmp_path / "tok_proj"
    worktree_dir = tmp_path / "tok_proj.worktrees" / "v64"
    project_dir.mkdir()
    worktree_dir.mkdir(parents=True)

    worker_db = tmp_path / "profiles" / "coder" / "state.db"
    reviewer_db = tmp_path / "profiles" / "reviewer" / "state.db"
    for dbp in (worker_db, reviewer_db):
        dbp.parent.mkdir(parents=True, exist_ok=True)
        sc = sqlite3.connect(str(dbp))
        sc.execute(
            "CREATE TABLE sessions ("
            "id TEXT PRIMARY KEY, model TEXT, input_tokens INTEGER DEFAULT 0, "
            "output_tokens INTEGER DEFAULT 0, cache_read_tokens INTEGER DEFAULT 0, "
            "cache_write_tokens INTEGER DEFAULT 0, reasoning_tokens INTEGER DEFAULT 0)"
        )
        sc.commit()
        sc.close()

    sc_w = sqlite3.connect(str(worker_db))
    sc_w.execute(
        "INSERT INTO sessions VALUES ('sess-w1', 'deepseek-flash', 100000, 4000, 50000, 0, 0)"
    )
    sc_w.execute(
        "INSERT INTO sessions VALUES ('sess-sp1', 'gpt-6.1-terra', 80000, 3000, 20000, 0, 500)"
    )
    sc_w.execute(
        "INSERT INTO sessions VALUES ('sess-cm1', 'gpt-6.3-astra', 90000, 2500, 30000, 0, 800)"
    )
    sc_w.commit()
    sc_w.close()

    sc_r = sqlite3.connect(str(reviewer_db))
    sc_r.execute(
        "INSERT INTO sessions VALUES ('sess-r1', 'gpt-6.3-astra', 150000, 5000, 60000, 0, 1000)"
    )
    sc_r.commit()
    sc_r.close()

    conn, tid = _make_plan_card_for_log(
        fake_hermes_env,
        title="[plan:v64] [Task 1/2] 01 Core [review]",
        project_dir=project_dir,
        worktree_dir=worktree_dir,
        status="done",
    )
    # 1. Worker default run
    fake_hermes_env.db._record_event(conn, tid, "claimed", {"run_id": 1})
    fake_hermes_env.db._record_event(conn, tid, "owner_admitted", {"db": str(worker_db), "session_id": "sess-w1"})
    # 2. Calling Mom mid-run advice comment
    fake_hermes_env.db.add_comment(
        conn,
        tid,
        "coder",
        "[architecture/critical_change] run 1 · gpt-6.3-astra (openai-codex): 2000 in / 150 out\nFix check.",
    )
    # 3. Reviewer run
    fake_hermes_env.db._record_event(conn, tid, "claimed", {"run_id": 2, "source_status": "review"})
    fake_hermes_env.db._record_event(conn, tid, "owner_admitted", {"db": str(reviewer_db), "session_id": "sess-r1"})
    fake_hermes_env.db.request_changes(conn, tid, reason="Bug 1")
    fake_hermes_env.db.request_changes(conn, tid, reason="Bug 2")
    # 4. Superpowers takeover run
    fake_hermes_env.db.set_model_override(conn, tid, "gpt-6.1-terra", provider="openai-codex")
    fake_hermes_env.db.add_comment(conn, tid, "superpowers", "[superpowers/review-escalation:rev-1] Escalated to Mom")
    fake_hermes_env.db._record_event(conn, tid, "claimed", {"run_id": 3})
    fake_hermes_env.db._record_event(conn, tid, "owner_admitted", {"db": str(worker_db), "session_id": "sess-sp1"})

    # Second card with Calling Mom takeover
    _, tid2 = _make_plan_card_for_log(
        fake_hermes_env,
        title="[plan:v64] [Task 2/2] 02 Crash [review]",
        project_dir=project_dir,
        worktree_dir=worktree_dir,
        status="done",
    )
    fake_hermes_env.db.set_model_override(conn, tid2, "gpt-6.3-astra", provider="openai-codex")
    fake_hermes_env.db.add_comment(conn, tid2, "escalation", "Escalated to gpt-6.3-astra after crashes")
    fake_hermes_env.db._record_event(conn, tid2, "claimed", {"run_id": 4})
    fake_hermes_env.db._record_event(conn, tid2, "owner_admitted", {"db": str(worker_db), "session_id": "sess-cm1"})

    out = activity.sync_board_log(board="default", project_dir=str(project_dir))
    assert out["ok"] is True
    log_card = fake_hermes_env.db.get_task(conn, out["log_card_id"])
    body = log_card.body or ""
    assert "## Token Usage Summary" in body
    assert "Worker (default)" in body and "100,000" in body
    assert "Reviewer" in body and "150,000" in body
    assert "Superpowers Takeover" in body and "80,000" in body
    assert "Calling Mom Takeover" in body and "90,000" in body
    assert "Calling Mom Advice" in body and "2,000" in body and "150" in body
    assert "--reset-tokens" in body

    # Reset token usage baseline -> prior runs excluded, card shows clean reset
    reset_ts = fake_hermes_env.db._clock + 10
    res_reset = activity.reset_token_usage(board="default", project_dir=str(project_dir), now_ts=reset_ts)
    assert res_reset["ok"] is True
    body_after = fake_hermes_env.db.get_task(conn, res_reset["log_card_id"]).body or ""
    assert "Token counter reset" in body_after
    assert "150,000" not in body_after



def test_review_handoff_clears_model_override_for_reviewer_and_restores_on_changes_requested(
    fake_hermes_env, mock_ctx, tmp_path, monkeypatch
):
    import activity
    import escalation

    fake_hermes_env.config["superpowers"]["mom"] = {"provider": "openai-codex", "model": "gpt-6.1-terra"}
    fake_hermes_env.config["superpowers"]["mom_failures_after_advice_before_human"] = 1

    project_dir = tmp_path / "rev_iso"
    worktree_dir = tmp_path / "rev_iso.worktrees" / "v1"
    project_dir.mkdir()
    worktree_dir.mkdir(parents=True)
    conn, tid = _make_plan_card_for_log(
        fake_hermes_env,
        title="[plan:v1] [Task 1/1] 01 Cashin [review]",
        project_dir=project_dir,
        worktree_dir=worktree_dir,
        status="running",
    )

    # 2 failed reviews -> Superpowers pins Terra takeover
    fake_hermes_env.db.request_changes(conn, tid, reason="Fail 1")
    fake_hermes_env.db.request_changes(conn, tid, reason="Fail 2")
    res_esc = escalation.process_card_escalation(mock_ctx, conn, tid, board="default")
    assert res_esc["action"] == "escalated_to_mom"
    assert fake_hermes_env.db.get_task(conn, tid).model_override == "gpt-6.1-terra"

    # Terra finishes and calling-mom hands card off to reviewer -> model_override MUST be cleared so reviewer uses its own model!
    monkeypatch.setenv("HERMES_KANBAN_TASK", tid)
    monkeypatch.setenv("HERMES_KANBAN_BOARD", "default")
    monkeypatch.setenv("HERMES_PROFILE", "coder")
    activity.on_post_tool_call(
        tool_name="kanban_complete",
        args={"task_id": tid, "summary": "Terra fix ready"},
        result='{"blocked": "This card is marked for review. Your result was handed to the reviewer profile \'reviewer\' (kanban_request_review)."}',
        status="error",
    )
    assert fake_hermes_env.db.get_task(conn, tid).model_override is None

    # Reviewer rejects -> pre-review Terra override is restored AND mom_rejections counts this rejection (= 1)!
    monkeypatch.setenv("HERMES_PROFILE", "reviewer")
    fake_hermes_env.db.request_changes(conn, tid, reason="Still has edge case")
    activity.on_post_tool_call(
        tool_name="kanban_request_changes",
        args={"task_id": tid, "reason": "Still has edge case"},
        result='{"ok": true}',
        status="ok",
    )
    task_after = fake_hermes_env.db.get_task(conn, tid)
    assert task_after.model_override == "gpt-6.1-terra"
    assert task_after.provider_override == "openai-codex"

    # With mom_failures_after_advice_before_human=1, next escalation check blocks immediately for human!
    res_final = escalation.process_card_escalation(mock_ctx, conn, tid, board="default")
    assert res_final["action"] == "blocked_for_human"
    assert fake_hermes_env.db.get_task(conn, tid).status == "blocked"


def test_reviewer_pre_llm_clears_leftover_model_override_and_reclaims_for_own_model(
    fake_hermes_env, mock_ctx, monkeypatch
):
    import bootstrap

    conn, tid = _create_impl_card(fake_hermes_env, title="[plan:v1] [Task 1/1] 01 Review [review]")
    # Simulate a leftover model_override (e.g. from manual set-model or calling-mom) when reviewer spawns
    fake_hermes_env.db.set_model_override(conn, tid, "gpt-6.1-terra", provider="openai-codex")
    conn.execute("UPDATE tasks SET status = 'running' WHERE id = ?", (tid,))
    conn.commit()

    monkeypatch.setenv("HERMES_KANBAN_TASK", tid)
    monkeypatch.setenv("HERMES_KANBAN_BOARD", "default")
    monkeypatch.setenv("HERMES_PROFILE", "reviewer")

    skills_dir = str(Path(__file__).resolve().parent.parent / "skills")
    hook = bootstrap.make_pre_llm_hook(skills_dir, ctx=mock_ctx)
    verdict = hook(session_id="rev-run-1", is_first_turn=True, model="gpt-6.1-terra")
    assert isinstance(verdict, dict)
    assert verdict.get("action") == "block"
    assert fake_hermes_env.db.get_task(conn, tid).model_override is None


def test_on_tool_result_compacts_kanban_show_for_current_and_other_cards(
    fake_hermes_env, mock_ctx, monkeypatch
):
    import json
    import escalation

    conn, tid = _create_impl_card(fake_hermes_env, title="[plan:v1] [Task 1/2] 01 Card [review]")
    monkeypatch.setenv("HERMES_KANBAN_TASK", tid)
    monkeypatch.setenv("HERMES_KANBAN_BOARD", "default")
    monkeypatch.setenv("HERMES_PROFILE", "reviewer")
    monkeypatch.setenv("HERMES_KANBAN_RUN_ID", "99")

    big_body = "# Task Brief\n" + ("Requirement details. " * 400)
    big_comments = [
        {"id": 1, "author": "reviewer", "body": "Changes requested on abc1234: fix wallet.py:42", "created_at": 100},
        {"id": 2, "author": "coder", "body": "Fixed in def5678", "created_at": 200},
    ]
    noisy_events = [
        {"id": i, "kind": "heartbeat", "payload": {"pid": 1234}, "created_at": 10 + i}
        for i in range(1, 20)
    ] + [
        {"id": 21, "kind": "owner_admitted", "payload": {"session_id": "local-xyz", "db": "/tmp/state.db"}, "created_at": 50},
        {"id": 22, "kind": "worker_result", "payload": {"pid": 1234, "exit_code": 0, "last_output": "LOG " * 1000}, "created_at": 60},
        {"id": 23, "kind": "review_requested", "payload": {"summary": "Ready for review"}, "created_at": 70},
        {"id": 24, "kind": "changes_requested", "payload": {"reason": "Fix wallet.py:42"}, "created_at": 80},
    ]
    # Case A: Current card (args={}) silently drops worker_context, ALL events, bookkeeping comments, and duplicated task.body
    big_comments.extend([
        {"id": 3, "author": "superpowers", "body": "[superpowers/review-escalation:rev-24] Escalated to Mom.", "created_at": 210},
        {"id": 4, "author": "calling-mom", "body": "[quota] Rate limit hit, waiting.", "created_at": 220},
    ])
    raw_current = json.dumps({
        "task": {
            "id": tid,
            "title": "[Task 1/2] 01 Card [review]",
            "status": "review",
            "body": big_body,
            "created_by": "user",
            "priority": 0,
        },
        "parents": [],
        "unsatisfied_parents": [],
        "children": ["t_child"],
        "comments": big_comments,
        "events": noisy_events,
        "runs": [
            {"id": 1, "profile": "coder", "outcome": "failed", "error": "TRACE " * 500, "summary": None},
            {"id": 2, "profile": "coder", "outcome": "review_requested", "error": None, "summary": "Committed def5678"},
            {"id": 3, "profile": "reviewer", "outcome": "changes_requested", "error": None, "summary": "Fix wallet.py:42"},
        ],
        "worker_context": big_body + "\n" + json.dumps(big_comments),
    })

    out_current = escalation.on_tool_result(
        mock_ctx, tool_name="kanban_show", args={}, result=raw_current, status="ok"
    )
    assert out_current is not None
    parsed = json.loads(out_current)
    assert "worker_context" not in parsed
    assert "events" not in parsed
    assert "unsatisfied_parents" not in parsed
    assert "body" not in parsed["task"]
    assert "already" not in out_current.lower()
    # Only substantive comments kept (superpowers escalation & calling-mom quota bookkeeping stripped)
    assert len(parsed["comments"]) == 2
    assert all("[superpowers/review-escalation:" not in c["body"] for c in parsed["comments"])
    assert all("[quota]" not in c["body"] for c in parsed["comments"])
    # Only latest 2 runs kept, without verbose error tracebacks
    assert len(parsed["runs"]) == 2
    assert parsed["runs"][-1]["summary"] == "Fix wallet.py:42"
    assert all("error" not in r for r in parsed["runs"])
    assert len(out_current) < len(raw_current) * 0.15

    # Case B: Another card (e.g. child card) silently strips worker_context & ALL events, but KEEPS task.body!
    other_body = "# Child Task Brief\nOwns Card 6 settlement scope."
    raw_other = json.dumps({
        "task": {"id": "t_child", "title": "[Task 2/2] 02 Child [review]", "status": "todo", "body": other_body},
        "parents": [tid],
        "unsatisfied_parents": [],
        "children": [],
        "comments": [],
        "events": noisy_events,
        "runs": [],
        "worker_context": other_body + "\n" + ("EXTRA " * 400),
    })
    out_other = escalation.on_tool_result(
        mock_ctx, tool_name="kanban_show", args={"task_id": "t_child"}, result=raw_other, status="ok"
    )
    assert out_other is not None
    parsed_other = json.loads(out_other)
    assert "worker_context" not in parsed_other
    assert "events" not in parsed_other
    assert parsed_other["task"]["body"] == other_body
    assert len(out_other) < len(raw_other) * 0.25


def test_deepseek_peak_window_math_matches_deepseek_whale():
    from datetime import datetime, timezone
    import escalation

    # Weekday peak windows: 01:00-04:00 UTC and 06:00-10:00 UTC (Mon-Fri)
    thu = lambda h, m=0: datetime(2026, 12, 17, h, m, tzinfo=timezone.utc)  # Thursday
    sat = lambda h, m=0: datetime(2026, 12, 19, h, m, tzinfo=timezone.utc)  # Saturday
    sun = lambda h, m=0: datetime(2026, 12, 20, h, m, tzinfo=timezone.utc)  # Sunday

    assert escalation.deepseek_next_offpeak_utc(thu(0, 59)) is None
    assert escalation.deepseek_next_offpeak_utc(thu(1, 0)) == "2026-12-17T04:00:00+00:00"
    assert escalation.deepseek_next_offpeak_utc(thu(3, 59)) == "2026-12-17T04:00:00+00:00"
    assert escalation.deepseek_next_offpeak_utc(thu(4, 0)) is None
    assert escalation.deepseek_next_offpeak_utc(thu(5, 59)) is None
    assert escalation.deepseek_next_offpeak_utc(thu(6, 0)) == "2026-12-17T10:00:00+00:00"
    assert escalation.deepseek_next_offpeak_utc(thu(9, 30)) == "2026-12-17T10:00:00+00:00"
    assert escalation.deepseek_next_offpeak_utc(thu(10, 0)) is None
    # Weekends are always off-peak
    assert escalation.deepseek_next_offpeak_utc(sat(2, 0)) is None
    assert escalation.deepseek_next_offpeak_utc(sun(8, 0)) is None


def test_reviewer_exit_schedules_deepseek_card_during_peak_and_skips_mom_or_non_ds(
    fake_hermes_env, tmp_path, monkeypatch
):
    from datetime import datetime, timezone
    import activity
    import escalation

    peak_time = datetime(2026, 12, 17, 7, 30, tzinfo=timezone.utc)  # Thu 07:30 UTC -> peak until 10:00Z
    offpeak_time = datetime(2026, 12, 17, 12, 0, tzinfo=timezone.utc)  # Thu 12:00 UTC -> off-peak

    ds_cfg = {
        "model": {"provider": "deepseek", "default": "deepseek-flash"},
        "calling_mom": fake_hermes_env.config["calling_mom"],
        "superpowers": {
            "deepseek_offpeak_only": True,
            "worker_review_failures_before_mom": 2,
            "mom": {"provider": "openai-codex", "model": "gpt-6.3-astra"},
        },
    }
    non_ds_cfg = {
        "model": {"provider": "openai-codex", "default": "gpt-6.3-astra"},
        "calling_mom": fake_hermes_env.config["calling_mom"],
        "superpowers": {"deepseek_offpeak_only": True},
    }
    fake_hermes_env.profile_configs["coder"] = ds_cfg
    fake_hermes_env.profile_configs["codex_worker"] = non_ds_cfg

    project_dir = tmp_path / "peak_proj"
    worktree_dir = tmp_path / "peak_proj.worktrees" / "v1"
    project_dir.mkdir()
    worktree_dir.mkdir(parents=True)
    conn = fake_hermes_env.db.connection("default")

    c1 = fake_hermes_env.db.create_task(
        conn,
        title="[plan:v1] [Task 1/3] 01 DS Card [review]",
        body=f"- **Shared Worktree:** `{worktree_dir}`\n",
        assignee="coder",
        workspace_kind="dir",
        workspace_path=str(worktree_dir),
    )
    c2 = fake_hermes_env.db.create_task(
        conn,
        title="[plan:v1] [Task 2/3] 02 Child DS Card [review]",
        body=f"- **Shared Worktree:** `{worktree_dir}`\n",
        assignee="coder",
        parents=[c1],
        workspace_kind="dir",
        workspace_path=str(worktree_dir),
    )
    c3 = fake_hermes_env.db.create_task(
        conn,
        title="[plan:v1] [Task 3/3] 03 Grandchild DS Card [review]",
        body=f"- **Shared Worktree:** `{worktree_dir}`\n",
        assignee="coder",
        parents=[c2],
        workspace_kind="dir",
        workspace_path=str(worktree_dir),
    )

    # 1. Fail #1 (below Mom threshold) during peak -> current card c1 becomes scheduled until 10:00Z; c2/c3 untouched!
    fake_hermes_env.db.request_changes(conn, c1, reason="Fix bug 1")
    deferred = escalation.defer_deepseek_card_after_review(conn, c1, approved=False, board="default", now=peak_time)
    assert deferred == [c1]
    assert fake_hermes_env.db.get_task(conn, c1).status == "scheduled"
    assert fake_hermes_env.db.get_task(conn, c2).status == "todo"
    assert fake_hermes_env.db.get_task(conn, c3).status == "todo"
    sched_evs = [e for e in fake_hermes_env.db.list_events(conn, c1) if e.kind == "scheduled"]
    assert sched_evs[-1].payload["until"] == "2026-12-17T10:00:00+00:00"

    # 2. Fail #2 (reaches Mom threshold=2, Mom is Astra non-DS) during peak -> NOT scheduled (Mom runs immediately!)
    conn.execute("UPDATE tasks SET status = 'ready' WHERE id = ?", (c1,))
    conn.commit()
    fake_hermes_env.db.request_changes(conn, c1, reason="Fix bug 2")
    deferred_mom = escalation.defer_deepseek_card_after_review(conn, c1, approved=False, board="default", now=peak_time)
    assert deferred_mom == []
    assert fake_hermes_env.db.get_task(conn, c1).status == "ready"

    # 3. Reviewer approves c1 during peak -> direct child c2 becomes scheduled; grandchild c3 untouched!
    fake_hermes_env.db.complete_task(conn, c1, summary="Approved")
    assert fake_hermes_env.db.get_task(conn, c2).status == "ready"
    deferred_child = escalation.defer_deepseek_card_after_review(conn, c1, approved=True, board="default", now=peak_time)
    assert deferred_child == [c2]
    assert fake_hermes_env.db.get_task(conn, c2).status == "scheduled"
    assert fake_hermes_env.db.get_task(conn, c3).status == "todo"

    # 4. Off-peak hours -> never schedules
    conn.execute("UPDATE tasks SET status = 'ready' WHERE id = ?", (c2,))
    conn.commit()
    assert escalation.defer_deepseek_card_after_review(conn, c2, approved=False, board="default", now=offpeak_time) == []
    assert fake_hermes_env.db.get_task(conn, c2).status == "ready"

    # 5. Non-DeepSeek assignee -> never schedules even during peak
    c_codex = fake_hermes_env.db.create_task(
        conn, title="[plan:v1] [Task 1/1] Codex Card [review]", assignee="codex_worker"
    )
    fake_hermes_env.db.request_changes(conn, c_codex, reason="Fix")
    assert escalation.defer_deepseek_card_after_review(conn, c_codex, approved=False, board="default", now=peak_time) == []
    assert fake_hermes_env.db.get_task(conn, c_codex).status == "ready"

    # 6. End-to-end via activity.on_post_tool_call on reviewer exit during peak
    monkeypatch.setattr(escalation, "deepseek_next_offpeak_utc", lambda now=None: "2026-12-17T10:00:00+00:00")
    monkeypatch.setenv("HERMES_PROFILE", "reviewer")
    monkeypatch.setenv("HERMES_KANBAN_TASK", c2)
    monkeypatch.setenv("HERMES_KANBAN_BOARD", "default")
    fake_hermes_env.db.complete_task(conn, c2, summary="Approved c2")
    activity.on_post_tool_call(
        tool_name="kanban_complete",
        args={"task_id": c2, "summary": "Approved c2"},
        result='{"ok": true}',
        status="ok",
    )
    assert fake_hermes_env.db.get_task(conn, c3).status == "scheduled"


def test_load_profile_config_bypasses_frozen_managed_worker_snapshot(monkeypatch, tmp_path):
    """Inside a managed worker, Hermes freezes load_config() to the active worker's snapshot.

    Cross-profile reads (e.g., reviewer reading assignee's deepseek_offpeak_only and model)
    must read the target profile's config.yaml directly rather than returning reviewer's snapshot.
    """
    import sys
    import types
    import _hermes

    reviewer_cfg = {"model": {"provider": "openai-codex", "default": "gpt-6.3-astra"}}
    coder_dir = tmp_path / "profiles" / "coder"
    coder_dir.mkdir(parents=True)
    coder_cfg_path = coder_dir / "config.yaml"
    coder_cfg_path.write_text("model:\n  provider: deepseek\n  default: deepseek-flash\n", encoding="utf-8")
    coder_cfg = {
        "model": {"provider": "deepseek", "default": "deepseek-flash"},
        "superpowers": {"deepseek_offpeak_only": True},
    }

    fake_cfg_mod = types.ModuleType("hermes_cli.config")
    fake_cfg_mod._worker_config_snapshot = lambda: dict(reviewer_cfg)
    fake_cfg_mod.load_config = lambda: dict(reviewer_cfg)
    fake_cfg_mod.read_user_config_raw = lambda path=None: dict(coder_cfg) if path == coder_cfg_path else {}

    fake_prof_mod = types.ModuleType("hermes_cli.profiles")
    fake_prof_mod.get_profile_dir = lambda name: coder_dir if name == "coder" else tmp_path / "profiles" / name

    fake_pkg = types.ModuleType("hermes_cli")
    fake_pkg.config = fake_cfg_mod
    fake_pkg.profiles = fake_prof_mod

    monkeypatch.setitem(sys.modules, "hermes_cli", fake_pkg)
    monkeypatch.setitem(sys.modules, "hermes_cli.config", fake_cfg_mod)
    monkeypatch.setitem(sys.modules, "hermes_cli.profiles", fake_prof_mod)
    monkeypatch.setattr(_hermes, "current_profile", lambda: "reviewer")
    monkeypatch.setattr(_hermes, "load_config", lambda: dict(reviewer_cfg))

    # Same-profile read still uses active worker config
    assert _hermes.load_profile_config("reviewer") == reviewer_cfg
    # Cross-profile read bypasses frozen snapshot and returns coder's real config
    got = _hermes.load_profile_config("coder")
    assert got["model"]["provider"] == "deepseek"
    assert got["superpowers"]["deepseek_offpeak_only"] is True


def test_independent_reviewer_routing_prevents_worker_self_review_and_handles_missing_reviewer(
    fake_hermes_env, mock_ctx, monkeypatch
):
    import activity
    import escalation

    conn = fake_hermes_env.db.connection()

    # 1. Layer 1: worker calls kanban_request_review without reviewer= -> post_tool_call reassigns to reviewer
    tid = fake_hermes_env.db.create_task(
        conn, title="[plan:v1] [Task 22/38] 22 Conduct [review]", assignee="coder"
    )
    conn.execute("UPDATE tasks SET status = 'review' WHERE id = ?", (tid,))
    conn.commit()
    assert fake_hermes_env.db.get_task(conn, tid).status == "review"
    monkeypatch.setenv("HERMES_PROFILE", "coder")
    monkeypatch.setenv("HERMES_KANBAN_TASK", tid)
    monkeypatch.setenv("HERMES_KANBAN_BOARD", "default")
    activity.on_post_tool_call(
        tool_name="kanban_request_review",
        args={"task_id": tid, "summary": "Completed card 22"},
        result='{"ok": true}',
        status="ok",
    )
    assert fake_hermes_env.db.get_task(conn, tid).assignee == "reviewer"

    # 2. Layer 2: if coder somehow claimed a review-status card (even with worker model_override),
    # check_worker_pre_llm clears override, reclaims to review, reassigns to reviewer, and vetoes Turn 1.
    tid2 = fake_hermes_env.db.create_task(
        conn, title="[plan:v1] [Task 23/38] 23 Misassigned Review [review]", assignee="coder"
    )
    conn.execute("UPDATE tasks SET status = 'running' WHERE id = ?", (tid2,))
    conn.commit()
    fake_hermes_env.db.set_model_override(conn, tid2, "gpt-6.3-astra", provider="openai-codex")
    fake_hermes_env.db._record_event(conn, tid2, "claimed", {"source_status": "review", "profile": "coder"})
    veto = escalation.check_worker_pre_llm(mock_ctx, task_id=tid2, board="default")
    assert veto is not None and veto["action"] == "block"
    t2 = fake_hermes_env.db.get_task(conn, tid2)
    assert t2.status == "review"
    assert t2.assignee == "reviewer"
    assert t2.model_override is None

    # 3. Missing reviewer profile -> zero exceptions, zero reassignment, zero block!
    fake_hermes_env.profiles.discard("reviewer")
    tid3 = fake_hermes_env.db.create_task(
        conn, title="[plan:v1] [Task 24/38] 24 Standalone [review]", assignee="coder"
    )
    conn.execute("UPDATE tasks SET status = 'review' WHERE id = ?", (tid3,))
    conn.commit()
    activity.on_post_tool_call(
        tool_name="kanban_request_review",
        args={"task_id": tid3, "summary": "Standalone review request"},
        result='{"ok": true}',
        status="ok",
    )
    assert fake_hermes_env.db.get_task(conn, tid3).assignee == "coder"

    tid4 = fake_hermes_env.db.create_task(
        conn, title="[plan:v1] [Task 25/38] 25 Standalone Claimed [review]", assignee="coder"
    )
    conn.execute("UPDATE tasks SET status = 'running' WHERE id = ?", (tid4,))
    conn.commit()
    fake_hermes_env.db._record_event(conn, tid4, "claimed", {"source_status": "review", "profile": "coder"})
    assert escalation.check_worker_pre_llm(mock_ctx, task_id=tid4, board="default") is None
    assert fake_hermes_env.db.get_task(conn, tid4).status == "running"
    assert fake_hermes_env.db.get_task(conn, tid4).assignee == "coder"


def test_diagnose_board_card_ranges_checks_and_error_log_audit(fake_hermes_env, monkeypatch, tmp_path):
    import argparse
    import json
    import sqlite3
    import pytest
    import _hermes
    import activity
    import cli

    assert activity.parse_card_spec(None) is None
    assert activity.parse_card_spec("all") is None
    assert activity.parse_card_spec("22") == {22}
    assert activity.parse_card_spec("1-3") == {1, 2, 3}
    assert activity.parse_card_spec("1, 5, 19-21") == {1, 5, 19, 20, 21}
    assert activity.parse_card_selector("640728") == {"nums": set(), "id_prefixes": {"640728"}, "include_final": False}
    assert activity.parse_card_selector("e7321a, t_640728de, 22, final") == {
        "nums": {22},
        "id_prefixes": {"e7321a", "640728de"},
        "include_final": True,
    }
    with pytest.raises(ValueError):
        activity.parse_card_spec("5-2")
    with pytest.raises(ValueError):
        activity.parse_card_spec("xyz!")

    # Build isolated profile dirs with state.db and errors.log
    coder_dir = tmp_path / "profiles" / "coder"
    rev_dir = tmp_path / "profiles" / "reviewer"
    def_dir = tmp_path / "default"
    for d in (coder_dir, rev_dir, def_dir):
        (d / "logs").mkdir(parents=True)

    def _make_state_db(path, sess_rows, msg_rows):
        sc = sqlite3.connect(path)
        sc.execute(
            "CREATE TABLE sessions (id TEXT PRIMARY KEY, model TEXT, input_tokens INTEGER, output_tokens INTEGER, cache_read_tokens INTEGER, reasoning_tokens INTEGER)"
        )
        sc.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, role TEXT, tool_calls TEXT)")
        sc.executemany("INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?)", sess_rows)
        sc.executemany("INSERT INTO messages (session_id, role, tool_calls) VALUES (?, ?, ?)", msg_rows)
        sc.commit()
        sc.close()

    from datetime import datetime as _dt

    t_c1_start = _dt(2026, 12, 18, 12, 0, 0).timestamp()
    t_c1_end = _dt(2026, 12, 18, 12, 10, 0).timestamp()
    t_c2_start = _dt(2026, 12, 18, 12, 20, 0).timestamp()
    t_c2_end = _dt(2026, 12, 18, 12, 25, 0).timestamp()
    t_c3_start = _dt(2026, 12, 18, 13, 0, 0).timestamp()
    t_c3_end = _dt(2026, 12, 18, 13, 10, 0).timestamp()

    sid_w1 = "local-111111111111"
    sid_r1 = "local-222222222222"
    sid_c2 = "local-aaaaaaaaaaaa"
    sid_c3 = "local-333333333333"

    coder_db = coder_dir / "state.db"
    rev_db = rev_dir / "state.db"
    _make_state_db(
        coder_db,
        [(sid_w1, "deepseek-flash", 100000, 40000, 5000000, 1000), (sid_c2, "deepseek-flash", 20000, 1000, 100000, 0)],
        [
            (sid_w1, "assistant", json.dumps([{"function": {"name": "terminal", "arguments": '{"command": "python3 scripts/verify64.py alpha"}'}}])),
            (sid_w1, "assistant", json.dumps([{"function": {"name": "kanban_complete", "arguments": '{"summary": "done"}'}}])),
        ],
    )
    _make_state_db(
        rev_db,
        [(sid_r1, "gpt-6.3-astra", 55000, 1800, 350000, 20)],
        [],
    )

    (coder_dir / "logs" / "errors.log").write_text(
        "\n".join([
            f"2026-12-18 12:01:00,000 WARNING [{sid_w1}] agent.tool_executor: Tool terminal returned error (5.0s): FAILED test_x",
            f"2026-12-18 12:05:00,000 WARNING [{sid_w1}] agent.tool_executor: Tool kanban_complete returned error (180.0s): verify running: `python3 scripts/verify64.py alpha`",
            f"2026-12-18 12:11:00,000 WARNING [{sid_r1}] agent.tool_executor: Tool execute_code returned error (0.06s): {{\"status\": \"error\", \"error\": \"BLOCKED: execute_code runs arbitrary local\"}}",
            "2026-12-18 12:06:00,000 WARNING hermes.lint.lsp: lsp[ty] fresh diagnostics timed out for backend/app/a.py",
            "2026-12-18 12:22:00,000 WARNING agent.stream_diag: Stream drop on attempt 1/3",
            # Card 3 lines (must be excluded when diagnosing cards 1-2!)
            f"2026-12-18 13:02:00,000 ERROR [{sid_c3}] agent.tool_executor: Card 3 unrelated error",
            "2026-12-18 13:05:00,000 WARNING hermes.lint.lsp: lsp[ty] fresh diagnostics timed out for backend/app/card3.py",
        ]) + "\n",
        encoding="utf-8",
    )

    monkeypatch.setattr(
        _hermes,
        "profile_dir",
        lambda p=None: {"coder": coder_dir, "reviewer": rev_dir, "default": def_dir}.get(p or "coder", def_dir),
    )
    monkeypatch.setattr(_hermes, "current_profile", lambda: "coder")
    monkeypatch.setattr(
        _hermes,
        "load_profile_config",
        lambda p=None: {"model": {"provider": "openai-codex", "default": "gpt-6.3-astra"}} if p == "reviewer" else fake_hermes_env.config,
    )
    fake_hermes_env.config["model"] = {"provider": "deepseek", "default": "deepseek-flash"}
    fake_hermes_env.config["superpowers"] = {"calling_mom_verify_gate": "on", "deepseek_offpeak_only": False}

    conn = fake_hermes_env.db.connection()
    conn.execute("DROP TABLE IF EXISTS task_runs")
    conn.execute(
        "CREATE TABLE task_runs (id INTEGER PRIMARY KEY, task_id TEXT, profile TEXT, outcome TEXT, error TEXT, summary TEXT, started_at REAL, ended_at REAL)"
    )
    c1 = fake_hermes_env.db.create_task(
        conn,
        title="[plan:v1] [Task 1/3] 01 Alpha [review]",
        body="verify: python3 scripts/verify64.py alpha\n",
        assignee="coder",
    )
    c2 = fake_hermes_env.db.create_task(
        conn,
        title="[plan:v1] [Task 2/3] 02 Beta [review]",
        body="verify: python3 scripts/verify64.py beta\n",
        assignee="coder",
    )
    c3 = fake_hermes_env.db.create_task(
        conn,
        title="[plan:v1] [Task 3/3] 03 Gamma [review]",
        assignee="coder",
    )
    conn.execute(
        "INSERT INTO task_runs VALUES (1, ?, 'coder', 'review_requested', NULL, 'ok', ?, ?)", (c1, t_c1_start, t_c1_end)
    )
    conn.execute(
        "INSERT INTO task_runs VALUES (2, ?, 'reviewer', 'completed', NULL, 'approved', ?, ?)", (c1, t_c1_end + 10, t_c1_end + 130)
    )
    # Card 2 has a self-review run by coder!
    conn.execute(
        "INSERT INTO task_runs VALUES (3, ?, 'coder', 'changes_requested', NULL, 'self review', ?, ?)", (c2, t_c2_start, t_c2_end)
    )
    conn.execute(
        "INSERT INTO task_runs VALUES (4, ?, 'coder', 'review_requested', NULL, 'card 3', ?, ?)", (c3, t_c3_start, t_c3_end)
    )
    conn.commit()
    fake_hermes_env.db._record_event(conn, c1, "owner_admitted", {"db": str(coder_db), "session_id": sid_w1}, run_id=1)
    fake_hermes_env.db._record_event(conn, c1, "owner_admitted", {"db": str(rev_db), "session_id": sid_r1}, run_id=2)
    fake_hermes_env.db._record_event(conn, c1, "unblocked", {"status": "ready", "reason": "manual"})
    fake_hermes_env.db.add_comment(conn, c1, "user", "/retry Fix both edge cases")
    fake_hermes_env.db._record_event(conn, c2, "owner_admitted", {"db": str(coder_db), "session_id": sid_c2}, run_id=3)
    fake_hermes_env.db._record_event(conn, c3, "owner_admitted", {"db": str(coder_db), "session_id": sid_c3}, run_id=4)

    rep = activity.diagnose_board(cards="1-2", board="default")
    assert rep["ok"] is True
    assert [c["card"] for c in rep["cards"]] == [1, 2]
    assert rep["totals"]["base"]["in"] == 120000
    assert rep["totals"]["reviewer"]["in"] == 55000
    checks_by_name = {ch["name"]: ch for ch in rep["checks"]}
    assert checks_by_name["self_review_isolation"]["status"] == "FAIL"
    assert "Card 2 run #3" in checks_by_name["self_review_isolation"]["detail"]
    assert checks_by_name["reviewer_model_isolation"]["status"] == "OK"
    assert checks_by_name["calling_mom_verify_gate"]["status"] == "WARN"
    # Card-scoped errors.log: Card 3's error & lsp timeout at 13:02-13:05 are excluded!
    assert rep["error_audit"]["scoped"] is True
    assert rep["error_audit"]["actionable_counts"] == {"lsp_timeout": 1, "stream_drop": 1}
    assert rep["error_audit"]["benign_counts"] == {"execute_code_blocked": 1, "tdd_terminal_exit": 1, "verify_poll": 1}

    txt = activity.format_diagnose_report(rep)
    assert f"Card 1 | {c1} | " in txt and "01 Alpha [review]" in txt
    assert f"Card 2 | {c2} | " in txt and "Card 3" not in txt
    assert "W_MIN" not in txt and "BASE_IN" not in txt
    assert "=== Card State & History ===" in txt
    assert "Key events:" not in txt
    assert "Recent comments:" not in txt
    assert "#1   coder                review_requested   10.0m [deepseek-flash]" in txt
    assert "[deepseek-flash]  ok" not in txt
    assert "Error Log Audit (card-scoped)" in txt
    assert "[FAIL] self_review_isolation" in txt
    # All matched error log entries (actionable + benign) are included for LLM inspection
    assert "FAILED test_x" in txt
    assert "lsp[ty] fresh diagnostics timed out for backend/app/a.py" in txt
    assert "Stream drop on attempt 1/3" in txt
    assert "card3.py" not in txt

    # Missing/truncated errors.log is OK (no crash, status OK, clear note)
    (coder_dir / "logs" / "errors.log").write_text(
        f"2026-12-18 14:00:00,000 WARNING [{sid_c3}] agent.tool_executor: Later session only\n",
        encoding="utf-8",
    )
    rep_trunc = activity.diagnose_board(cards="1-2", board="default")
    assert rep_trunc["ok"] is True
    chk_trunc = {ch["name"]: ch for ch in rep_trunc["checks"]}
    assert chk_trunc["error_log_health"]["status"] == "OK"
    assert "truncated" in rep_trunc["error_audit"]["truncated_note"].lower()

    (coder_dir / "logs" / "errors.log").unlink()
    rep_absent = activity.diagnose_board(cards="1-2", board="default")
    assert rep_absent["ok"] is True
    chk_absent = {ch["name"]: ch for ch in rep_absent["checks"]}
    assert chk_absent["error_log_health"]["status"] == "OK"

    # CLI subcommand wiring + unnumbered card lookup by 6-digit UI short ID (e.g. '640728')
    conn.execute(
        "INSERT INTO tasks (id, title, body, status, assignee, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        ("t_640728de", "Manual hotfix card without Task N [review]", "", "done", "coder", 1700000000, 1700000001),
    )
    conn.commit()
    rep_short = activity.diagnose_board(cards="640728", board="default")
    assert rep_short["ok"] is True
    assert [c["task_id"] for c in rep_short["cards"]] == ["t_640728de"]
    assert rep_short["cards"][0]["label"] == "640728"

    parser = argparse.ArgumentParser()
    cli.setup_parser(parser)
    args = parser.parse_args(["diagnose", "1-2"])
    assert cli.handle_cli(args) == 0


def test_calling_mom_verbatim_review_redirect_clears_override_and_logs(fake_hermes_env, monkeypatch, tmp_path):
    """Exact Calling Mom redirect ends with 'do not call kanban_complete again' — must NOT be ignored as verify-poll."""
    import activity

    verbatim_redirect = (
        '{"error": "This card is marked for review. Your result was handed to the reviewer profile \'reviewer\' '
        '(kanban_request_review). The card is now in review: do not call kanban_complete again, just end your turn."}'
    )
    assert activity._classify_tool_result(verbatim_redirect) == ("review_handoff", "")
    assert activity._classify_tool_result(
        '{"error": "verify running: `python3 scripts/verify64.py media`. Do not edit files. Call kanban_complete again; each call waits up to 180 s."}'
    ) == ("ignore", "")
    assert activity._classify_tool_result(
        '{"error": "verify running: `python3 scripts/verify64.py media`. Do not edit files. Call kanban_request_review again; each call waits up to 180 s."}'
    ) == ("ignore", "")

    fake_hermes_env.config["calling_mom"] = {"reviewer_profile": "reviewer"}
    fake_hermes_env.profiles.add("reviewer")
    project_dir = tmp_path / "proj"
    worktree_dir = tmp_path / "proj.worktrees" / "v64"
    project_dir.mkdir()
    worktree_dir.mkdir(parents=True)
    conn, tid = _make_plan_card_for_log(
        fake_hermes_env,
        title="[plan:v1] [Task 26/38] 26 Queue [review]",
        project_dir=project_dir,
        worktree_dir=worktree_dir,
        status="review",
    )
    fake_hermes_env.db.set_model_override(conn, tid, "gpt-6.3-astra", provider="openai-codex")

    monkeypatch.setenv("HERMES_KANBAN_TASK", tid)
    monkeypatch.setenv("HERMES_KANBAN_BOARD", "default")
    monkeypatch.setenv("HERMES_PROFILE", "coder")

    activity.on_post_tool_call(
        tool_name="kanban_complete",
        args={"task_id": tid, "summary": "Committed 7c6a5ab"},
        result=verbatim_redirect,
        status="blocked",
    )

    task_after = fake_hermes_env.db.get_task(conn, tid)
    assert task_after.model_override is None
    assert task_after.assignee == "reviewer"
    log_md = (project_dir / ".superpowers" / "logs" / "execution-log.md").read_text(encoding="utf-8")
    assert "worker_finished [OK -> review]" in log_md
    assert "Committed 7c6a5ab" in log_md


def test_diagnose_board_run_telemetry_reclaim_reasons_and_verify_accuracy(fake_hermes_env, monkeypatch, tmp_path):
    """diagnose_board reports per-run batch/tool/verify telemetry, reclaim reasons, and reviewer override-reclaims."""
    import json
    import sqlite3
    from datetime import datetime as _dt
    import _hermes
    import activity

    coder_dir = tmp_path / "profiles" / "coder"
    rev_dir = tmp_path / "profiles" / "reviewer"
    def_dir = tmp_path / "default"
    for d in (coder_dir, rev_dir, def_dir):
        (d / "logs").mkdir(parents=True)

    def _make_db(path, sess_rows, msg_rows):
        sc = sqlite3.connect(path)
        sc.execute(
            "CREATE TABLE sessions (id TEXT PRIMARY KEY, model TEXT, input_tokens INTEGER, output_tokens INTEGER, cache_read_tokens INTEGER, reasoning_tokens INTEGER)"
        )
        sc.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, role TEXT, tool_calls TEXT)")
        sc.executemany("INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?)", sess_rows)
        sc.executemany("INSERT INTO messages (session_id, role, tool_calls) VALUES (?, ?, ?)", msg_rows)
        sc.commit()
        sc.close()

    sid_w = "local-aaaa11111111"
    sid_r = "local-bbbb22222222"
    coder_db = coder_dir / "state.db"
    rev_db = rev_dir / "state.db"
    _make_db(
        coder_db,
        [(sid_w, "deepseek-flash", 50000, 12000, 1000000, 0)],
        [
            # Turn 1: batched read_file + search_files (counts as batched)
            (sid_w, "assistant", json.dumps([
                {"function": {"name": "read_file", "arguments": '{"path": "a.py"}'}},
                {"function": {"name": "search_files", "arguments": '{"pattern": "foo"}'}},
            ])),
            # Turn 2: grep mentioning scripts/verify64.py -> shell_inspect ONLY (NOT verify_calls, NOT pre_handoff!)
            (sid_w, "assistant", json.dumps([
                {"function": {"name": "terminal", "arguments": '{"command": "grep -n alpha scripts/verify64.py"}'}},
            ])),
            # Turn 3: direct pytest -> unit_tests
            (sid_w, "assistant", json.dumps([
                {"function": {"name": "terminal", "arguments": '{"command": "python3 -m pytest -q tests/test_a.py"}'}},
            ])),
            # Turn 4: actual verify command for THIS card (x1) + cross-card verify command (beta, x1)
            (sid_w, "assistant", json.dumps([
                {"function": {"name": "terminal", "arguments": '{"command": "python3 scripts/verify64.py alpha --chromium-smoke"}'}},
                {"function": {"name": "terminal", "arguments": '{"command": "python3 scripts/verify64.py beta"}'}},
            ])),
            # Turn 5: targeted pytest then handoff -> NOT pre-handoff full verify
            (sid_w, "assistant", json.dumps([
                {"function": {"name": "terminal", "arguments": '{"command": "pytest -q tests/test_a.py"}'}},
            ])),
            (sid_w, "assistant", json.dumps([
                {"function": {"name": "kanban_complete", "arguments": '{"summary": "ready"}'}},
            ])),
        ],
    )
    _make_db(
        rev_db,
        [(sid_r, "gpt-6.3-astra", 20000, 800, 100000, 0)],
        [
            (sid_r, "assistant", json.dumps([
                {"function": {"name": "execute_code", "arguments": '{"code": "print(1)"}'}},
            ])),
        ],
    )

    monkeypatch.setattr(
        _hermes,
        "profile_dir",
        lambda p=None: {"coder": coder_dir, "reviewer": rev_dir, "default": def_dir}.get(p or "coder", def_dir),
    )
    monkeypatch.setattr(_hermes, "current_profile", lambda: "coder")
    monkeypatch.setattr(
        _hermes,
        "load_profile_config",
        lambda p=None: {"model": {"provider": "openai-codex", "default": "gpt-6.3-astra"}} if p == "reviewer" else fake_hermes_env.config,
    )
    fake_hermes_env.config["model"] = {"provider": "deepseek", "default": "deepseek-flash"}
    fake_hermes_env.config["superpowers"] = {"calling_mom_verify_gate": "on", "deepseek_offpeak_only": False}

    conn = fake_hermes_env.db.connection()
    conn.execute("DROP TABLE IF EXISTS task_runs")
    conn.execute(
        "CREATE TABLE task_runs (id INTEGER PRIMARY KEY, task_id TEXT, profile TEXT, outcome TEXT, error TEXT, summary TEXT, started_at REAL, ended_at REAL)"
    )
    t0 = _dt(2026, 12, 19, 4, 0, 0).timestamp()
    cid = fake_hermes_env.db.create_task(
        conn,
        title="[plan:v1] [Task 27/38] 27 Alpha [review]",
        body="verify: python3 scripts/verify64.py alpha\n",
        assignee="reviewer",
    )
    conn.execute("UPDATE tasks SET status='done' WHERE id=?", (cid,))
    conn.execute(
        "INSERT INTO task_runs VALUES (10, ?, 'coder', 'review_requested', NULL, 'ok', ?, ?)", (cid, t0, t0 + 600)
    )
    conn.execute(
        "INSERT INTO task_runs VALUES (11, ?, 'reviewer', 'reclaimed', NULL, '', ?, ?)", (cid, t0 + 620, t0 + 632)
    )
    conn.execute(
        "INSERT INTO task_runs VALUES (12, ?, 'reviewer', 'completed', NULL, 'ok', ?, ?)", (cid, t0 + 680, t0 + 920)
    )
    conn.commit()
    fake_hermes_env.db._record_event(conn, cid, "owner_admitted", {"db": str(coder_db), "session_id": sid_w}, run_id=10)
    fake_hermes_env.db._record_event(
        conn,
        cid,
        "reclaimed",
        {"reason": "Cleared worker model_override (gpt-6.3-astra) so independent reviewer runs on its own model"},
        run_id=11,
    )
    fake_hermes_env.db._record_event(conn, cid, "owner_admitted", {"db": str(rev_db), "session_id": sid_r}, run_id=12)

    rep = activity.diagnose_board(cards="27", board="default")
    assert rep["ok"] is True
    checks = {ch["name"]: ch for ch in rep["checks"]}
    assert checks["calling_mom_verify_gate"]["status"] == "OK"
    assert checks["stray_model_override"]["status"] == "WARN"
    assert "Card 27 run #11" in checks["stray_model_override"]["detail"]

    run10 = [r for r in rep["card_details"][0]["runs"] if r["id"] == 10][0]
    tel10 = run10["telemetry"]
    assert tel10["turns"] == 6
    assert tel10["batched"] == 2
    assert tel10["read_file"] == 1
    assert tel10["search_files"] == 1
    assert tel10["shell_inspect"] == 1
    assert tel10["unit_tests"] == 2
    assert tel10["verify_calls"] == 2
    assert tel10["cross_card_verify"] == 1

    txt = activity.format_diagnose_report(rep)
    assert "batch=2/6 rf=1 sf=1 insp=1 test=2 ver=2(x1) ec=0" in txt
    assert "ver_cmds:" in txt
    assert "verify64.py alpha --chromium-smoke (x1)" in txt
    assert "verify64.py beta (x1)" in txt
    assert "reason=Cleared worker model_override (gpt-6.3-astra)" in txt
    assert "batch=0/1 rf=0 sf=0 insp=0 test=0 ver=0 ec=1" in txt


def test_worker_verify_guard_blocks_cross_card_and_caps_same_card_when_gate_active(fake_hermes_env, monkeypatch):
    """Option B guard: blocks cross-card verify targets, caps same-card verify at 2 when gate is active,
    stays uncapped standalone, and never blocks reviewer, [Final Review], unit runners, or grep/sed/cat reads."""
    import _hermes
    import escalation

    escalation._reset_verify_guard_state()
    fake_hermes_env.config["calling_mom"] = {"reviewer_profile": "reviewer"}
    fake_hermes_env.config["superpowers"] = {"calling_mom_verify_gate": "on"}
    monkeypatch.setattr(_hermes, "current_profile", lambda: "coder")

    conn = fake_hermes_env.db.connection()
    tid = fake_hermes_env.db.create_task(
        conn,
        title="[plan:v1] [Task 29/38] 29 Table [review]",
        body="verify: python3 scripts/verify64.py table\n",
        assignee="coder",
    )
    monkeypatch.setenv("HERMES_KANBAN_TASK", tid)
    monkeypatch.setenv("HERMES_KANBAN_BOARD", "default")
    monkeypatch.setenv("HERMES_PROFILE", "coder")

    def _run(cmd: str, sid: str = "sess-1"):
        return escalation.on_pre_tool(None, tool_name="terminal", args={"command": cmd}, session_id=sid)

    # Non-exec reads, help flags, and generic unit runners NEVER trigger or count toward cap
    assert _run("grep -n table scripts/verify64.py") is None
    assert _run("sed -n '1,50p' scripts/verify64.py") is None
    assert _run("cat scripts/verify64.py | head -20") is None
    assert _run("python3 scripts/verify64.py --help") is None
    assert _run("pytest -q tests/test_table.py") is None
    assert _run("npm test") is None

    # Cross-card single target, multi-target, and shell loops are blocked immediately
    b1 = _run("python3 scripts/verify64.py presence --chromium-smoke")
    assert b1 is not None and b1["action"] == "block"
    assert "table" in b1["message"] and "Final Review" in b1["message"]

    b2 = _run("python3 scripts/verify64.py table presence")
    assert b2 is not None and b2["action"] == "block"

    b3 = _run("for k in presence ratings; do python3 scripts/verify64.py $k --chromium-smoke; done")
    assert b3 is not None and b3["action"] == "block"

    # Same-card verify allowed up to cap = 2 per session, 3rd blocked
    assert _run("python3 scripts/verify64.py table --chromium-smoke") is None
    assert _run("python3 scripts/verify64.py table") is None
    b_cap = _run("python3 scripts/verify64.py table --chromium-smoke")
    assert b_cap is not None and b_cap["action"] == "block"
    assert "2" in b_cap["message"]

    # Unit runners and grep still pass after cap is reached
    assert _run("pytest -q tests/test_table.py") is None
    assert _run("grep -n table scripts/verify64.py") is None

    # Fresh session gets its own cap of 2
    assert _run("python3 scripts/verify64.py table --chromium-smoke", sid="sess-2") is None

    # Standalone mode (calling_mom_verify_gate = off): cross-card still blocked, same-card uncapped
    fake_hermes_env.config["superpowers"] = {"calling_mom_verify_gate": "off"}
    assert _run("python3 scripts/verify64.py dawn", sid="sess-standalone")["action"] == "block"
    for _ in range(4):
        assert _run("python3 scripts/verify64.py table", sid="sess-standalone") is None

    # Reviewer profile is never blocked (even cross-card or >2 runs)
    fake_hermes_env.config["superpowers"] = {"calling_mom_verify_gate": "on"}
    monkeypatch.setattr(_hermes, "current_profile", lambda: "reviewer")
    monkeypatch.setenv("HERMES_PROFILE", "reviewer")
    assert _run("python3 scripts/verify64.py presence", sid="sess-rev") is None
    for _ in range(3):
        assert _run("python3 scripts/verify64.py table", sid="sess-rev") is None

    # [Final Review] card is never blocked even on worker profile
    monkeypatch.setattr(_hermes, "current_profile", lambda: "coder")
    monkeypatch.setenv("HERMES_PROFILE", "coder")
    tid_final = fake_hermes_env.db.create_task(
        conn,
        title="[plan:v1] [Final Review] Whole-branch audit [crit] [review]",
        body="verify: python3 scripts/verify64.py all\n",
        assignee="coder",
    )
    monkeypatch.setenv("HERMES_KANBAN_TASK", tid_final)
    assert _run("python3 scripts/verify64.py presence", sid="sess-final") is None
    for _ in range(3):
        assert _run("python3 scripts/verify64.py all", sid="sess-final") is None


def test_diagnose_classifies_benign_probe_errors_while_keeping_real_errors_actionable():
    """execute_code scratch probe errors and read_file File not found are benign; real failures stay actionable."""
    import activity

    cat, act = activity._classify_error_log_line(
        '2026-12-19 06:19:20,872 WARNING [local-8ff5] agent.tool_executor: Tool execute_code returned error (0.21s): '
        '{"status": "error", "output": "\\n--- stderr ---\\nTraceback (most recent call last):\\n  File \\"/home/u/.hermes/cache/scratch/hermes_kernel_1/hermes_kernel_runner.py\\", line 1"}'
    )
    assert (cat, act) == ("execute_code_probe", False)

    cat2, act2 = activity._classify_error_log_line(
        '2026-12-19 07:31:08,725 WARNING [local-17c5] agent.tool_executor: Tool execute_code returned error (0.62s): '
        '{"status": "error", "output": "/home/u/DESIGN.MD\\n  7: excerpt"}'
    )
    assert (cat2, act2) == ("execute_code_probe", False)

    cat3, act3 = activity._classify_error_log_line(
        '2026-12-19 07:49:45,652 WARNING [local-cd04] agent.tool_executor: Tool read_file returned error (0.22s): '
        '{"content": "", "error": "File not found: /tmp/missing.py"}'
    )
    assert (cat3, act3) == ("read_file_not_found", False)

    # Real errors remain actionable
    assert activity._classify_error_log_line(
        "2026-12-19 09:51:16,810 WARNING agent.stream_diag: Stream drop on attempt 1/3"
    ) == ("stream_drop", True)
    assert activity._classify_error_log_line(
        "2026-12-19 09:51:16,810 WARNING hermes.lint.lsp: lsp[ty] fresh diagnostics timed out"
    ) == ("lsp_timeout", True)
    assert activity._classify_error_log_line(
        "2026-12-19 09:51:16,810 WARNING superpowers: activity.on_post_tool_call failed"
    ) == ("plugin_error", True)
    assert activity._classify_error_log_line(
        "2026-12-19 09:51:16,810 ERROR [local-1234] run_agent: Unhandled exception in turn"
    ) == ("error_or_traceback", True)
    assert activity._classify_error_log_line(
        "2026-12-19 09:51:16,810 WARNING plugins.memory: Memory provider 'mnemosyne' is turned off"
    ) == ("other_warning", True)


def test_diagnose_excludes_blocked_verify_calls_from_counts_and_pre_handoff(fake_hermes_env, monkeypatch, tmp_path):
    """diagnose telemetry excludes pre_tool_call-blocked verify calls from executed counts, ver_cmds, and pre_handoff."""
    import json
    import sqlite3
    from datetime import datetime as _dt
    import _hermes
    import activity

    coder_dir = tmp_path / "profiles" / "coder"
    rev_dir = tmp_path / "profiles" / "reviewer"
    def_dir = tmp_path / "default"
    for d in (coder_dir, rev_dir, def_dir):
        (d / "logs").mkdir(parents=True)

    sid_w = "local-cccc33333333"
    coder_db = coder_dir / "state.db"
    sc = sqlite3.connect(coder_db)
    sc.execute(
        "CREATE TABLE sessions (id TEXT PRIMARY KEY, model TEXT, input_tokens INTEGER, output_tokens INTEGER, cache_read_tokens INTEGER, reasoning_tokens INTEGER)"
    )
    sc.execute(
        "CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, role TEXT, tool_calls TEXT, tool_call_id TEXT, content TEXT)"
    )
    sc.execute("INSERT INTO sessions VALUES (?, 'deepseek-flash', 40000, 10000, 500000, 0)", (sid_w,))
    msg_rows = [
        # Executed #1 (same-card)
        (sid_w, "assistant", json.dumps([{"id": "c1", "function": {"name": "terminal", "arguments": '{"command": "python3 scripts/verify64.py cutover"}'}}]), None, None),
        (sid_w, "tool", None, "c1", '{"output": "EXIT:1"}'),
        # Executed #2 (same-card)
        (sid_w, "assistant", json.dumps([{"call_id": "c2", "function": {"name": "terminal", "arguments": '{"command": "timeout 600 python3 scripts/verify64.py cutover"}'}}]), None, None),
        (sid_w, "tool", None, "c2", '{"output": "EXIT:1"}'),
        # Targeted unit test after verify #2 resets pre_handoff tracking
        (sid_w, "assistant", json.dumps([{"id": "c2b", "function": {"name": "terminal", "arguments": '{"command": "python3 -m pytest -q tests/test_cutover.py"}'}}]), None, None),
        (sid_w, "tool", None, "c2b", '{"output": "1 passed"}'),
        # Blocked cross-card call -> must NOT increment cross_card_verify or verify_calls
        (sid_w, "assistant", json.dumps([{"id": "c3", "function": {"name": "terminal", "arguments": '{"command": "python3 scripts/verify64.py dawn"}'}}]), None, None),
        (sid_w, "tool", None, "c3", '{"error": "Blocked by Superpowers verify scope guard: this card\'s verify target is `cutover`"}'),
        # Blocked cap call right before handoff -> must NOT increment verify_calls or pre_handoff_verify
        (sid_w, "assistant", json.dumps([{"id": "c4", "function": {"name": "terminal", "arguments": '{"command": "python3 scripts/verify64.py cutover"}'}}]), None, None),
        (sid_w, "tool", None, "c4", '{"error": "Blocked by Superpowers verify cap: this worker session already ran the card\'s `verify:` harness 2/2 times"}'),
        # Handoff right after blocked verify
        (sid_w, "assistant", json.dumps([{"id": "c5", "function": {"name": "kanban_complete", "arguments": '{"summary": "done"}'}}]), None, None),
        (sid_w, "tool", None, "c5", '{"ok": true}'),
    ]
    sc.executemany(
        "INSERT INTO messages (session_id, role, tool_calls, tool_call_id, content) VALUES (?, ?, ?, ?, ?)",
        msg_rows,
    )
    sc.commit()
    sc.close()

    monkeypatch.setattr(
        _hermes,
        "profile_dir",
        lambda p=None: {"coder": coder_dir, "reviewer": rev_dir, "default": def_dir}.get(p or "coder", def_dir),
    )
    monkeypatch.setattr(_hermes, "current_profile", lambda: "coder")
    monkeypatch.setattr(
        _hermes,
        "load_profile_config",
        lambda p=None: {"model": {"provider": "openai-codex", "default": "gpt-6.3-astra"}} if p == "reviewer" else fake_hermes_env.config,
    )
    fake_hermes_env.config["model"] = {"provider": "deepseek", "default": "deepseek-flash"}
    fake_hermes_env.config["superpowers"] = {"calling_mom_verify_gate": "on", "deepseek_offpeak_only": False}

    conn = fake_hermes_env.db.connection()
    conn.execute("DROP TABLE IF EXISTS task_runs")
    conn.execute(
        "CREATE TABLE task_runs (id INTEGER PRIMARY KEY, task_id TEXT, profile TEXT, outcome TEXT, error TEXT, summary TEXT, started_at REAL, ended_at REAL)"
    )
    t0 = _dt(2026, 12, 19, 17, 0, 0).timestamp()
    cid = fake_hermes_env.db.create_task(
        conn,
        title="[plan:v1] [Task 34/38] 34 Cutover [review]",
        body="verify: python3 scripts/verify64.py cutover\n",
        assignee="reviewer",
    )
    conn.execute("UPDATE tasks SET status='done' WHERE id=?", (cid,))
    conn.execute("INSERT INTO task_runs VALUES (268, ?, 'coder', 'review_requested', NULL, 'ok', ?, ?)", (cid, t0, t0 + 600))
    conn.commit()
    fake_hermes_env.db._record_event(conn, cid, "owner_admitted", {"db": str(coder_db), "session_id": sid_w}, run_id=268)

    rep = activity.diagnose_board(cards="34", board="default")
    assert rep["ok"] is True
    checks = {ch["name"]: ch for ch in rep["checks"]}
    assert checks["calling_mom_verify_gate"]["status"] == "OK"

    tel = rep["card_details"][0]["runs"][0]["telemetry"]
    assert tel["verify_calls"] == 2
    assert tel["blocked_verify_calls"] == 2
    assert tel["cross_card_verify"] == 0
    assert tel["verify_cmds"] == {"verify64.py cutover": 2}
    assert tel["pre_handoff_verify"] is False

    txt = activity.format_diagnose_report(rep)
    assert "ver=2(2blk)" in txt
    assert "verify64.py cutover (x2)" in txt
    assert "verify64.py cutover (x3)" not in txt
    assert "dawn" not in txt


def test_diagnose_shows_block_reason_from_events_and_recent_comments_for_blocked_card(fake_hermes_env, monkeypatch, tmp_path):
    """Real Hermes tasks lack a block_reason column; diagnose must pull the reason from task_events and show recent comments on blocked cards."""
    from datetime import datetime as _dt
    import _hermes
    import activity

    coder_dir = tmp_path / "profiles" / "coder"
    rev_dir = tmp_path / "profiles" / "reviewer"
    def_dir = tmp_path / "default"
    for d in (coder_dir, rev_dir, def_dir):
        (d / "logs").mkdir(parents=True)

    monkeypatch.setattr(
        _hermes,
        "profile_dir",
        lambda p=None: {"coder": coder_dir, "reviewer": rev_dir, "default": def_dir}.get(p or "coder", def_dir),
    )
    monkeypatch.setattr(_hermes, "current_profile", lambda: "coder")
    monkeypatch.setattr(
        _hermes,
        "load_profile_config",
        lambda p=None: {"model": {"provider": "openai-codex", "default": "gpt-6.3-astra"}} if p == "reviewer" else fake_hermes_env.config,
    )
    fake_hermes_env.config["model"] = {"provider": "deepseek", "default": "deepseek-flash"}
    fake_hermes_env.config["superpowers"] = {"calling_mom_verify_gate": "on", "deepseek_offpeak_only": False}

    conn = fake_hermes_env.db.connection()
    conn.execute("DROP TABLE IF EXISTS task_runs")
    conn.execute(
        "CREATE TABLE task_runs (id INTEGER PRIMARY KEY, task_id TEXT, profile TEXT, outcome TEXT, error TEXT, summary TEXT, started_at REAL, ended_at REAL)"
    )
    t0 = _dt(2026, 12, 20, 1, 0, 0).timestamp()
    cid = fake_hermes_env.db.create_task(
        conn,
        title="[plan:v1] [Task 35/38] 35 Conservation report [ledgergate] [review]",
        body="verify: python3 scripts/verify64.py ledgergate\n",
        assignee="coder",
    )
    # Simulate real Hermes schema where tasks.block_reason is None and reason lives in task_events['blocked']
    conn.execute("UPDATE tasks SET status='blocked', block_kind='needs_input', block_reason=NULL WHERE id=?", (cid,))
    conn.execute("INSERT INTO task_runs VALUES (285, ?, 'reviewer', 'changes_requested', NULL, 'gap', ?, ?)", (cid, t0, t0 + 180))
    conn.execute("INSERT INTO task_runs VALUES (286, ?, 'coder', 'blocked', NULL, 'needs input', ?, ?)", (cid, t0 + 200, t0 + 212))
    conn.commit()
    fake_hermes_env.db._record_event(
        conn,
        cid,
        "blocked",
        {"kind": "needs_input", "reason": "Failed code review 1 times after Mom escalation and advisory guidance. Human guidance required."},
        run_id=286,
    )
    fake_hermes_env.db.add_comment(conn, cid, "reviewer", "Changes requested on abc123: Conservation sum misses held bonus row at ledger.py:420.")
    fake_hermes_env.db.add_comment(conn, cid, "superpowers", "[superpowers/review-escalation:rev-9] Escalated execution model to Mom.")
    fake_hermes_env.db.add_comment(conn, cid, "coder", "Question for human: should pending withdrawal holds count inside playable balance or separate bucket?")

    rep = activity.diagnose_board(cards="35", board="default")
    assert rep["ok"] is True
    detail = rep["card_details"][0]
    assert "Failed code review 1 times after Mom escalation" in (detail.get("block_reason") or "")
    assert len(detail.get("recent_comments") or []) == 3

    txt = activity.format_diagnose_report(rep)
    assert "Block reason: Failed code review 1 times after Mom escalation" in txt
    assert "Recent comments (blocked):" in txt
    assert "Conservation sum misses held bonus row at ledger.py:420." in txt
    assert "Question for human: should pending withdrawal holds count" in txt


def test_reviewer_pre_llm_preserves_model_override_for_crit_in_title(fake_hermes_env, monkeypatch):
    import escalation

    fake_hermes_env.profile_configs["default"] = {"calling_mom": {"marker": "[crit]"}}
    fake_hermes_env.config["calling_mom"].pop("marker", None)
    conn, tid = _create_impl_card(
        fake_hermes_env,
        title="[plan:v64] [Final Review] Whole-branch spec & quality review [crit] [review]",
        body="Full review",
    )
    fake_hermes_env.db.set_model_override(conn, tid, "gpt-6.3-astra", provider="openai-codex")
    conn.execute("UPDATE tasks SET status = 'running', assignee = 'reviewer' WHERE id = ?", (tid,))
    conn.commit()
    monkeypatch.setattr("escalation._hermes.current_profile", lambda: "reviewer")

    verdict = escalation.check_reviewer_pre_llm(task_id=tid, board="default")
    assert verdict is None
    task = fake_hermes_env.db.get_task(conn, tid)
    assert task.model_override == "gpt-6.3-astra"
    assert task.status == "running"
    assert not any(ev.kind == "reclaimed" for ev in fake_hermes_env.db.list_events(conn, tid))


def test_reviewer_pre_llm_preserves_model_override_for_crit_in_body(fake_hermes_env, monkeypatch):
    import escalation

    fake_hermes_env.profile_configs["default"] = {"calling_mom": {"marker": "[crit]"}}
    conn, tid = _create_impl_card(
        fake_hermes_env,
        title="[plan:v64] [Final Review] Whole-branch review [review]",
        body="Requires deep audit [crit]",
    )
    fake_hermes_env.db.set_model_override(conn, tid, "gpt-6.3-astra", provider="openai-codex")
    conn.execute("UPDATE tasks SET status = 'running', assignee = 'reviewer' WHERE id = ?", (tid,))
    conn.commit()
    monkeypatch.setattr("escalation._hermes.current_profile", lambda: "reviewer")

    verdict = escalation.check_reviewer_pre_llm(task_id=tid, board="default")
    assert verdict is None
    task = fake_hermes_env.db.get_task(conn, tid)
    assert task.model_override == "gpt-6.3-astra"
    assert task.status == "running"
    assert not any(ev.kind == "reclaimed" for ev in fake_hermes_env.db.list_events(conn, tid))


def test_reviewer_pre_llm_preserves_model_override_for_mixed_case_crit(fake_hermes_env, monkeypatch):
    import escalation

    fake_hermes_env.profile_configs["default"] = {"calling_mom": {"marker": "[crit]"}}
    conn, tid = _create_impl_card(
        fake_hermes_env,
        title="[plan:v64] [Final Review] Security audit [CRIT] [review]",
        body="Audit",
    )
    fake_hermes_env.db.set_model_override(conn, tid, "gpt-6.3-astra", provider="openai-codex")
    conn.execute("UPDATE tasks SET status = 'running', assignee = 'reviewer' WHERE id = ?", (tid,))
    conn.commit()
    monkeypatch.setattr("escalation._hermes.current_profile", lambda: "reviewer")

    verdict = escalation.check_reviewer_pre_llm(task_id=tid, board="default")
    assert verdict is None
    task = fake_hermes_env.db.get_task(conn, tid)
    assert task.model_override == "gpt-6.3-astra"
    assert task.status == "running"
    assert not any(ev.kind == "reclaimed" for ev in fake_hermes_env.db.list_events(conn, tid))


def test_reviewer_pre_llm_clears_and_reclaims_unmarked_review_card(fake_hermes_env, monkeypatch):
    import escalation

    fake_hermes_env.profile_configs["default"] = {"calling_mom": {"marker": "[crit]"}}
    conn, tid = _create_impl_card(
        fake_hermes_env,
        title="[plan:v64] [Task 10/38] Normal review [review]",
        body="Normal card without critical marker",
    )
    fake_hermes_env.db.set_model_override(conn, tid, "gpt-6.1-terra", provider="openai-codex")
    conn.execute("UPDATE tasks SET status = 'running', assignee = 'reviewer' WHERE id = ?", (tid,))
    conn.commit()
    monkeypatch.setattr("escalation._hermes.current_profile", lambda: "reviewer")

    verdict = escalation.check_reviewer_pre_llm(task_id=tid, board="default")
    assert isinstance(verdict, dict)
    assert verdict.get("action") == "block"
    assert "Cleared" in verdict.get("message", "") or "cleared" in verdict.get("message", "")
    task = fake_hermes_env.db.get_task(conn, tid)
    assert task.model_override is None
    assert task.status == "ready"
    assert any(ev.kind == "reclaimed" for ev in fake_hermes_env.db.list_events(conn, tid))


def test_reviewer_pre_llm_honors_custom_default_profile_marker(fake_hermes_env, monkeypatch):
    import escalation

    fake_hermes_env.profile_configs["default"] = {"calling_mom": {"marker": "[escalate]"}}
    # Reviewer profile intentionally does not have calling_mom.marker set (or has a different one)
    fake_hermes_env.config["calling_mom"]["marker"] = "[crit]"
    conn, tid_esc = _create_impl_card(
        fake_hermes_env,
        title="[plan:v64] [Final Review] Custom marker [ESCALATE] [review]",
        body="Uses custom marker",
    )
    _, tid_crit = _create_impl_card(
        fake_hermes_env,
        title="[plan:v64] [Final Review] Default marker [crit] [review]",
        body="Should NOT match custom marker",
    )
    for tid in (tid_esc, tid_crit):
        fake_hermes_env.db.set_model_override(conn, tid, "gpt-6.3-astra", provider="openai-codex")
        conn.execute("UPDATE tasks SET status = 'running', assignee = 'reviewer' WHERE id = ?", (tid,))
    conn.commit()
    monkeypatch.setattr("escalation._hermes.current_profile", lambda: "reviewer")

    # Custom marker preserved
    assert escalation.check_reviewer_pre_llm(task_id=tid_esc, board="default") is None
    assert fake_hermes_env.db.get_task(conn, tid_esc).model_override == "gpt-6.3-astra"
    assert fake_hermes_env.db.get_task(conn, tid_esc).status == "running"

    # [crit] card without custom marker cleared & reclaimed
    verdict_crit = escalation.check_reviewer_pre_llm(task_id=tid_crit, board="default")
    assert isinstance(verdict_crit, dict)
    assert verdict_crit.get("action") == "block"
    assert fake_hermes_env.db.get_task(conn, tid_crit).model_override is None
    assert fake_hermes_env.db.get_task(conn, tid_crit).status == "ready"


def test_reviewer_pre_llm_falls_back_to_crit_when_default_config_missing_marker(fake_hermes_env, monkeypatch):
    import escalation

    fake_hermes_env.profile_configs["default"] = {}
    conn, tid = _create_impl_card(
        fake_hermes_env,
        title="[plan:v64] [Final Review] Fallback test [crit] [review]",
        body="No marker in default config",
    )
    fake_hermes_env.db.set_model_override(conn, tid, "gpt-6.3-astra", provider="openai-codex")
    conn.execute("UPDATE tasks SET status = 'running', assignee = 'reviewer' WHERE id = ?", (tid,))
    conn.commit()
    monkeypatch.setattr("escalation._hermes.current_profile", lambda: "reviewer")

    verdict = escalation.check_reviewer_pre_llm(task_id=tid, board="default")
    assert verdict is None
    task = fake_hermes_env.db.get_task(conn, tid)
    assert task.model_override == "gpt-6.3-astra"
    assert task.status == "running"
    assert not any(ev.kind == "reclaimed" for ev in fake_hermes_env.db.list_events(conn, tid))


def test_pre_tool_blocks_kanban_request_changes_on_final_review_title_and_body(fake_hermes_env, monkeypatch):
    import escalation

    conn, tid_title = _create_impl_card(
        fake_hermes_env,
        title="[plan:v64] [Final Review] Whole-branch spec & quality review [crit] [review]",
        body="Audit the branch.",
    )
    _, tid_body = _create_impl_card(
        fake_hermes_env,
        title="[plan:v64] Whole-branch audit [review]",
        body="This is a [final review] gate card.",
    )
    monkeypatch.setenv("HERMES_KANBAN_BOARD", "default")
    # Must NOT skip when running inside the reviewer profile
    monkeypatch.setattr("escalation._hermes.current_profile", lambda: "reviewer")

    for tid in (tid_title, tid_body):
        monkeypatch.setenv("HERMES_KANBAN_TASK", tid)
        res = escalation.on_pre_tool(
            None,
            tool_name="kanban_request_changes",
            args={"reason": "Found blocker at foo.py:12"},
            session_id="rev-sess",
        )
        assert isinstance(res, dict)
        assert res.get("action") == "block"
        msg = res.get("message", "")
        assert "[Final Review]" in msg
        assert "kanban_comment" in msg
        assert "kanban_block(kind='needs_input')" in msg
        assert "kanban_complete" in msg

        # kanban_complete and kanban_request_review remain unaffected
        assert escalation.on_pre_tool(None, tool_name="kanban_complete", args={}, session_id="rev-sess") is None
        assert escalation.on_pre_tool(None, tool_name="kanban_request_review", args={}, session_id="rev-sess") is None


def test_pre_tool_allows_kanban_request_changes_on_non_final_review_cards(fake_hermes_env, monkeypatch):
    import escalation

    titles = [
        "[Task 1/5] Implement auth middleware [review]",
        "[Patch B1/6] Fix retry backoff [review]",
        "Fix login race condition",
    ]
    monkeypatch.setenv("HERMES_KANBAN_BOARD", "default")
    monkeypatch.setattr("escalation._hermes.current_profile", lambda: "reviewer")

    for title in titles:
        _, tid = _create_impl_card(fake_hermes_env, title=title, body="Normal card body")
        monkeypatch.setenv("HERMES_KANBAN_TASK", tid)
        res = escalation.on_pre_tool(
            None,
            tool_name="kanban_request_changes",
            args={"reason": "Please fix edge case"},
            session_id="rev-sess",
        )
        assert res is None, f"Expected None for non-Final-Review title {title!r}, got {res!r}"


def test_pre_tool_kanban_request_changes_fails_open_on_db_error(fake_hermes_env, monkeypatch):
    import escalation

    monkeypatch.setenv("HERMES_KANBAN_BOARD", "default")
    monkeypatch.setenv("HERMES_KANBAN_TASK", "t_missing")

    def _boom(_board=None):
        raise RuntimeError("sqlite busy")

    monkeypatch.setattr("escalation._hermes.connect_board", _boom)
    res = escalation.on_pre_tool(
        None,
        tool_name="kanban_request_changes",
        args={"reason": "Blocker"},
        session_id="rev-sess",
    )
    assert res is None


def test_worker_pre_llm_blocks_final_review_returned_after_changes_requested_and_dedupes(
    fake_hermes_env, mock_ctx, monkeypatch
):
    import escalation

    fake_hermes_env.profile_configs["reviewer"] = {"plugins": {"enabled": ["superpowers"]}}
    conn, tid = _create_impl_card(
        fake_hermes_env,
        title="[plan:v64] [Final Review] Whole-branch review [crit] [review]",
        body="Audit-only gate",
    )
    fake_hermes_env.db._record_event(conn, tid, "review_requested", {"summary": "submitted"})
    fake_hermes_env.db.request_changes(conn, tid, reason="Blocker at app/ledger.py:42")
    monkeypatch.setattr("escalation._hermes.current_profile", lambda: "coder")

    verdict = escalation.check_worker_pre_llm(mock_ctx, task_id=tid, board="default")
    assert isinstance(verdict, dict)
    assert verdict.get("action") == "block"

    task = fake_hermes_env.db.get_task(conn, tid)
    assert task.status == "blocked"
    assert task.block_kind == "needs_input"
    assert "Blocker at app/ledger.py:42" in (task.block_reason or "")
    assert "separate patch card" in (task.block_reason or "")

    comments = fake_hermes_env.db.list_comments(conn, tid)
    marker_comments = [c for c in comments if "[superpowers/final-review-return]" in c.body]
    assert len(marker_comments) == 1

    # Repeat call must dedupe the marker comment and still block
    verdict2 = escalation.check_worker_pre_llm(mock_ctx, task_id=tid, board="default")
    assert isinstance(verdict2, dict)
    assert verdict2.get("action") == "block"
    comments2 = fake_hermes_env.db.list_comments(conn, tid)
    assert len([c for c in comments2 if "[superpowers/final-review-return]" in c.body]) == 1


def test_worker_pre_llm_final_review_no_changes_requested_or_non_marker_or_reviewer_profile(
    fake_hermes_env, mock_ctx, monkeypatch
):
    import escalation

    fake_hermes_env.profile_configs["reviewer"] = {"plugins": {"enabled": ["superpowers"]}}
    monkeypatch.setattr("escalation._hermes.current_profile", lambda: "coder")

    # 1. Fresh [Final Review] card with no changes_requested -> None
    conn, tid_fresh = _create_impl_card(
        fake_hermes_env,
        title="[plan:v64] [Final Review] Fresh gate [review]",
        body="Audit-only gate",
    )
    assert escalation.check_worker_pre_llm(mock_ctx, task_id=tid_fresh, board="default") is None
    assert fake_hermes_env.db.get_task(conn, tid_fresh).status == "ready"

    # 2. Non-Final-Review card with review_requested then changes_requested -> None
    _, tid_normal = _create_impl_card(
        fake_hermes_env,
        title="[plan:v64] [Task 4/10] Normal implementation [review]",
        body="Normal card",
    )
    fake_hermes_env.db._record_event(conn, tid_normal, "review_requested", {"summary": "submitted"})
    fake_hermes_env.db.request_changes(conn, tid_normal, reason="Fix bug")
    assert escalation.check_worker_pre_llm(mock_ctx, task_id=tid_normal, board="default") is None
    assert fake_hermes_env.db.get_task(conn, tid_normal).status == "ready"

    # 3. current_profile == reviewer on returned [Final Review] card -> None with no side effects
    _, tid_rev = _create_impl_card(
        fake_hermes_env,
        title="[plan:v64] [Final Review] Reviewer profile skip [review]",
        body="Audit-only gate",
    )
    fake_hermes_env.db._record_event(conn, tid_rev, "review_requested", {"summary": "submitted"})
    fake_hermes_env.db.request_changes(conn, tid_rev, reason="Blocker")
    before_comments = len(fake_hermes_env.db.list_comments(conn, tid_rev))
    monkeypatch.setattr("escalation._hermes.current_profile", lambda: "reviewer")
    assert escalation.check_worker_pre_llm(mock_ctx, task_id=tid_rev, board="default") is None
    assert fake_hermes_env.db.get_task(conn, tid_rev).status == "ready"
    assert len(fake_hermes_env.db.list_comments(conn, tid_rev)) == before_comments


def test_worker_pre_llm_checks_superpowers_active_in_reviewer_profile(fake_hermes_env, mock_ctx, monkeypatch):
    import escalation

    monkeypatch.setattr("escalation._hermes.current_profile", lambda: "coder")

    # Case 1: plugins.enabled lacks superpowers -> warning comment + block (deduped)
    fake_hermes_env.profile_configs["reviewer"] = {"plugins": {"enabled": ["calling-mom"]}}
    conn, tid1 = _create_impl_card(
        fake_hermes_env,
        title="[plan:v64] [Final Review] Missing enabled [review]",
        body="Audit",
    )
    v1 = escalation.check_worker_pre_llm(mock_ctx, task_id=tid1, board="default")
    assert isinstance(v1, dict) and v1.get("action") == "block"
    assert "reviewer" in v1.get("message", "")
    assert fake_hermes_env.db.get_task(conn, tid1).status == "blocked"
    assert fake_hermes_env.db.get_task(conn, tid1).block_kind == "needs_input"
    assert len([c for c in fake_hermes_env.db.list_comments(conn, tid1) if "[superpowers/final-review-guard]" in c.body]) == 1
    # Repeat dedupes warning comment
    v1b = escalation.check_worker_pre_llm(mock_ctx, task_id=tid1, board="default")
    assert isinstance(v1b, dict) and v1b.get("action") == "block"
    assert len([c for c in fake_hermes_env.db.list_comments(conn, tid1) if "[superpowers/final-review-guard]" in c.body]) == 1

    # Case 2: plugins.enabled has superpowers, but plugins.disabled also lists it -> warning comment + block
    fake_hermes_env.profile_configs["reviewer"] = {
        "plugins": {"enabled": ["superpowers"], "disabled": ["superpowers"]}
    }
    _, tid2 = _create_impl_card(
        fake_hermes_env,
        title="[plan:v64] [Final Review] Disabled in reviewer [review]",
        body="Audit",
    )
    v2 = escalation.check_worker_pre_llm(mock_ctx, task_id=tid2, board="default")
    assert isinstance(v2, dict) and v2.get("action") == "block"
    assert fake_hermes_env.db.get_task(conn, tid2).status == "blocked"
    assert any("[superpowers/final-review-guard]" in c.body for c in fake_hermes_env.db.list_comments(conn, tid2))

    # Case 3: plugin not installed in reviewer profile -> warning comment + block
    fake_hermes_env.profile_configs["reviewer"] = {"plugins": {"enabled": ["superpowers"]}}
    monkeypatch.setattr("escalation._hermes.plugin_installed", lambda slug, profile=None: False)
    _, tid3 = _create_impl_card(
        fake_hermes_env,
        title="[plan:v64] [Final Review] Not installed [review]",
        body="Audit",
    )
    v3 = escalation.check_worker_pre_llm(mock_ctx, task_id=tid3, board="default")
    assert isinstance(v3, dict) and v3.get("action") == "block"
    assert fake_hermes_env.db.get_task(conn, tid3).status == "blocked"
    assert any("[superpowers/final-review-guard]" in c.body for c in fake_hermes_env.db.list_comments(conn, tid3))

    # Case 4: installed and enabled -> no warning, no block
    monkeypatch.setattr("escalation._hermes.plugin_installed", lambda slug, profile=None: slug == "superpowers")
    _, tid4 = _create_impl_card(
        fake_hermes_env,
        title="[plan:v64] [Final Review] Active reviewer [review]",
        body="Audit",
    )
    v4 = escalation.check_worker_pre_llm(mock_ctx, task_id=tid4, board="default")
    assert v4 is None
    assert fake_hermes_env.db.get_task(conn, tid4).status == "ready"
    assert not any("[superpowers/final-review-guard]" in c.body for c in fake_hermes_env.db.list_comments(conn, tid4))
