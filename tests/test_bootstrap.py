import argparse
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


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
    (skills / "brainstorming").mkdir(parents=True)
    (skills / "brainstorming" / "SKILL.md").write_text(
        "---\nname: brainstorming\ndescription: Interactive design brainstorming\n---\n\n# Brainstorming\n",
        encoding="utf-8",
    )
    return skills


def test_all_role_bootstraps_are_static_and_under_spill_limit(tmp_path):
    import bootstrap

    skills_dir = _stage_minimal_skills(tmp_path)
    first = bootstrap.build_role_bootstraps(str(skills_dir))
    second = bootstrap.build_role_bootstraps(str(skills_dir))
    assert set(first.keys()) == {"chat", "implementer", "reviewer"}
    for role, text in first.items():
        assert text == second[role], f"{role} bootstrap is not deterministic (breaks prompt cache)"
        assert text.startswith("<EXTREMELY_IMPORTANT>")
        assert text.rstrip().endswith("</EXTREMELY_IMPORTANT>")
        assert len(text) < bootstrap.MAX_BOOTSTRAP_CHARS
        assert len(text) < bootstrap.HERMES_CONTEXT_SPILL_LIMIT


def test_subagent_platform_always_returns_none(tmp_path, fake_hermes_env):
    import bootstrap

    skills_dir = _stage_minimal_skills(tmp_path)
    hook = bootstrap.make_pre_llm_hook(str(skills_dir))
    assert hook(session_id="s1", user_message="hi", is_first_turn=True, platform="subagent") is None


def test_worker_and_reviewer_roles_receive_distinct_bootstraps(tmp_path, fake_hermes_env, monkeypatch):
    import bootstrap

    skills_dir = _stage_minimal_skills(tmp_path)
    hook = bootstrap.make_pre_llm_hook(str(skills_dir))

    monkeypatch.setenv("HERMES_KANBAN_TASK", "t_0001")
    monkeypatch.setenv("HERMES_PROFILE", "coder")
    impl_res = hook(session_id="w1", user_message="work on card", is_first_turn=True, platform="cli")
    assert impl_res is not None
    assert "Kanban Implementer" in impl_res["context"]
    assert "test-driven-development" in impl_res["context"]
    assert "already in the initial prompt" in impl_res["context"].lower()
    assert "[final review]" in impl_res["context"].lower()
    assert "proposed solution" in impl_res["context"].lower()
    assert "batching independent read-only calls in one turn before editing" in impl_res["context"].lower()
    assert "pytest -q" in impl_res["context"]
    assert "mnemosyne" not in impl_res["context"].lower()
    assert "do not " not in impl_res["context"].lower()
    assert "never " not in impl_res["context"].lower()
    assert hook(session_id="w1", user_message="next", is_first_turn=False, platform="cli") is None

    monkeypatch.setenv("HERMES_PROFILE", "reviewer")
    rev_res = hook(session_id="r1", user_message="review card", is_first_turn=True, platform="cli")
    assert rev_res is not None
    assert "Kanban Code Reviewer" in rev_res["context"]
    assert "kanban_request_changes" in rev_res["context"]
    assert "kanban_block(kind='needs_input')" in rev_res["context"]
    assert "kanban_comment" in rev_res["context"]
    assert "<prev_sha>..HEAD" not in rev_res["context"]
    assert "full card commits" in rev_res["context"].lower()
    assert "callers" in rev_res["context"].lower()
    assert "verified" in rev_res["context"].lower()
    assert "without repeating the full suite" in rev_res["context"].lower()
    assert "same `verify:` scope" in rev_res["context"].lower()
    assert "already in the initial prompt" in rev_res["context"].lower()
    assert "--stat" in rev_res["context"]
    assert "mnemosyne" not in rev_res["context"].lower()
    assert "skill_view(\"superpowers:requesting-code-review\")" not in rev_res["context"]
    assert "do not " not in rev_res["context"].lower()
    assert "never " not in rev_res["context"].lower()

    verify_skill = (ROOT / "skills" / "verification-before-completion" / "SKILL.md").read_text(encoding="utf-8")
    assert "calling-mom" in verify_skill.lower()
    assert "pytest -q" in verify_skill
    assert "independent code review" in verify_skill.lower()
    assert "without repeating the full suite" in verify_skill.lower()

    review_skill = (ROOT / "skills" / "requesting-code-review" / "SKILL.md").read_text(encoding="utf-8")
    assert "<prev_sha>..HEAD" not in review_skill
    assert "Trace Compatibility & Callers" in review_skill
    assert "Reuse Verified Checks" in review_skill
    assert "without routinely repeating the entire suite" in review_skill.lower()
    assert "unreliable" in review_skill.lower()

    plan_skill = (ROOT / "skills" / "writing-plans" / "SKILL.md").read_text(encoding="utf-8")
    assert "ASD-STE100" in plan_skill
    kdd_skill = (ROOT / "skills" / "kanban-driven-development" / "SKILL.md").read_text(encoding="utf-8")
    assert "ASD-STE100" in kdd_skill


def test_using_superpowers_slash_invocation_auto_creates_brainstorm_card_once_per_session(
    tmp_path, fake_hermes_env, monkeypatch
):
    import bootstrap

    monkeypatch.delenv("HERMES_KANBAN_TASK", raising=False)
    monkeypatch.chdir(tmp_path)
    skills_dir = _stage_minimal_skills(tmp_path)
    hook = bootstrap.make_pre_llm_hook(str(skills_dir))

    res1 = hook(
        session_id="chat-1",
        user_message="/using-superpowers Build notifications service",
        is_first_turn=True,
        platform="cli",
    )
    assert res1 is not None
    ctx_text = res1["context"]
    assert "superpowers:brainstorming" in ctx_text
    assert "IDEA.MD" in ctx_text
    conn = fake_hermes_env.db.connection("default")
    cards = fake_hermes_env.db.list_tasks(conn)
    assert len(cards) == 1
    assert "[brainstorming]" in cards[0].title
    assert "[human]" in cards[0].title and "[local-only]" in cards[0].title

    # Second turn in same session must NOT create a duplicate brainstorming card
    res2 = hook(
        session_id="chat-1",
        user_message="/using-superpowers follow up",
        is_first_turn=False,
        platform="cli",
    )
    assert res2 is None
    assert len(fake_hermes_env.db.list_tasks(conn)) == 1


def test_namespaced_using_superpowers_without_leading_slash_triggers_brainstorm_card_and_chat_rule(
    tmp_path, fake_hermes_env, monkeypatch
):
    import bootstrap

    monkeypatch.delenv("HERMES_KANBAN_TASK", raising=False)
    monkeypatch.chdir(tmp_path)
    skills_dir = _stage_minimal_skills(tmp_path)
    hook = bootstrap.make_pre_llm_hook(str(skills_dir))

    res = hook(
        session_id="chat-ns",
        user_message="superpowers:using-superpowers Lets start work on this project",
        is_first_turn=True,
        platform="desktop",
    )
    assert res is not None
    ctx_text = res["context"]
    assert "SUPERPOWERS_BRAINSTORM_SESSION" in ctx_text
    assert "never ask where" in ctx_text.lower() or "always happen" in ctx_text.lower()
    conn = fake_hermes_env.db.connection("default")
    cards = fake_hermes_env.db.list_tasks(conn)
    assert len(cards) == 1
    assert "[brainstorming]" in cards[0].title


def test_desktop_cwd_inside_hermes_home_or_explicit_project_path_does_not_autocreate_wrong_board(
    tmp_path, fake_hermes_env, monkeypatch
):
    import bootstrap

    monkeypatch.delenv("HERMES_KANBAN_TASK", raising=False)
    skills_dir = _stage_minimal_skills(tmp_path)
    hook = bootstrap.make_pre_llm_hook(str(skills_dir))

    # Case A: Hermes Desktop gateway running with cwd = ~/.hermes
    hermes_cwd = tmp_path / ".hermes"
    hermes_cwd.mkdir()
    monkeypatch.chdir(hermes_cwd)

    res_a = hook(
        session_id="desktop-1",
        user_message="superpowers:using-superpowers Let's continue an existing project",
        is_first_turn=True,
        platform="desktop",
    )
    assert res_a is not None
    assert "SUPERPOWERS_BRAINSTORM_SESSION" in res_a["context"]
    assert "superpowers_brainstorm_card" in res_a["context"]
    assert not (hermes_cwd / ".superpowers").exists()
    conn = fake_hermes_env.db.connection("default")
    assert fake_hermes_env.db.list_tasks(conn) == []

    # Case B: Prompt explicitly specifies a different Project directory than cwd
    other_cwd = tmp_path / "some_other_dir"
    other_cwd.mkdir()
    monkeypatch.chdir(other_cwd)
    res_b = hook(
        session_id="desktop-2",
        user_message=(
            "superpowers:using-superpowers Continue existing project\n"
            "- Project directory: `/home/slav2/projects/mafiaonline_factory`\n"
        ),
        is_first_turn=True,
        platform="desktop",
    )
    assert res_b is not None
    assert "SUPERPOWERS_BRAINSTORM_SESSION" in res_b["context"]
    assert not (other_cwd / ".superpowers").exists()
    assert fake_hermes_env.db.list_tasks(conn) == []


def test_register_wires_skills_tools_hooks_and_does_not_shadow_using_superpowers(
    tmp_path, fake_hermes_env, mock_ctx, monkeypatch
):
    skills_dir = _stage_minimal_skills(tmp_path)
    spec = importlib.util.spec_from_file_location("sp_root_plugin", ROOT / "__init__.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod, "_skills_dir", lambda: str(skills_dir))

    mod.register(mock_ctx)
    assert "using-superpowers" in mock_ctx._skills


def test_calling_mom_verify_gate_auto_and_explicit_modes(fake_hermes_env, monkeypatch):
    import _hermes
    import bootstrap
    import config

    hook = bootstrap.make_pre_llm_hook(str(ROOT / "skills"))
    monkeypatch.setenv("HERMES_KANBAN_TASK", "t_verify1")
    monkeypatch.setenv("HERMES_PROFILE", "coder")

    # 1. auto + calling-mom installed in default/launch scope -> delegates verify: gate to calling-mom
    monkeypatch.setattr(_hermes, "plugin_installed", lambda slug, profile=None: slug == "calling-mom" and profile == "default")
    fake_hermes_env.config["superpowers"] = {"calling_mom_verify_gate": "auto"}
    assert config.resolve_calling_mom_verify_gate(fake_hermes_env.config) == (True, "auto (calling-mom installed)")
    out_cm = hook(is_first_turn=True)
    assert "executes the `verify:` gate once" in out_cm["context"]
    assert "Do not " not in out_cm["context"]

    # 2. auto + calling-mom disabled -> standalone verification instruction
    fake_hermes_env.config["plugins"] = {"disabled": ["calling-mom"]}
    assert config.resolve_calling_mom_verify_gate(fake_hermes_env.config) == (False, "auto (calling-mom disabled)")
    out_dis = hook(is_first_turn=True)
    assert "Run this card's verification command" in out_dis["context"]

    # 3. auto + calling-mom not installed -> standalone verification instruction
    fake_hermes_env.config.pop("plugins", None)
    monkeypatch.setattr(_hermes, "plugin_installed", lambda slug, profile=None: False)
    assert config.resolve_calling_mom_verify_gate(fake_hermes_env.config) == (False, "auto (standalone)")
    out_standalone = hook(is_first_turn=True)
    assert "Run this card's verification command" in out_standalone["context"]

    # 4. explicit on overrides standalone detection; explicit off overrides installed detection
    fake_hermes_env.config["superpowers"] = {"calling_mom_verify_gate": "on"}
    assert config.resolve_calling_mom_verify_gate(fake_hermes_env.config) == (True, "config")
    assert "executes the `verify:` gate once" in hook(is_first_turn=True)["context"]

    monkeypatch.setattr(_hermes, "plugin_installed", lambda slug, profile=None: slug == "calling-mom")
    fake_hermes_env.config["superpowers"] = {"calling_mom_verify_gate": "off"}
    assert config.resolve_calling_mom_verify_gate(fake_hermes_env.config) == (False, "config")
    assert "Run this card's verification command" in hook(is_first_turn=True)["context"]
    assert "brainstorming" in mock_ctx._skills
    assert all(isinstance(p, Path) for p in mock_ctx._skills.values())
    assert all(d.strip() for d in mock_ctx._descriptions.values())

    assert set(mock_ctx._tools.keys()) == {
        "superpowers_brainstorm_card",
        "superpowers_publish_plan",
        "superpowers_plan_status",
        "superpowers_session_handoff",
    }
    assert set(mock_ctx._hooks.keys()) == {
        "pre_llm_call",
        "kanban_task_claimed",
        "on_kanban_dispatch_tick",
        "pre_tool_call",
        "post_tool_call",
        "transform_tool_result",
    }
    assert "superpowers" in mock_ctx._commands
    assert "using-superpowers" not in mock_ctx._commands
    assert "superpowers" in mock_ctx._cli_commands


def test_cli_setup_saves_without_touching_calling_mom_or_llm_allowlist(fake_hermes_env):
    import cli

    before_cm = dict(fake_hermes_env.config["calling_mom"])
    parser = argparse.ArgumentParser()
    cli.setup_parser(parser)
    args = parser.parse_args(["setup", "--non-interactive"])
    rc = cli.handle_cli(args)
    assert rc == 0

    assert fake_hermes_env.config["calling_mom"] == before_cm
    assert "entries" not in (fake_hermes_env.config.get("plugins") or {})


def test_cli_setup_interactive_wizard_picks_mom_takeover_and_thresholds(fake_hermes_env, monkeypatch):
    import _hermes
    import cli

    providers = [
        {"slug": "openrouter", "name": "OpenRouter", "models": ["deepseek/deepseek-v4.1-flash", "qwen/qwen3-coder"]},
        {"slug": "anthropic", "name": "Anthropic", "models": ["claude-sonnet-5", "claude-opus-5"]},
    ]
    monkeypatch.setattr(_hermes, "list_providers", lambda cfg: providers)
    monkeypatch.setattr(_hermes, "has_menu", lambda: False)

    # Interactive prompt answers in order:
    # 1. Mom takeover provider: 2 (anthropic)
    # 2. Mom takeover model: 1 (claude-sonnet-5)
    # 3. worker_review_failures_before_mom: "3"
    # 4. mom_failures_after_advice_before_human: "4"
    # 5. deepseek_offpeak_only: "y"
    # 6. calling_mom_verify_gate: "on"
    # 7. enable OhMyGame stage: "" (default No)
    answers = iter(["2", "1", "3", "4", "y", "on", ""])
    spoken: list[str] = []

    parser = argparse.ArgumentParser()
    cli.setup_parser(parser)
    assert not any("--brainstorming-dir" in a.option_strings for a in parser._actions)
    assert not any("--alt-mom" in a.option_strings for a in parser._actions)
    assert not any("--first-review-advice" in a.option_strings for a in parser._actions)
    assert not any("--timeout" in a.option_strings for a in parser._actions)
    assert not any("--max-tokens" in a.option_strings for a in parser._actions)
    args = parser.parse_args(["setup"])
    rc = cli.run_setup(args, ask=lambda _p="": next(answers), say=spoken.append, interactive=True)
    assert rc == 0
    joined_say = "\n".join(spoken)
    assert "note:" not in joined_say.lower()
    assert "takeover only" in joined_say.lower()
    assert "inherit from calling-mom" in joined_say.lower()
    # Footer comment appears AFTER the numbered selector options
    assert joined_say.index("o) other") < joined_say.index("Mom chosen here")

    sp = fake_hermes_env.config["superpowers"]
    assert sp["mom"] == {"provider": "anthropic", "model": "claude-sonnet-5"}
    assert "mom_fallback" not in sp
    assert "mom_advice_on_first_review_failure" not in sp
    assert "brainstorming_dir" not in sp
    assert sp["worker_review_failures_before_mom"] == 3
    assert sp["mom_failures_after_advice_before_human"] == 4
    assert sp["deepseek_offpeak_only"] is True
    assert sp["calling_mom_verify_gate"] == "on"


def test_cli_setup_flags_configure_mom_takeover_and_thresholds_non_interactively(fake_hermes_env):
    import cli

    fake_hermes_env.config["superpowers"]["mom_advice_on_first_review_failure"] = True
    fake_hermes_env.config["superpowers"]["mom_fallback"] = {"provider": "openai", "model": "gpt-4.1-mini"}
    parser = argparse.ArgumentParser()
    cli.setup_parser(parser)
    args = parser.parse_args([
        "setup",
        "--mom", "anthropic/claude-sonnet-5",
        "--worker-fails-before-mom", "2",
        "--mom-fails-before-human", "3",
        "--deepseek-offpeak-only", "on",
        "--calling-mom-verify-gate", "on",
        "--non-interactive",
    ])
    rc = cli.handle_cli(args)
    assert rc == 0
    sp = fake_hermes_env.config["superpowers"]
    assert sp["mom"] == {"provider": "anthropic", "model": "claude-sonnet-5"}
    assert "mom_fallback" not in sp
    assert "mom_advice_on_first_review_failure" not in sp
    assert "brainstorming_dir" not in sp
    assert sp["worker_review_failures_before_mom"] == 2
    assert sp["mom_failures_after_advice_before_human"] == 3
    assert sp["deepseek_offpeak_only"] is True
    assert sp["calling_mom_verify_gate"] == "on"

    args_off = parser.parse_args(["setup", "--deepseek-offpeak-only", "off", "--calling-mom-verify-gate", "off", "--non-interactive"])
    spoken_off: list[str] = []
    assert cli.run_setup(args_off, say=spoken_off.append, interactive=False) == 0
    assert fake_hermes_env.config["superpowers"]["deepseek_offpeak_only"] is False
    assert fake_hermes_env.config["superpowers"]["calling_mom_verify_gate"] == "off"
    joined_off = "\n".join(spoken_off)
    assert "DeepSeek off-peak only: off" in joined_off
    assert "Calling Mom verify gate: off (config)" in joined_off


def test_cli_setup_without_p_selects_single_profile_and_never_touches_others(fake_hermes_env, monkeypatch):
    import _hermes
    import cli

    profile_configs = {
        "default": {"calling_mom": {"mom": {"provider": "openrouter", "model": "deepseek/deepseek-v4.1-flash"}}},
        "coder": {"calling_mom": {"mom": {"provider": "openrouter", "model": "deepseek/deepseek-v4.1-flash"}}},
        "worker": {"calling_mom": {"mom": {"provider": "openrouter", "model": "deepseek/deepseek-v4.1-flash"}}},
        "reviewer": {"model": {"provider": "anthropic", "default": "claude-opus-5"}},
    }
    saved_profiles: list[str] = []

    monkeypatch.setattr(_hermes, "explicit_cli_profile", lambda: None)
    monkeypatch.setattr(_hermes, "list_profiles", lambda: ["default", "coder", "worker", "reviewer"])
    monkeypatch.setattr(_hermes, "load_profile_config", lambda p=None: dict(profile_configs[p or "default"]))

    def _save_prof(cfg, profile=None):
        target = profile or "default"
        profile_configs[target] = dict(cfg)
        saved_profiles.append(target)

    monkeypatch.setattr(_hermes, "save_profile_config", _save_prof)
    providers = [
        {"slug": "openrouter", "name": "OpenRouter", "models": ["deepseek/deepseek-v4.1-flash", "qwen/qwen3-coder"]},
        {"slug": "anthropic", "name": "Anthropic", "models": ["claude-sonnet-5"]},
    ]
    monkeypatch.setattr(_hermes, "list_providers", lambda cfg=None: providers)
    monkeypatch.setattr(_hermes, "has_menu", lambda: False)

    # Interactive answers (single profile only):
    # 0. Profile selector: "2" -> coder ONLY
    # 1. Mom provider: "2" (anthropic)
    # 2. Mom model: "1" (claude-sonnet-5)
    # 3-6. Optional threshold, off-peak & calling-mom verify settings (press Enter to keep defaults)
    # 7. Enable OhMyGame stage: "" (default No)
    answers = iter(["2", "2", "1", "", "", "", "", ""])
    parser = argparse.ArgumentParser()
    cli.setup_parser(parser)
    # Multi-profile --profiles flag must no longer exist
    assert not any("--profiles" in a.option_strings for a in parser._actions)
    args = parser.parse_args(["setup"])
    rc = cli.run_setup(args, ask=lambda _p="": next(answers), say=lambda _m="": None, interactive=True)
    assert rc == 0

    assert saved_profiles == ["coder"]
    assert "superpowers" not in profile_configs["default"]
    assert "superpowers" not in profile_configs["worker"]
    assert "superpowers" not in profile_configs["reviewer"]
    assert profile_configs["coder"]["superpowers"]["mom"] == {
        "provider": "anthropic",
        "model": "claude-sonnet-5",
    }


def test_cli_setup_with_explicit_p_skips_profile_selector(fake_hermes_env, monkeypatch):
    import _hermes
    import cli

    profile_configs = {
        "default": {},
        "coder": {"calling_mom": {"mom": {"provider": "openrouter", "model": "deepseek/deepseek-v4.1-flash"}}},
    }
    saved_profiles: list[str] = []

    monkeypatch.setattr(_hermes, "explicit_cli_profile", lambda: "coder")
    monkeypatch.setattr(_hermes, "current_profile", lambda: "coder")
    monkeypatch.setattr(_hermes, "list_profiles", lambda: ["default", "coder"])
    monkeypatch.setattr(_hermes, "load_profile_config", lambda p=None: dict(profile_configs[p or "coder"]))
    monkeypatch.setattr(
        _hermes,
        "save_profile_config",
        lambda cfg, profile=None: (
            profile_configs.__setitem__(profile or "coder", dict(cfg)),
            saved_profiles.append(profile or "coder"),
        ),
    )
    providers = [{"slug": "anthropic", "name": "Anthropic", "models": ["claude-sonnet-5"]}]
    monkeypatch.setattr(_hermes, "list_providers", lambda cfg=None: providers)
    monkeypatch.setattr(_hermes, "has_menu", lambda: False)

    # Starts directly at Mom provider (no profile selector prompt!)
    answers = iter(["1", "1", "", "", "", "", ""])
    parser = argparse.ArgumentParser()
    cli.setup_parser(parser)
    args = parser.parse_args(["setup"])
    rc = cli.run_setup(args, ask=lambda _p="": next(answers), say=lambda _m="": None, interactive=True)
    assert rc == 0
    assert saved_profiles == ["coder"]
    assert "superpowers" not in profile_configs["default"]


def test_cli_setup_profile_menu_cancel_aborts_without_writing(fake_hermes_env, monkeypatch):
    import _hermes
    import cli

    saved: list[str] = []
    monkeypatch.setattr(_hermes, "explicit_cli_profile", lambda: None)
    monkeypatch.setattr(_hermes, "list_profiles", lambda: ["default", "coder"])
    monkeypatch.setattr(_hermes, "load_profile_config", lambda p=None: {})
    monkeypatch.setattr(_hermes, "save_profile_config", lambda cfg, profile=None: saved.append(profile or "default"))
    monkeypatch.setattr(_hermes, "has_menu", lambda: True)
    monkeypatch.setattr(_hermes, "menu", lambda title, labels, default=0, search=None: None)

    parser = argparse.ArgumentParser()
    cli.setup_parser(parser)
    args = parser.parse_args(["setup"])
    rc = cli.run_setup(args, ask=input, say=lambda _m="": None, interactive=True)
    assert rc == 1
    assert saved == []


def test_cli_setup_recommends_creating_missing_reviewer_profile_without_mutating(fake_hermes_env, monkeypatch):
    import _hermes
    import cli

    fake_hermes_env.profiles.discard("reviewer")
    profile_configs = {
        "coder": {
            "calling_mom": {
                "mom": {"provider": "openrouter", "model": "deepseek/deepseek-v4.1-flash"},
                "mom_fallback": {"provider": "openai", "model": "gpt-4.1-mini"},
                "olymp": {"provider": "anthropic", "model": "claude-opus-5"},
            }
        }
    }
    saved_profiles: list[str] = []
    spoken: list[str] = []

    monkeypatch.setattr(_hermes, "explicit_cli_profile", lambda: "coder")
    monkeypatch.setattr(_hermes, "current_profile", lambda: "coder")
    monkeypatch.setattr(_hermes, "list_profiles", lambda: ["coder"])
    monkeypatch.setattr(_hermes, "load_profile_config", lambda p=None: dict(profile_configs.get(p or "coder", {})))
    monkeypatch.setattr(
        _hermes,
        "save_profile_config",
        lambda cfg, profile=None: (
            profile_configs.__setitem__(profile or "coder", dict(cfg)),
            saved_profiles.append(profile or "coder"),
        ),
    )
    monkeypatch.setattr(_hermes, "plugin_installed", lambda slug, profile=None: slug in {"superpowers", "calling-mom"})
    providers = [{"slug": "anthropic", "name": "Anthropic", "models": ["claude-sonnet-5"]}]
    monkeypatch.setattr(_hermes, "list_providers", lambda cfg=None: providers)
    monkeypatch.setattr(_hermes, "has_menu", lambda: False)

    # No extra prompt for creating reviewer — just recommendations!
    answers = iter(["1", "1", "", "", "", "", ""])
    parser = argparse.ArgumentParser()
    cli.setup_parser(parser)
    args = parser.parse_args(["setup"])
    rc = cli.run_setup(args, ask=lambda _p="": next(answers), say=spoken.append, interactive=True)
    assert rc == 0
    assert saved_profiles == ["coder"]
    assert "reviewer" not in fake_hermes_env.profiles
    output = "\n".join(spoken)
    assert "hermes profile create reviewer --no-alias" in output
    assert "superpowers" in output.lower()
    assert "mnemosyne" not in output.lower()
    assert "#" not in output
    assert output.count("Optional Superpowers settings") == 1


def test_cli_setup_recommends_fixing_existing_reviewer_plugins(fake_hermes_env, monkeypatch):
    import _hermes
    import cli

    profile_configs = {
        "coder": {
            "calling_mom": {
                "mom": {"provider": "openrouter", "model": "deepseek/deepseek-v4.1-flash"},
                "mom_fallback": {"provider": "openai", "model": "gpt-4.1-mini"},
                "olymp": {"provider": "anthropic", "model": "claude-opus-5"},
            }
        },
        "reviewer": {"model": {"provider": "openai-codex", "default": "gpt-6.2-sol"}},
    }
    installed_by_profile = {
        "coder": {"superpowers", "calling-mom"},
        # reviewer is missing superpowers AND wrongly has calling-mom installed!
        "reviewer": {"calling-mom"},
    }
    spoken: list[str] = []

    monkeypatch.setattr(_hermes, "explicit_cli_profile", lambda: "coder")
    monkeypatch.setattr(_hermes, "current_profile", lambda: "coder")
    monkeypatch.setattr(_hermes, "list_profiles", lambda: ["coder", "reviewer"])
    monkeypatch.setattr(_hermes, "load_profile_config", lambda p=None: dict(profile_configs.get(p or "coder", {})))
    monkeypatch.setattr(
        _hermes,
        "save_profile_config",
        lambda cfg, profile=None: profile_configs.__setitem__(profile or "coder", dict(cfg)),
    )
    monkeypatch.setattr(
        _hermes,
        "plugin_installed",
        lambda slug, profile=None: slug in installed_by_profile.get(profile or "coder", set()),
    )
    providers = [{"slug": "anthropic", "name": "Anthropic", "models": ["claude-sonnet-5"]}]
    monkeypatch.setattr(_hermes, "list_providers", lambda cfg=None: providers)
    monkeypatch.setattr(_hermes, "has_menu", lambda: False)

    answers = iter(["1", "1", "", "", "", "", ""])
    parser = argparse.ArgumentParser()
    cli.setup_parser(parser)
    args = parser.parse_args(["setup"])
    rc = cli.run_setup(args, ask=lambda _p="": next(answers), say=spoken.append, interactive=True)
    assert rc == 0
    output = "\n".join(spoken)
    assert "hermes -p reviewer plugins install https://github.com/VIBECODERSTEAM/hermes-superpowers" in output
    assert "mnemosyne" not in output.lower()
    assert "hermes -p reviewer plugins remove calling-mom" in output
    assert "#" not in output
    # Blank line separates each recommendation command block from the next [WARN]
    assert "\n\n  [WARN]" in output


def test_cli_setup_warns_when_calling_mom_not_installed_or_missing_models(fake_hermes_env, monkeypatch):
    import _hermes
    import cli

    # Case A: calling-mom installed on coder, but NO Mom, Alt Mom, or Olymp configured
    profile_configs = {"coder": {}, "reviewer": {}}
    installed_by_profile = {
        "coder": {"superpowers", "calling-mom"},
        "reviewer": {"superpowers"},
    }
    spoken_a: list[str] = []

    monkeypatch.setattr(_hermes, "explicit_cli_profile", lambda: "coder")
    monkeypatch.setattr(_hermes, "current_profile", lambda: "coder")
    monkeypatch.setattr(_hermes, "list_profiles", lambda: ["coder", "reviewer"])
    monkeypatch.setattr(_hermes, "load_profile_config", lambda p=None: dict(profile_configs.get(p or "coder", {})))
    monkeypatch.setattr(
        _hermes,
        "save_profile_config",
        lambda cfg, profile=None: profile_configs.__setitem__(profile or "coder", dict(cfg)),
    )
    monkeypatch.setattr(
        _hermes,
        "plugin_installed",
        lambda slug, profile=None: slug in installed_by_profile.get(profile or "coder", set()),
    )
    providers = [{"slug": "anthropic", "name": "Anthropic", "models": ["claude-sonnet-5"]}]
    monkeypatch.setattr(_hermes, "list_providers", lambda cfg=None: providers)
    monkeypatch.setattr(_hermes, "has_menu", lambda: False)

    answers = iter(["1", "1", "", "", "", "", ""])
    parser = argparse.ArgumentParser()
    cli.setup_parser(parser)
    args = parser.parse_args(["setup"])
    rc = cli.run_setup(args, ask=lambda _p="": next(answers), say=spoken_a.append, interactive=True)
    assert rc == 0
    out_a = "\n".join(spoken_a)
    assert "[WARN]" in out_a
    assert "Mom" in out_a and "Alt Mom" in out_a and "Olymp" in out_a
    assert "hermes -p coder calling-mom setup" in out_a
    assert "#" not in out_a

    # Case B: calling-mom NOT installed on coder
    installed_by_profile["coder"] = {"superpowers"}
    spoken_b: list[str] = []
    answers_b = iter(["1", "1", "", "", "", "", ""])
    rc_b = cli.run_setup(args, ask=lambda _p="": next(answers_b), say=spoken_b.append, interactive=True)
    assert rc_b == 0
    out_b = "\n".join(spoken_b)
    assert "hermes -p coder plugins install https://github.com/SlyBase/calling-mom" in out_b
    assert "hermes -p coder calling-mom setup" in out_b


def test_register_loads_cleanly_under_hermes_plugins_namespace_even_when_core_tools_exists(
    mock_ctx, monkeypatch
):
    import sys
    import types

    # Mirror real Hermes runtime: top-level `tools`, `config`, `cli` exist in sys.modules
    # and the plugin is loaded as package `hermes_plugins.superpowers`.
    for name in ("tools", "config", "cli", "state", "bootstrap", "escalation", "handoff"):
        fake_core = types.ModuleType(name)
        fake_core.__path__ = []
        monkeypatch.setitem(sys.modules, name, fake_core)

    ns = types.ModuleType("hermes_plugins")
    ns.__path__ = []
    ns.__package__ = "hermes_plugins"
    monkeypatch.setitem(sys.modules, "hermes_plugins", ns)

    mod_name = "hermes_plugins.superpowers"
    for k in [k for k in list(sys.modules) if k == mod_name or k.startswith(mod_name + ".")]:
        monkeypatch.delitem(sys.modules, k, raising=False)

    spec = importlib.util.spec_from_file_location(
        mod_name, ROOT / "__init__.py", submodule_search_locations=[str(ROOT)]
    )
    mod = importlib.util.module_from_spec(spec)
    mod.__package__ = mod_name
    mod.__path__ = [str(ROOT)]
    monkeypatch.setitem(sys.modules, mod_name, mod)
    spec.loader.exec_module(mod)

    mod.register(mock_ctx)
    assert "superpowers" in mock_ctx._cli_commands
    assert "superpowers" in mock_ctx._commands
    assert set(mock_ctx._tools.keys()) == {
        "superpowers_brainstorm_card",
        "superpowers_publish_plan",
        "superpowers_plan_status",
        "superpowers_session_handoff",
    }
    assert "using-superpowers" in mock_ctx._skills


def test_calling_mom_verify_gate_auto_and_explicit_modes(fake_hermes_env, monkeypatch):
    import _hermes
    import bootstrap
    import config

    hook = bootstrap.make_pre_llm_hook(str(ROOT / "skills"))
    monkeypatch.setenv("HERMES_KANBAN_TASK", "t_verify1")
    monkeypatch.setenv("HERMES_PROFILE", "coder")

    # 1. auto + calling-mom installed in default/launch scope -> delegates verify: gate to calling-mom
    monkeypatch.setattr(_hermes, "plugin_installed", lambda slug, profile=None: slug == "calling-mom" and profile == "default")
    fake_hermes_env.config["superpowers"] = {"calling_mom_verify_gate": "auto"}
    assert config.resolve_calling_mom_verify_gate(fake_hermes_env.config) == (True, "auto (calling-mom installed)")
    out_cm = hook(is_first_turn=True)
    assert "executes the `verify:` gate once" in out_cm["context"]
    assert "Do not " not in out_cm["context"]

    # 2. auto + calling-mom disabled -> standalone verification instruction
    fake_hermes_env.config["plugins"] = {"disabled": ["calling-mom"]}
    assert config.resolve_calling_mom_verify_gate(fake_hermes_env.config) == (False, "auto (calling-mom disabled)")
    out_dis = hook(is_first_turn=True)
    assert "Run this card's verification command" in out_dis["context"]

    # 3. auto + calling-mom not installed -> standalone verification instruction
    fake_hermes_env.config.pop("plugins", None)
    monkeypatch.setattr(_hermes, "plugin_installed", lambda slug, profile=None: False)
    assert config.resolve_calling_mom_verify_gate(fake_hermes_env.config) == (False, "auto (standalone)")
    out_standalone = hook(is_first_turn=True)
    assert "Run this card's verification command" in out_standalone["context"]

    # 4. explicit on overrides standalone detection; explicit off overrides installed detection
    fake_hermes_env.config["superpowers"] = {"calling_mom_verify_gate": "on"}
    assert config.resolve_calling_mom_verify_gate(fake_hermes_env.config) == (True, "config")
    assert "executes the `verify:` gate once" in hook(is_first_turn=True)["context"]

    monkeypatch.setattr(_hermes, "plugin_installed", lambda slug, profile=None: slug == "calling-mom")
    fake_hermes_env.config["superpowers"] = {"calling_mom_verify_gate": "off"}
    assert config.resolve_calling_mom_verify_gate(fake_hermes_env.config) == (False, "config")
    assert "Run this card's verification command" in hook(is_first_turn=True)["context"]
