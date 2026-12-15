import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_no_other_module_imports_hermes_internals():
    forbidden = ("hermes_cli", "agent", "hermes_constants", "gateway")
    violations: list[str] = []
    for py_file in sorted(ROOT.glob("*.py")):
        if py_file.name == "_hermes.py":
            continue
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.split(".")[0] in forbidden:
                        violations.append(f"{py_file.name}: import {alias.name}")
            elif isinstance(node, ast.ImportFrom) and node.module:
                if node.module.split(".")[0] in forbidden:
                    violations.append(f"{py_file.name}: from {node.module} import ...")
    assert violations == [], f"Private Hermes imports outside _hermes.py: {violations}"


def test_config_merges_and_validates_configurable_timeout():
    import config

    default_cfg = config.load_superpowers_config({})
    assert default_cfg["mom_advice_timeout_s"] == 120.0
    assert default_cfg["mom_advice_max_output_tokens"] == 4000
    assert default_cfg["worker_review_failures_before_mom"] == 2
    assert default_cfg["mom_failures_after_advice_before_human"] == 2

    custom = config.load_superpowers_config(
        {
            "superpowers": {
                "mom_advice_timeout_s": 25.0,
                "worker_review_failures_before_mom": 3,
                "mom_advice_on_first_review_failure": False,
            }
        }
    )
    assert custom["mom_advice_timeout_s"] == 25.0
    assert custom["worker_review_failures_before_mom"] == 3
    assert custom["mom_advice_on_first_review_failure"] is False

    invalid = config.load_superpowers_config(
        {
            "superpowers": {
                "mom_advice_timeout_s": -5,
                "mom_advice_max_output_tokens": 10,
                "worker_review_failures_before_mom": True,
                "mom_failures_after_advice_before_human": "bad",
            }
        }
    )
    assert invalid["mom_advice_timeout_s"] == 120.0
    assert invalid["mom_advice_max_output_tokens"] == 4000
    assert invalid["worker_review_failures_before_mom"] == 2
    assert invalid["mom_failures_after_advice_before_human"] == 2


def test_effective_hook_timeout_clamps_to_hook_budget():
    import _hermes

    raw_cfg = {"plugins": {"hook_callback_timeout": 30.0}}
    assert _hermes.effective_hook_timeout(20.0, in_hook=True, raw_config=raw_cfg) == 10.5
    assert _hermes.effective_hook_timeout(20.0, in_hook=False, raw_config=raw_cfg) == 20.0
    assert _hermes.effective_hook_timeout(6.0, in_hook=True, raw_config=raw_cfg) == 6.0


def test_read_calling_mom_routes_prefers_mom_block_over_legacy_top_level():
    import config

    routes = config.read_calling_mom_routes(
        {
            "calling_mom": {
                "provider": "legacy-prov",
                "model": "legacy-model",
                "mom": {"provider": "openrouter", "model": "deepseek/v4-flash"},
                "review": {"marker": "[review]", "reviewer": "sec-reviewer"},
                "advisor": {"enabled": True, "boards": ["coding"]},
            }
        }
    )
    assert routes["mom_provider"] == "openrouter"
    assert routes["mom_model"] == "deepseek/v4-flash"
    assert routes["reviewer_profile"] == "sec-reviewer"
    assert routes["review_marker"] == "[review]"
    assert routes["human_marker"] == "[human]"
    assert routes["local_only_marker"] == "[local-only]"
    assert routes["advisor_enabled"] is True
    assert routes["advisor_boards"] == ["coding"]

    legacy = config.read_calling_mom_routes(
        {"calling_mom": {"provider": "openrouter", "model": "legacy/model"}}
    )
    assert legacy["mom_provider"] == "openrouter"
    assert legacy["mom_model"] == "legacy/model"


def test_superpowers_mom_override_and_fallback_take_precedence_and_fall_back_to_calling_mom():
    import config

    # Superpowers explicit mom + mom_fallback win over calling_mom when configured
    raw = {
        "calling_mom": {
            "mom": {"provider": "openrouter", "model": "deepseek/v4-flash"},
            "mom_fallback": {"provider": "openai", "model": "gpt-4.1-mini"},
        },
        "superpowers": {
            "mom": {"provider": "anthropic", "model": "claude-sonnet-5"},
            "mom_fallback": {"provider": "openrouter", "model": "qwen/qwen3-coder"},
        },
    }
    routes = config.resolve_effective_mom_routes(raw)
    assert routes["mom_provider"] == "anthropic"
    assert routes["mom_model"] == "claude-sonnet-5"
    assert routes["mom_fallback_provider"] == "openrouter"
    assert routes["mom_fallback_model"] == "qwen/qwen3-coder"

    # When superpowers.mom is unset, inherits calling_mom.mom & calling_mom.mom_fallback
    raw2 = {
        "calling_mom": {
            "mom": {"provider": "openrouter", "model": "deepseek/v4-flash"},
            "mom_fallback": {"provider": "openai", "model": "gpt-4.1-mini"},
        },
        "superpowers": {},
    }
    routes2 = config.resolve_effective_mom_routes(raw2)
    assert routes2["mom_provider"] == "openrouter"
    assert routes2["mom_model"] == "deepseek/v4-flash"
    assert routes2["mom_fallback_provider"] == "openai"
    assert routes2["mom_fallback_model"] == "gpt-4.1-mini"


def test_redact_text_scrubs_url_credentials_even_without_hermes_redact():
    import _hermes

    raw = "Connect to https://alice:supersecret@db.example.com/app and Bearer sk-abc1234567890xyz"
    cleaned = _hermes.redact_text(raw)
    assert "supersecret" not in cleaned
    assert "https://alice:***@db.example.com/app" in cleaned


def test_list_providers_requests_uncapped_picker_catalog(monkeypatch):
    import sys
    import types
    import _hermes

    captured: dict = {}

    def _fake_picker(**kwargs):
        captured.update(kwargs)
        return [{"slug": "openai-codex", "name": "OpenAI Codex", "models": ["gpt-6.2-sol", "gpt-6-sol"]}]

    fake_pkg = types.ModuleType("hermes_cli")
    fake_pkg.__path__ = []
    fake_msp = types.ModuleType("hermes_cli.model_switch_providers")
    fake_msp.list_picker_providers = _fake_picker
    monkeypatch.setitem(sys.modules, "hermes_cli", fake_pkg)
    monkeypatch.setitem(sys.modules, "hermes_cli.model_switch_providers", fake_msp)

    rows = _hermes.list_providers({"model": {"provider": "openai-codex", "default": "gpt-6.2-sol"}})
    assert captured["max_models"] is None
    assert captured["current_provider"] == "openai-codex"
    assert captured["current_model"] == "gpt-6.2-sol"
    assert rows[0]["models"] == ["gpt-6.2-sol", "gpt-6-sol"]


def test_list_providers_refreshes_codex_oauth_and_loads_live_models_when_codex_detected(monkeypatch):
    import sys
    import types
    import _hermes

    calls: list[tuple] = []

    def _fake_picker(**kwargs):
        return [
            {"slug": "openai-codex", "name": "OpenAI Codex", "models": ["gpt-6-sol", "gpt-6-luna"]},
            {"slug": "anthropic", "name": "Anthropic", "models": ["claude-sonnet-5"]},
        ]

    def _fake_resolve_codex(*, refresh_if_expiring=True, read_only=False, **_kw):
        calls.append(("resolve_codex", refresh_if_expiring, read_only))
        return {"api_key": "fresh-codex-jwt", "base_url": "https://chatgpt.com/backend-api/codex"}

    def _fake_get_codex_ids(*, access_token=None, base_url=None):
        calls.append(("get_codex_model_ids", access_token, base_url))
        return ["gpt-6.2-sol", "gpt-6.2-sol-900k", "gpt-6-sol"]

    fake_pkg = types.ModuleType("hermes_cli")
    fake_pkg.__path__ = []
    fake_msp = types.ModuleType("hermes_cli.model_switch_providers")
    fake_msp.list_picker_providers = _fake_picker
    fake_auth = types.ModuleType("hermes_cli.auth")
    fake_auth.resolve_codex_runtime_credentials = _fake_resolve_codex
    fake_codex = types.ModuleType("hermes_cli.codex_models")
    fake_codex.get_codex_model_ids = _fake_get_codex_ids

    monkeypatch.setitem(sys.modules, "hermes_cli", fake_pkg)
    monkeypatch.setitem(sys.modules, "hermes_cli.model_switch_providers", fake_msp)
    monkeypatch.setitem(sys.modules, "hermes_cli.auth", fake_auth)
    monkeypatch.setitem(sys.modules, "hermes_cli.codex_models", fake_codex)

    rows = _hermes.list_providers({"model": {"provider": "openai-codex"}})
    assert ("resolve_codex", True, False) in calls
    assert ("get_codex_model_ids", "fresh-codex-jwt", "https://chatgpt.com/backend-api/codex") in calls
    codex_row = next(r for r in rows if r["slug"] == "openai-codex")
    assert codex_row["models"] == ["gpt-6.2-sol", "gpt-6.2-sol-900k", "gpt-6-sol"]


def test_plugin_installed_checks_target_profile_dir_without_default_fallback(tmp_path, monkeypatch):
    import sys
    import types
    import _hermes

    default_dir = tmp_path / "default"
    reviewer_dir = tmp_path / "profiles" / "reviewer"
    (default_dir / "plugins" / "superpowers").mkdir(parents=True)
    (default_dir / "plugins" / "superpowers" / "plugin.yaml").write_text("name: superpowers\n", encoding="utf-8")
    (reviewer_dir / "plugins").mkdir(parents=True)

    fake_pkg = types.ModuleType("hermes_cli")
    fake_pkg.__path__ = []
    fake_prof = types.ModuleType("hermes_cli.profiles")
    fake_prof.get_profile_dir = lambda name: default_dir if name == "default" else reviewer_dir
    fake_const = types.ModuleType("hermes_constants")
    fake_const.get_default_hermes_root = lambda: default_dir
    monkeypatch.setitem(sys.modules, "hermes_cli", fake_pkg)
    monkeypatch.setitem(sys.modules, "hermes_cli.profiles", fake_prof)
    monkeypatch.setitem(sys.modules, "hermes_constants", fake_const)

    assert _hermes.plugin_installed("superpowers", profile="default") is True
    assert _hermes.plugin_installed("superpowers", profile="reviewer") is False
