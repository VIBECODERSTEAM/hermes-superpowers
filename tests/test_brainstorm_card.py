import json


def test_start_creates_protected_non_dispatchable_card_and_idea_file(fake_hermes_env, tmp_path):
    import tools

    project_dir = tmp_path / "myproj"
    project_dir.mkdir()
    raw = tools.handle_brainstorm_card(
        {
            "action": "start",
            "topic": "Auth Redesign",
            "project_dir": str(project_dir),
            "summary": "Design OAuth2 token refresh flow.",
        }
    )
    res = json.loads(raw)
    assert res["ok"] is True
    task_id = res["task_id"]
    idea_path = project_dir / "brainstorming" / "IDEA.MD"
    assert idea_path.is_file()
    assert "Auth Redesign" in idea_path.read_text(encoding="utf-8")

    conn = fake_hermes_env.db.connection("default")
    task = fake_hermes_env.db.get_task(conn, task_id)
    assert task is not None
    assert "[brainstorming]" in task.title
    assert "[human]" in task.title
    assert "[local-only]" in task.title
    assert task.assignee is None
    assert task.status == "blocked"
    assert task.block_kind == "needs_input"
    assert idea_path.as_uri() in (task.body or "")
    assert "DO NOT PROCESS WITH WORKERS OR CALLING MOM" in (task.body or "")

    # Must remain non-dispatchable even after recompute_ready()
    fake_hermes_env.db.recompute_ready(conn)
    assert fake_hermes_env.db.get_task(conn, task_id).status == "blocked"


def test_update_preserves_protection_and_adds_spec_link(fake_hermes_env, tmp_path):
    import tools

    project_dir = tmp_path / "proj"
    project_dir.mkdir()
    start_res = json.loads(
        tools.handle_brainstorm_card({"action": "start", "topic": "Caching", "project_dir": str(project_dir)})
    )
    task_id = start_res["task_id"]
    spec_file = project_dir / "docs" / "spec.md"
    spec_file.parent.mkdir(parents=True)
    spec_file.write_text("# Spec\n", encoding="utf-8")

    upd_res = json.loads(
        tools.handle_brainstorm_card(
            {
                "action": "update",
                "task_id": task_id,
                "summary": "Agreed on LRU cache with Redis fallback.",
                "spec_path": str(spec_file),
            }
        )
    )
    assert upd_res["ok"] is True

    conn = fake_hermes_env.db.connection("default")
    task = fake_hermes_env.db.get_task(conn, task_id)
    assert task.status == "blocked"
    assert task.assignee is None
    assert "[human]" in task.title and "[local-only]" in task.title
    assert spec_file.as_uri() in task.body
    assert "LRU cache" in task.body


def test_complete_moves_card_to_done_with_full_links(fake_hermes_env, tmp_path):
    import tools

    project_dir = tmp_path / "proj2"
    project_dir.mkdir()
    start_res = json.loads(
        tools.handle_brainstorm_card({"action": "start", "topic": "Billing", "project_dir": str(project_dir)})
    )
    task_id = start_res["task_id"]
    spec_file = project_dir / "spec.md"
    plan_file = project_dir / "plan.md"
    spec_file.write_text("# Spec", encoding="utf-8")
    plan_file.write_text("# Plan", encoding="utf-8")

    done_res = json.loads(
        tools.handle_brainstorm_card(
            {
                "action": "complete",
                "task_id": task_id,
                "summary": "Approved Stripe webhook handler plan.",
                "spec_path": str(spec_file),
                "plan_path": str(plan_file),
            }
        )
    )
    assert done_res["ok"] is True

    conn = fake_hermes_env.db.connection("default")
    task = fake_hermes_env.db.get_task(conn, task_id)
    assert task.status == "done"
    assert (project_dir / "brainstorming" / "IDEA.MD").as_uri() in task.body
    assert spec_file.as_uri() in task.body
    assert plan_file.as_uri() in task.body
    comments = fake_hermes_env.db.list_comments(conn, task_id)
    assert any("Approved Stripe webhook handler plan." in c.body for c in comments)
