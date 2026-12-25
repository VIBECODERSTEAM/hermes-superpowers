"""Tests for ohmygame-design stage infrastructure, routing, metadata preservation, planning, and handoffs."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest


# ---------------------------------------------------------------------------
# 1. Stage normalization, title detection, and primary stage files
# ---------------------------------------------------------------------------


def test_stage_normalization_supports_all_three_stages_and_rejects_unknown(fake_hermes_env, tmp_path):
    import tools

    project_dir = tmp_path / "stage-norm"
    project_dir.mkdir()

    # Empty / None defaults to brainstorming
    r_default = tools.start_brainstorm_card(topic="Default Stage", stage="", project_dir=str(project_dir))
    assert r_default["ok"] is True
    assert r_default["stage"] == "brainstorming"

    # Explicit ohmygame-design
    r_omg = tools.start_brainstorm_card(
        topic="UI Pass",
        stage="ohmygame-design",
        project_dir=str(project_dir),
    )
    assert r_omg["ok"] is True
    assert r_omg["stage"] == "ohmygame-design"

    # Explicit planning
    r_plan = tools.start_brainstorm_card(
        topic="Plan Pass",
        stage="planning",
        project_dir=str(project_dir),
    )
    assert r_plan["ok"] is True
    assert r_plan["stage"] == "planning"

    # Unsupported stage rejected with clear error (both direct and handler)
    with pytest.raises(ValueError, match="ohmygame-design"):
        tools.start_brainstorm_card(topic="Bad", stage="unknown-stage", project_dir=str(project_dir))

    bad_raw = tools.handle_brainstorm_card(
        {"action": "start", "topic": "Bad", "stage": "bogus", "project_dir": str(project_dir)}
    )
    bad = json.loads(bad_raw)
    assert bad["ok"] is False
    assert "bogus" in bad["error"].lower() or "unsupported stage" in bad["error"].lower()


def test_detect_stage_from_title_recognizes_all_three_markers():
    import tools

    assert tools._detect_stage_from_title("[brainstorming] [human] [local-only] Idea") == "brainstorming"
    assert tools._detect_stage_from_title("[ohmygame-design] [human] [local-only] Visuals") == "ohmygame-design"
    assert tools._detect_stage_from_title("[planning] [human] [local-only] Build Plan") == "planning"
    assert tools._detect_stage_from_title("[OHMYGAME-DESIGN] [human] [local-only] Case Test") == "ohmygame-design"


def test_primary_stage_files_includes_design_ui_md():
    import tools

    assert "DESIGN_UI.MD" in tools._PRIMARY_STAGE_FILES
    assert {"IDEA.MD", "DESIGN_UI.MD", "DESIGN.MD", "PLAN.MD"} <= tools._PRIMARY_STAGE_FILES


# ---------------------------------------------------------------------------
# 2. Protected Kanban card creation, reuse, and cross-board isolation
# ---------------------------------------------------------------------------


def test_start_ohmygame_card_properties_defaults_and_no_design_md(fake_hermes_env, tmp_path):
    import tools

    project_dir = tmp_path / "arcade-game"
    project_dir.mkdir()

    # Start brainstorming first so we have a parent card ID
    bs = json.loads(
        tools.handle_brainstorm_card(
            {"action": "start", "topic": "Arcade UI", "project_dir": str(project_dir)}
        )
    )
    bs_id = bs["task_id"]

    # Omit topic on ohmygame-design start to verify default topic fallback works
    res = json.loads(
        tools.handle_brainstorm_card(
            {
                "action": "start",
                "stage": "ohmygame-design",
                "project_dir": str(project_dir),
                "parent_task_id": bs_id,
            }
        )
    )
    assert res["ok"] is True
    assert res["stage"] == "ohmygame-design"
    assert res["board"] == "default"
    assert res["project_dir"] == str(project_dir.resolve())
    assert res["ohmygame_project_dir"] == str(project_dir.resolve())
    assert res["reused"] is False

    design_ui_path = (project_dir / ".superpowers" / "attachments" / "DESIGN_UI.MD").resolve()
    design_md_path = (project_dir / ".superpowers" / "attachments" / "DESIGN.MD").resolve()
    assert res["design_ui_path"] == str(design_ui_path)
    assert design_ui_path.is_file()
    assert not design_md_path.exists()

    conn = fake_hermes_env.db.connection("default")
    task = fake_hermes_env.db.get_task(conn, res["task_id"])
    assert task is not None
    assert task.title.startswith("[ohmygame-design] [human] [local-only] ")
    assert task.assignee is None
    assert task.created_by == "user"
    assert task.status == "blocked"
    assert task.block_kind == "needs_input"
    assert fake_hermes_env.db.parent_ids(conn, res["task_id"]) == [bs_id]
    assert design_ui_path.as_uri() in (task.body or "")
    assert "DO NOT PROCESS WITH WORKERS OR CALLING MOM" in (task.body or "")


def test_ohmygame_card_reuse_and_cross_board_isolation(fake_hermes_env, tmp_path, monkeypatch):
    import _hermes
    import tools

    proj_a = tmp_path / "game-alpha"
    proj_b = tmp_path / "game-beta"
    proj_a.mkdir()
    proj_b.mkdir()

    boards: list[dict] = [{"slug": "default", "name": "Default", "default_workdir": None}]

    def _list_boards(*, include_archived=False):
        return list(boards)

    def _create_board(slug, *, name=None, description="", default_workdir=None):
        meta = {"slug": slug, "name": name or slug, "description": description, "default_workdir": default_workdir}
        boards.append(meta)
        return meta

    monkeypatch.setattr(_hermes, "list_boards", _list_boards)
    monkeypatch.setattr(_hermes, "create_board", _create_board)

    a1 = json.loads(
        tools.handle_brainstorm_card(
            {"action": "start", "stage": "ohmygame-design", "topic": "Alpha UI", "project_dir": str(proj_a)}
        )
    )
    assert a1["ok"] is True
    assert a1["stage"] == "ohmygame-design"
    assert a1["board"] == "game-alpha"
    assert a1["reused"] is False
    assert "[ohmygame-design]" in a1["title"]

    # Same board -> reuses active ohmygame-design card
    a2 = json.loads(
        tools.handle_brainstorm_card(
            {"action": "start", "stage": "ohmygame-design", "topic": "Alpha UI Again", "project_dir": str(proj_a)}
        )
    )
    assert a2["ok"] is True
    assert a2["stage"] == "ohmygame-design"
    assert a2["board"] == "game-alpha"
    assert a2["reused"] is True
    assert a2["task_id"] == a1["task_id"]

    # Different board -> creates its own isolated ohmygame-design card
    b1 = json.loads(
        tools.handle_brainstorm_card(
            {"action": "start", "stage": "ohmygame-design", "topic": "Beta UI", "project_dir": str(proj_b)}
        )
    )
    assert b1["ok"] is True
    assert b1["stage"] == "ohmygame-design"
    assert b1["board"] == "game-beta"
    assert b1["reused"] is False
    assert "[ohmygame-design]" in b1["title"]

    conn_a = fake_hermes_env.db.connection("game-alpha")
    conn_b = fake_hermes_env.db.connection("game-beta")
    assert len(fake_hermes_env.db.list_tasks(conn_a)) == 1
    assert len(fake_hermes_env.db.list_tasks(conn_b)) == 1


# ---------------------------------------------------------------------------
# 3. Partial update metadata preservation, canvas_board_id vs board, optionality, secrets
# ---------------------------------------------------------------------------


def test_ohmygame_partial_updates_preserve_all_metadata_and_distinguish_canvas_board_id(
    fake_hermes_env, tmp_path
):
    import tools

    project_dir = tmp_path / "shelter-game"
    old_proj = tmp_path / "legacy-shelter-ui"
    project_dir.mkdir()
    old_proj.mkdir()

    extra_doc = project_dir / ".superpowers" / "attachments" / "PALETTE.md"
    extra_doc.parent.mkdir(parents=True, exist_ok=True)
    extra_doc.write_text("# Palette\n", encoding="utf-8")

    started = json.loads(
        tools.handle_brainstorm_card(
            {
                "action": "start",
                "stage": "ohmygame-design",
                "topic": "Shelter Visuals",
                "project_dir": str(project_dir),
                "project_classification": "designed",
            }
        )
    )
    assert started["ok"] is True
    card_id = started["task_id"]

    full_meta_update = {
        "action": "update",
        "task_id": card_id,
        "project_dir": str(project_dir),
        "summary": "Initial canvas and browser pairing verified.",
        "design_status": "awaiting_approval",
        "approval_status": "pending",
        "ohmygame_project_name": "shelter-game",
        "canvas_board_id": "omg-canvas-b42",
        "chat_id": "chat-9901",
        "chat_agent": "claude",
        "chat_model": "claude-sonnet-4-5",
        "chat_effort": "high",
        "chat_mode": "accept-edits",
        "connected_plugins": ["godot", "blender"],
        "last_prompt": "Design a warm dark shelter interior with HUD.",
        "last_attachments": [".superpowers/attachments/IDEA.MD", "refs/mood.png"],
        "last_plan_mode": True,
        "latest_backup": {
            "timestamp": "20261225-140000",
            "design_ui_backup": ".superpowers/backups/DESIGN_UI-20261225-140000.MD",
            "omg_backup": ".superpowers/backups/omg-backup-20261225-140000.zip",
        },
        "backup_history": [
            {
                "timestamp": "20261225-140000",
                "design_ui_backup": ".superpowers/backups/DESIGN_UI-20261225-140000.MD",
                "omg_backup": ".superpowers/backups/omg-backup-20261225-140000.zip",
            }
        ],
        "old_project_dir": str(old_proj),
        "migration_mode": "transfer_and_adapt",
        "old_project_retired": False,
        "server_lan_ip": "192.168.1.42",
        "browser_url": "http://hermes-lan.local:4321/p/shelter-game?chat=chat-9901",
        "browser_access_method": "lan_pair",
        "paired_devices": ["desktop-win11"],
        "browser_access_status": "verified",
        "browser_access_verified_at": "2026-12-25T14:05:00Z",
        "compatibility_status": "compatible",
        "environment_status": "ready",
        "media_provider_status": {
            "coding": {"status": "ready", "provider": "anthropic", "model": "claude-sonnet-4-5", "configuration_required": False, "last_checked": "2026-12-25T14:00:00Z"},
            "image": {"status": "ready", "provider": "openai", "model": "gpt-image-1", "configuration_required": False, "last_checked": "2026-12-25T14:00:00Z"},
            "video": {"status": "not_required", "provider": "", "model": "", "configuration_required": False, "last_checked": "2026-12-25T14:00:00Z"},
            "3d": {"status": "configuration_required", "provider": "tripo", "model": "", "configuration_required": True, "last_checked": "2026-12-25T14:00:00Z"},
            "audio": {"status": "unavailable", "provider": "", "model": "", "configuration_required": False, "last_checked": "2026-12-25T14:00:00Z"},
        },
        "attachments": [str(extra_doc)],
    }
    u1 = json.loads(tools.handle_brainstorm_card(full_meta_update))
    assert u1["ok"] is True
    assert u1["status"] == "blocked"
    assert u1["design_status"] == "awaiting_approval"

    # Partial update changing ONLY summary must preserve EVERY stored metadata field & link
    u2 = json.loads(
        tools.handle_brainstorm_card(
            {
                "action": "update",
                "task_id": card_id,
                "summary": "User reviewed desktop layout in browser.",
            }
        )
    )
    assert u2["ok"] is True
    assert u2["status"] == "blocked"

    meta = u2["metadata"]
    assert meta["board"] == "default"
    assert meta["canvas_board_id"] == "omg-canvas-b42"
    assert meta["board"] != meta["canvas_board_id"]
    assert meta["project_classification"] == "designed"
    assert meta["design_status"] == "awaiting_approval"
    assert meta["approval_status"] == "pending"
    assert meta["ohmygame_project_dir"] == str(project_dir.resolve())
    assert meta["ohmygame_project_name"] == "shelter-game"
    assert meta["chat_id"] == "chat-9901"
    assert meta["chat_agent"] == "claude"
    assert meta["chat_model"] == "claude-sonnet-4-5"
    assert meta["chat_effort"] == "high"
    assert meta["chat_mode"] == "accept-edits"
    assert meta["connected_plugins"] == ["godot", "blender"]
    assert meta["last_prompt"] == "Design a warm dark shelter interior with HUD."
    assert meta["last_attachments"] == [".superpowers/attachments/IDEA.MD", "refs/mood.png"]
    assert meta["last_plan_mode"] is True
    assert meta["latest_backup"]["timestamp"] == "20261225-140000"
    assert len(meta["backup_history"]) == 1
    assert meta["old_project_dir"] == str(old_proj)
    assert meta["migration_mode"] == "transfer_and_adapt"
    assert meta["old_project_retired"] is False
    assert meta["server_lan_ip"] == "192.168.1.42"
    assert meta["browser_url"] == "http://hermes-lan.local:4321/p/shelter-game?chat=chat-9901"
    assert meta["browser_access_method"] == "lan_pair"
    assert meta["paired_devices"] == ["desktop-win11"]
    assert meta["browser_access_status"] == "verified"
    assert meta["browser_access_verified_at"] == "2026-12-25T14:05:00Z"
    assert meta["compatibility_status"] == "compatible"
    assert meta["environment_status"] == "ready"
    assert meta["media_provider_status"]["image"]["model"] == "gpt-image-1"
    assert meta["media_provider_status"]["3d"]["status"] == "configuration_required"

    conn = fake_hermes_env.db.connection("default")
    task = fake_hermes_env.db.get_task(conn, card_id)
    assert "[human]" in task.title and "[local-only]" in task.title
    assert task.status == "blocked"
    assert task.block_kind == "needs_input"
    assert extra_doc.as_uri() in (task.body or "")
    assert "User reviewed desktop layout in browser." in (task.body or "")
    assert "omg-canvas-b42" in (task.body or "")


def test_optional_readiness_and_spec_path_may_be_omitted_and_secrets_never_stored(
    fake_hermes_env, tmp_path
):
    import tools

    project_dir = tmp_path / "minimal-ui"
    project_dir.mkdir()
    started = json.loads(
        tools.handle_brainstorm_card(
            {"action": "start", "stage": "ohmygame-design", "topic": "Minimal", "project_dir": str(project_dir)}
        )
    )
    assert started["ok"] is True
    card_id = started["task_id"]

    # Update without compatibility_status, environment_status, or spec_path succeeds
    upd = json.loads(
        tools.handle_brainstorm_card(
            {
                "action": "update",
                "task_id": card_id,
                "summary": "Working with minimal metadata.",
                "media_provider_status": {
                    "image": {
                        "status": "ready",
                        "provider": "openai",
                        "model": "gpt-image-1",
                        "api_key": "sk-SUPER-SECRET-SHOULD-NOT-PERSIST",
                    }
                },
            }
        )
    )
    assert upd["ok"] is True
    assert "compatibility_status" not in upd["metadata"]
    assert "environment_status" not in upd["metadata"]
    assert "spec_path" not in upd["metadata"]
    assert not (project_dir / ".superpowers" / "attachments" / "DESIGN.MD").exists()

    conn = fake_hermes_env.db.connection("default")
    task = fake_hermes_env.db.get_task(conn, card_id)
    assert "sk-SUPER-SECRET-SHOULD-NOT-PERSIST" not in (task.body or "")
    assert "api_key" not in upd["metadata"]["media_provider_status"]["image"]


# ---------------------------------------------------------------------------
# 4. Card lifecycle: complete/skip idempotency, completion label, backups/rollback
# ---------------------------------------------------------------------------


def test_ohmygame_complete_and_skip_are_idempotent_with_correct_label_and_backups_preserved(
    fake_hermes_env, tmp_path
):
    import tools

    # --- Case A: Approved (complete) ---
    proj_a = tmp_path / "approved-proj"
    proj_a.mkdir()
    bdir = proj_a / ".superpowers" / "backups"
    bdir.mkdir(parents=True)
    bak_md = bdir / "DESIGN_UI-20261225-120000.MD"
    bak_zip = bdir / "omg-backup-20261225-120000.zip"
    bak_md.write_text("# Old UI\n", encoding="utf-8")
    with zipfile.ZipFile(bak_zip, "w") as zf:
        zf.writestr("ohmygame.json", "{}")

    s_a = json.loads(
        tools.handle_brainstorm_card(
            {"action": "start", "stage": "ohmygame-design", "topic": "Approved UI", "project_dir": str(proj_a)}
        )
    )
    cid_a = s_a["task_id"]

    # Simulate rollback update preserving backup_history and leaving .superpowers/backups untouched
    rb = json.loads(
        tools.handle_brainstorm_card(
            {
                "action": "update",
                "task_id": cid_a,
                "canvas_board_id": "board-restored-1",
                "chat_id": "chat-restored-1",
                "latest_backup": str(bak_zip),
                "backup_history": [
                    {"design_ui_backup": str(bak_md), "omg_backup": str(bak_zip)}
                ],
                "summary": "Rolled back to 120000 snapshot.",
            }
        )
    )
    assert rb["ok"] is True
    assert bak_md.is_file() and bak_zip.is_file()

    c1 = json.loads(
        tools.handle_brainstorm_card(
            {
                "action": "complete",
                "task_id": cid_a,
                "summary": "Final UI approved.",
                "old_project_dir": str(tmp_path / "old-src"),
                "migration_mode": "new_codebase",
                "old_project_retired": True,
            }
        )
    )
    assert c1["ok"] is True
    assert c1["status"] == "done"
    assert c1["design_status"] == "approved"
    assert c1["approval_status"] == "approved"
    assert c1["next_stage"] == "planning"
    plan_id_1 = c1["planning_task_id"]
    assert plan_id_1

    conn = fake_hermes_env.db.connection("default")
    comments_after_c1 = fake_hermes_env.db.list_comments(conn, cid_a)
    assert any("OhMyGame Design complete." in c.body for c in comments_after_c1)
    assert bak_md.is_file() and bak_zip.is_file()

    # Second complete call is idempotent: no duplicate comment, reuses same planning card
    c2 = json.loads(
        tools.handle_brainstorm_card(
            {"action": "complete", "task_id": cid_a, "summary": "Duplicate click."}
        )
    )
    assert c2["ok"] is True
    assert c2["status"] == "done"
    assert c2["next_stage"] == "planning"
    assert c2["planning_task_id"] == plan_id_1
    assert c2["next_stage_card"]["reused"] is True
    assert len(fake_hermes_env.db.list_comments(conn, cid_a)) == len(comments_after_c1)

    # Verify planning card received handoff inputs (DESIGN_UI.MD, outcome, card_id, migration fields)
    plan_task = fake_hermes_env.db.get_task(conn, plan_id_1)
    assert plan_task is not None
    assert "[planning]" in plan_task.title
    assert fake_hermes_env.db.parent_ids(conn, plan_id_1) == [cid_a]
    assert (proj_a / ".superpowers" / "attachments" / "DESIGN_UI.MD").as_uri() in (plan_task.body or "")
    assert (proj_a / ".superpowers" / "attachments" / "DESIGN.MD").is_file()
    assert c1["next_stage_card"]["ohmygame_stage_outcome"] == "approved"
    assert c1["next_stage_card"]["ohmygame_card_id"] == cid_a
    assert c1["next_stage_card"]["ohmygame_project_dir"] == str(proj_a.resolve())
    assert c1["next_stage_card"]["migration_mode"] == "new_codebase"
    assert c1["next_stage_card"]["old_project_retired"] is True

    # --- Case B: Skipped (skip) on a separate board ---
    proj_b = tmp_path / "skipped-proj"
    proj_b.mkdir()
    s_b = json.loads(
        tools.handle_brainstorm_card(
            {
                "action": "start",
                "stage": "ohmygame-design",
                "topic": "CLI Tool",
                "project_dir": str(proj_b),
                "board": "cli-board",
            }
        )
    )
    cid_b = s_b["task_id"]

    sk1 = json.loads(
        tools.handle_brainstorm_card(
            {
                "action": "skip",
                "task_id": cid_b,
                "board": "cli-board",
                "skip_reason": "User chose to skip OhMyGame UI generation.",
            }
        )
    )
    assert sk1["ok"] is True
    assert sk1["status"] == "done"
    assert sk1["design_status"] == "skipped"
    assert sk1["approval_status"] == "skipped"
    assert sk1["skip_reason"] == "User chose to skip OhMyGame UI generation."
    assert sk1["next_stage"] == "planning"
    plan_id_b = sk1["planning_task_id"]
    assert sk1["next_stage_card"]["ohmygame_stage_outcome"] == "skipped"
    assert sk1["next_stage_card"]["ohmygame_card_id"] == cid_b
    assert sk1["next_stage_card"]["skip_reason"] == "User chose to skip OhMyGame UI generation."

    conn_b = fake_hermes_env.db.connection("cli-board")
    comments_b1 = fake_hermes_env.db.list_comments(conn_b, cid_b)
    assert any("OhMyGame Design skipped" in c.body for c in comments_b1)
    assert fake_hermes_env.db.parent_ids(conn_b, plan_id_b) == [cid_b]

    # Idempotent second skip call
    sk2 = json.loads(
        tools.handle_brainstorm_card(
            {
                "action": "skip",
                "task_id": cid_b,
                "board": "cli-board",
                "skip_reason": "Repeated skip.",
            }
        )
    )
    assert sk2["ok"] is True
    assert sk2["status"] == "done"
    assert sk2["planning_task_id"] == plan_id_b
    assert sk2["next_stage_card"]["reused"] is True
    assert len(fake_hermes_env.db.list_comments(conn_b, cid_b)) == len(comments_b1)


# ---------------------------------------------------------------------------
# 5. Brainstorming conditional routing: designed, non-designed, unknown
# ---------------------------------------------------------------------------


def test_brainstorming_designed_routes_to_ohmygame_without_creating_design_md(fake_hermes_env, tmp_path):
    import state
    import tools

    project_dir = tmp_path / "designed-game"
    project_dir.mkdir()
    bs = json.loads(
        tools.handle_brainstorm_card(
            {"action": "start", "topic": "Space Game", "project_dir": str(project_dir)}
        )
    )
    bs_id = bs["task_id"]

    done = json.loads(
        tools.handle_brainstorm_card(
            {
                "action": "complete",
                "task_id": bs_id,
                "project_classification": "designed",
                "summary": "Core concept approved; entering UI design.",
            }
        )
    )
    assert done["ok"] is True
    assert done["status"] == "done"
    assert done["project_classification"] == "designed"
    assert done["next_stage"] == "ohmygame-design"
    assert "planning_task_id" not in done
    omg_id = done["ohmygame_task_id"]
    assert omg_id and omg_id != bs_id
    assert done["next_stage_card"]["stage"] == "ohmygame-design"
    assert done["next_stage_card"]["task_id"] == omg_id

    # DESIGN.MD must NOT be created during brainstorming -> ohmygame-design!
    assert not (project_dir / ".superpowers" / "attachments" / "DESIGN.MD").exists()
    assert (project_dir / ".superpowers" / "attachments" / "DESIGN_UI.MD").is_file()

    conn = fake_hermes_env.db.connection("default")
    omg_task = fake_hermes_env.db.get_task(conn, omg_id)
    assert omg_task is not None
    assert "[ohmygame-design]" in omg_task.title
    assert fake_hermes_env.db.parent_ids(conn, omg_id) == [bs_id]

    # Durable classification stored in state.py
    pmeta = state.get_project_metadata(project_dir)
    assert pmeta["project_classification"] == "designed"


def test_brainstorming_non_designed_routes_directly_to_planning(fake_hermes_env, tmp_path):
    import state
    import tools

    project_dir = tmp_path / "backend-svc"
    project_dir.mkdir()
    bs = json.loads(
        tools.handle_brainstorm_card(
            {"action": "start", "topic": "Queue Worker", "project_dir": str(project_dir)}
        )
    )
    done = json.loads(
        tools.handle_brainstorm_card(
            {
                "action": "complete",
                "task_id": bs["task_id"],
                "project_classification": "non-designed",
                "summary": "Headless backend service approved.",
            }
        )
    )
    assert done["ok"] is True
    assert done["status"] == "done"
    assert done["project_classification"] == "non-designed"
    assert done["next_stage"] == "planning"
    assert done["planning_task_id"]
    assert done["next_stage_card"]["stage"] == "planning"
    assert done["next_stage_card"]["ohmygame_stage_outcome"] == "not_applicable"
    assert (project_dir / ".superpowers" / "attachments" / "DESIGN.MD").is_file()
    assert (project_dir / ".superpowers" / "attachments" / "PLAN.MD").is_file()
    assert state.get_project_metadata(project_dir)["project_classification"] == "non-designed"


def test_brainstorming_unknown_classification_requires_human_confirmation_then_routes(
    fake_hermes_env, tmp_path
):
    import tools

    project_dir = tmp_path / "ambiguous-app"
    project_dir.mkdir()
    bs = json.loads(
        tools.handle_brainstorm_card(
            {"action": "start", "topic": "Admin Tool", "project_dir": str(project_dir)}
        )
    )
    bs_id = bs["task_id"]

    # Completing with classification="unknown" must NOT advance or close card
    res_unknown = json.loads(
        tools.handle_brainstorm_card(
            {
                "action": "complete",
                "task_id": bs_id,
                "project_classification": "unknown",
                "summary": "Unsure whether UI design stage is needed.",
            }
        )
    )
    assert res_unknown["ok"] is True
    assert res_unknown["status"] == "blocked"
    assert res_unknown["project_classification"] == "unknown"
    assert res_unknown["requires_human_confirmation"] is True
    assert res_unknown["next_stage"] is None

    conn = fake_hermes_env.db.connection("default")
    assert fake_hermes_env.db.get_task(conn, bs_id).status == "blocked"
    assert len(fake_hermes_env.db.list_tasks(conn)) == 1

    # Human confirms 'designed' via update, then complete routes to ohmygame-design without re-passing classification
    upd = json.loads(
        tools.handle_brainstorm_card(
            {"action": "update", "task_id": bs_id, "project_classification": "designed"}
        )
    )
    assert upd["ok"] is True

    done = json.loads(tools.handle_brainstorm_card({"action": "complete", "task_id": bs_id}))
    assert done["ok"] is True
    assert done["status"] == "done"
    assert done["next_stage"] == "ohmygame-design"
    assert done["ohmygame_task_id"]


# ---------------------------------------------------------------------------
# 6. handle_publish_plan optional DESIGN_UI.MD references
# ---------------------------------------------------------------------------


def test_publish_plan_includes_optional_design_ui_refs_while_spec_stays_design_md(
    fake_hermes_env, tmp_path
):
    import tools

    project_dir = tmp_path / "ui-plan-proj"
    project_dir.mkdir()
    wt = project_dir / "wt"
    wt.mkdir()
    (wt / ".git").write_text("gitdir: ../.git/worktrees/wt\n", encoding="utf-8")

    att = project_dir / ".superpowers" / "attachments"
    att.mkdir(parents=True)
    spec = att / "DESIGN.MD"
    plan = att / "PLAN.MD"
    design_ui = att / "DESIGN_UI.MD"
    spec.write_text("# Design Spec\n", encoding="utf-8")
    plan.write_text("# Plan\n", encoding="utf-8")
    design_ui.write_text("# Graphical Design\n", encoding="utf-8")

    pub = json.loads(
        tools.handle_publish_plan(
            {
                "plan_title": "UI Shell",
                "plan_path": str(plan),
                "spec_path": str(spec),
                "design_ui_path": str(design_ui),
                "worktree_path": str(wt),
                "assignee": "coder",
                "tasks": [
                    {
                        "key": "t1",
                        "title": "Build HUD layout",
                        "brief": "Implement HUD from DESIGN_UI.MD",
                        "verify_command": "pytest -q",
                    },
                    {
                        "key": "t2",
                        "title": "Add DB migration",
                        "brief": "Pure backend schema task",
                        "include_design_ui": False,
                        "verify_command": "pytest -q",
                    },
                ],
            }
        )
    )
    assert pub["ok"] is True
    assert pub["design_ui_path"] == str(design_ui.resolve())

    conn = fake_hermes_env.db.connection("default")
    t1 = fake_hermes_env.db.get_task(conn, pub["task_ids"][0])
    t2 = fake_hermes_env.db.get_task(conn, pub["task_ids"][1])
    final_task = fake_hermes_env.db.get_task(conn, pub["final_review_id"])

    # spec_path stays DESIGN.MD on all cards
    assert f"**Spec (Binding Authority):** [{spec.name}]({spec.as_uri()})" in (t1.body or "")
    assert f"**Spec (Binding Authority):** [{spec.name}]({spec.as_uri()})" in (t2.body or "")
    # DESIGN_UI.MD linked on UI task and Final Review, omitted where explicitly opted out
    assert design_ui.as_uri() in (t1.body or "")
    assert design_ui.as_uri() not in (t2.body or "")
    assert design_ui.as_uri() in (final_task.body or "")


# ---------------------------------------------------------------------------
# 7. Session handoff integration, skill routing, metadata preservation, locking
# ---------------------------------------------------------------------------


def test_handoff_schema_defaults_and_resolve_stage_skills_for_ohmygame_design():
    import handoff

    assert handoff._STAGE_SKILL_DEFAULTS["ohmygame-design"] == ["superpowers:ohmygame-design"]
    assert "ohmygame-design" in handoff.SESSION_HANDOFF_SCHEMA["properties"]["stage"]["enum"]

    assert handoff.resolve_stage_skills("ohmygame-design", "in_progress") == ["superpowers:ohmygame-design"]
    assert handoff.resolve_stage_skills("ohmygame-design", "awaiting_approval") == ["superpowers:ohmygame-design"]
    assert handoff.resolve_stage_skills("ohmygame-design", "approved") == ["superpowers:writing-plans"]
    assert handoff.resolve_stage_skills("ohmygame-design", "skipped") == ["superpowers:writing-plans"]
    assert handoff.resolve_stage_skills("ohmygame-design", "finished") == ["superpowers:writing-plans"]

    # Existing stages unchanged
    assert handoff.resolve_stage_skills("planning", "in_progress") == [
        "superpowers:writing-plans",
        "superpowers:kanban-driven-development",
    ]
    assert handoff.resolve_stage_skills("brainstorming", "in_progress") == ["superpowers:brainstorming"]


def test_handoff_create_load_preserves_ohmygame_metadata_attaches_card_and_locks_session(
    fake_hermes_env, tmp_path
):
    import handoff
    import state
    import tools

    project_dir = tmp_path / "handoff-omg"
    old_dir = tmp_path / "old-frontend"
    project_dir.mkdir()
    old_dir.mkdir()

    started = json.loads(
        tools.handle_brainstorm_card(
            {"action": "start", "stage": "ohmygame-design", "topic": "RPG UI", "project_dir": str(project_dir)}
        )
    )
    card_id = started["task_id"]

    # Seed card with existing metadata that handoff must NOT wipe
    tools.handle_brainstorm_card(
        {
            "action": "update",
            "task_id": card_id,
            "connected_plugins": ["godot"],
            "server_lan_ip": "10.0.0.15",
            "media_provider_status": {
                "image": {"status": "ready", "provider": "openai", "model": "gpt-image-1"}
            },
        }
    )

    created = json.loads(
        handoff.handle_session_handoff(
            {
                "action": "create",
                "project_dir": str(project_dir),
                "stage": "ohmygame-design",
                "status": "awaiting_approval",
                "summary": "Waiting for browser review on canvas v2.",
                "content": "# OhMyGame Handoff\nReview scenes in browser.",
                "board": "default",
                "active_card_id": card_id,
                "session_id": "sess-omg-1",
                "ohmygame_project_dir": str(project_dir),
                "ohmygame_project_name": "handoff-omg",
                "canvas_board_id": "canvas-v2",
                "chat_id": "chat-abc",
                "chat_agent": "claude",
                "chat_model": "claude-sonnet-4-5",
                "chat_effort": "medium",
                "chat_mode": "accept-edits",
                "connected_plugins": ["godot", "tiled"],
                "last_prompt": "Refine inventory grid.",
                "last_attachments": [".superpowers/attachments/IDEA.MD"],
                "last_plan_mode": False,
                "latest_backup": ".superpowers/backups/omg-backup-20261225-150000.zip",
                "backup_history": [{"timestamp": "20261225-150000", "omg_backup": "omg-backup-20261225-150000.zip"}],
                "old_project_dir": str(old_dir),
                "migration_mode": "transfer_and_adapt",
                "old_project_retired": False,
                "browser_url": "http://hermes-lan.local:4321/p/handoff-omg?chat=chat-abc",
                "browser_access_method": "lan_pair",
                "paired_devices": ["my-pc"],
                "approval_status": "awaiting_approval",
            }
        )
    )
    assert created["ok"] is True
    assert created["linked_card_id"] == card_id
    assert created["session_lock"] == "locked"
    assert created["skills_to_load"] == ["superpowers:ohmygame-design"]
    assert state.get_closed_session("sess-omg-1") is not None

    # Card body retains handoff link AND all OhMyGame metadata (including previously set server_lan_ip)
    conn = fake_hermes_env.db.connection("default")
    task = fake_hermes_env.db.get_task(conn, card_id)
    assert Path(created["handoff_path"]).as_uri() in (task.body or "")
    card_meta = tools._extract_stage_metadata(task.body or "")
    assert card_meta["canvas_board_id"] == "canvas-v2"
    assert card_meta["chat_id"] == "chat-abc"
    assert card_meta["server_lan_ip"] == "10.0.0.15"
    assert card_meta["connected_plugins"] == ["godot", "tiled"]

    # Load handoff round-trips key_files (IDEA.MD + DESIGN_UI.MD) and all OhMyGame metadata
    loaded = json.loads(
        handoff.handle_session_handoff(
            {
                "action": "load",
                "project_dir": str(project_dir),
                "handoff": Path(created["handoff_path"]).name,
            }
        )
    )
    assert loaded["ok"] is True
    assert loaded["stage"] == "ohmygame-design"
    assert loaded["status"] == "awaiting_approval"
    assert loaded["active_card_id"] == card_id
    assert loaded["skills_to_load"] == ["superpowers:ohmygame-design"]
    assert any(p.endswith("IDEA.MD") for p in loaded["key_files"])
    assert any(p.endswith("DESIGN_UI.MD") for p in loaded["key_files"])
    assert loaded["ohmygame_project_dir"] == str(project_dir.resolve())
    assert loaded["ohmygame_project_name"] == "handoff-omg"
    assert loaded["canvas_board_id"] == "canvas-v2"
    assert loaded["chat_id"] == "chat-abc"
    assert loaded["chat_agent"] == "claude"
    assert loaded["chat_model"] == "claude-sonnet-4-5"
    assert loaded["chat_effort"] == "medium"
    assert loaded["chat_mode"] == "accept-edits"
    assert loaded["connected_plugins"] == ["godot", "tiled"]
    assert loaded["last_prompt"] == "Refine inventory grid."
    assert loaded["last_attachments"] == [".superpowers/attachments/IDEA.MD"]
    assert loaded["last_plan_mode"] is False
    assert loaded["latest_backup"] == ".superpowers/backups/omg-backup-20261225-150000.zip"
    assert loaded["backup_history"][0]["timestamp"] == "20261225-150000"
    assert loaded["old_project_dir"] == str(old_dir)
    assert loaded["migration_mode"] == "transfer_and_adapt"
    assert loaded["old_project_retired"] is False
    assert loaded["browser_url"] == "http://hermes-lan.local:4321/p/handoff-omg?chat=chat-abc"
    assert loaded["browser_access_method"] == "lan_pair"
    assert loaded["paired_devices"] == ["my-pc"]
    assert loaded["approval_status"] == "awaiting_approval"


# ---------------------------------------------------------------------------
# 8. Activity protected-milestone handling & skill discovery
# ---------------------------------------------------------------------------


def test_activity_treats_ohmygame_design_as_protected_milestone(fake_hermes_env, tmp_path):
    import activity
    import tools

    project_dir = tmp_path / "act-proj"
    project_dir.mkdir()
    res = json.loads(
        tools.handle_brainstorm_card(
            {"action": "start", "stage": "ohmygame-design", "topic": "HUD", "project_dir": str(project_dir)}
        )
    )
    assert res["ok"] is True
    assert res["stage"] == "ohmygame-design"
    assert "[ohmygame-design]" in res["title"]
    conn = fake_hermes_env.db.connection("default")
    tasks = fake_hermes_env.db.list_tasks(conn)
    assert activity._plan_progress_line(tasks) == "No execution cards yet"

    # If someone erroneously assigned the protected card, diagnose_board flags it
    fake_hermes_env.db.assign_task(conn, res["task_id"], "coder")
    diag = activity.diagnose_board(board="default")
    prot = next(c for c in diag["checks"] if c["name"] == "protected_cards")
    assert prot["status"] == "FAIL"
    assert res["task_id"] in prot["detail"]


def test_skill_discovery_registers_ohmygame_design(fake_hermes_env):
    import importlib

    plugin_init = importlib.import_module("__init__")

    registered_skills: dict[str, tuple[Path, str]] = {}

    class _MockCtx:
        def register_skill(self, name, path, *, description=""):
            registered_skills[name] = (Path(path), description)

        def register_tool(self, **kwargs):
            pass

        def register_hook(self, name, fn):
            pass

        def register_command(self, name, fn, *, description=""):
            pass

        def register_cli_command(self, **kwargs):
            pass

    plugin_init.register(_MockCtx())
    assert "ohmygame-design" in registered_skills
    skill_path, desc = registered_skills["ohmygame-design"]
    assert skill_path.is_file()
    assert skill_path.name == "SKILL.md"
    assert "ohmygame" in desc.lower()
