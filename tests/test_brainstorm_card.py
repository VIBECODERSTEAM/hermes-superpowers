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
    idea_path = project_dir / ".superpowers" / "attachments" / "IDEA.MD"
    inbox_path = project_dir / ".superpowers" / "inbox"
    assert idea_path.is_file()
    assert inbox_path.is_dir()
    assert res["inbox_path"] == str(inbox_path.resolve())
    assert res["inbox_files"] == []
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
    assert (project_dir / ".superpowers" / "attachments" / "IDEA.MD").as_uri() in task.body
    assert spec_file.as_uri() in task.body
    assert plan_file.as_uri() in task.body
    comments = fake_hermes_env.db.list_comments(conn, task_id)
    assert any("Approved Stripe webhook handler plan." in c.body for c in comments)


def test_start_creates_project_board_when_missing_and_reuses_existing_brainstorm_card(
    fake_hermes_env, tmp_path, monkeypatch
):
    import _hermes
    import tools

    project_dir = tmp_path / "mafia-online"
    project_dir.mkdir()
    boards: list[dict] = [{"slug": "default", "name": "Default", "default_workdir": None}]
    created_boards: list[dict] = []

    def _list_boards(*, include_archived=False):
        return list(boards)

    def _create_board(slug, *, name=None, description="", default_workdir=None):
        meta = {"slug": slug, "name": name or slug, "description": description, "default_workdir": default_workdir}
        boards.append(meta)
        created_boards.append(meta)
        return meta

    monkeypatch.setattr(_hermes, "list_boards", _list_boards)
    monkeypatch.setattr(_hermes, "create_board", _create_board)

    # First call: no board for 'mafia-online' -> creates board + creates first brainstorming card
    r1 = json.loads(
        tools.handle_brainstorm_card(
            {"action": "start", "topic": "Core Loop", "project_dir": str(project_dir)}
        )
    )
    assert r1["ok"] is True
    assert r1["board"] == "mafia-online"
    assert r1["board_created"] is True
    assert r1["reused"] is False
    assert len(created_boards) == 1
    assert created_boards[0]["slug"] == "mafia-online"

    # Second call: board exists AND active brainstorming card exists -> reuses BOTH without duplicating
    r2 = json.loads(
        tools.handle_brainstorm_card(
            {"action": "start", "topic": "Core Loop", "project_dir": str(project_dir)}
        )
    )
    assert r2["ok"] is True
    assert r2["board"] == "mafia-online"
    assert r2["board_created"] is False
    assert r2["reused"] is True
    assert r2["task_id"] == r1["task_id"]
    assert len(created_boards) == 1
    conn = fake_hermes_env.db.connection("mafia-online")
    assert len(fake_hermes_env.db.list_tasks(conn)) == 1


def test_complete_brainstorm_creates_protected_planning_milestone_card_and_publish_completes_it(
    fake_hermes_env, tmp_path
):
    import tools

    project_dir = tmp_path / "proj-stages"
    project_dir.mkdir()
    wt = project_dir / "wt"
    wt.mkdir()
    (wt / ".git").write_text("gitdir: ../.git/worktrees/wt\n", encoding="utf-8")

    # 1. Start brainstorming card
    bs = json.loads(
        tools.handle_brainstorm_card(
            {"action": "start", "topic": "Payments", "project_dir": str(project_dir)}
        )
    )
    bs_id = bs["task_id"]
    spec_file = project_dir / "spec.md"
    spec_file.write_text("# Design Spec\n", encoding="utf-8")

    # 2. Complete brainstorming (no explicit spec/plan passed) -> marks brainstorming done & opens [planning] card
    #    with BOTH DESIGN.MD and PLAN.MD created in .superpowers/attachments/ and linked on the planning card.
    done_bs = json.loads(
        tools.handle_brainstorm_card(
            {
                "action": "complete",
                "task_id": bs_id,
                "summary": "Brainstorming approved; moving to interactive design & planning.",
            }
        )
    )
    assert done_bs["ok"] is True
    assert done_bs["status"] == "done"
    plan_card_id = done_bs.get("planning_task_id")
    assert plan_card_id and plan_card_id != bs_id

    default_design = project_dir / ".superpowers" / "attachments" / "DESIGN.MD"
    default_plan = project_dir / ".superpowers" / "attachments" / "PLAN.MD"
    assert default_design.is_file()
    assert default_plan.is_file()
    assert done_bs["next_stage_card"]["design_path"] == str(default_design.resolve())
    assert done_bs["next_stage_card"]["plan_path"] == str(default_plan.resolve())

    conn = fake_hermes_env.db.connection("default")
    bs_task = fake_hermes_env.db.get_task(conn, bs_id)
    plan_task = fake_hermes_env.db.get_task(conn, plan_card_id)
    assert bs_task.status == "done"
    assert plan_task is not None
    assert "[planning]" in plan_task.title
    assert "[human]" in plan_task.title and "[local-only]" in plan_task.title
    assert plan_task.assignee is None
    assert plan_task.status == "blocked"
    assert plan_task.block_kind == "needs_input"
    assert default_design.as_uri() in (plan_task.body or "")
    assert default_plan.as_uri() in (plan_task.body or "")
    assert fake_hermes_env.db.parent_ids(conn, plan_card_id) == [bs_id]

    # 3. Publish plan -> automatically completes the active [planning] milestone card with both design + plan links
    pub = json.loads(
        tools.handle_publish_plan(
            {
                "plan_title": "Payments v1",
                "plan_path": str(default_plan),
                "spec_path": str(default_design),
                "worktree_path": str(wt),
                "assignee": "coder",
                "planning_task_id": plan_card_id,
                "tasks": [
                    {"key": "t1", "title": "Add billing model", "brief": "Implement model", "verify_command": "pytest -q"}
                ],
            }
        )
    )
    assert pub["ok"] is True
    plan_task_after = fake_hermes_env.db.get_task(conn, plan_card_id)
    assert plan_task_after.status == "done"
    assert default_design.as_uri() in (plan_task_after.body or "")
    assert default_plan.as_uri() in (plan_task_after.body or "")


def test_start_reports_existing_files_dropped_in_project_inbox(fake_hermes_env, tmp_path):
    import zipfile
    import tools

    project_dir = tmp_path / "proj-inbox"
    inbox = project_dir / ".superpowers" / "inbox"
    inbox.mkdir(parents=True)
    (inbox / "brief.md").write_text("# Brief\n", encoding="utf-8")
    with zipfile.ZipFile(inbox / "starter.zip", "w") as zf:
        zf.writestr("README.md", "# Starter\n")

    res = json.loads(
        tools.handle_brainstorm_card(
            {"action": "start", "topic": "Imported App", "project_dir": str(project_dir)}
        )
    )
    assert res["ok"] is True
    assert res["inbox_path"] == str(inbox.resolve())
    assert res["inbox_files"] == ["brief.md", "starter.zip"]


def test_start_refuses_hermes_internal_directory_as_project_dir(fake_hermes_env, tmp_path, monkeypatch):
    import tools

    hermes_dir = tmp_path / ".hermes"
    prof_dir = hermes_dir / "profiles" / "mafiaonline_factory"
    prof_dir.mkdir(parents=True)
    monkeypatch.setenv("HERMES_HOME", str(prof_dir))

    for bad_dir in (hermes_dir, prof_dir):
        res = json.loads(
            tools.handle_brainstorm_card(
                {"action": "start", "topic": "Accidental", "project_dir": str(bad_dir)}
            )
        )
        assert res["ok"] is False
        assert "hermes" in res["error"].lower()
        assert not (bad_dir / ".superpowers").exists()

    conn = fake_hermes_env.db.connection("default")
    assert fake_hermes_env.db.list_tasks(conn) == []


def test_ensure_project_board_activates_newly_created_board(fake_hermes_env, tmp_path, monkeypatch):
    import _hermes

    proj = tmp_path / "mafiaonline_factory"
    proj.mkdir()
    boards: list[dict] = [{"slug": "default", "name": "Default", "default_workdir": None}]
    switched: list[str] = []

    monkeypatch.setattr(_hermes, "list_boards", lambda include_archived=False: list(boards))
    monkeypatch.setattr(
        _hermes,
        "create_board",
        lambda slug, *, name=None, description="", default_workdir=None: boards.append(
            {"slug": slug, "name": name or slug, "default_workdir": default_workdir}
        )
        or {"slug": slug},
    )
    monkeypatch.setattr(_hermes, "set_current_board", lambda slug: switched.append(slug) or True)

    slug, created = _hermes.ensure_project_board(proj)
    assert created is True
    assert slug == "mafiaonline-factory"
    assert switched == ["mafiaonline-factory"]


def test_ensure_project_board_auto_registers_board_in_calling_mom_advisor_and_answer(
    fake_hermes_env, tmp_path, monkeypatch
):
    import _hermes

    fake_hermes_env.config["calling_mom"]["advisor"] = {
        "enabled": True,
        "boards": ["default", "mafia-online"],
    }
    fake_hermes_env.config["calling_mom"]["answer"] = {
        "enabled": True,
        "boards": ["mafia-online"],
    }

    proj = tmp_path / "mafiaonline_factory"
    proj.mkdir()
    boards: list[dict] = [{"slug": "default", "name": "Default", "default_workdir": None}]

    monkeypatch.setattr(_hermes, "list_boards", lambda include_archived=False: list(boards))
    monkeypatch.setattr(
        _hermes,
        "create_board",
        lambda slug, *, name=None, description="", default_workdir=None: boards.append(
            {"slug": slug, "name": name or slug, "default_workdir": default_workdir}
        )
        or {"slug": slug},
    )
    monkeypatch.setattr(_hermes, "set_current_board", lambda slug: True)

    slug, created = _hermes.ensure_project_board(proj)
    assert created is True
    assert slug == "mafiaonline-factory"
    assert "mafiaonline-factory" in fake_hermes_env.config["calling_mom"]["advisor"]["boards"]
    assert "mafiaonline-factory" in fake_hermes_env.config["calling_mom"]["answer"]["boards"]
    # Existing boards and mom settings preserved intact
    assert "mafia-online" in fake_hermes_env.config["calling_mom"]["advisor"]["boards"]
    assert fake_hermes_env.config["calling_mom"]["mom"]["model"] == "deepseek/deepseek-v4.1-flash"
    saves_after_first = len(fake_hermes_env.saved_configs)
    assert saves_after_first == 1

    # Second call is idempotent (no duplicate entries, no redundant save)
    slug2, created2 = _hermes.ensure_project_board(proj)
    assert created2 is False
    assert slug2 == "mafiaonline-factory"
    assert fake_hermes_env.config["calling_mom"]["advisor"]["boards"].count("mafiaonline-factory") == 1
    assert len(fake_hermes_env.saved_configs) == saves_after_first


def test_brainstorm_card_auto_links_extra_attachments_and_explicit_files(fake_hermes_env, tmp_path):
    import tools

    project_dir = tmp_path / "proj-files"
    project_dir.mkdir()
    start_res = json.loads(
        tools.handle_brainstorm_card(
            {"action": "start", "topic": "Audit Test", "project_dir": str(project_dir)}
        )
    )
    task_id = start_res["task_id"]

    # Create an extra file in .superpowers/attachments/ (e.g. AUDIT.md) AND an explicit external file
    audit_file = project_dir / ".superpowers" / "attachments" / "AUDIT.md"
    audit_file.write_text("# Audit\n", encoding="utf-8")
    notes_file = project_dir / "docs" / "notes.md"
    notes_file.parent.mkdir(parents=True)
    notes_file.write_text("# Notes\n", encoding="utf-8")

    upd = json.loads(
        tools.handle_brainstorm_card(
            {
                "action": "update",
                "task_id": task_id,
                "summary": "Audit complete.",
                "attachments": [str(notes_file)],
            }
        )
    )
    assert upd["ok"] is True

    conn = fake_hermes_env.db.connection("default")
    task = fake_hermes_env.db.get_task(conn, task_id)
    assert audit_file.as_uri() in (task.body or "")
    assert notes_file.as_uri() in (task.body or "")
    assert "Additional Files" in (task.body or "")

    # Subsequent update without re-passing attachments still preserves both links
    upd2 = json.loads(
        tools.handle_brainstorm_card(
            {"action": "update", "task_id": task_id, "summary": "Second update."}
        )
    )
    assert upd2["ok"] is True
    task2 = fake_hermes_env.db.get_task(conn, task_id)
    assert audit_file.as_uri() in (task2.body or "")
    assert notes_file.as_uri() in (task2.body or "")
