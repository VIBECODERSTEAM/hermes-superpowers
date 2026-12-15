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
    assert hook(session_id="w1", user_message="next", is_first_turn=False, platform="cli") is None

    monkeypatch.setenv("HERMES_PROFILE", "reviewer")
    rev_res = hook(session_id="r1", user_message="review card", is_first_turn=True, platform="cli")
    assert rev_res is not None
    assert "Kanban Code Reviewer" in rev_res["context"]
    assert "kanban_request_changes" in rev_res["context"]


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
    assert "brainstorming" in mock_ctx._skills
    assert all(isinstance(p, Path) for p in mock_ctx._skills.values())
    assert all(d.strip() for d in mock_ctx._descriptions.values())

    assert set(mock_ctx._tools.keys()) == {
        "superpowers_brainstorm_card",
        "superpowers_publish_plan",
        "superpowers_plan_status",
    }
    assert set(mock_ctx._hooks.keys()) == {
        "pre_llm_call",
        "kanban_task_claimed",
        "on_kanban_dispatch_tick",
        "pre_tool_call",
        "transform_tool_result",
    }
    assert "superpowers" in mock_ctx._commands
    assert "using-superpowers" not in mock_ctx._commands
    assert "superpowers" in mock_ctx._cli_commands


def test_cli_setup_syncs_superpowers_llm_allowlist_without_touching_calling_mom(fake_hermes_env):
    import cli

    before_cm = dict(fake_hermes_env.config["calling_mom"])
    parser = argparse.ArgumentParser()
    cli.setup_parser(parser)
    args = parser.parse_args(["setup", "--non-interactive"])
    rc = cli.handle_cli(args)
    assert rc == 0

    assert fake_hermes_env.config["calling_mom"] == before_cm
    llm_cfg = fake_hermes_env.config["plugins"]["entries"]["superpowers"]["llm"]
    assert llm_cfg["allow_model_override"] is True
    assert llm_cfg["allow_provider_override"] is True
    assert "deepseek/deepseek-v4.1-flash" in llm_cfg["allowed_models"]
    assert "openrouter" in llm_cfg["allowed_providers"]


def test_cli_setup_interactive_wizard_picks_mom_alt_mom_and_all_optional_settings(fake_hermes_env, monkeypatch):
    import _hermes
    import cli

    providers = [
        {"slug": "openrouter", "name": "OpenRouter", "models": ["deepseek/deepseek-v4.1-flash", "qwen/qwen3-coder"]},
        {"slug": "anthropic", "name": "Anthropic", "models": ["claude-sonnet-5", "claude-opus-5"]},
    ]
    monkeypatch.setattr(_hermes, "list_providers", lambda cfg: providers)
    monkeypatch.setattr(_hermes, "has_menu", lambda: False)

    # Interactive prompt answers in order:
    # 1. Mom provider: 2 (anthropic)
    # 2. Mom model: 1 (claude-sonnet-5)
    # 3. Alt Mom provider: 1 (openrouter)
    # 4. Alt Mom model: 2 (qwen/qwen3-coder)
    # 5. brainstorming_dir: "ideas"
    # 6. mom_advice_on_first_review_failure: "y"
    # 7. mom_advice_timeout_s: "22"
    # 8. mom_advice_max_output_tokens: "600"
    # 9. worker_review_failures_before_mom: "3"
    # 10. mom_failures_after_advice_before_human: "4"
    answers = iter(["2", "1", "1", "2", "ideas", "y", "22", "600", "3", "4"])
    spoken: list[str] = []

    parser = argparse.ArgumentParser()
    cli.setup_parser(parser)
    args = parser.parse_args(["setup"])
    rc = cli.run_setup(args, ask=lambda _p="": next(answers), say=spoken.append, interactive=True)
    assert rc == 0
    joined_say = "\n".join(spoken).lower()
    assert "review failures only" in joined_say
    assert "inherit from calling-mom" in joined_say

    sp = fake_hermes_env.config["superpowers"]
    assert sp["mom"] == {"provider": "anthropic", "model": "claude-sonnet-5"}
    assert sp["mom_fallback"] == {"provider": "openrouter", "model": "qwen/qwen3-coder"}
    assert sp["brainstorming_dir"] == "ideas"
    assert sp["mom_advice_on_first_review_failure"] is True
    assert sp["mom_advice_timeout_s"] == 22.0
    assert sp["mom_advice_max_output_tokens"] == 600
    assert sp["worker_review_failures_before_mom"] == 3
    assert sp["mom_failures_after_advice_before_human"] == 4

    llm_cfg = fake_hermes_env.config["plugins"]["entries"]["superpowers"]["llm"]
    assert {"claude-sonnet-5", "qwen/qwen3-coder"} <= set(llm_cfg["allowed_models"])
    assert {"anthropic", "openrouter"} <= set(llm_cfg["allowed_providers"])


def test_cli_setup_flags_configure_mom_alt_mom_and_settings_non_interactively(fake_hermes_env):
    import cli

    parser = argparse.ArgumentParser()
    cli.setup_parser(parser)
    args = parser.parse_args([
        "setup",
        "--mom", "anthropic/claude-sonnet-5",
        "--alt-mom", "openrouter/qwen/qwen3-coder",
        "--brainstorming-dir", "specs/ideas",
        "--timeout", "30",
        "--max-tokens", "750",
        "--worker-fails-before-mom", "2",
        "--mom-fails-before-human", "3",
        "--non-interactive",
    ])
    rc = cli.handle_cli(args)
    assert rc == 0
    sp = fake_hermes_env.config["superpowers"]
    assert sp["mom"] == {"provider": "anthropic", "model": "claude-sonnet-5"}
    assert sp["mom_fallback"] == {"provider": "openrouter", "model": "qwen/qwen3-coder"}
    assert sp["brainstorming_dir"] == "specs/ideas"
    assert sp["mom_advice_timeout_s"] == 30.0
    assert sp["mom_advice_max_output_tokens"] == 750
    assert sp["worker_review_failures_before_mom"] == 2
    assert sp["mom_failures_after_advice_before_human"] == 3


def test_cli_setup_without_p_shows_profile_checklist_and_writes_only_checked_profiles(fake_hermes_env, monkeypatch):
    import _hermes
    import cli

    profile_configs = {
        "default": {"calling_mom": {"mom": {"provider": "openrouter", "model": "deepseek/deepseek-v4.1-flash"}}},
        "coder": {"calling_mom": {"mom": {"provider": "openrouter", "model": "deepseek/deepseek-v4.1-flash"}}},
        "worker": {"calling_mom": {"mom": {"provider": "openrouter", "model": "deepseek/deepseek-v4.1-flash"}}},
        "reviewer": {"model": {"provider": "anthropic", "model": "claude-opus-5"}},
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
    monkeypatch.setattr(_hermes, "list_providers", lambda cfg=None, profile=None: providers)
    monkeypatch.setattr(_hermes, "has_menu", lambda: False)
    monkeypatch.setattr(_hermes, "has_checklist", lambda: False)

    # Interactive answers:
    # 0. Profile checklist: "2,3" -> coder + worker (leaving default & reviewer unchecked)
    # 1. Mom provider: "2" (anthropic)
    # 2. Mom model: "1" (claude-sonnet-5)
    # 3. Alt Mom provider: "1" (openrouter)
    # 4. Alt Mom model: "2" (qwen/qwen3-coder)
    # 5-10. Optional settings (press Enter to keep defaults)
    answers = iter(["2,3", "2", "1", "1", "2", "", "", "", "", "", ""])
    parser = argparse.ArgumentParser()
    cli.setup_parser(parser)
    args = parser.parse_args(["setup"])
    rc = cli.run_setup(args, ask=lambda _p="": next(answers), say=lambda _m="": None, interactive=True)
    assert rc == 0

    assert saved_profiles == ["coder", "worker"]
    assert "superpowers" not in profile_configs["default"]
    assert "superpowers" not in profile_configs["reviewer"]
    for prof in ("coder", "worker"):
        assert profile_configs[prof]["superpowers"]["mom"] == {
            "provider": "anthropic",
            "model": "claude-sonnet-5",
        }
        assert profile_configs[prof]["superpowers"]["mom_fallback"] == {
            "provider": "openrouter",
            "model": "qwen/qwen3-coder",
        }
        llm_cfg = profile_configs[prof]["plugins"]["entries"]["superpowers"]["llm"]
        assert {"claude-sonnet-5", "qwen/qwen3-coder"} <= set(llm_cfg["allowed_models"])


def test_cli_setup_with_explicit_p_skips_profile_checklist(fake_hermes_env, monkeypatch):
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
    monkeypatch.setattr(_hermes, "list_providers", lambda cfg=None, profile=None: providers)
    monkeypatch.setattr(_hermes, "has_menu", lambda: False)
    monkeypatch.setattr(_hermes, "has_checklist", lambda: False)

    # Starts directly at Mom provider (no profile checklist prompt!)
    answers = iter(["1", "1", "2", "", "", "", "", "", ""])
    parser = argparse.ArgumentParser()
    cli.setup_parser(parser)
    args = parser.parse_args(["setup"])
    rc = cli.run_setup(args, ask=lambda _p="": next(answers), say=lambda _m="": None, interactive=True)
    assert rc == 0
    assert saved_profiles == ["coder"]
    assert "superpowers" not in profile_configs["default"]


def test_cli_setup_profiles_flag_configures_multiple_profiles_non_interactively(fake_hermes_env, monkeypatch):
    import _hermes
    import cli

    profile_configs = {"default": {}, "coder": {}, "worker": {}}
    saved_profiles: list[str] = []

    monkeypatch.setattr(_hermes, "list_profiles", lambda: ["default", "coder", "worker"])
    monkeypatch.setattr(_hermes, "load_profile_config", lambda p=None: dict(profile_configs[p or "default"]))
    monkeypatch.setattr(
        _hermes,
        "save_profile_config",
        lambda cfg, profile=None: (
            profile_configs.__setitem__(profile or "default", dict(cfg)),
            saved_profiles.append(profile or "default"),
        ),
    )

    parser = argparse.ArgumentParser()
    cli.setup_parser(parser)
    args = parser.parse_args([
        "setup",
        "--profiles", "coder,worker",
        "--mom", "anthropic/claude-sonnet-5",
        "--non-interactive",
    ])
    rc = cli.handle_cli(args)
    assert rc == 0
    assert saved_profiles == ["coder", "worker"]
    assert "superpowers" not in profile_configs["default"]
    assert profile_configs["coder"]["superpowers"]["mom"] == {"provider": "anthropic", "model": "claude-sonnet-5"}
    assert profile_configs["worker"]["superpowers"]["mom"] == {"provider": "anthropic", "model": "claude-sonnet-5"}


def test_cli_setup_checklist_cancel_aborts_without_writing(fake_hermes_env, monkeypatch):
    import _hermes
    import cli

    saved: list[str] = []
    monkeypatch.setattr(_hermes, "explicit_cli_profile", lambda: None)
    monkeypatch.setattr(_hermes, "list_profiles", lambda: ["default", "coder"])
    monkeypatch.setattr(_hermes, "load_profile_config", lambda p=None: {})
    monkeypatch.setattr(_hermes, "save_profile_config", lambda cfg, profile=None: saved.append(profile or "default"))
    monkeypatch.setattr(_hermes, "has_checklist", lambda: True)
    monkeypatch.setattr(_hermes, "checklist", lambda title, items, selected: None)

    parser = argparse.ArgumentParser()
    cli.setup_parser(parser)
    args = parser.parse_args(["setup"])
    # Pass ask=input so curses checklist path is exercised
    rc = cli.run_setup(args, ask=input, say=lambda _m="": None, interactive=True)
    assert rc == 1
    assert saved == []


def test_cli_setup_creates_clean_reviewer_profile_when_missing(fake_hermes_env, monkeypatch):
    import _hermes
    import cli

    fake_hermes_env.profiles.discard("reviewer")
    profile_configs = {
        "coder": {
            "calling_mom": {"mom": {"provider": "openrouter", "model": "deepseek/deepseek-v4.1-flash"}},
        },
    }
    created: list[tuple] = []
    installed: list[tuple[str, str | None]] = []
    enabled: list[tuple[str, str]] = []
    disabled: list[tuple[str, str]] = []
    installed_by_profile: dict[str, set[str]] = {
        "coder": {"superpowers", "calling-mom"},
    }

    monkeypatch.setattr(_hermes, "explicit_cli_profile", lambda: "coder")
    monkeypatch.setattr(_hermes, "current_profile", lambda: "coder")
    monkeypatch.setattr(_hermes, "list_profiles", lambda: list(profile_configs.keys()))
    monkeypatch.setattr(_hermes, "load_profile_config", lambda p=None: dict(profile_configs.get(p or "coder", {})))
    monkeypatch.setattr(
        _hermes,
        "save_profile_config",
        lambda cfg, profile=None: profile_configs.__setitem__(profile or "coder", dict(cfg)),
    )

    def _fake_create(name, *, no_alias=True, seed_model=False):
        created.append((name, no_alias, seed_model))
        fake_hermes_env.profiles.add(name)
        profile_configs[name] = {}
        installed_by_profile[name] = set()  # clean profile starts with empty plugins/
        return fake_hermes_env.tmp_path / name

    def _fake_install(source, *, profile=None):
        installed.append((source, profile))
        if "superpowers" in source:
            installed_by_profile.setdefault(profile or "default", set()).add("superpowers")
        return True

    monkeypatch.setattr(_hermes, "create_profile", _fake_create)
    monkeypatch.setattr(_hermes, "install_plugin", _fake_install)
    monkeypatch.setattr(_hermes, "enable_plugin", lambda slug, profile=None: (enabled.append((slug, profile or "default")), True)[1])
    monkeypatch.setattr(_hermes, "disable_plugin", lambda slug, profile=None: (disabled.append((slug, profile or "default")), True)[1])
    monkeypatch.setattr(
        _hermes,
        "plugin_installed",
        lambda slug, profile=None: slug in installed_by_profile.get(profile or "coder", set()),
    )

    providers = [
        {"slug": "anthropic", "name": "Anthropic", "models": ["claude-sonnet-5", "claude-opus-5"]},
    ]
    monkeypatch.setattr(_hermes, "list_providers", lambda cfg=None: providers)
    monkeypatch.setattr(_hermes, "has_menu", lambda: False)

    # Answers:
    # 1. Mom provider: 1 (anthropic), 2. Mom model: 1 (claude-sonnet-5)
    # 3. Alt Mom provider: 2 (none)
    # 4-9. Optional settings: Enter x6
    # 10. Create missing reviewer profile? "y"
    # 11. Reviewer provider: 1 (anthropic), 12. Reviewer model: 2 (claude-opus-5)
    answers = iter(["1", "1", "2", "", "", "", "", "", "", "y", "1", "2"])
    parser = argparse.ArgumentParser()
    cli.setup_parser(parser)
    args = parser.parse_args(["setup"])
    rc = cli.run_setup(args, ask=lambda _p="": next(answers), say=lambda _m="": None, interactive=True)
    assert rc == 0

    assert created == [("reviewer", True, False)]
    assert profile_configs["reviewer"]["model"] == {"provider": "anthropic", "default": "claude-opus-5"}
    assert installed == [("https://github.com/VIBECODERSTEAM/hermes-superpowers", "reviewer")]
    # Clean profile does not have calling-mom installed, so disable_plugin must NOT be called (avoids error)
    assert ("calling-mom", "reviewer") not in disabled


def test_cli_setup_prompts_to_install_and_tune_calling_mom_with_superpowers_mom_defaults(fake_hermes_env, monkeypatch):
    import _hermes
    import cli

    profile_configs = {"coder": {}}
    installed_plugins: set[str] = {"superpowers"}
    install_calls: list[tuple[str, str | None]] = []
    enabled_calls: list[tuple[str, str | None]] = []
    cm_setup_calls: list[dict] = []

    monkeypatch.setattr(_hermes, "explicit_cli_profile", lambda: "coder")
    monkeypatch.setattr(_hermes, "current_profile", lambda: "coder")
    monkeypatch.setattr(_hermes, "list_profiles", lambda: ["coder", "reviewer"])
    monkeypatch.setattr(_hermes, "load_profile_config", lambda p=None: dict(profile_configs.get(p or "coder", {})))
    monkeypatch.setattr(
        _hermes,
        "save_profile_config",
        lambda cfg, profile=None: profile_configs.__setitem__(profile or "coder", dict(cfg)),
    )
    monkeypatch.setattr(_hermes, "plugin_installed", lambda slug, profile=None: slug in installed_plugins)

    def _fake_install(source, *, profile=None):
        install_calls.append((source, profile))
        installed_plugins.add("calling-mom")
        return True

    monkeypatch.setattr(_hermes, "install_plugin", _fake_install)
    monkeypatch.setattr(_hermes, "enable_plugin", lambda slug, profile=None: (enabled_calls.append((slug, profile)), True)[1])
    monkeypatch.setattr(
        _hermes,
        "run_calling_mom_setup",
        lambda profile, *, mom=None, fallback=None, interactive=False: (
            cm_setup_calls.append({"profile": profile, "mom": mom, "fallback": fallback, "interactive": interactive}),
            True,
        )[1],
    )

    providers = [
        {"slug": "anthropic", "name": "Anthropic", "models": ["claude-sonnet-5"]},
        {"slug": "openrouter", "name": "OpenRouter", "models": ["qwen/qwen3-coder"]},
    ]
    monkeypatch.setattr(_hermes, "list_providers", lambda cfg=None: providers)
    monkeypatch.setattr(_hermes, "has_menu", lambda: False)

    # Answers:
    # 1. Mom provider: 1 (anthropic), 2. Mom model: 1 (claude-sonnet-5)
    # 3. Alt Mom provider: 2 (openrouter), 4. Alt Mom model: 1 (qwen/qwen3-coder)
    # 5-10. Optional settings: Enter x6
    # 11. Install calling-mom? "y"
    # 12. Tune calling-mom with superpowers.mom defaults? "y"
    answers = iter(["1", "1", "2", "1", "", "", "", "", "", "", "y", "y"])
    parser = argparse.ArgumentParser()
    cli.setup_parser(parser)
    args = parser.parse_args(["setup"])
    rc = cli.run_setup(args, ask=lambda _p="": next(answers), say=lambda _m="": None, interactive=True)
    assert rc == 0

    assert install_calls == [("https://github.com/SlyBase/calling-mom", "coder")]
    assert ("calling-mom", "coder") in enabled_calls
    assert cm_setup_calls == [
        {
            "profile": "coder",
            "mom": ("anthropic", "claude-sonnet-5"),
            "fallback": ("openrouter", "qwen/qwen3-coder"),
            "interactive": False,
        }
    ]


def test_cli_setup_tunes_already_installed_calling_mom_when_unconfigured_using_superpowers_mom(
    fake_hermes_env, monkeypatch
):
    import _hermes
    import cli

    profile_configs = {"coder": {}}
    cm_setup_calls: list[dict] = []

    monkeypatch.setattr(_hermes, "explicit_cli_profile", lambda: "coder")
    monkeypatch.setattr(_hermes, "current_profile", lambda: "coder")
    monkeypatch.setattr(_hermes, "list_profiles", lambda: ["coder", "reviewer"])
    monkeypatch.setattr(_hermes, "load_profile_config", lambda p=None: dict(profile_configs.get(p or "coder", {})))
    monkeypatch.setattr(
        _hermes,
        "save_profile_config",
        lambda cfg, profile=None: profile_configs.__setitem__(profile or "coder", dict(cfg)),
    )
    monkeypatch.setattr(_hermes, "plugin_installed", lambda slug, profile=None: True)
    monkeypatch.setattr(_hermes, "enable_plugin", lambda slug, profile=None: True)
    monkeypatch.setattr(
        _hermes,
        "run_calling_mom_setup",
        lambda profile, *, mom=None, fallback=None, interactive=False: (
            cm_setup_calls.append({"profile": profile, "mom": mom, "fallback": fallback}),
            True,
        )[1],
    )

    providers = [{"slug": "anthropic", "name": "Anthropic", "models": ["claude-sonnet-5"]}]
    monkeypatch.setattr(_hermes, "list_providers", lambda cfg=None: providers)
    monkeypatch.setattr(_hermes, "has_menu", lambda: False)

    # 1. Mom: anthropic/claude-sonnet-5; 2. Alt Mom: none; 3. Optional x6; 4. Tune calling-mom? "y"
    answers = iter(["1", "1", "2", "", "", "", "", "", "", "y"])
    parser = argparse.ArgumentParser()
    cli.setup_parser(parser)
    args = parser.parse_args(["setup"])
    rc = cli.run_setup(args, ask=lambda _p="": next(answers), say=lambda _m="": None, interactive=True)
    assert rc == 0

    assert cm_setup_calls == [
        {"profile": "coder", "mom": ("anthropic", "claude-sonnet-5"), "fallback": None}
    ]


def test_cli_setup_never_enables_or_tunes_calling_mom_on_reviewer_profile(fake_hermes_env, monkeypatch):
    import _hermes
    import cli

    profile_configs = {
        "default": {},
        "coder": {},
        "reviewer": {"plugins": {"disabled": ["calling-mom"]}},
    }
    enabled_calls: list[tuple[str, str | None]] = []
    cm_setup_calls: list[str] = []

    monkeypatch.setattr(_hermes, "explicit_cli_profile", lambda: None)
    monkeypatch.setattr(_hermes, "current_profile", lambda: "default")
    monkeypatch.setattr(_hermes, "list_profiles", lambda: ["default", "coder", "reviewer"])
    monkeypatch.setattr(_hermes, "load_profile_config", lambda p=None: dict(profile_configs.get(p or "default", {})))
    monkeypatch.setattr(
        _hermes,
        "save_profile_config",
        lambda cfg, profile=None: profile_configs.__setitem__(profile or "default", dict(cfg)),
    )
    monkeypatch.setattr(_hermes, "plugin_installed", lambda slug, profile=None: True)
    monkeypatch.setattr(_hermes, "enable_plugin", lambda slug, profile=None: (enabled_calls.append((slug, profile)), True)[1])
    monkeypatch.setattr(
        _hermes,
        "run_calling_mom_setup",
        lambda profile, *, mom=None, fallback=None, interactive=False: (cm_setup_calls.append(profile), True)[1],
    )

    providers = [{"slug": "anthropic", "name": "Anthropic", "models": ["claude-sonnet-5"]}]
    monkeypatch.setattr(_hermes, "list_providers", lambda cfg=None: providers)
    monkeypatch.setattr(_hermes, "has_menu", lambda: False)
    monkeypatch.setattr(_hermes, "has_checklist", lambda: False)

    # User checks BOTH coder (#2) AND reviewer (#3), sets Mom, then says "y" to tune calling-mom
    answers = iter(["2,3", "1", "1", "2", "", "", "", "", "", "", "y"])
    parser = argparse.ArgumentParser()
    cli.setup_parser(parser)
    args = parser.parse_args(["setup"])
    rc = cli.run_setup(args, ask=lambda _p="": next(answers), say=lambda _m="": None, interactive=True)
    assert rc == 0

    assert cm_setup_calls == ["coder"]
    assert ("calling-mom", "reviewer") not in enabled_calls


def test_cli_setup_offers_to_install_superpowers_on_target_profiles_missing_it(fake_hermes_env, monkeypatch):
    import _hermes
    import cli

    profile_configs = {
        "coder": {
            "calling_mom": {"mom": {"provider": "openrouter", "model": "deepseek/deepseek-v4.1-flash"}},
        },
    }
    installed_by_profile = {
        "coder": {"calling-mom"},  # superpowers missing on coder
        "reviewer": {"superpowers"},
    }
    install_calls: list[tuple[str, str | None]] = []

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

    def _fake_install(source, *, profile=None):
        install_calls.append((source, profile))
        if "superpowers" in source:
            installed_by_profile.setdefault(profile or "default", set()).add("superpowers")
        return True

    monkeypatch.setattr(_hermes, "install_plugin", _fake_install)
    providers = [{"slug": "anthropic", "name": "Anthropic", "models": ["claude-sonnet-5"]}]
    monkeypatch.setattr(_hermes, "list_providers", lambda cfg=None: providers)
    monkeypatch.setattr(_hermes, "has_menu", lambda: False)

    # Mom: 1/1, Alt Mom: 2 (none), Optional x6, Install superpowers on coder? "y"
    answers = iter(["1", "1", "2", "", "", "", "", "", "", "y"])
    parser = argparse.ArgumentParser()
    cli.setup_parser(parser)
    args = parser.parse_args(["setup"])
    rc = cli.run_setup(args, ask=lambda _p="": next(answers), say=lambda _m="": None, interactive=True)
    assert rc == 0
    assert install_calls == [("https://github.com/VIBECODERSTEAM/hermes-superpowers", "coder")]


def test_cli_setup_warns_and_skips_mnemosyne_auto_install_on_reviewer(fake_hermes_env, monkeypatch):
    import _hermes
    import cli

    fake_hermes_env.profiles.discard("reviewer")
    profile_configs = {
        "coder": {
            "calling_mom": {"mom": {"provider": "openrouter", "model": "deepseek/deepseek-v4.1-flash"}},
        },
    }
    installed_by_profile: dict[str, set[str]] = {
        "coder": {"superpowers", "calling-mom", "mnemosyne"},
    }
    install_calls: list[tuple[str, str | None]] = []
    spoken: list[str] = []

    monkeypatch.setattr(_hermes, "explicit_cli_profile", lambda: "coder")
    monkeypatch.setattr(_hermes, "current_profile", lambda: "coder")
    monkeypatch.setattr(_hermes, "list_profiles", lambda: list(profile_configs.keys()))
    monkeypatch.setattr(_hermes, "load_profile_config", lambda p=None: dict(profile_configs.get(p or "coder", {})))
    monkeypatch.setattr(
        _hermes,
        "save_profile_config",
        lambda cfg, profile=None: profile_configs.__setitem__(profile or "coder", dict(cfg)),
    )

    def _fake_create(name, *, no_alias=True, seed_model=False):
        fake_hermes_env.profiles.add(name)
        profile_configs[name] = {}
        installed_by_profile[name] = set()
        return fake_hermes_env.tmp_path / name

    def _fake_install(source, *, profile=None):
        install_calls.append((source, profile))
        if "superpowers" in source:
            installed_by_profile.setdefault(profile or "default", set()).add("superpowers")
        return True

    monkeypatch.setattr(_hermes, "create_profile", _fake_create)
    monkeypatch.setattr(_hermes, "install_plugin", _fake_install)
    monkeypatch.setattr(
        _hermes,
        "plugin_installed",
        lambda slug, profile=None: slug in installed_by_profile.get(profile or "coder", set()),
    )
    providers = [{"slug": "anthropic", "name": "Anthropic", "models": ["claude-sonnet-5"]}]
    monkeypatch.setattr(_hermes, "list_providers", lambda cfg=None: providers)
    monkeypatch.setattr(_hermes, "has_menu", lambda: False)

    # Mom: 1/1, Alt Mom: 2, Optional x6, Create reviewer? y, Reviewer model: 1/1 (NO mnemosyne install prompt)
    answers = iter(["1", "1", "2", "", "", "", "", "", "", "y", "1", "1"])
    parser = argparse.ArgumentParser()
    cli.setup_parser(parser)
    args = parser.parse_args(["setup"])
    rc = cli.run_setup(args, ask=lambda _p="": next(answers), say=spoken.append, interactive=True)
    assert rc == 0
    assert install_calls == [("https://github.com/VIBECODERSTEAM/hermes-superpowers", "reviewer")]
    output = "\n".join(spoken)
    assert "[WARN]" in output and "mnemosyne" in output and "skipping" in output.lower()


def test_cli_setup_warns_and_skips_gracefully_when_plugin_install_fails(fake_hermes_env, monkeypatch):
    import _hermes
    import cli

    profile_configs = {
        "coder": {},
        "reviewer": {"model": {"provider": "openai-codex", "default": "gpt-6.2-sol"}},
    }
    installed_by_profile: dict[str, set[str]] = {
        "coder": set(),
        "reviewer": set(),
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
    # Simulate failed/blocked auto-install for every plugin
    monkeypatch.setattr(_hermes, "install_plugin", lambda source, profile=None: False)
    providers = [{"slug": "anthropic", "name": "Anthropic", "models": ["claude-sonnet-5"]}]
    monkeypatch.setattr(_hermes, "list_providers", lambda cfg=None: providers)
    monkeypatch.setattr(_hermes, "has_menu", lambda: False)

    # Mom: 1/1, Alt Mom: 2, Optional x6, Install superpowers on coder? y, Install superpowers on reviewer? y, Install calling-mom? y
    answers = iter(["1", "1", "2", "", "", "", "", "", "", "y", "y", "y"])
    parser = argparse.ArgumentParser()
    cli.setup_parser(parser)
    args = parser.parse_args(["setup"])
    rc = cli.run_setup(args, ask=lambda _p="": next(answers), say=spoken.append, interactive=True)
    assert rc == 0
    output = "\n".join(spoken)
    assert output.count("[WARN]") >= 3
    assert "skipping" in output.lower()


def test_cli_setup_repairs_existing_reviewer_profile_missing_superpowers(fake_hermes_env, monkeypatch):
    import _hermes
    import cli

    profile_configs = {
        "coder": {
            "calling_mom": {"mom": {"provider": "openrouter", "model": "deepseek/deepseek-v4.1-flash"}},
        },
        "reviewer": {"model": {"provider": "openai-codex", "default": "gpt-6.2-sol"}},
    }
    installed_by_profile = {
        "coder": {"superpowers", "calling-mom"},
        "reviewer": set(),  # exists, but superpowers not installed yet
    }
    install_calls: list[tuple[str, str | None]] = []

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

    def _fake_install(source, *, profile=None):
        install_calls.append((source, profile))
        if "superpowers" in source:
            installed_by_profile.setdefault(profile or "default", set()).add("superpowers")
        return True

    monkeypatch.setattr(_hermes, "install_plugin", _fake_install)
    providers = [{"slug": "anthropic", "name": "Anthropic", "models": ["claude-sonnet-5"]}]
    monkeypatch.setattr(_hermes, "list_providers", lambda cfg=None: providers)
    monkeypatch.setattr(_hermes, "has_menu", lambda: False)

    # Mom: 1/1, Alt Mom: 2, Optional x6, Install superpowers on existing reviewer? y
    answers = iter(["1", "1", "2", "", "", "", "", "", "", "y"])
    parser = argparse.ArgumentParser()
    cli.setup_parser(parser)
    args = parser.parse_args(["setup"])
    rc = cli.run_setup(args, ask=lambda _p="": next(answers), say=lambda _m="": None, interactive=True)
    assert rc == 0
    assert install_calls == [("https://github.com/VIBECODERSTEAM/hermes-superpowers", "reviewer")]


def test_register_loads_cleanly_under_hermes_plugins_namespace_even_when_core_tools_exists(
    mock_ctx, monkeypatch
):
    import sys
    import types

    # Mirror real Hermes runtime: top-level `tools`, `config`, `cli` exist in sys.modules
    # and the plugin is loaded as package `hermes_plugins.superpowers`.
    for name in ("tools", "config", "cli", "state", "bootstrap", "escalation"):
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
    }
    assert "using-superpowers" in mock_ctx._skills
