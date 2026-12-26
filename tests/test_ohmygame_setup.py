"""Tests for OhMyGame setup wizard stages, config schema, gateway/provider setup, shell probe, status, and doctor."""

from __future__ import annotations

import argparse
import getpass
import json
import subprocess
from pathlib import Path

import pytest


# ---------------------------------------------------------------------------
# 1. Config schema defaults, validation, and secret stripping
# ---------------------------------------------------------------------------


def test_ohmygame_config_defaults_and_validation():
    import config

    cfg = config.load_superpowers_config({})
    omg = cfg["ohmygame"]
    assert omg["enabled"] is False
    assert omg["cli_path"] == ""
    assert omg["shell_path"] == ""
    assert omg["lan_address"] == ""
    assert omg["browser_port"] == 0
    assert omg["default_classification"] == "ask"
    assert omg["providers"] == {}
    assert omg["defaults"] == {
        "language": {"provider": "", "model": ""},
        "image": {"provider": "", "model": ""},
        "video": {"provider": "", "model": ""},
        "3d": {"provider": "", "model": ""},
        "audio": {"provider": "", "model": ""},
    }
    assert omg["plugins"] == []
    assert omg["plugin_programs"] == {}

    # Valid overrides + secret stripping inside provider entries
    custom = config.load_superpowers_config({
        "superpowers": {
            "ohmygame": {
                "enabled": True,
                "cli_path": "/usr/local/bin/omg",
                "shell_path": "/bin/bash",
                "lan_address": "hermes-lan.local",
                "browser_port": 4321,
                "default_classification": "designed",
                "providers": {
                    "google-gemini": {
                        "enabled": True,
                        "kind": "provider",
                        "capabilities": ["language", "image"],
                        "enabled_models": ["gemini-nano-banana-2.1"],
                        "base_url": "",
                        "api_key_env": "GEMINI_API_KEY",
                        "api_key": "SHOULD-BE-STRIPPED",
                    },
                    "openrouter": {
                        "enabled": True,
                        "kind": "gateway",
                        "capabilities": ["language", "image", "video"],
                        "enabled_models": ["openai/gpt-image-1"],
                    },
                },
                "defaults": {
                    "image": {"provider": "google-gemini", "model": "gemini-nano-banana-2.1"},
                },
                "plugins": ["godot", "blender"],
                "plugin_programs": {"godot": "/usr/bin/godot4"},
            }
        }
    })
    omg_c = custom["ohmygame"]
    assert omg_c["enabled"] is True
    assert omg_c["browser_port"] == 4321
    assert omg_c["default_classification"] == "designed"
    assert "api_key" not in omg_c["providers"]["google-gemini"]
    assert omg_c["providers"]["google-gemini"]["api_key_env"] == "GEMINI_API_KEY"
    assert omg_c["providers"]["openrouter"]["kind"] == "gateway"
    assert omg_c["defaults"]["image"] == {"provider": "google-gemini", "model": "gemini-nano-banana-2.1"}
    assert omg_c["defaults"]["language"] == {"provider": "", "model": ""}
    assert omg_c["plugins"] == ["godot", "blender"]
    assert omg_c["plugin_programs"] == {"godot": "/usr/bin/godot4"}

    # Invalid port and classification clamp safely to defaults
    bad = config.load_superpowers_config({
        "superpowers": {
            "ohmygame": {
                "enabled": "yes",
                "browser_port": 999999,
                "default_classification": "bogus",
                "providers": {"bad": {"kind": "alien", "enabled": True}},
            }
        }
    })
    assert bad["ohmygame"]["enabled"] is True
    assert bad["ohmygame"]["browser_port"] == 0
    assert bad["ohmygame"]["default_classification"] == "ask"
    assert bad["ohmygame"]["providers"]["bad"]["kind"] == "provider"


# ---------------------------------------------------------------------------
# 2. ohmygame_env probes, gateways catalog, secret-safe key forwarding
# ---------------------------------------------------------------------------


def test_known_gateways_include_all_five_ohmygame_gateways():
    import ohmygame_env

    slugs = {g["id"] for g in ohmygame_env.KNOWN_GATEWAYS}
    assert {
        "openrouter",
        "opencode-zen",
        "opencode-go",
        "vercel-ai-gateway",
        "cloudflare-ai-gateway",
    } <= slugs


def test_find_omg_binary_and_shell_path(tmp_path, monkeypatch):
    import ohmygame_env

    fake_omg = tmp_path / "omg"
    fake_omg.write_text("#!/bin/sh\n", encoding="utf-8")
    fake_bash = tmp_path / "bash.exe"
    fake_bash.write_text("", encoding="utf-8")
    monkeypatch.setenv("PI_CODING_AGENT_DIR", str(tmp_path / ".pi" / "agent"))
    monkeypatch.setenv("OMG_HOME", str(tmp_path / ".ohmygame"))

    assert ohmygame_env.find_omg_binary(str(fake_omg)) == str(fake_omg)
    assert ohmygame_env.find_shell_path(str(fake_bash)) == str(fake_bash)

    monkeypatch.setattr(ohmygame_env.shutil, "which", lambda name: str(fake_omg) if name == "omg" else None)
    assert ohmygame_env.find_omg_binary("") == str(fake_omg)

    monkeypatch.setattr(ohmygame_env.shutil, "which", lambda _name: None)
    assert ohmygame_env.find_omg_binary(str(tmp_path / "missing-omg")) is None


def test_run_omg_json_sets_headless_env_handles_errors_and_redacts_secrets(monkeypatch):
    import ohmygame_env

    captured: dict = {}

    def _ok_run(argv, **kwargs):
        captured["argv"] = argv
        captured["env"] = kwargs.get("env")
        return subprocess.CompletedProcess(
            argv,
            0,
            stdout=json.dumps({"ok": True, "provider": "deepseek", "api_key": "sk-secret-123"}),
            stderr="",
        )

    monkeypatch.setattr(ohmygame_env.subprocess, "run", _ok_run)
    res = ohmygame_env.run_omg_json("/bin/omg", ["provider", "list"])
    assert res["ok"] is True
    assert captured["argv"] == ["/bin/omg", "provider", "list", "--json"]
    assert captured["env"]["OMG_NO_BROWSER"] == "1"
    assert "api_key" not in res["data"]

    # Timeout
    def _timeout_run(argv, **kwargs):
        raise subprocess.TimeoutExpired(argv, timeout=5)

    monkeypatch.setattr(ohmygame_env.subprocess, "run", _timeout_run)
    tres = ohmygame_env.run_omg_json("/bin/omg", ["status"], timeout_s=5)
    assert tres["ok"] is False
    assert "timed out" in tres["error"].lower()

    # Malformed JSON
    monkeypatch.setattr(
        ohmygame_env.subprocess,
        "run",
        lambda argv, **kwargs: subprocess.CompletedProcess(argv, 0, stdout="not-json", stderr=""),
    )
    jres = ohmygame_env.run_omg_json("/bin/omg", ["status"])
    assert jres["ok"] is False
    assert "json" in jres["error"].lower()


def test_set_provider_key_uses_shell_false_and_never_leaks_key(monkeypatch):
    import ohmygame_env

    calls: list[tuple[list[str], bool]] = []

    def _ok_run(argv, **kwargs):
        calls.append((list(argv), bool(kwargs.get("shell", False))))
        return subprocess.CompletedProcess(argv, 0, stdout="saved", stderr="")

    monkeypatch.setattr(ohmygame_env.subprocess, "run", _ok_run)
    ok = ohmygame_env.set_provider_key("/bin/omg", "deepseek", "sk-TOP-SECRET-KEY")
    assert ok["ok"] is True
    assert calls == [(["/bin/omg", "provider", "key", "deepseek", "sk-TOP-SECRET-KEY"], False)]
    assert "sk-TOP-SECRET-KEY" not in json.dumps(ok)

    # Failure stderr containing the secret must be redacted
    def _fail_run(argv, **kwargs):
        return subprocess.CompletedProcess(argv, 1, stdout="", stderr="rejected sk-TOP-SECRET-KEY")

    monkeypatch.setattr(ohmygame_env.subprocess, "run", _fail_run)
    bad = ohmygame_env.set_provider_key("/bin/omg", "deepseek", "sk-TOP-SECRET-KEY")
    assert bad["ok"] is False
    assert "sk-TOP-SECRET-KEY" not in json.dumps(bad)


def test_probe_and_doctor_lines_cover_disabled_healthy_missing_cli_and_warnings(tmp_path, monkeypatch):
    import ohmygame_env

    # 1. Disabled -> info only, ok=True
    dis_lines, dis_ok = ohmygame_env.format_doctor_report({"enabled": False}, probe=None)
    assert dis_ok is True
    assert any("disabled" in line.lower() for line in dis_lines)

    # 2. Enabled + omg missing -> FAIL (ok=False) + docs URL (no curl|sh)
    missing_probe = ohmygame_env.probe_ohmygame_environment(
        {"enabled": True, "cli_path": str(tmp_path / "no-omg"), "shell_path": str(tmp_path / "no-bash")}
    )
    miss_lines, miss_ok = ohmygame_env.format_doctor_report(
        {"enabled": True, "cli_path": str(tmp_path / "no-omg")},
        probe=missing_probe,
    )
    assert miss_ok is False
    joined_miss = "\n".join(miss_lines)
    assert "[FAIL]" in joined_miss
    assert "https://www.ohmygame.ai/docs" in joined_miss
    assert "curl " not in joined_miss.lower()

    # 3. Healthy full probe
    fake_godot = tmp_path / "godot4"
    fake_godot.write_text("#!/bin/sh\n", encoding="utf-8")
    fake_bash = tmp_path / "bash.exe"
    fake_bash.write_text("", encoding="utf-8")
    omg_cfg = {
        "enabled": True,
        "cli_path": "/usr/local/bin/omg",
        "shell_path": str(fake_bash),
        "lan_address": "hermes-lan.local",
        "browser_port": 4321,
        "default_classification": "designed",
        "providers": {
            "google-gemini": {
                "enabled": True,
                "kind": "provider",
                "capabilities": ["language", "image"],
                "enabled_models": ["gemini-nano-banana-2.1"],
            },
            "openrouter": {
                "enabled": True,
                "kind": "gateway",
                "capabilities": ["language", "image", "video"],
                "enabled_models": ["openai/gpt-image-1"],
            },
        },
        "defaults": {
            "language": {"provider": "", "model": ""},
            "image": {"provider": "google-gemini", "model": "gemini-nano-banana-2.1"},
            "video": {"provider": "", "model": ""},
            "3d": {"provider": "", "model": ""},
            "audio": {"provider": "", "model": ""},
        },
        "plugins": ["godot"],
        "plugin_programs": {"godot": str(fake_godot)},
    }
    healthy_probe = {
        "cli_found": True,
        "cli_path": "/usr/local/bin/omg",
        "cli_version": "0.5.0",
        "shell_found": True,
        "shell_path": str(fake_bash),
        "engine_running": True,
        "engine_port": 4321,
        "devices": [{"name": "win10-desktop"}],
        "providers": [
            {"id": "google-gemini", "configured": True, "enabled": True},
            {"id": "openrouter", "configured": True, "enabled": True},
        ],
        "models": {
            "image": [{"provider": "google-gemini", "model": "gemini-nano-banana-2.1"}],
            "video": [],
            "3d": [],
            "audio": [],
        },
        "plugins": [{"name": "godot", "enabled": True}],
        "account": {"signed_in": False},
    }
    h_lines, h_ok = ohmygame_env.format_doctor_report(omg_cfg, probe=healthy_probe)
    assert h_ok is True
    joined_h = "\n".join(h_lines)
    assert "[FAIL]" not in joined_h
    assert "pick in chat" in joined_h.lower()
    assert "gemini-nano-banana-2.1" in joined_h
    assert "godot" in joined_h
    assert "hermes-lan.local:4321" in joined_h
    assert "openrouter" in joined_h

    # 4. Missing shell, 0 devices, unconfigured provider, missing image default, missing plugin -> WARN (still ok=True)
    warn_cfg = dict(omg_cfg)
    warn_cfg["defaults"] = {
        "language": {"provider": "", "model": ""},
        "image": {"provider": "", "model": ""},
        "video": {"provider": "", "model": ""},
        "3d": {"provider": "", "model": ""},
        "audio": {"provider": "", "model": ""},
    }
    warn_probe = dict(healthy_probe)
    warn_probe["shell_found"] = False
    warn_probe["shell_path"] = None
    warn_probe["devices"] = []
    warn_probe["providers"] = [{"id": "google-gemini", "configured": False, "enabled": True}]
    warn_probe["plugins"] = []
    w_lines, w_ok = ohmygame_env.format_doctor_report(warn_cfg, probe=warn_probe)
    assert w_ok is True
    joined_w = "\n".join(w_lines)
    assert "git bash" in joined_w.lower()
    assert "omg device pair" in joined_w
    assert "omg provider key google-gemini" in joined_w
    assert "omg plugin add godot" in joined_w


# ---------------------------------------------------------------------------
# 3. Interactive run_setup wizard with Option A masked key + gateway + shell
# ---------------------------------------------------------------------------


def test_cli_setup_interactive_ohmygame_with_masked_key_gateway_and_defaults(
    fake_hermes_env, monkeypatch, tmp_path
):
    import _hermes
    import cli
    import ohmygame_env

    fake_omg = tmp_path / "omg"
    fake_omg.write_text("#!/bin/sh\n", encoding="utf-8")
    fake_bash = tmp_path / "bash.exe"
    fake_bash.write_text("", encoding="utf-8")
    monkeypatch.setenv("PI_CODING_AGENT_DIR", str(tmp_path / ".pi" / "agent"))
    monkeypatch.setenv("OMG_HOME", str(tmp_path / ".ohmygame"))

    monkeypatch.setattr(_hermes, "explicit_cli_profile", lambda: "hexlords")
    monkeypatch.setattr(_hermes, "current_profile", lambda: "hexlords")
    monkeypatch.setattr(_hermes, "list_profiles", lambda: ["default", "mafiaonline_factory", "hexlords"])
    profile_configs = {
        "default": {},
        "mafiaonline_factory": {},
        "hexlords": {
            "calling_mom": {"mom": {"provider": "openrouter", "model": "deepseek/deepseek-v4.1-flash"}}
        },
    }
    saved: list[str] = []
    monkeypatch.setattr(_hermes, "load_profile_config", lambda p=None: dict(profile_configs[p or "hexlords"]))
    monkeypatch.setattr(
        _hermes,
        "save_profile_config",
        lambda cfg, profile=None: (
            profile_configs.__setitem__(profile or "hexlords", dict(cfg)),
            saved.append(profile or "hexlords"),
        ),
    )
    monkeypatch.setattr(
        _hermes,
        "list_providers",
        lambda cfg=None: [{"slug": "anthropic", "name": "Anthropic", "models": ["claude-sonnet-5"]}],
    )
    monkeypatch.setattr(_hermes, "has_menu", lambda: False)
    monkeypatch.setattr(_hermes, "plugin_installed", lambda slug, profile=None: slug in {"superpowers", "calling-mom"})

    monkeypatch.setattr(
        ohmygame_env,
        "probe_ohmygame_environment",
        lambda omg_cfg: {
            "cli_found": True,
            "cli_path": str(fake_omg),
            "cli_version": "0.5.0",
            "shell_found": True,
            "shell_path": str(fake_bash),
            "engine_running": True,
            "engine_port": 4321,
            "devices": [],
            "providers": [
                {"id": "google-gemini", "name": "Google Gemini", "kind": "provider", "configured": False, "enabled": True, "capabilities": ["language", "image"], "models": ["gemini-nano-banana-2.1", "gemini-2.5-pro"]},
                {"id": "openrouter", "name": "OpenRouter", "kind": "gateway", "configured": False, "enabled": False, "capabilities": ["language", "image", "video"], "models": ["openai/gpt-image-1"]},
            ],
            "models": {
                "image": [{"provider": "google-gemini", "model": "gemini-nano-banana-2.1"}],
                "video": [],
                "3d": [],
                "audio": [],
            },
            "plugins": [],
            "account": {"signed_in": False},
        },
    )

    forwarded_keys: list[tuple[str, str]] = []
    monkeypatch.setattr(
        ohmygame_env,
        "set_provider_key",
        lambda cli_path, prov, key: (forwarded_keys.append((prov, key)) or {"ok": True}),
    )
    secret_iter = iter(["sk-gemini-secret-999", "sk-openrouter-secret-888"])
    monkeypatch.setattr(getpass, "getpass", lambda _prompt="": next(secret_iter))
    monkeypatch.setattr(ohmygame_env, "check_tcp_port", lambda _h, _p: True)
    synced_cfg: list[tuple[str, str]] = []
    monkeypatch.setattr(
        ohmygame_env,
        "set_omg_config_value",
        lambda _bin, k, v: (synced_cfg.append((k, v)) or {"ok": True, "key": k, "value": v}),
    )
    monkeypatch.setattr(
        ohmygame_env,
        "fetch_provider_models",
        lambda _bin, **_kw: {"ok": True, "models": ["gemini-nano-banana-2.1", "gemini-2.5-pro"]},
    )

    # Prompt sequence:
    # Core: mom provider ("1"), mom model ("1"), worker_fails (""), mom_fails (""), offpeak (""), verify_gate ("")
    # Stage 2 opt-in: "y"
    # 2A (both omg & bash auto-detected): write shellPath ("n"), default_classification ("designed")
    # 2B: lan_address ("hermes-lan.local"), pair now ("n")  [no port prompt!]
    # 2C Provider menu: pick "1" (google-gemini) -> auth "1" -> API key -> checkbox "a", ""
    #                   pick "2" (openrouter) -> auth "1" -> API key -> checkbox "a", ""
    #                   pick "0" (Done with providers -> Default Models)
    # 2D Defaults: image ("google-gemini/gemini-nano-banana-2.1"), video (""), 3d (""), audio (""), language ("")
    # 2E Plugins: plugins ("godot")  [auto-detected, no path prompt!]
    answers = iter([
        "1", "1", "", "", "", "",
        "y",
        "n", "designed",
        "hermes-lan.local", "n",
        "1", "1", "sk-gemini-secret-999", "a", "",
        "2", "1", "sk-openrouter-secret-888", "a", "",
        "0",
        "google-gemini/gemini-nano-banana-2.1", "", "", "", "",
        "godot",
    ])
    spoken: list[str] = []
    parser = argparse.ArgumentParser()
    cli.setup_parser(parser)
    args = parser.parse_args(["setup"])
    rc = cli.run_setup(args, ask=lambda _p="": next(answers), say=spoken.append, interactive=True)
    assert rc == 0

    # Profile isolation
    assert saved == ["hexlords"]
    assert "superpowers" not in profile_configs["default"]
    assert "superpowers" not in profile_configs["mafiaonline_factory"]

    # Secrets forwarded via Option A to omg provider key, NEVER written to config.yaml or stdout
    assert forwarded_keys == [
        ("google-gemini", "sk-gemini-secret-999"),
        ("openrouter", "sk-openrouter-secret-888"),
    ]
    raw_saved = json.dumps(profile_configs["hexlords"])
    assert "sk-gemini-secret-999" not in raw_saved
    assert "sk-openrouter-secret-888" not in raw_saved
    assert "sk-gemini-secret-999" not in "\n".join(spoken)
    assert "sk-openrouter-secret-888" not in "\n".join(spoken)

    omg = profile_configs["hexlords"]["superpowers"]["ohmygame"]
    assert omg["enabled"] is True
    assert omg["default_classification"] == "designed"
    assert omg["lan_address"] == "hermes-lan.local"
    assert omg["browser_port"] == 4321
    assert synced_cfg == [("gen.image", "google-gemini/gemini-nano-banana-2.1")]
    assert omg["providers"]["google-gemini"]["enabled"] is True
    assert omg["providers"]["google-gemini"]["enabled_models"] == ["gemini-nano-banana-2.1", "gemini-2.5-pro"]
    assert omg["providers"]["openrouter"]["kind"] == "gateway"
    assert omg["providers"]["openrouter"]["enabled"] is True
    assert omg["defaults"]["image"] == {"provider": "google-gemini", "model": "gemini-nano-banana-2.1"}
    assert omg["defaults"]["language"] == {"provider": "", "model": ""}
    assert omg["plugins"] == ["godot"]
    assert "2 selected, 0 disabled - DONE" in "\n".join(spoken)


# ---------------------------------------------------------------------------
# 4. Non-interactive CLI flags, status, and doctor
# ---------------------------------------------------------------------------


def test_cli_setup_ohmygame_flags_and_status_and_doctor(fake_hermes_env, monkeypatch, capsys, tmp_path):
    import cli
    import ohmygame_env

    fake_bash = tmp_path / "bash.exe"
    fake_bash.write_text("", encoding="utf-8")
    fake_godot = tmp_path / "godot4"
    fake_godot.write_text("", encoding="utf-8")

    parser = argparse.ArgumentParser()
    cli.setup_parser(parser)
    args = parser.parse_args([
        "setup",
        "--ohmygame", "on",
        "--ohmygame-cli-path", "/usr/local/bin/omg",
        "--ohmygame-shell-path", str(fake_bash),
        "--ohmygame-lan-address", "hermes-lan.local",
        "--ohmygame-port", "4321",
        "--ohmygame-default-classification", "designed",
        "--ohmygame-provider", "google-gemini:on:gemini-nano-banana-2.1,gemini-2.5-pro",
        "--ohmygame-provider", "openrouter:on:gateway:openai/gpt-image-1",
        "--ohmygame-language-model", "chat",
        "--ohmygame-image-model", "google-gemini/gemini-nano-banana-2.1",
        "--ohmygame-video-model", "none",
        "--ohmygame-3d-model", "none",
        "--ohmygame-audio-model", "none",
        "--ohmygame-plugins", "godot,blender",
        "--ohmygame-plugin-program", f"godot={fake_godot}",
        "--non-interactive",
    ])
    assert cli.handle_cli(args) == 0

    omg = fake_hermes_env.config["superpowers"]["ohmygame"]
    assert omg["enabled"] is True
    assert omg["lan_address"] == "hermes-lan.local"
    assert omg["browser_port"] == 4321
    assert omg["default_classification"] == "designed"
    assert omg["providers"]["google-gemini"]["enabled"] is True
    assert omg["providers"]["openrouter"]["kind"] == "gateway"
    assert omg["defaults"]["language"] == {"provider": "", "model": ""}
    assert omg["defaults"]["image"] == {"provider": "google-gemini", "model": "gemini-nano-banana-2.1"}
    assert omg["plugins"] == ["godot", "blender"]
    assert omg["plugin_programs"] == {"godot": str(fake_godot)}

    # Disabling preserves sub-settings
    off_args = parser.parse_args(["setup", "--ohmygame", "off", "--non-interactive"])
    assert cli.handle_cli(off_args) == 0
    assert fake_hermes_env.config["superpowers"]["ohmygame"]["enabled"] is False
    assert fake_hermes_env.config["superpowers"]["ohmygame"]["plugins"] == ["godot", "blender"]

    # Re-enable and check status + doctor
    fake_hermes_env.config["superpowers"]["ohmygame"]["enabled"] = True
    monkeypatch.setattr(
        ohmygame_env,
        "probe_ohmygame_environment",
        lambda _cfg: {
            "cli_found": True,
            "cli_path": "/usr/local/bin/omg",
            "cli_version": "0.5.0",
            "shell_found": True,
            "shell_path": str(fake_bash),
            "engine_running": True,
            "engine_port": 4321,
            "devices": [{"name": "desktop"}],
            "providers": [
                {"id": "google-gemini", "configured": True, "enabled": True},
                {"id": "openrouter", "configured": True, "enabled": True},
            ],
            "models": {"image": [{"provider": "google-gemini", "model": "gemini-nano-banana-2.1"}], "video": [], "3d": [], "audio": []},
            "plugins": [{"name": "godot", "enabled": True}, {"name": "blender", "enabled": True}],
            "account": {"signed_in": False},
        },
    )
    assert cli.handle_cli(parser.parse_args(["status"])) == 0
    st_out = capsys.readouterr().out
    assert "OhMyGame stage" in st_out
    assert "enabled" in st_out.lower()
    assert "gemini-nano-banana-2.1" in st_out

    assert cli.handle_cli(parser.parse_args(["doctor"])) == 0
    doc_out = capsys.readouterr().out
    assert "OhMyGame" in doc_out
    assert "godot" in doc_out
    assert "hermes-lan.local:4321" in doc_out
    assert "pick in chat" in doc_out.lower()

    # Missing omg when enabled causes doctor exit code 1
    monkeypatch.setattr(
        ohmygame_env,
        "probe_ohmygame_environment",
        lambda _cfg: {
            "cli_found": False,
            "cli_path": None,
            "cli_version": "",
            "shell_found": False,
            "shell_path": None,
            "engine_running": False,
            "engine_port": 0,
            "devices": [],
            "providers": [],
            "models": {"image": [], "video": [], "3d": [], "audio": []},
            "plugins": [],
            "account": {"signed_in": False},
        },
    )
    assert cli.handle_cli(parser.parse_args(["doctor"])) == 1
    bad_doc_out = capsys.readouterr().out
    assert "[FAIL]" in bad_doc_out
    assert "https://www.ohmygame.ai/docs" in bad_doc_out


# ---------------------------------------------------------------------------
# 5. Ubuntu bash & Pi/OhMyGame shellPath read/write/doctor/setup
# ---------------------------------------------------------------------------


def test_shell_path_read_write_preserves_existing_settings_and_validates(tmp_path, monkeypatch):
    import ohmygame_env

    pi_dir = tmp_path / ".pi" / "agent"
    pi_dir.mkdir(parents=True)
    pi_settings = pi_dir / "settings.json"
    pi_settings.write_text(json.dumps({"theme": "dark", "defaultProvider": "deepseek"}), encoding="utf-8")
    monkeypatch.setenv("PI_CODING_AGENT_DIR", str(pi_dir))
    monkeypatch.setenv("OMG_HOME", str(tmp_path / ".ohmygame"))

    val, src = ohmygame_env.read_shell_path_setting()
    assert val == ""
    assert src == ""

    fake_bash = tmp_path / "bash"
    fake_bash.write_text("#!/bin/sh\n", encoding="utf-8")

    # Non-existent shell path rejected
    bad = ohmygame_env.write_pi_shell_path(str(tmp_path / "no-bash"))
    assert bad["ok"] is False

    # Valid write preserves unrelated keys
    ok = ohmygame_env.write_pi_shell_path(str(fake_bash))
    assert ok["ok"] is True
    assert ok["path"] == str(pi_settings)
    data = json.loads(pi_settings.read_text(encoding="utf-8"))
    assert data["theme"] == "dark"
    assert data["defaultProvider"] == "deepseek"
    assert data["shellPath"] == str(fake_bash)

    val2, src2 = ohmygame_env.read_shell_path_setting()
    assert val2 == str(fake_bash)
    assert src2 == str(pi_settings)


def test_doctor_reports_shell_path_setting_ok_unset_and_broken(tmp_path):
    import ohmygame_env

    fake_bash = tmp_path / "bash"
    fake_bash.write_text("#!/bin/sh\n", encoding="utf-8")
    base_cfg = {
        "enabled": True,
        "cli_path": "/usr/local/bin/omg",
        "shell_path": str(fake_bash),
        "lan_address": "hermes-lan.local",
        "browser_port": 4321,
        "defaults": {"image": {"provider": "google-gemini", "model": "gemini-nano-banana-2.1"}},
    }
    base_probe = {
        "cli_found": True,
        "cli_path": "/usr/local/bin/omg",
        "cli_version": "0.5.0",
        "shell_found": True,
        "shell_path": str(fake_bash),
        "shell_path_setting": "",
        "shell_path_setting_source": "",
        "shell_path_setting_valid": False,
        "engine_running": True,
        "engine_port": 4321,
        "devices": [{"name": "pc"}],
        "providers": [],
        "plugins": [],
        "account": {"signed_in": False},
    }

    # Unset shellPath -> WARN
    lines_unset, ok_unset = ohmygame_env.format_doctor_report(base_cfg, probe=base_probe)
    assert ok_unset is True
    assert any("shellpath" in l.lower() and "[warn]" in l.lower() for l in lines_unset)

    # Set & valid -> OK
    ok_probe = dict(base_probe, shell_path_setting=str(fake_bash), shell_path_setting_source="/home/u/.pi/agent/settings.json", shell_path_setting_valid=True)
    lines_ok, ok_flag = ohmygame_env.format_doctor_report(base_cfg, probe=ok_probe)
    assert ok_flag is True
    assert any("shellpath" in l.lower() and "[ok]" in l.lower() for l in lines_ok)

    # Set but points to missing file -> WARN
    broken_probe = dict(base_probe, shell_path_setting="/nonexistent/bash", shell_path_setting_source="/home/u/.pi/agent/settings.json", shell_path_setting_valid=False)
    lines_bad, ok_bad = ohmygame_env.format_doctor_report(base_cfg, probe=broken_probe)
    assert ok_bad is True
    assert any("missing" in l.lower() and "shellpath" in l.lower() and "[warn]" in l.lower() for l in lines_bad)


def test_cli_setup_writes_shell_path_flag_non_interactively(fake_hermes_env, monkeypatch, tmp_path):
    import cli

    pi_dir = tmp_path / ".pi" / "agent"
    monkeypatch.setenv("PI_CODING_AGENT_DIR", str(pi_dir))
    fake_bash = tmp_path / "bash"
    fake_bash.write_text("#!/bin/sh\n", encoding="utf-8")

    parser = argparse.ArgumentParser()
    cli.setup_parser(parser)
    args = parser.parse_args([
        "setup",
        "--ohmygame", "on",
        "--ohmygame-shell-path", str(fake_bash),
        "--ohmygame-write-shell-path",
        "--non-interactive",
    ])
    assert cli.handle_cli(args) == 0
    settings_file = pi_dir / "settings.json"
    assert settings_file.is_file()
    assert json.loads(settings_file.read_text(encoding="utf-8"))["shellPath"] == str(fake_bash)


def test_bare_setup_has_no_explicit_flags_so_interactive_wizard_runs():
    import cli

    parser = argparse.ArgumentParser()
    cli.setup_parser(parser)
    bare = parser.parse_args(["setup"])
    assert cli._has_explicit_flags(bare) is False

    flagged = parser.parse_args(["setup", "--ohmygame-write-shell-path"])
    assert cli._has_explicit_flags(flagged) is True


def test_interactive_setup_missing_omg_recheck_and_deactivate_menu(
    fake_hermes_env, monkeypatch, tmp_path
):
    import cli
    import ohmygame_env

    monkeypatch.setenv("PI_CODING_AGENT_DIR", str(tmp_path / ".pi" / "agent"))
    monkeypatch.setenv("OMG_HOME", str(tmp_path / ".ohmygame"))
    monkeypatch.setattr(cli.sys, "platform", "linux")

    fake_bash = tmp_path / "bash"
    fake_bash.write_text("#!/bin/sh\n", encoding="utf-8")

    missing_probe = {
        "cli_found": False,
        "cli_path": None,
        "cli_version": "",
        "shell_found": False,
        "shell_path": None,
        "shell_path_setting": "",
        "shell_path_setting_source": "",
        "shell_path_setting_valid": False,
        "engine_running": False,
        "engine_port": 0,
        "devices": [],
        "providers": [],
        "models": {"image": [], "video": [], "3d": [], "audio": []},
        "plugins": [],
        "account": {"signed_in": False},
    }
    found_probe = dict(missing_probe, cli_found=True, cli_path="/usr/local/bin/omg", cli_version="0.5.0")

    # Case 1: User selects "2" -> deactivates OhMyGame and exits immediately
    monkeypatch.setattr(ohmygame_env, "probe_ohmygame_environment", lambda _cfg: missing_probe)
    spoken_exit: list[str] = []
    res_exit = cli._run_ohmygame_setup_interactive(
        {"plugins": ["godot"]},
        ask=lambda _p="": "2",
        say=spoken_exit.append,
    )
    assert res_exit["enabled"] is False
    assert res_exit["plugins"] == ["godot"]
    exit_out = "\n".join(spoken_exit)
    assert "https://www.ohmygame.ai/docs" in exit_out
    assert "Check again" in exit_out
    assert "Deactivate OhMyGame" in exit_out

    # Case 2: User selects "1" (Check again) -> omg is now found, proceeds to bash install + shellPath
    probe_seq = iter([missing_probe, found_probe])
    monkeypatch.setattr(ohmygame_env, "probe_ohmygame_environment", lambda _cfg: next(probe_seq))
    monkeypatch.setattr(ohmygame_env, "find_shell_path", lambda _p="": None)

    installed_calls: list[bool] = []
    monkeypatch.setattr(
        ohmygame_env,
        "install_bash_linux",
        lambda: (installed_calls.append(True) or {"ok": True, "shell_path": str(fake_bash)}),
    )

    monkeypatch.setattr(ohmygame_env, "check_tcp_port", lambda _h, _p: True)
    spoken: list[str] = []
    # 2A: check omg again ("1"), install bash ("y"), write shellPath ("y"), default_classification ("ask")
    # 2B: lan (""), pair now ("n")  [no port prompt!]
    # 2C: done with providers ("0")
    # 2D: image/video/3d/audio/language ("")
    # 2E: plugins ("")
    answers = iter([
        "1", "y", "y", "ask",
        "", "n",
        "0",
        "", "", "", "", "",
        "",
    ])
    res = cli._run_ohmygame_setup_interactive({}, ask=lambda _p="": next(answers), say=spoken.append)
    assert res["enabled"] is True
    assert installed_calls == [True]
    out = "\n".join(spoken)
    assert "https://www.ohmygame.ai/docs" in out
    assert "Detected omg: /usr/local/bin/omg" in out
    assert "Installed bash" in out
    settings_file = tmp_path / ".pi" / "agent" / "settings.json"
    assert json.loads(settings_file.read_text(encoding="utf-8"))["shellPath"] == str(fake_bash)


def test_probe_parses_real_omg_beta_result_data_envelope(tmp_path, monkeypatch):
    import ohmygame_env

    fake_omg = tmp_path / "omg"
    fake_omg.write_text("#!/bin/sh\n", encoding="utf-8")
    fake_bash = tmp_path / "bash"
    fake_bash.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setenv("PI_CODING_AGENT_DIR", str(tmp_path / ".pi" / "agent"))
    monkeypatch.setenv("OMG_HOME", str(tmp_path / ".ohmygame"))

    def _fake_run(_omg_bin, sub_args, **_kwargs):
        if sub_args == ["status"]:
            return {
                "ok": True,
                "data": {
                    "ok": True,
                    "result": {
                        "text": "Engine 0.0.0-beta.6.3",
                        "data": {
                            "engineVersion": "0.0.0-beta.6.3",
                            "pid": 2406612,
                            "platform": "linux",
                            "uptimeMs": 246,
                            "jobsRunning": 0,
                            "home": str(tmp_path / ".ohmygame"),
                        },
                    },
                },
            }
        if sub_args == ["device", "list"]:
            return {"ok": True, "data": {"ok": True, "result": {"data": {"devices": [{"name": "win-pc"}]}}}}
        if sub_args == ["provider", "list"]:
            return {
                "ok": True,
                "data": {
                    "ok": True,
                    "result": {
                        "data": {
                            "providers": [
                                {"id": "deepseek", "name": "DeepSeek", "configured": True, "enabled": True}
                            ]
                        }
                    },
                },
            }
        if sub_args == ["plugin", "list"]:
            return {"ok": True, "data": {"ok": True, "result": {"data": {"plugins": [{"name": "godot", "enabled": True}]}}}}
        if sub_args == ["account", "status"]:
            return {"ok": True, "data": {"ok": True, "result": {"data": {"signedIn": False}}}}
        return {"ok": True, "data": {"ok": True, "result": {"data": {"models": []}}}}

    monkeypatch.setattr(ohmygame_env, "run_omg_json", _fake_run)
    monkeypatch.setattr(ohmygame_env, "_probe_version", lambda _bin: "")

    probe = ohmygame_env.probe_ohmygame_environment(
        {"enabled": True, "cli_path": str(fake_omg), "shell_path": str(fake_bash)}
    )
    assert probe["cli_found"] is True
    assert probe["engine_running"] is True
    assert probe["cli_version"] == "0.0.0-beta.6.3"
    assert probe["omg_home"] == str(tmp_path / ".ohmygame")
    assert len(probe["devices"]) == 1
    assert probe["providers"][0]["id"] == "deepseek"
    assert probe["plugins"][0]["name"] == "godot"


def test_interactive_setup_runs_lan_pairing_auto_detects_port_and_does_not_persist_pair_code(
    fake_hermes_env, monkeypatch, tmp_path
):
    import cli
    import ohmygame_env

    fake_bash = tmp_path / "bash"
    fake_bash.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setenv("PI_CODING_AGENT_DIR", str(tmp_path / ".pi" / "agent"))
    monkeypatch.setenv("OMG_HOME", str(tmp_path / ".ohmygame"))

    monkeypatch.setattr(
        ohmygame_env,
        "probe_ohmygame_environment",
        lambda _cfg: {
            "cli_found": True,
            "cli_path": "/usr/local/bin/omg",
            "cli_version": "0.0.0-beta.6.3",
            "shell_found": True,
            "shell_path": str(fake_bash),
            "shell_path_setting": str(fake_bash),
            "shell_path_setting_source": str(tmp_path / ".pi" / "agent" / "settings.json"),
            "shell_path_setting_valid": True,
            "engine_running": True,
            "engine_port": 0,
            "devices": [],
            "providers": [],
            "models": {"image": [], "video": [], "3d": [], "audio": []},
            "plugins": [],
            "account": {"signed_in": False},
        },
    )
    pair_calls: list[str] = []
    monkeypatch.setattr(
        ohmygame_env,
        "pair_lan_device",
        lambda _bin, lan_address="": (
            pair_calls.append(lan_address)
            or {
                "ok": True,
                "url": "http://hermes-lan.local:4567/pair#SECRET-ONE-TIME-CODE",
                "port": 4567,
                "text": "Open link",
            }
        ),
    )
    monkeypatch.setattr(
        ohmygame_env,
        "list_lan_devices",
        lambda _bin, lan_address="": [{"name": "win10-browser"}],
    )
    port_checks = iter([False, False, False, True])
    monkeypatch.setattr(ohmygame_env, "check_tcp_port", lambda _h, _p: next(port_checks))

    spoken: list[str] = []
    # 2A: default_classification ("designed")  [omg, bash, shellPath already OK]
    # 2B: lan ("hermes-lan.local"), recheck port ("1"), pair now ("y"), press Enter after opening ("")
    # 2C: done with providers ("0")
    # 2D: image/video/3d/audio/language ("")
    # 2E: plugins ("")
    answers = iter([
        "designed",
        "hermes-lan.local", "1", "y", "",
        "0",
        "", "", "", "", "",
        "",
    ])
    res = cli._run_ohmygame_setup_interactive({}, ask=lambda _p="": next(answers), say=spoken.append)
    assert pair_calls == ["hermes-lan.local"]
    assert res["browser_port"] == 4567
    assert "SECRET-ONE-TIME-CODE" not in json.dumps(res)
    out = "\n".join(spoken)
    assert "omg serve --port 35847 --idle-timeout 0" in out
    assert "ufw allow" in out
    assert "http://hermes-lan.local:4567/pair#SECRET-ONE-TIME-CODE" in out
    assert "Paired LAN devices verified: 1" in out


def test_prompt_model_checkboxes_supports_all_none_and_ranges():
    import cli

    models = ["m1", "m2", "m3", "m4", "m5"]
    spoken: list[str] = []
    # Select all -> deselect all -> toggle 1,3-4 -> finish
    ans = iter(["a", "n", "1,3-4", ""])
    res = cli._prompt_model_checkboxes(
        "Test models",
        models,
        [],
        ask=lambda _p="": next(ans),
        say=spoken.append,
    )
    assert res == ["m1", "m3", "m4"]
    joined = "\n".join(spoken)
    assert "[ ]  1) m1" in joined
    assert "[x]  1) m1" in joined


def test_extract_media_models_and_table_picker(monkeypatch):
    import cli
    import ohmygame_env

    # Dict keyed by category inside result.data
    raw = {
        "ok": True,
        "result": {
            "data": {
                "image": [
                    {"provider": "google", "id": "gemini-nano-banana-2.1"},
                    "openai/gpt-image-1",
                ],
                "video": [{"provider": "fal", "id": "kling-v2"}],
            }
        },
    }
    imgs = ohmygame_env.extract_media_models(raw, "image")
    assert imgs == [
        {"provider": "google", "model": "gemini-nano-banana-2.1", "label": "google / gemini-nano-banana-2.1"},
        {"provider": "openai", "model": "gpt-image-1", "label": "openai / gpt-image-1"},
    ]

    # Pick row 1 from numbered table without typing provider/model
    spoken: list[str] = []
    ans = iter(["1"])
    picked = cli._prompt_model_table_picker(
        "Default Image model",
        imgs,
        {"provider": "", "model": ""},
        ask=lambda _p="": next(ans),
        say=spoken.append,
    )
    assert picked == {"provider": "google", "model": "gemini-nano-banana-2.1"}
    out = "\n".join(spoken)
    assert "1) google / gemini-nano-banana-2.1" in out
    assert "2) openai / gpt-image-1" in out


def test_ohmygame_provider_fetch_add_config_and_doctor_port_mismatch(monkeypatch, tmp_path):
    import ohmygame_env

    # 1. format_serve_instructions
    inst = "\n".join(ohmygame_env.format_serve_instructions("hermes-lan.local", 48121, idle_timeout=0))
    assert "ufw allow" in inst
    assert "omg serve --port 48121 --idle-timeout 0" in inst

    # 2. fetch_provider_models unwraps result.data and redacts key on error
    monkeypatch.setattr(
        ohmygame_env,
        "run_omg_json",
        lambda _bin, sub_args, **_kw: {
            "ok": True,
            "data": {"ok": True, "result": {"data": {"models": [{"id": "m-alpha"}, "m-beta"]}}},
        },
    )
    fres = ohmygame_env.fetch_provider_models("/bin/omg", url="https://relay.example/v1", api_key="sk-secret")
    assert fres["ok"] is True
    assert fres["models"] == ["m-alpha", "m-beta"]

    monkeypatch.setattr(
        ohmygame_env,
        "run_omg_json",
        lambda _bin, sub_args, **_kw: {"ok": False, "error": "bad key sk-secret"},
    )
    fbad = ohmygame_env.fetch_provider_models("/bin/omg", url="https://relay.example/v1", api_key="sk-secret")
    assert fbad["ok"] is False
    assert "sk-secret" not in fbad["error"]

    # 3. add_custom_provider uses shell=False and redacts key on error
    calls: list[tuple[list[str], bool]] = []

    def _fake_add(argv, **kwargs):
        calls.append((list(argv), bool(kwargs.get("shell", False))))
        return subprocess.CompletedProcess(argv, 1, stdout="", stderr="denied sk-add-secret")

    monkeypatch.setattr(ohmygame_env.subprocess, "run", _fake_add)
    ares = ohmygame_env.add_custom_provider(
        "/bin/omg",
        name="my-relay",
        url="https://relay.example/v1",
        api="openai-completions",
        auth="api_key",
        models=["m-alpha"],
        api_key="sk-add-secret",
    )
    assert ares["ok"] is False
    assert "sk-add-secret" not in ares["error"]
    assert calls[0][1] is False
    assert calls[0][0][:4] == ["/bin/omg", "provider", "add", "my-relay"]

    # 4. get_omg_config_defaults parses real `omg config list` output
    monkeypatch.setattr(
        ohmygame_env.subprocess,
        "run",
        lambda argv, **kwargs: subprocess.CompletedProcess(
            argv,
            0,
            stdout="gen.image = gemini-nano-banana-2.1\ngen.video = (unset)\ngen.3d = meshy-4\ngen.audio = (unset)\ncloud.url = https://cloud.ohmygame.ai (default)\n",
            stderr="",
        ),
    )
    defs = ohmygame_env.get_omg_config_defaults("/bin/omg")
    assert defs == {"image": "gemini-nano-banana-2.1", "video": "", "3d": "meshy-4", "audio": ""}

    # 5. doctor flags closed port and gen.image mismatch
    fake_bash = tmp_path / "bash"
    fake_bash.write_text("#!/bin/sh\n", encoding="utf-8")
    dlines, dok = ohmygame_env.format_doctor_report(
        {
            "enabled": True,
            "lan_address": "hermes-lan.local",
            "browser_port": 48121,
            "defaults": {"image": {"provider": "openai", "model": "gpt-image-1"}},
        },
        probe={
            "cli_found": True,
            "cli_path": "/bin/omg",
            "cli_version": "0.0.0-beta.6.3",
            "shell_found": True,
            "shell_path": str(fake_bash),
            "shell_path_setting": str(fake_bash),
            "shell_path_setting_source": "/home/u/.pi/agent/settings.json",
            "shell_path_setting_valid": True,
            "engine_running": True,
            "engine_port": 48121,
            "port_open": False,
            "devices": [{"name": "pc"}],
            "providers": [],
            "omg_defaults": {"image": "gemini-nano-banana-2.1", "video": "", "3d": "", "audio": ""},
            "plugins": [],
            "account": {"signed_in": False},
        },
    )
    assert dok is True
    joined = "\n".join(dlines)
    assert "not reachable" in joined
    assert "omg serve --port 48121 --idle-timeout 0" in joined
    assert "mismatch" in joined


def test_provider_matches_model_handles_aliases_and_rejects_unrelated():
    import ohmygame_env

    assert ohmygame_env.provider_matches_model("google", "google", "gemini-nano-banana-2.1") is True
    assert ohmygame_env.provider_matches_model("google", "google-gemini", "gemini-nano-banana-2.1") is True
    assert ohmygame_env.provider_matches_model("google", "gemini", "imagen-3") is True
    assert ohmygame_env.provider_matches_model("google", "", "google/gemini-nano-banana-2.1") is True
    assert ohmygame_env.provider_matches_model("google", "openai", "gpt-image-1") is False
    assert ohmygame_env.provider_matches_model("google", "fal", "flux-pro") is False


def test_stage_2c_shows_language_and_media_models_together_in_provider_checkboxes(
    fake_hermes_env, monkeypatch, tmp_path
):
    import cli
    import ohmygame_env

    fake_bash = tmp_path / "bash"
    fake_bash.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setenv("PI_CODING_AGENT_DIR", str(tmp_path / ".pi" / "agent"))
    monkeypatch.setenv("OMG_HOME", str(tmp_path / ".ohmygame"))
    monkeypatch.setattr(ohmygame_env, "check_tcp_port", lambda _h, _p: True)

    monkeypatch.setattr(
        ohmygame_env,
        "probe_ohmygame_environment",
        lambda _cfg: {
            "cli_found": True,
            "cli_path": "/usr/local/bin/omg",
            "cli_version": "0.0.0-beta.6.3",
            "shell_found": True,
            "shell_path": str(fake_bash),
            "shell_path_setting": str(fake_bash),
            "shell_path_setting_source": str(tmp_path / ".pi" / "agent" / "settings.json"),
            "shell_path_setting_valid": True,
            "engine_running": True,
            "engine_port": 35847,
            "devices": [{"name": "pc"}],
            "providers": [
                {
                    "id": "google",
                    "name": "Google",
                    "kind": "provider",
                    "configured": True,
                    "enabled": True,
                    "capabilities": ["language"],
                    "models": ["gemini-2.5-flash", "gemini-2.5-pro"],
                },
            ],
            "models": {"image": [], "video": [], "3d": [], "audio": []},
            "plugins": [],
            "account": {"signed_in": False},
        },
    )

    def _fake_omg_json(_omg_bin, sub_args, **_kw):
        if sub_args[:2] == ["models", "image"]:
            return {
                "ok": True,
                "data": {
                    "ok": True,
                    "result": {
                        "data": {
                            "models": [
                                {"provider": "google-gemini", "id": "gemini-nano-banana-2.1"},
                                {"provider": "openai", "id": "gpt-image-1"},
                            ]
                        }
                    },
                },
            }
        return {"ok": True, "data": {"ok": True, "result": {"data": {"models": []}}}}

    monkeypatch.setattr(ohmygame_env, "run_omg_json", _fake_omg_json)
    monkeypatch.setattr(ohmygame_env, "set_omg_config_value", lambda _bin, k, v: {"ok": True, "key": k, "value": v})

    spoken: list[str] = []
    # 2A: default_classification ("ask")
    # 2B: lan ("hermes-lan.local"), create new pair link ("n")
    # 2C: pick provider 1 ("google"), keep existing auth ("3"), toggle model 3 (image model), done (""), finish providers ("0")
    # 2D: default image pick 1 (gemini-nano-banana-2.1), video/3d/audio/lang ("")
    # 2E: plugins ("")
    # 2E: plugins ("godot") — must NOT prompt for a manual path override
    answers = iter([
        "ask",
        "hermes-lan.local", "n",
        "1", "3", "3", "", "0",
        "1", "", "", "", "",
        "godot",
    ])
    monkeypatch.setattr(cli.shutil, "which", lambda name: "/usr/bin/godot4" if name == "godot4" else None)
    res = cli._run_ohmygame_setup_interactive({}, ask=lambda _p="": next(answers), say=spoken.append)
    out = "\n".join(spoken)
    assert "[language] gemini-2.5-flash" in out
    assert "[language] gemini-2.5-pro" in out
    assert "[image]" in out and "gemini-nano-banana-2.1" in out
    assert "1 selected, 2 disabled - DONE" in out
    # Stage 2D must show ONLY the enabled image model (not openai/gpt-image-1)
    default_img_section = out.split("Default Image model", 1)[1].split("Default Video model", 1)[0]
    assert "gemini-nano-banana-2.1" in default_img_section
    assert "gpt-image-1" not in default_img_section
    # Stage 2D Default Language model must NOT list the image model
    default_lang_section = out.split("Default Language model", 1)[1].split("Engine / Tool plugins", 1)[0]
    assert "gemini-nano-banana-2.1" not in default_lang_section
    # Stage 2E auto-detected godot4 without prompting for a manual path
    assert "Detected 'godot' binary: /usr/bin/godot4" in out
    assert "Binary path override" not in out
    assert res["plugin_programs"]["godot"] == "/usr/bin/godot4"
    assert res["providers"]["google"]["enabled_models"] == ["gemini-nano-banana-2.1"]
    assert "image" in res["providers"]["google"]["capabilities"]
    assert res["defaults"]["image"] == {"provider": "google-gemini", "model": "gemini-nano-banana-2.1"}


def test_extract_media_models_parses_real_omg_beta_data_media_envelope(monkeypatch):
    import ohmygame_env

    real_payload = {
        "ok": True,
        "result": {
            "text": "image: ...",
            "data": {
                "media": [
                    {
                        "media": "image",
                        "models": [
                            {
                                "name": "antigravity/antigravity-image",
                                "label": "Antigravity Image",
                                "node": {"provider": "antigravity", "id": "antigravity-image"},
                                "default": True,
                            },
                            {
                                "name": "gemini/gemini-nano-banana-2.1",
                                "node": {"provider": "gemini", "id": "gemini-nano-banana-2.1"},
                                "default": False,
                            },
                            {
                                "name": "gemini/gemini-3.1-flash-image",
                                "node": {"provider": "gemini", "id": "gemini-3.1-flash-image"},
                                "default": False,
                            },
                        ],
                        "computer": "antigravity/antigravity-image",
                    },
                    {"media": "video", "models": []},
                    {"media": "3d", "models": []},
                    {"media": "audio", "models": []},
                ],
                "antigravityImage": True,
            },
        },
    }

    calls: list[list[str]] = []

    def _fake_run(_bin, sub_args, **_kw):
        calls.append(list(sub_args))
        return {"ok": True, "data": real_payload}

    monkeypatch.setattr(ohmygame_env, "run_omg_json", _fake_run)
    fetched = ohmygame_env.fetch_all_media_models("/bin/omg", include_hidden=True)
    assert calls == [["models", "--all"]]
    assert fetched["video"] == []
    assert fetched["3d"] == []
    assert fetched["audio"] == []
    assert fetched["image"] == [
        {"provider": "antigravity", "model": "antigravity-image", "label": "Antigravity Image"},
        {"provider": "gemini", "model": "gemini-nano-banana-2.1", "label": "gemini / gemini-nano-banana-2.1"},
        {"provider": "gemini", "model": "gemini-3.1-flash-image", "label": "gemini / gemini-3.1-flash-image"},
    ]
    # Google matches gemini/* image models, not antigravity
    google_hits = [m["model"] for m in fetched["image"] if ohmygame_env.provider_matches_model("google", m["provider"], m["model"])]
    assert google_hits == ["gemini-nano-banana-2.1", "gemini-3.1-flash-image"]


def test_ohmygame_setup_uses_dedicated_pages_and_shared_provider_footer_when_use_menu_true(
    fake_hermes_env, monkeypatch, tmp_path
):
    import _hermes
    import cli
    import ohmygame_env

    fake_bash = tmp_path / "bash"
    fake_bash.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setenv("PI_CODING_AGENT_DIR", str(tmp_path / ".pi" / "agent"))
    monkeypatch.setenv("OMG_HOME", str(tmp_path / ".ohmygame"))
    monkeypatch.setattr(ohmygame_env, "check_tcp_port", lambda _h, _p: True)
    monkeypatch.setattr(ohmygame_env, "set_omg_config_value", lambda _b, k, v: {"ok": True, "key": k, "value": v})
    monkeypatch.setattr(_hermes, "has_menu", lambda: True)
    monkeypatch.setattr(
        ohmygame_env,
        "probe_ohmygame_environment",
        lambda _cfg: {
            "cli_found": True,
            "cli_path": "/usr/local/bin/omg",
            "cli_version": "0.0.0-beta.6.3",
            "shell_found": True,
            "shell_path": str(fake_bash),
            "shell_path_setting": str(fake_bash),
            "shell_path_setting_source": str(tmp_path / ".pi" / "agent" / "settings.json"),
            "shell_path_setting_valid": True,
            "engine_running": True,
            "engine_port": 35847,
            "devices": [{"name": "pc"}],
            "providers": [
                {
                    "id": "google",
                    "name": "Google",
                    "kind": "provider",
                    "configured": True,
                    "enabled": True,
                    "capabilities": ["language"],
                    "models": ["gemini-2.5-flash"],
                },
            ],
            "models": {
                "image": [{"provider": "gemini", "model": "gemini-nano-banana-3", "label": "gemini / gemini-nano-banana-3"}],
                "video": [],
                "3d": [],
                "audio": [],
            },
            "plugins": [],
            "account": {"signed_in": False},
        },
    )
    monkeypatch.setattr(
        ohmygame_env,
        "run_omg_json",
        lambda _bin, _args, **_kw: {"ok": False, "error": "use fallback"},
    )
    monkeypatch.setattr(cli.shutil, "which", lambda _name: None)

    menu_calls: list[tuple[str, str | None]] = []
    checkbox_calls: list[tuple[str, str | None]] = []
    # Menu order:
    # 1) Stage 2A classification -> pick index 1 ("designed")
    # 2) Stage 2B LAN pairing -> pick index 0 ("Keep existing paired devices")
    # 3) Stage 2C providers list -> pick index 0 ("google")
    # 4) Stage 2C google auth -> pick index 2 ("Keep existing auth")
    # 5) Stage 2C providers list -> pick last ("Done with providers")
    # 6) Stage 2D Default Image -> pick index 0 (gemini-nano-banana-3)
    # 7) Stage 2D Default Video -> pick index 0 (None/unset)
    # 8) Stage 2D Default 3D -> pick index 0 (None/unset)
    # 9) Stage 2D Default Audio -> pick index 0 (None/unset)
    # 10) Stage 2D Default Language -> pick index 0 (gemini-2.5-flash or chat)
    # 11) Stage 2E godot binary missing -> pick index 1 ("Skip 'godot' plugin for now")
    menu_returns = iter([1, 0, 0, 2, 2, 0, 0, 0, 0, 0, 1])

    def _fake_menu(title, labels, default=0, search=None, footer=None):
        menu_calls.append((title, footer))
        return next(menu_returns)

    # Checkbox order:
    # 1) Stage 2C google models -> select index 1 (gemini-nano-banana-3)
    # 2) Stage 2E plugins -> select index 0 (godot)
    cb_returns = iter([[1], [0]])

    def _fake_cb(title, labels, selected_indices=(), search=None, footer=None):
        checkbox_calls.append((title, footer))
        return next(cb_returns)

    text_calls: list[tuple[str, str | None]] = []

    def _fake_text(title, default="", footer=None):
        text_calls.append((title, footer))
        return "hermes-lan.local"

    monkeypatch.setattr(_hermes, "menu", _fake_menu)
    monkeypatch.setattr(_hermes, "checkbox_menu", _fake_cb)
    monkeypatch.setattr(_hermes, "text_prompt", _fake_text)

    res = cli._run_ohmygame_setup_interactive({}, ask=lambda _p="": "", say=lambda _s: None, use_menu=True)
    assert res["default_classification"] == "designed"
    assert res["lan_address"] == "hermes-lan.local"
    assert res["providers"]["google"]["enabled_models"] == ["gemini-nano-banana-3"]
    assert res["defaults"]["image"] == {"provider": "gemini", "model": "gemini-nano-banana-3"}
    assert res["plugins"] == ["godot"]

    # Every dedicated page carries a summary footer
    assert all(footer and footer.strip() for _t, footer in menu_calls)
    assert all(footer and footer.strip() for _t, footer in checkbox_calls)
    assert all(footer and footer.strip() for _t, footer in text_calls)

    # Provider list, provider auth, and model selection share the exact same footer
    prov_footer = menu_calls[2][1]
    assert menu_calls[3][1] == prov_footer
    assert checkbox_calls[0][1] == prov_footer
    assert prov_footer == cli._OMG_PROVIDERS_FOOTER


def test_checkbox_menu_space_returns_keep_sentinel_and_supports_multi_select(monkeypatch):
    import sys
    import types
    import _hermes

    keep = object()
    fake_curses_ui = types.ModuleType("hermes_cli.curses_ui")
    fake_curses_ui._KEEP = keep
    fake_curses_ui.NAV_SELECT = "select"
    fake_curses_ui.NAV_TOGGLE = "toggle"
    fake_curses_ui.NAV_CANCEL = "cancel"
    fake_curses_ui.NAV_INTERRUPT = "interrupt"
    fake_curses_ui._draw_title_and_hint = lambda *a, **k: None
    fake_curses_ui._draw_plain_row = lambda *a, **k: None
    fake_curses_ui._draw_radio_item = lambda *a, **k: None
    fake_curses_ui._search_hint = lambda *a, **k: ""
    fake_curses_ui._addnstr = lambda *a, **k: None
    fake_curses_ui.flush_stdin = lambda: None

    captured: dict[str, object] = {}

    def _fake_run_curses_menu(**kwargs):
        on_action = kwargs["on_action"]
        # Toggle index 0 and index 2 with SPACE -> MUST return _KEEP (never exit early!)
        assert on_action("toggle", 0) is keep
        assert on_action("toggle", 2) is keep
        # Confirm with ENTER -> returns [0, 2]
        res = on_action("select", 2)
        captured["res"] = res
        return res

    fake_curses_ui._run_curses_menu = _fake_run_curses_menu
    fake_pkg = types.ModuleType("hermes_cli")
    fake_pkg.curses_ui = fake_curses_ui
    monkeypatch.setitem(sys.modules, "hermes_cli", fake_pkg)
    monkeypatch.setitem(sys.modules, "hermes_cli.curses_ui", fake_curses_ui)

    out = _hermes.checkbox_menu("Models", ["m1", "m2", "m3"], [], footer="summary")
    assert out == [0, 2]
    assert captured["res"] == [0, 2]


def test_stage_2e_waits_for_godot_binary_before_installing_omg_plugin(
    fake_hermes_env, monkeypatch, tmp_path
):
    import _hermes
    import cli
    import ohmygame_env

    fake_bash = tmp_path / "bash"
    fake_bash.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setenv("PI_CODING_AGENT_DIR", str(tmp_path / ".pi" / "agent"))
    monkeypatch.setenv("OMG_HOME", str(tmp_path / ".ohmygame"))
    monkeypatch.setattr(ohmygame_env, "check_tcp_port", lambda _h, _p: True)
    monkeypatch.setattr(_hermes, "has_menu", lambda: True)
    monkeypatch.setattr(
        ohmygame_env,
        "probe_ohmygame_environment",
        lambda _cfg: {
            "cli_found": True,
            "cli_path": "/usr/local/bin/omg",
            "cli_version": "0.0.0-beta.6.3",
            "shell_found": True,
            "shell_path": str(fake_bash),
            "shell_path_setting": str(fake_bash),
            "shell_path_setting_source": str(tmp_path / ".pi" / "agent" / "settings.json"),
            "shell_path_setting_valid": True,
            "engine_running": True,
            "engine_port": 35847,
            "devices": [{"name": "pc"}],
            "providers": [],
            "models": {"image": [], "video": [], "3d": [], "audio": []},
            "plugins": [],
            "account": {"signed_in": False},
        },
    )
    monkeypatch.setattr(ohmygame_env, "run_omg_json", lambda _b, _a, **_kw: {"ok": False})

    # First check: godot missing; after user clicks "Check again": godot4 appears!
    which_calls = {"n": 0}

    def _fake_which(name):
        if name == "godot4":
            which_calls["n"] += 1
            return "/usr/bin/godot4" if which_calls["n"] >= 2 else None
        return None

    monkeypatch.setattr(cli.shutil, "which", _fake_which)

    installed: list[str] = []
    monkeypatch.setattr(
        ohmygame_env,
        "install_plugin",
        lambda _bin, pname: (
            assert_godot_found(which_calls["n"]) or installed.append(pname) or {"ok": True, "plugin": pname}
        ),
    )

    def assert_godot_found(n):
        assert n >= 2, "Must not install OhMyGame plugin before godot binary is detected!"
        return False

    monkeypatch.setattr(_hermes, "text_prompt", lambda _t, default="", footer=None: "hermes-lan.local")
    monkeypatch.setattr(_hermes, "checkbox_menu", lambda _t, _l, sel=(), search=None, footer=None: [0])  # godot
    # Menus: 2A(0), 2B pair(0), 2C done(1), 2D img/vid/3d/aud/lang(0),
    # 2E wait godot -> Check again (0), 2E install omg plugin godot -> Install now (0)
    menu_titles: list[tuple[str, str | None]] = []
    menu_returns = iter([0, 0, 1, 0, 0, 0, 0, 0, 0, 0])

    def _fake_menu(title, labels, default=0, search=None, footer=None):
        menu_titles.append((title, footer))
        return next(menu_returns)

    monkeypatch.setattr(_hermes, "menu", _fake_menu)

    res = cli._run_ohmygame_setup_interactive({}, ask=lambda _p="": "", say=lambda _s: None, use_menu=True)
    assert res["plugin_programs"]["godot"] == "/usr/bin/godot4"
    assert installed == ["godot"]
    assert any("not installed on this machine yet" in t for t, _f in menu_titles)
    wait_footer = next(f for t, f in menu_titles if "not installed on this machine yet" in t)
    assert "https://godotengine.org/download/linux/" in (wait_footer or "")
    assert "Install OhMyGame plugin 'godot'?" in [t for t, _f in menu_titles]


def test_parse_auth_respond_prompt_handles_real_openai_codex_output():
    import ohmygame_env

    sample = (
        "Select OpenAI Codex login method: Options: browser (Browser login (default)), "
        "device_code (Device code login (headless)).\n"
        "Reply with: omg provider auth-respond 4290f8d8-5c8b-4244-91fc-3d600d3c6d88 "
        "6b2c77bc-1d30-4ada-b171-13cdefd51a1f <value>"
    )
    parsed = ohmygame_env.parse_auth_respond_prompt(sample)
    assert parsed is not None
    assert parsed["op_id"] == "4290f8d8-5c8b-4244-91fc-3d600d3c6d88"
    assert parsed["prompt_id"] == "6b2c77bc-1d30-4ada-b171-13cdefd51a1f"
    assert parsed["options"] == [
        ("browser", "Browser login (default)"),
        ("device_code", "Device code login (headless)"),
    ]
    assert ohmygame_env.parse_auth_respond_prompt("All done!") is None


def test_format_setup_summary_lines_groups_all_selected_choices():
    import cli

    sp_updates = {
        "mom": {"provider": "openai-codex", "model": "gpt-6.3-astra"},
        "worker_review_failures_before_mom": 4,
        "mom_failures_after_advice_before_human": 1,
        "deepseek_offpeak_only": False,
        "calling_mom_verify_gate": "on",
        "ohmygame": {
            "enabled": True,
            "default_classification": "designed",
            "lan_address": "hermes-lan.local",
            "browser_port": 35847,
            "providers": {
                "google": {"enabled": True, "kind": "provider", "enabled_models": ["gemini-nano-banana-3"]},
                "openai-codex": {"enabled": True, "kind": "provider", "enabled_models": ["gpt-6.3-astra"]},
            },
            "defaults": {
                "language": {"provider": "openai-codex", "model": "gpt-6.3-astra"},
                "image": {"provider": "gemini", "model": "gemini-nano-banana-3"},
                "video": {"provider": "", "model": ""},
                "3d": {"provider": "", "model": ""},
                "audio": {"provider": "", "model": ""},
            },
            "plugins": ["godot"],
            "plugin_programs": {"godot": "/usr/local/bin/godot4"},
        },
    }
    lines = cli._format_setup_summary_lines("hexlords", sp_updates, "Inherit from calling-mom")
    joined = "\n".join(lines)
    assert "Core Superpowers" in joined
    assert "hexlords" in joined
    assert "OhMyGame Stage" in joined
    assert "http://hermes-lan.local:35847/p/<project>" in joined
    assert "Providers & Default Models" in joined
    assert "google (1 model(s) enabled)" in joined
    assert "openai-codex/gpt-6.3-astra" in joined
    assert "gemini/gemini-nano-banana-3" in joined
    assert "Engine / Tool Plugins" in joined
    assert "/usr/local/bin/godot4" in joined








