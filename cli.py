"""CLI subcommands for ``hermes superpowers {status, doctor, setup}``."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

try:
    from . import _hermes, bootstrap, config
except ImportError:
    import _hermes
    import bootstrap
    import config


def setup_parser(parser: argparse.ArgumentParser) -> None:
    sub = parser.add_subparsers(dest="superpowers_cmd")
    sub.add_parser("status", help="Show Superpowers config, Calling Mom routes, and bootstrap sizes")
    sub.add_parser("doctor", help="Verify Hermes Kanban DB, reviewer profile, skills, and LLM override permissions")
    sub.add_parser("setup", help="Grant plugins.entries.superpowers.llm access to Calling Mom's Mom model")


def _skills_root() -> Path:
    here = Path(__file__).resolve().parent
    return here / "skills"


def _cmd_status() -> int:
    raw = _hermes.load_config()
    sp = config.load_superpowers_config(raw)
    routes = config.read_calling_mom_routes(raw)
    print(f"Superpowers for Hermes (Hermes {_hermes.hermes_version()})")
    print(f"  Kanban DB boundary : {'ok' if _hermes.has_kanban_db() else f'ERROR ({_hermes.ERROR})'}")
    print(f"  Mom route          : {routes['mom_provider'] or '(unset)'} / {routes['mom_model'] or '(unset)'}")
    print(f"  Reviewer profile   : {routes['reviewer_profile'] or '(unset)'}")
    print(f"  Mom advice timeout : {sp['mom_advice_timeout_s']}s (hook budget {_hermes.hook_budget(raw)}s)")
    print(f"  Review escalation  : 1st fail -> Mom advice; {sp['worker_review_failures_before_mom']} fails -> Mom takeover")
    skills_dir = _skills_root()
    if (skills_dir / "using-superpowers" / "SKILL.md").is_file():
        bs = bootstrap.build_role_bootstraps(str(skills_dir))
        for role, text in bs.items():
            print(f"  Bootstrap [{role:11s}]: {len(text)} / {bootstrap.MAX_BOOTSTRAP_CHARS} chars")
    return 0


def _cmd_doctor() -> int:
    ok = True
    raw = _hermes.load_config()
    routes = config.read_calling_mom_routes(raw)
    if not _hermes.has_kanban_db():
        print(f"[FAIL] Hermes Kanban DB unavailable: {_hermes.ERROR}")
        ok = False
    else:
        print("[OK]   Hermes Kanban DB adapter ready")

    skills_dir = _skills_root()
    if (skills_dir / "using-superpowers" / "SKILL.md").is_file():
        bs = bootstrap.build_role_bootstraps(str(skills_dir))
        print(f"[OK]   Skills tree valid; bootstraps under limit ({max(len(v) for v in bs.values())} chars max)")
    else:
        print(f"[FAIL] Missing skills tree at {skills_dir}")
        ok = False

    reviewer = routes["reviewer_profile"]
    if reviewer and _hermes.profile_exists(reviewer):
        print(f"[OK]   Independent reviewer profile '{reviewer}' installed")
    else:
        print(f"[WARN] Reviewer profile '{reviewer}' not installed (required for strict [review] plans)")

    if routes["mom_model"] and routes["mom_provider"]:
        llm = (((raw.get("plugins") or {}).get("entries") or {}).get("superpowers") or {}).get("llm") or {}
        if llm.get("allow_model_override") and routes["mom_model"] in (llm.get("allowed_models") or []):
            print(f"[OK]   plugins.entries.superpowers.llm allows Mom model ({routes['mom_provider']}/{routes['mom_model']})")
        else:
            print("[WARN] plugins.entries.superpowers.llm not configured for Mom advice — run `hermes superpowers setup`")
    else:
        print("[WARN] calling_mom Mom model/provider not configured")

    return 0 if ok else 1


def _cmd_setup() -> int:
    raw = dict(_hermes.load_config() or {})
    routes = config.read_calling_mom_routes(raw)
    mom_model = routes["mom_model"]
    mom_provider = routes["mom_provider"]
    if not (mom_model and mom_provider):
        print("Calling Mom's Mom provider/model is not configured yet. Run `hermes calling-mom setup` first.")
        return 1

    plugins = dict(raw.get("plugins") or {})
    entries = dict(plugins.get("entries") or {})
    sp_entry = dict(entries.get("superpowers") or {})
    llm = dict(sp_entry.get("llm") or {})

    allowed_models = list(llm.get("allowed_models") or [])
    if mom_model not in allowed_models:
        allowed_models.append(mom_model)
    allowed_providers = list(llm.get("allowed_providers") or [])
    if mom_provider not in allowed_providers:
        allowed_providers.append(mom_provider)

    llm["allow_model_override"] = True
    llm["allow_provider_override"] = True
    llm["allowed_models"] = allowed_models
    llm["allowed_providers"] = allowed_providers
    sp_entry["llm"] = llm
    entries["superpowers"] = sp_entry
    plugins["entries"] = entries
    raw["plugins"] = plugins
    _hermes.save_config(raw)
    print(f"Configured plugins.entries.superpowers.llm for Mom route {mom_provider}/{mom_model}.")
    return 0


def handle_cli(args: Any) -> int:
    cmd = getattr(args, "superpowers_cmd", None) or "status"
    if cmd == "doctor":
        return _cmd_doctor()
    if cmd == "setup":
        return _cmd_setup()
    return _cmd_status()
