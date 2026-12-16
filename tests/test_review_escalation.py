import importlib
import threading
import time
from types import SimpleNamespace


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


def test_first_failed_review_posts_mom_advice_without_takeover_or_olymp(fake_hermes_env, mock_ctx):
    import escalation

    conn, tid = _create_impl_card(fake_hermes_env)
    fake_hermes_env.db.request_changes(conn, tid, reason="Missing edge case for empty token")

    result = escalation.process_card_escalation(mock_ctx, conn, tid, board="default", in_hook=True)
    assert result["action"] == "mom_advice_posted"
    assert len(mock_ctx.llm.calls) == 1
    call = mock_ctx.llm.calls[0]
    assert call["provider"] == "openrouter"
    assert call["model"] == "deepseek/deepseek-v4.1-flash"
    # Must NEVER include calling-mom's Olymp _GATE escalation prompt
    sys_prompt = call["messages"][0]["content"]
    assert "ESCALATE:" not in sys_prompt
    assert "olymp" not in sys_prompt.lower()

    # Worker keeps execution (no model_override takeover)
    task = fake_hermes_env.db.get_task(conn, tid)
    assert task.model_override is None
    comments = fake_hermes_env.db.list_comments(conn, tid)
    assert any("[superpowers/mom-advice:rev-" in c.body for c in comments)


def test_restart_safe_dedupe_prevents_duplicate_mom_calls_across_ticks_claims_and_reloads(
    fake_hermes_env, mock_ctx, monkeypatch
):
    import escalation
    import state

    conn, tid = _create_impl_card(fake_hermes_env)
    fake_hermes_env.db.request_changes(conn, tid, reason="Test assertion missing")

    escalation.on_dispatch_tick(mock_ctx, board="default")
    assert len(mock_ctx.llm.calls) == 1

    # Simulate gateway/worker restart by reloading both modules
    importlib.reload(state)
    escalation = importlib.reload(escalation)

    escalation.on_task_claimed(mock_ctx, task_id=tid, board="default")
    monkeypatch.setenv("HERMES_KANBAN_TASK", tid)
    monkeypatch.setenv("HERMES_KANBAN_BOARD", "default")
    monkeypatch.setenv("HERMES_PROFILE", "coder")
    assert escalation.on_pre_tool(mock_ctx, tool_name="kanban_show", args={}) is None
    assert len(mock_ctx.llm.calls) == 1

    # Also skip calling Mom if calling-mom already posted post-rejection advice
    conn2, tid2 = _create_impl_card(fake_hermes_env, title="[plan:demo] [Task 2/2] Other [review]")
    fake_hermes_env.db.request_changes(conn2, tid2, reason="Wrong return type")
    fake_hermes_env.db.add_comment(
        conn2, tid2, "coder", "[error/same_error] run 2 · deepseek/deepseek-v4.1-flash (openrouter): fix type"
    )
    res2 = escalation.process_card_escalation(mock_ctx, conn2, tid2, board="default", in_hook=True)
    assert res2["action"] == "skipped_calling_mom_advised"
    assert len(mock_ctx.llm.calls) == 1


def test_worker_pre_tool_waits_for_pending_mom_advice_and_releases_when_advice_arrives(
    fake_hermes_env, mock_ctx, monkeypatch
):
    import escalation
    import state

    fake_hermes_env.config["superpowers"]["mom_advice_timeout_s"] = 3.0
    conn, tid = _create_impl_card(fake_hermes_env)
    fake_hermes_env.db.request_changes(conn, tid, reason="Null check missing")
    events = fake_hermes_env.db.list_events(conn, tid)
    rev_id = [e.id for e in events if e.kind == "changes_requested"][-1]
    key = state.advisory_key("default", tid, rev_id)

    # Simulate an already-in-flight Mom consultation started by dispatcher tick
    outcome, _ = state.claim_advisory(key, timeout_s=3.0)
    assert outcome == "claimed"

    def _finish_soon():
        time.sleep(0.15)
        fake_hermes_env.db.add_comment(
            conn, tid, "superpowers", f"[superpowers/mom-advice:rev-{rev_id}]\nAdd null check."
        )
        state.finish_advisory(key, "completed", note="advice posted")

    worker = threading.Thread(target=_finish_soon, daemon=True)
    worker.start()

    monkeypatch.setenv("HERMES_KANBAN_TASK", tid)
    monkeypatch.setenv("HERMES_KANBAN_BOARD", "default")
    monkeypatch.setenv("HERMES_PROFILE", "coder")

    t0 = time.monotonic()
    verdict = escalation.on_pre_tool(mock_ctx, tool_name="patch", args={"path": "auth.py"})
    elapsed = time.monotonic() - t0
    worker.join(timeout=2.0)

    assert verdict is None
    assert elapsed >= 0.12
    comments = fake_hermes_env.db.list_comments(conn, tid)
    assert any(f"[superpowers/mom-advice:rev-{rev_id}]" in c.body for c in comments)


def test_worker_pre_tool_blocks_for_retry_when_hook_slice_ends_before_deadline_and_fails_open_on_timeout(
    fake_hermes_env, mock_ctx, monkeypatch
):
    import escalation
    import state

    # Case A: overall timeout (10s) > hook slice (0.35 * 0.4s = 0.14s) -> returns non-destructive wait block
    fake_hermes_env.config["superpowers"]["mom_advice_timeout_s"] = 10.0
    fake_hermes_env.config["plugins"]["hook_callback_timeout"] = 0.4
    conn, tid = _create_impl_card(fake_hermes_env)
    fake_hermes_env.db.request_changes(conn, tid, reason="Fix race")
    rev_id = [e.id for e in fake_hermes_env.db.list_events(conn, tid) if e.kind == "changes_requested"][-1]
    key = state.advisory_key("default", tid, rev_id)
    state.claim_advisory(key, timeout_s=10.0)

    monkeypatch.setenv("HERMES_KANBAN_TASK", tid)
    monkeypatch.setenv("HERMES_KANBAN_BOARD", "default")
    monkeypatch.setenv("HERMES_PROFILE", "coder")

    verdict = escalation.on_pre_tool(mock_ctx, tool_name="patch", args={"path": "x.py"})
    assert isinstance(verdict, dict)
    assert verdict["action"] == "block"
    assert "Waiting for Mom" in verdict["message"]

    # Case B: definitive timeout expires -> marks timed_out and fails open immediately
    fake_hermes_env.config["superpowers"]["mom_advice_timeout_s"] = 0.12
    fake_hermes_env.config["plugins"]["hook_callback_timeout"] = 30.0
    conn2, tid2 = _create_impl_card(fake_hermes_env, title="[plan:demo] [Task 2/2] Slow Mom [review]")
    fake_hermes_env.db.request_changes(conn2, tid2, reason="Slow endpoint test")

    def _hang(**kwargs):
        time.sleep(5.0)
        return SimpleNamespace(text="late", model="m", usage=SimpleNamespace(input_tokens=1, output_tokens=1, cost_usd=0.0))

    mock_ctx.llm.handler = _hang
    monkeypatch.setenv("HERMES_KANBAN_TASK", tid2)

    t0 = time.monotonic()
    verdict2 = escalation.on_pre_tool(mock_ctx, tool_name="kanban_show", args={})
    elapsed = time.monotonic() - t0
    assert verdict2 is None  # fail open!
    assert elapsed < 1.0
    rev2 = [e.id for e in fake_hermes_env.db.list_events(conn2, tid2) if e.kind == "changes_requested"][-1]
    rec2 = state.get_advisory(state.advisory_key("default", tid2, rev2))
    assert rec2["status"] == "timed_out"


def test_second_failed_review_pins_mom_model_on_same_card(fake_hermes_env, mock_ctx):
    import escalation

    conn, tid = _create_impl_card(fake_hermes_env)
    fake_hermes_env.db.request_changes(conn, tid, reason="Attempt 1 bug")
    escalation.process_card_escalation(mock_ctx, conn, tid, board="default")
    assert fake_hermes_env.db.get_task(conn, tid).model_override is None

    fake_hermes_env.db.request_changes(conn, tid, reason="Attempt 2 still buggy")
    res = escalation.process_card_escalation(mock_ctx, conn, tid, board="default")
    assert res["action"] == "escalated_to_mom"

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

    # Protected card never triggers LLM advice or model override
    res = escalation.process_card_escalation(mock_ctx, conn, dec_id, board="default")
    assert res["action"] == "skipped_protected"
    assert mock_ctx.llm.calls == []


def test_pre_tool_does_not_double_wait_hook_slice_on_direct_worker_start(
    fake_hermes_env, mock_ctx, monkeypatch
):
    import escalation

    # hook_budget=0.6s -> single hook slice = 0.35 * 0.6 = 0.21s; must NOT wait 2x (~0.42s)
    fake_hermes_env.config["superpowers"]["mom_advice_timeout_s"] = 5.0
    fake_hermes_env.config["plugins"]["hook_callback_timeout"] = 0.6
    conn, tid = _create_impl_card(fake_hermes_env)
    fake_hermes_env.db.request_changes(conn, tid, reason="Direct start slow Mom")

    def _slow(**kwargs):
        time.sleep(2.0)
        return SimpleNamespace(text="late", model="m", usage=SimpleNamespace(input_tokens=1, output_tokens=1, cost_usd=0.0))

    mock_ctx.llm.handler = _slow
    monkeypatch.setenv("HERMES_KANBAN_TASK", tid)
    monkeypatch.setenv("HERMES_KANBAN_BOARD", "default")
    monkeypatch.setenv("HERMES_PROFILE", "coder")

    t0 = time.monotonic()
    verdict = escalation.on_pre_tool(mock_ctx, tool_name="patch", args={"path": "a.py"})
    elapsed = time.monotonic() - t0
    assert isinstance(verdict, dict) and verdict["action"] == "block"
    assert elapsed < 0.35, f"on_pre_tool double-waited hook slice ({elapsed:.3f}s)"


def test_pre_tool_posts_timeout_note_when_pending_expired_before_poll(
    fake_hermes_env, mock_ctx, monkeypatch
):
    import escalation
    import state

    fake_hermes_env.config["superpowers"]["mom_advice_timeout_s"] = 1.0
    conn, tid = _create_impl_card(fake_hermes_env)
    fake_hermes_env.db.request_changes(conn, tid, reason="Expired prior tick")
    rev_id = [e.id for e in fake_hermes_env.db.list_events(conn, tid) if e.kind == "changes_requested"][-1]
    key = state.advisory_key("default", tid, rev_id)

    # Simulate pending record whose deadline already passed before worker starts
    state.claim_advisory(key, timeout_s=1.0, now=time.time() - 5.0)
    monkeypatch.setenv("HERMES_KANBAN_TASK", tid)
    monkeypatch.setenv("HERMES_KANBAN_BOARD", "default")
    monkeypatch.setenv("HERMES_PROFILE", "coder")

    assert escalation.on_pre_tool(mock_ctx, tool_name="kanban_show", args={}) is None
    comments = fake_hermes_env.db.list_comments(conn, tid)
    assert any(f"[superpowers/mom-advice-timeout:rev-{rev_id}]" in c.body for c in comments)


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


def test_dispatch_tick_shares_single_hook_budget_across_multiple_ready_cards(fake_hermes_env, mock_ctx):
    import escalation

    # hook_budget=0.6s -> single shared tick slice = 0.35 * 0.6 = 0.21s; 3 slow cards must NOT take 3x (~0.63s)
    fake_hermes_env.config["superpowers"]["mom_advice_timeout_s"] = 5.0
    fake_hermes_env.config["plugins"]["hook_callback_timeout"] = 0.6
    conn = fake_hermes_env.db.connection("default")
    for i in range(3):
        _, tid = _create_impl_card(fake_hermes_env, title=f"[plan:p] [Task {i+1}/3] Slow {i} [review]")
        fake_hermes_env.db.request_changes(conn, tid, reason=f"Reject {i}")

    def _slow(**kwargs):
        time.sleep(2.0)
        return SimpleNamespace(text="late", model="m", usage=SimpleNamespace(input_tokens=1, output_tokens=1, cost_usd=0.0))

    mock_ctx.llm.handler = _slow
    t0 = time.monotonic()
    escalation.on_dispatch_tick(mock_ctx, board="default")
    elapsed = time.monotonic() - t0
    assert elapsed < 0.40, f"on_dispatch_tick exceeded shared hook budget ({elapsed:.3f}s)"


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


def test_concurrent_tick_claim_and_pre_tool_invoke_mom_strictly_once(fake_hermes_env, mock_ctx, monkeypatch):
    import escalation

    fake_hermes_env.config["superpowers"]["mom_advice_timeout_s"] = 3.0
    conn, tid = _create_impl_card(fake_hermes_env, title="[plan:conc] [Task 1/1] Barrier [review]")
    fake_hermes_env.db.request_changes(conn, tid, reason="Concurrent race test")

    def _brief_delay(**kwargs):
        time.sleep(0.12)
        return SimpleNamespace(
            text="Fix concurrency race.",
            model="deepseek/deepseek-v4.1-flash",
            usage=SimpleNamespace(input_tokens=50, output_tokens=20, cost_usd=0.001),
        )

    mock_ctx.llm.handler = _brief_delay
    monkeypatch.setenv("HERMES_KANBAN_TASK", tid)
    monkeypatch.setenv("HERMES_KANBAN_BOARD", "default")
    monkeypatch.setenv("HERMES_PROFILE", "coder")

    barrier = threading.Barrier(3)
    errors: list[Exception] = []

    def _run(fn):
        try:
            barrier.wait(timeout=2.0)
            fn()
        except Exception as exc:
            errors.append(exc)

    threads = [
        threading.Thread(target=_run, args=(lambda: escalation.on_dispatch_tick(mock_ctx, board="default"),)),
        threading.Thread(target=_run, args=(lambda: escalation.on_task_claimed(mock_ctx, task_id=tid, board="default"),)),
        threading.Thread(target=_run, args=(lambda: escalation.on_pre_tool(mock_ctx, tool_name="kanban_show", args={}),)),
    ]
    for th in threads:
        th.start()
    for th in threads:
        th.join(timeout=5.0)

    assert errors == []
    assert len(mock_ctx.llm.calls) == 1
    comments = fake_hermes_env.db.list_comments(conn, tid)
    advice_comments = [c for c in comments if "[superpowers/mom-advice:rev-" in c.body]
    assert len(advice_comments) == 1


def test_first_failed_review_uses_alt_mom_fallback_when_primary_mom_fails(fake_hermes_env, mock_ctx):
    import escalation

    fake_hermes_env.config["superpowers"]["mom_fallback"] = {
        "provider": "openai",
        "model": "gpt-4.1-mini",
    }
    conn, tid = _create_impl_card(fake_hermes_env, title="[plan:fb] [Task 1/1] Alt Mom [review]")
    fake_hermes_env.db.request_changes(conn, tid, reason="Primary Mom down")

    def _fail_primary(**kwargs):
        if kwargs["provider"] == "openrouter":
            raise RuntimeError("openrouter 429 rate limited")
        return SimpleNamespace(
            text="Alt Mom advice: guard empty input.",
            model=kwargs["model"],
            usage=SimpleNamespace(input_tokens=40, output_tokens=20, cost_usd=0.001),
        )

    mock_ctx.llm.handler = _fail_primary
    res = escalation.process_card_escalation(mock_ctx, conn, tid, board="default", in_hook=True)
    assert res["action"] == "mom_advice_posted"
    assert len(mock_ctx.llm.calls) == 2
    assert mock_ctx.llm.calls[0]["provider"] == "openrouter"
    assert mock_ctx.llm.calls[1]["provider"] == "openai"
    assert mock_ctx.llm.calls[1]["model"] == "gpt-4.1-mini"
    comments = fake_hermes_env.db.list_comments(conn, tid)
    assert any("Alt Mom advice" in c.body and "openai/gpt-4.1-mini" in c.body for c in comments)


def test_max_tokens_exhausted_empty_reply_does_not_fallback_to_alt_mom_and_blocks_for_human(
    fake_hermes_env, mock_ctx
):
    import escalation

    fake_hermes_env.config["superpowers"]["mom_advice_max_output_tokens"] = 500
    fake_hermes_env.config["superpowers"]["mom_fallback"] = {
        "provider": "openai",
        "model": "gpt-4.1-mini",
    }
    conn, tid = _create_impl_card(fake_hermes_env, title="[plan:mt1] [Task 1/1] Reasoning cap [review]")
    fake_hermes_env.db.request_changes(conn, tid, reason="Edge case missing")

    def _starved_reasoning(**kwargs):
        return SimpleNamespace(
            text="",
            model=kwargs["model"],
            usage=SimpleNamespace(input_tokens=100, output_tokens=500, cost_usd=0.002),
        )

    mock_ctx.llm.handler = _starved_reasoning
    res = escalation.process_card_escalation(mock_ctx, conn, tid, board="default", in_hook=True)
    assert res["action"] == "blocked_max_tokens_error"
    # MUST NOT switch to Alt Mom with the same max_tokens limit
    assert len(mock_ctx.llm.calls) == 1
    task = fake_hermes_env.db.get_task(conn, tid)
    assert task.status == "blocked"
    assert task.block_kind == "needs_input"
    assert "max_output_tokens" in (task.block_reason or "") or "max_tokens" in (task.block_reason or "")
    comments = fake_hermes_env.db.list_comments(conn, tid)
    assert any("[superpowers/mom-advice-error:rev-" in c.body and "mom_advice_max_output_tokens" in c.body for c in comments)


def test_max_tokens_truncated_or_provider_error_blocks_for_human_without_alt_mom_fallback(
    fake_hermes_env, mock_ctx
):
    import escalation

    fake_hermes_env.config["superpowers"]["mom_advice_max_output_tokens"] = 500
    fake_hermes_env.config["superpowers"]["mom_fallback"] = {
        "provider": "openai",
        "model": "gpt-4.1-mini",
    }

    # Case A: finish_reason="length" with partial text
    conn, tid1 = _create_impl_card(fake_hermes_env, title="[plan:mt2] [Task 1/2] Truncated [review]")
    fake_hermes_env.db.request_changes(conn, tid1, reason="Fix race")
    mock_ctx.llm.handler = lambda **kwargs: SimpleNamespace(
        text="Partial truncated advi",
        model=kwargs["model"],
        finish_reason="length",
        usage=SimpleNamespace(input_tokens=100, output_tokens=500, cost_usd=0.002),
    )
    res1 = escalation.process_card_escalation(mock_ctx, conn, tid1, board="default", in_hook=True)
    assert res1["action"] == "blocked_max_tokens_error"
    assert len(mock_ctx.llm.calls) == 1
    assert fake_hermes_env.db.get_task(conn, tid1).status == "blocked"

    # Case B: provider raises max_output_tokens error
    mock_ctx.llm.calls.clear()
    _, tid2 = _create_impl_card(fake_hermes_env, title="[plan:mt2] [Task 2/2] Provider error [review]")
    fake_hermes_env.db.request_changes(conn, tid2, reason="Fix lock")

    def _raise_max_tokens(**kwargs):
        raise RuntimeError("Response incomplete: max_output_tokens limit reached")

    mock_ctx.llm.handler = _raise_max_tokens
    res2 = escalation.process_card_escalation(mock_ctx, conn, tid2, board="default", in_hook=True)
    assert res2["action"] == "blocked_max_tokens_error"
    assert len(mock_ctx.llm.calls) == 1
    assert fake_hermes_env.db.get_task(conn, tid2).status == "blocked"


def test_context_length_exceeded_blocks_for_human_asking_for_bigger_context_window(
    fake_hermes_env, mock_ctx
):
    import escalation

    fake_hermes_env.config["superpowers"]["mom_fallback"] = {
        "provider": "openai",
        "model": "gpt-4.1-mini",
    }

    # Case A: classic OpenAI / vLLM context_length_exceeded
    conn, tid1 = _create_impl_card(fake_hermes_env, title="[plan:ctx] [Task 1/2] Big diff [review]")
    fake_hermes_env.db.request_changes(conn, tid1, reason="Large refactor failed review")

    def _raise_ctx_len(**kwargs):
        raise RuntimeError(
            "Error code: 400 - {'error': {'code': 'context_length_exceeded', "
            "'message': 'This model maximum context length is 8192 tokens.'}}"
        )

    mock_ctx.llm.handler = _raise_ctx_len
    res1 = escalation.process_card_escalation(mock_ctx, conn, tid1, board="default", in_hook=True)
    assert res1["action"] == "blocked_context_length_error"
    assert len(mock_ctx.llm.calls) == 1
    t1 = fake_hermes_env.db.get_task(conn, tid1)
    assert t1.status == "blocked"
    assert t1.block_kind == "needs_input"
    assert "context window" in (t1.block_reason or "").lower()
    comments1 = fake_hermes_env.db.list_comments(conn, tid1)
    assert any(
        "[superpowers/mom-advice-error:rev-" in c.body and "larger context window" in c.body.lower()
        for c in comments1
    )

    # Case B: message mentioning BOTH input length + max_tokens exceeding context limit -> classified as context_length
    mock_ctx.llm.calls.clear()
    _, tid2 = _create_impl_card(fake_hermes_env, title="[plan:ctx] [Task 2/2] Combined limit [review]")
    fake_hermes_env.db.request_changes(conn, tid2, reason="Combined limit test")

    def _raise_combined(**kwargs):
        raise RuntimeError("input length and max_tokens exceed context limit: 12000 + 4000 > 8192")

    mock_ctx.llm.handler = _raise_combined
    res2 = escalation.process_card_escalation(mock_ctx, conn, tid2, board="default", in_hook=True)
    assert res2["action"] == "blocked_context_length_error"
    assert len(mock_ctx.llm.calls) == 1
    assert fake_hermes_env.db.get_task(conn, tid2).status == "blocked"


def test_first_review_advice_preserves_full_long_reviewer_findings_and_task_tail(
    fake_hermes_env, mock_ctx
):
    import escalation

    long_contract = "## Global Constraints\n" + ("constraint boilerplate line\n" * 120)
    task_section = (
        "\n### 01 · isolation — Isolated run manifest\n"
        "Files: scripts/verify64.py, backend/tests/test_v64_isolation.py\n"
        "verify: python3 scripts/verify64.py isolation\n"
    )
    conn, tid = _create_impl_card(
        fake_hermes_env,
        title="[plan:v64] [Task 1/38] 01 Isolated run manifest [review]",
        body=long_contract + task_section,
    )
    long_review = (
        "Changes requested on aa031ae.\n\n"
        "1. Critical — scripts/verify64.py:270-304. Redis PING is not proof of ownership. "
        + ("Detail about socket race. " * 25)
        + "\n2. Important — backend/alembic/env.py:60-80. Verify on the same DDL connection. "
        + ("Detail about NullPool connection. " * 25)
        + "\n3. Critical — scripts/verify64.py:422-436. Playwright posts to ambient localhost:8002. "
        + ("Detail about decoy listener. " * 25)
        + "\n4. Important — scripts/verify64.py:616-745. Reject PENDING matrix rows and empty suites (FINDING_FOUR_MARKER)."
    )
    assert len(long_review) > 2200
    fake_hermes_env.db.add_comment(conn, tid, "reviewer", long_review)
    fake_hermes_env.db.request_changes(conn, tid, reason="4 blocking findings in reviewer comment")

    res = escalation.process_card_escalation(mock_ctx, conn, tid, board="default", in_hook=True)
    assert res["action"] == "mom_advice_posted"
    assert len(mock_ctx.llm.calls) == 1
    sys_prompt = mock_ctx.llm.calls[0]["messages"][0]["content"]
    user_prompt = mock_ctx.llm.calls[0]["messages"][1]["content"]
    assert "every" in sys_prompt.lower()
    assert "FINDING_FOUR_MARKER" in user_prompt
    assert "### 01 · isolation" in user_prompt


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

    from pathlib import Path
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

    from pathlib import Path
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

    log_path = project_dir / ".superpowers" / "logs" / "execution-log.md"
    assert log_path.is_file()
    log_text = log_path.read_text(encoding="utf-8")
    assert "worker_started" in log_text
    assert "deepseek/deepseek-flash" in log_text
    assert "changes_requested" in log_text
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


def test_hooks_log_worker_reviewer_and_escalation_models_automatically(
    fake_hermes_env, mock_ctx, tmp_path, monkeypatch
):
    from pathlib import Path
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

    monkeypatch.setenv("HERMES_PROFILE", "coder")
    res = escalation.process_card_escalation(mock_ctx, conn, tid, board="default", in_hook=True)
    assert res["action"] == "mom_advice_posted"

    log_path = project_dir / ".superpowers" / "logs" / "execution-log.md"
    assert log_path.is_file()
    text = log_path.read_text(encoding="utf-8")
    assert "worker_started" in text
    assert "deepseek-flash" in text
    assert "worker_finished [OK -> review]" in text
    assert "review_started" in text
    assert "gpt-6.3-astra" in text
    assert "review_finished [CHANGES_REQUESTED]" in text
    assert "mom_advice" in text
    assert "openrouter/deepseek/deepseek-v4.1-flash" in text


def test_sync_board_backfills_existing_cards_and_calling_mom_comments(fake_hermes_env, tmp_path):
    from pathlib import Path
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
    from pathlib import Path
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
