import json


def _make_worktree(tmp_path, *, git_as_file: bool = True):
    wt = tmp_path / "wt-plan"
    wt.mkdir()
    if git_as_file:
        (wt / ".git").write_text("gitdir: ../.git/worktrees/wt-plan\n", encoding="utf-8")
    else:
        (wt / ".git").mkdir()
    return wt


def _base_payload(tmp_path, wt):
    spec = tmp_path / "spec.md"
    plan = tmp_path / "plan.md"
    spec.write_text("# Spec\n", encoding="utf-8")
    plan.write_text("# Plan\n", encoding="utf-8")
    return {
        "plan_title": "User Auth",
        "plan_path": str(plan),
        "spec_path": str(spec),
        "worktree_path": str(wt),
        "assignee": "coder",
        "full_test_command": "pytest -q",
        "tasks": [
            {"key": "t1", "title": "Add token model", "brief": "Implement Token dataclass", "verify_command": "pytest tests/test_token.py -q"},
            {"key": "t2", "title": "Add refresh endpoint", "brief": "Implement refresh handler", "verify_command": "pytest tests/test_refresh.py -q"},
            {"key": "t3", "title": "Add audit logging", "brief": "Log refresh events", "verify_command": "pytest tests/test_audit.py -q"},
        ],
    }


def test_shared_worktree_chains_all_tasks_strictly_sequentially_with_independent_final_review(fake_hermes_env, tmp_path):
    import tools

    wt = _make_worktree(tmp_path, git_as_file=True)
    res = json.loads(tools.handle_publish_plan(_base_payload(tmp_path, wt)))
    assert res["ok"] is True
    assert len(res["task_ids"]) == 3
    t1, t2, t3 = res["task_ids"]
    final_id = res["final_review_id"]
    decision_id = res["decision_id"]

    conn = fake_hermes_env.db.connection("default")
    task1 = fake_hermes_env.db.get_task(conn, t1)
    task2 = fake_hermes_env.db.get_task(conn, t2)
    task3 = fake_hermes_env.db.get_task(conn, t3)
    final_task = fake_hermes_env.db.get_task(conn, final_id)
    decision_task = fake_hermes_env.db.get_task(conn, decision_id)

    assert fake_hermes_env.db.parent_ids(conn, t1) == []
    assert fake_hermes_env.db.parent_ids(conn, t2) == [t1]
    assert fake_hermes_env.db.parent_ids(conn, t3) == [t2]
    assert fake_hermes_env.db.parent_ids(conn, final_id) == [t3]
    assert fake_hermes_env.db.parent_ids(conn, decision_id) == [final_id]

    assert task1.status == "ready"
    assert task2.status == "todo"
    assert task3.status == "todo"
    assert final_task.status == "todo"
    assert decision_task.status == "blocked"
    assert decision_task.block_kind == "needs_input"
    assert decision_task.assignee is None
    assert "[human]" in decision_task.title and "[local-only]" in decision_task.title

    for tk in (task1, task2, task3):
        assert tk.created_by == "user"
        assert tk.workspace_kind == "dir"
        assert tk.workspace_path == str(wt)
        assert "[review]" in tk.title
        assert "verify: pytest" in tk.body
        assert "## Execution & Review Contract" not in tk.body
        assert "kanban_show" not in tk.body

    # Final Whole-Branch Review runs on worker profile with [crit] (model override), no [review] switch
    assert "[crit]" in final_task.title
    assert "[review]" not in final_task.title
    assert "[review]" not in final_task.body
    assert final_task.assignee == "coder"
    assert final_task.created_by == "user"
    assert "verify: pytest -q" in final_task.body


def test_final_review_body_stays_on_worker_profile_without_reviewer_handoff(fake_hermes_env, tmp_path):
    import tools

    fake_hermes_env.config["calling_mom"]["review"]["reviewer"] = "sec-auditor"
    fake_hermes_env.profiles.add("sec-auditor")
    wt = _make_worktree(tmp_path)
    res = json.loads(tools.handle_publish_plan(_base_payload(tmp_path, wt)))
    assert res["ok"] is True
    conn = fake_hermes_env.db.connection("default")
    final_task = fake_hermes_env.db.get_task(conn, res["final_review_id"])
    assert "(`sec-auditor`)" not in final_task.body
    assert "kanban_block(kind='needs_input')" in final_task.body
    assert "proposed solution" in final_task.body.lower()


def test_isolated_worktree_mode_is_cleanly_rejected_in_v1_with_zero_orphan_cards(fake_hermes_env, tmp_path):
    import tools

    wt = _make_worktree(tmp_path)
    payload = _base_payload(tmp_path, wt)
    payload["workspace_mode"] = "isolated"
    res = json.loads(tools.handle_publish_plan(payload))
    assert res["ok"] is False
    assert "deferred" in res["error"].lower()

    payload2 = _base_payload(tmp_path, wt)
    payload2["tasks"][1]["workspace"] = "worktree"
    res2 = json.loads(tools.handle_publish_plan(payload2))
    assert res2["ok"] is False
    assert "deferred" in res2["error"].lower()

    conn = fake_hermes_env.db.connection("default")
    assert fake_hermes_env.db.list_tasks(conn) == []


def test_missing_or_same_reviewer_profile_is_rejected_to_prevent_self_review(fake_hermes_env, tmp_path):
    import tools

    wt = _make_worktree(tmp_path)
    payload = _base_payload(tmp_path, wt)
    payload["assignee"] = "reviewer"
    res = json.loads(tools.handle_publish_plan(payload))
    assert res["ok"] is False
    assert "independent" in res["error"].lower() or "reviewer" in res["error"].lower()

    fake_hermes_env.profiles.discard("reviewer")
    payload2 = _base_payload(tmp_path, wt)
    res2 = json.loads(tools.handle_publish_plan(payload2))
    assert res2["ok"] is False
    assert "reviewer" in res2["error"].lower()

    conn = fake_hermes_env.db.connection("default")
    assert fake_hermes_env.db.list_tasks(conn) == []


def test_published_tasks_warn_on_unlisted_verify_binary_and_reject_missing_git(fake_hermes_env, tmp_path):
    import tools

    not_git = tmp_path / "plain_dir"
    not_git.mkdir()
    bad_res = json.loads(tools.handle_publish_plan(_base_payload(tmp_path, not_git)))
    assert bad_res["ok"] is False
    assert ".git" in bad_res["error"]

    wt = _make_worktree(tmp_path, git_as_file=False)
    payload = _base_payload(tmp_path, wt)
    payload["tasks"][0]["verify_command"] = "custom-runner --all"
    res = json.loads(tools.handle_publish_plan(payload))
    assert res["ok"] is True
    assert any("custom-runner" in w for w in res["warnings"])


def test_plan_status_reports_progress_and_ready_for_decision(fake_hermes_env, tmp_path):
    import tools

    wt = _make_worktree(tmp_path)
    pub = json.loads(tools.handle_publish_plan(_base_payload(tmp_path, wt)))
    slug = pub["plan_slug"]

    status1 = json.loads(tools.handle_plan_status({"plan_slug": slug}))
    assert status1["ok"] is True
    assert status1["ready_for_decision"] is False
    assert len(status1["cards"]) == 5

    conn = fake_hermes_env.db.connection("default")
    for tid in [*pub["task_ids"], pub["final_review_id"]]:
        fake_hermes_env.db.complete_task(conn, tid, summary="passed")

    status2 = json.loads(tools.handle_plan_status({"plan_slug": slug}))
    assert status2["ok"] is True
    assert status2["ready_for_decision"] is True
