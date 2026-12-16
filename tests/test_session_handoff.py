import json
from pathlib import Path


def _stage_minimal_skills(tmp_path: Path) -> Path:
    skills = tmp_path / "skills"
    us_ref = skills / "using-superpowers" / "references"
    us_ref.mkdir(parents=True)
    (skills / "using-superpowers" / "SKILL.md").write_text(
        "---\nname: using-superpowers\ndescription: Start Superpowers workflow on Hermes\n---\n\n"
        "## The Rule\nAlways check skills before acting.\n",
        encoding="utf-8",
    )
    (us_ref / "hermes-tools.md").write_text(
        "# Hermes Agent Tool Mapping\n- Read a file -> `read_file`\n",
        encoding="utf-8",
    )
    for name, desc in (
        ("brainstorming", "Interactive brainstorming"),
        ("writing-plans", "Interactive design and planning"),
        ("refresh-session", "Distill context and hand off to a fresh session"),
    ):
        (skills / name).mkdir(parents=True, exist_ok=True)
        (skills / name / "SKILL.md").write_text(
            f"---\nname: {name}\ndescription: {desc}\n---\n\n# {name}\n",
            encoding="utf-8",
        )
    return skills


def test_create_handoff_writes_timestamped_file_supports_large_content_and_stage_skills(
    fake_hermes_env, tmp_path
):
    import handoff
    import state

    project_dir = tmp_path / "app"
    project_dir.mkdir()
    big_content = "## Distilled Context\n" + ("Important decision and rationale line.\n" * 450)
    assert len(big_content) > 15_000

    raw = handoff.handle_session_handoff(
        {
            "action": "create",
            "project_dir": str(project_dir),
            "stage": "planning",
            "status": "in_progress",
            "summary": "Brainstorming finished; moving to design & planning with stronger model.",
            "content": big_content,
            "board": "app",
            "active_card_id": "t_0002",
            "session_id": "sess-brainstorm-1",
            "key_files": [str(project_dir / ".superpowers" / "attachments" / "IDEA.MD")],
        }
    )
    res = json.loads(raw)
    assert res["ok"] is True
    assert res["action"] == "create"
    assert res["close_session"] is True
    assert res["session_lock"] == "locked"
    hpath = Path(res["handoff_path"])
    assert hpath.is_file()
    assert hpath.parent == (project_dir / ".superpowers" / "handoffs").resolve()
    assert hpath.name.startswith("HANDOFF-") and hpath.name.endswith(".md")

    text = hpath.read_text(encoding="utf-8")
    assert len(text) > 15_000
    assert "stage: planning" in text
    assert "status: in_progress" in text
    assert "skills_to_skip" not in text
    assert "skills_to_skip" not in res
    assert "superpowers:writing-plans" in res["skills_to_load"]
    assert "superpowers:brainstorming" not in res["skills_to_load"]

    # Persistent lock + pending handoff must survive reloads
    closed = state.get_closed_session("sess-brainstorm-1")
    assert closed is not None
    assert closed["handoff_path"] == str(hpath)
    pending = state.get_pending_handoff(str(project_dir))
    assert pending is not None
    assert pending["handoff_path"] == str(hpath)


def test_closed_session_is_hard_blocked_by_pre_llm_call_and_pre_tool_call(
    fake_hermes_env, tmp_path, monkeypatch
):
    import bootstrap
    import escalation
    import handoff

    project_dir = tmp_path / "proj"
    project_dir.mkdir()
    monkeypatch.chdir(project_dir)
    monkeypatch.delenv("HERMES_KANBAN_TASK", raising=False)

    res = json.loads(
        handoff.handle_session_handoff(
            {
                "action": "create",
                "project_dir": str(project_dir),
                "stage": "polishing",
                "status": "in_progress",
                "summary": "Initial version done; starting polish pass.",
                "content": "# Handoff\nPolish checklist here.",
                "session_id": "sess-old-42",
            }
        )
    )
    assert res["ok"] is True
    handoff_name = Path(res["handoff_path"]).name

    # Any future user message in sess-old-42 must be deterministically vetoed BEFORE LLM inference
    skills_dir = _stage_minimal_skills(tmp_path)
    hook = bootstrap.make_pre_llm_hook(str(skills_dir))
    veto = hook(
        session_id="sess-old-42",
        user_message="Actually wait, let's keep chatting here",
        is_first_turn=False,
        platform="desktop",
    )
    assert isinstance(veto, dict)
    assert veto.get("action") == "block"
    assert "new" in veto.get("message", "").lower() and "session" in veto.get("message", "").lower()
    assert handoff_name in veto.get("message", "")

    # Any further tool call in the closed session during the closing turn must also be blocked
    tool_veto = escalation.on_pre_tool(
        None,
        tool_name="write_file",
        args={"path": "foo.py"},
        session_id="sess-old-42",
    )
    assert isinstance(tool_veto, dict)
    assert tool_veto.get("action") == "block"
    assert "closed" in tool_veto.get("message", "").lower()


def test_post_tool_call_closes_session_when_tool_did_not_receive_session_id(
    fake_hermes_env, tmp_path, monkeypatch
):
    import _hermes
    import bootstrap
    import handoff
    import state

    project_dir = tmp_path / "proj-post"
    project_dir.mkdir()
    monkeypatch.chdir(project_dir)
    monkeypatch.delenv("HERMES_KANBAN_TASK", raising=False)
    monkeypatch.setattr(_hermes, "get_current_session_id", lambda: "")

    raw = handoff.handle_session_handoff(
        {
            "action": "create",
            "project_dir": str(project_dir),
            "stage": "polishing",
            "status": "in_progress",
            "summary": "Ready for fresh polish window.",
            "content": "# Handoff\nDetails.",
        }
    )
    res = json.loads(raw)
    assert res["ok"] is True
    assert res["session_lock"] == "locking_on_return"
    assert "session_closed" not in res
    assert state.get_closed_session("sess-from-hook") is None

    # Simulate Hermes post_tool_call delivering authoritative session_id
    handoff.on_post_tool_call(
        tool_name="superpowers_session_handoff",
        args={"action": "create"},
        result=raw,
        session_id="sess-from-hook",
    )
    assert state.get_closed_session("sess-from-hook") is not None

    skills_dir = _stage_minimal_skills(tmp_path)
    hook = bootstrap.make_pre_llm_hook(str(skills_dir))
    veto = hook(session_id="sess-from-hook", user_message="hello?", is_first_turn=False, platform="cli")
    assert veto is not None and veto.get("action") == "block"


def test_new_session_auto_loads_compact_pointer_under_spill_limit_and_skips_finished_skills(
    fake_hermes_env, tmp_path, monkeypatch
):
    import bootstrap
    import handoff
    import state

    project_dir = tmp_path / "proj-auto"
    other_dir = tmp_path / "other-proj"
    project_dir.mkdir()
    other_dir.mkdir()
    monkeypatch.delenv("HERMES_KANBAN_TASK", raising=False)

    big_body = "# Full Distilled Project State\n" + ("Decision detail paragraph.\n" * 600)
    assert len(big_body) > 15_000

    res = json.loads(
        handoff.handle_session_handoff(
            {
                "action": "create",
                "project_dir": str(project_dir),
                "stage": "polishing",
                "status": "in_progress",
                "summary": "Initial release done; polishing UX and bugs.",
                "content": big_body,
                "session_id": "sess-1",
            }
        )
    )
    hpath = res["handoff_path"]
    skills_dir = _stage_minimal_skills(tmp_path)
    hook = bootstrap.make_pre_llm_hook(str(skills_dir))

    # Different project must NOT pick up proj-auto's handoff
    monkeypatch.chdir(other_dir)
    other_ctx = hook(session_id="sess-other", user_message="hello", is_first_turn=True, platform="desktop")
    assert other_ctx is not None
    assert "SUPERPOWERS_SESSION_HANDOFF" not in other_ctx["context"]
    assert state.get_pending_handoff(str(project_dir)) is not None

    # Kanban worker must NOT consume chat handoff
    monkeypatch.chdir(project_dir)
    monkeypatch.setenv("HERMES_KANBAN_TASK", "t_9999")
    worker_ctx = hook(session_id="sess-worker", user_message="run task", is_first_turn=True, platform="cli")
    assert worker_ctx is not None
    assert "SUPERPOWERS_SESSION_HANDOFF" not in worker_ctx["context"]
    assert state.get_pending_handoff(str(project_dir)) is not None
    monkeypatch.delenv("HERMES_KANBAN_TASK", raising=False)

    # Fresh chat session in proj-auto DOES auto-load compact pointer (well under 10KB spill limit!)
    new_ctx = hook(session_id="sess-2", user_message="Let's continue polishing", is_first_turn=True, platform="desktop")
    assert new_ctx is not None
    assert "action" not in new_ctx
    text = new_ctx["context"]
    assert len(text) < bootstrap.HERMES_CONTEXT_SPILL_LIMIT
    assert "SUPERPOWERS_SESSION_HANDOFF" in text
    assert hpath in text
    assert "read_file" in text
    assert "superpowers:systematic-debugging" in text
    assert "superpowers:verification-before-completion" in text
    assert "skills_to_skip" not in text
    assert "Do NOT load" not in text

    # Pending flag is now consumed, but file remains on disk for explicit resume
    assert state.get_pending_handoff(str(project_dir)) is None
    assert Path(hpath).is_file()


def test_explicit_resume_lists_handoffs_and_loads_chosen_file_without_silent_consume(
    fake_hermes_env, tmp_path, monkeypatch
):
    import bootstrap
    import handoff
    import state

    project_dir = tmp_path / "proj-resume"
    project_dir.mkdir()
    monkeypatch.chdir(project_dir)
    monkeypatch.delenv("HERMES_KANBAN_TASK", raising=False)

    r1 = json.loads(
        handoff.handle_session_handoff(
            {
                "action": "create",
                "project_dir": str(project_dir),
                "stage": "planning",
                "status": "in_progress",
                "summary": "First handoff (planning)",
                "content": "# Handoff 1\nPlanning notes.",
                "session_id": "s1",
            }
        )
    )
    r2 = json.loads(
        handoff.handle_session_handoff(
            {
                "action": "create",
                "project_dir": str(project_dir),
                "stage": "polishing",
                "status": "in_progress",
                "summary": "Second handoff (polishing)",
                "content": "# Handoff 2\nPolish notes.",
                "session_id": "s2",
            }
        )
    )
    assert r1["handoff_path"] != r2["handoff_path"]

    # Explicit resume in new session does NOT silently consume pending; asks which file to load
    skills_dir = _stage_minimal_skills(tmp_path)
    hook = bootstrap.make_pre_llm_hook(str(skills_dir))
    res_ctx = hook(
        session_id="s3",
        user_message="superpowers:refresh-session resume",
        is_first_turn=True,
        platform="desktop",
    )
    assert res_ctx is not None
    assert "SUPERPOWERS_HANDOFF_RESUME" in res_ctx["context"]
    assert "superpowers_session_handoff" in res_ctx["context"]
    assert state.get_pending_handoff(str(project_dir)) is not None

    # List returns both files newest-first
    listed = json.loads(handoff.handle_session_handoff({"action": "list", "project_dir": str(project_dir)}))
    assert listed["ok"] is True
    assert len(listed["handoffs"]) == 2
    assert listed["handoffs"][0]["handoff_path"] == r2["handoff_path"]
    assert listed["handoffs"][1]["handoff_path"] == r1["handoff_path"]

    # Load by filename returns full content and stage skills
    loaded = json.loads(
        handoff.handle_session_handoff(
            {
                "action": "load",
                "project_dir": str(project_dir),
                "handoff": Path(r1["handoff_path"]).name,
            }
        )
    )
    assert loaded["ok"] is True
    assert loaded["stage"] == "planning"
    assert "Planning notes." in loaded["content"]
    assert "superpowers:writing-plans" in loaded["skills_to_load"]


def test_using_superpowers_fresh_start_is_not_hijacked_by_old_pending_handoff(
    fake_hermes_env, tmp_path, monkeypatch
):
    import bootstrap
    import handoff

    project_dir = tmp_path / "proj-fresh"
    project_dir.mkdir()
    monkeypatch.chdir(project_dir)
    monkeypatch.delenv("HERMES_KANBAN_TASK", raising=False)

    handoff.handle_session_handoff(
        {
            "action": "create",
            "project_dir": str(project_dir),
            "stage": "polishing",
            "status": "in_progress",
            "summary": "Old polish handoff",
            "content": "# Old handoff",
            "session_id": "s-old",
        }
    )

    skills_dir = _stage_minimal_skills(tmp_path)
    hook = bootstrap.make_pre_llm_hook(str(skills_dir))
    ctx = hook(
        session_id="s-brand-new",
        user_message="superpowers:using-superpowers Start a brand new feature",
        is_first_turn=True,
        platform="desktop",
    )
    assert ctx is not None
    assert "SUPERPOWERS_BRAINSTORM_SESSION" in ctx["context"]
    assert "SUPERPOWERS_SESSION_HANDOFF" not in ctx["context"]


def test_desktop_cwd_inside_hermes_home_still_auto_loads_and_resumes_profile_handoff(
    fake_hermes_env, tmp_path, monkeypatch
):
    import bootstrap
    import handoff
    import state

    project_dir = tmp_path / "projects" / "mafiaonline_factory"
    project_dir.mkdir(parents=True)
    hermes_cwd = tmp_path / ".hermes"
    hermes_cwd.mkdir()
    monkeypatch.delenv("HERMES_KANBAN_TASK", raising=False)

    created = json.loads(
        handoff.handle_session_handoff(
            {
                "action": "create",
                "project_dir": str(project_dir),
                "stage": "brainstorming",
                "status": "in_progress",
                "summary": "Audit done; ready for Step 2 approaches.",
                "content": "# Handoff\nAudit complete in AUDIT.md.",
                "session_id": "desktop-s1",
            }
        )
    )
    assert created["ok"] is True

    # Simulate Hermes Agent Desktop where gateway cwd is ~/.hermes
    monkeypatch.chdir(hermes_cwd)

    # 1. Explicit list without project_dir still finds the profile's handoff directory
    listed = json.loads(handoff.handle_session_handoff({"action": "list"}))
    assert listed["ok"] is True
    assert len(listed["handoffs"]) == 1
    assert listed["handoffs"][0]["handoff_path"] == created["handoff_path"]

    # 2. Brand-new Desktop session auto-loads the profile's pending handoff
    skills_dir = _stage_minimal_skills(tmp_path)
    hook = bootstrap.make_pre_llm_hook(str(skills_dir))
    ctx = hook(
        session_id="desktop-s2",
        user_message="Continue from our handoff",
        is_first_turn=True,
        platform="desktop",
    )
    assert ctx is not None
    assert "SUPERPOWERS_SESSION_HANDOFF" in ctx["context"]
    assert created["handoff_path"] in ctx["context"]
    assert state.get_pending_handoff(str(project_dir)) is None


def test_session_handoff_auto_links_handoff_and_key_files_onto_active_card(fake_hermes_env, tmp_path):
    import handoff
    import tools

    project_dir = tmp_path / "proj-link"
    project_dir.mkdir()
    bs = json.loads(
        tools.handle_brainstorm_card(
            {"action": "start", "topic": "Mafia Audit", "project_dir": str(project_dir)}
        )
    )
    card_id = bs["task_id"]
    audit_file = project_dir / ".superpowers" / "attachments" / "AUDIT.md"
    audit_file.write_text("# Audit Findings\n", encoding="utf-8")

    created = json.loads(
        handoff.handle_session_handoff(
            {
                "action": "create",
                "project_dir": str(project_dir),
                "stage": "brainstorming",
                "status": "in_progress",
                "summary": "Audit done; switching to lighter model.",
                "content": "# Handoff\nFull audit context.",
                "active_card_id": card_id,
                "key_files": [str(audit_file)],
                "session_id": "sess-link-1",
            }
        )
    )
    assert created["ok"] is True
    assert created["linked_card_id"] == card_id

    conn = fake_hermes_env.db.connection("default")
    task = fake_hermes_env.db.get_task(conn, card_id)
    hpath = Path(created["handoff_path"])
    assert hpath.as_uri() in (task.body or "")
    assert audit_file.as_uri() in (task.body or "")
    assert "Session Handoffs" in (task.body or "")
    comments = fake_hermes_env.db.list_comments(conn, card_id)
    assert any(hpath.name in c.body for c in comments)

