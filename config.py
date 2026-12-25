"""Typed configuration loader for hermes-superpowers and read-only Calling Mom inspection."""

from __future__ import annotations

from typing import Any

_DEFAULT_OHMYGAME_MODEL_SLOT: dict[str, str] = {"provider": "", "model": ""}

OHMYGAME_MODEL_CATEGORIES: tuple[str, ...] = ("language", "image", "video", "3d", "audio")
OHMYGAME_CLASSIFICATIONS: tuple[str, ...] = ("ask", "designed", "non-designed")
OHMYGAME_PROVIDER_KINDS: tuple[str, ...] = ("provider", "gateway")

DEFAULTS: dict[str, Any] = {
    "mom": {"provider": "", "model": ""},
    "worker_review_failures_before_mom": 2,
    "mom_failures_after_advice_before_human": 2,
    "deepseek_offpeak_only": False,
    "calling_mom_verify_gate": "auto",
    "max_worker_verify_runs": 2,
    "ohmygame": {
        "enabled": False,
        "cli_path": "",
        "shell_path": "",
        "lan_address": "",
        "browser_port": 0,
        "default_classification": "ask",
        "providers": {},
        "defaults": {cat: dict(_DEFAULT_OHMYGAME_MODEL_SLOT) for cat in OHMYGAME_MODEL_CATEGORIES},
        "plugins": [],
        "plugin_programs": {},
    },
}

_DEFAULT_VERIFY_ALLOW = [
    "python3",
    "python",
    "pytest",
    "test",
    "true",
    "false",
    "make",
    "ruff",
    "uv",
    "node",
    "npm",
    "go",
    "cargo",
]


def _merge(default: Any, override: Any) -> Any:
    if isinstance(default, dict):
        if not isinstance(override, dict):
            return {k: _merge(v, None) for k, v in default.items()}
        merged = {
            k: _merge(v, override[k]) if k in override else _merge(v, None)
            for k, v in default.items()
        }
        for k, v in override.items():
            if k not in default:
                merged[k] = v
        return merged
    if isinstance(default, bool):
        return override if isinstance(override, bool) else default
    if isinstance(default, float):
        if isinstance(override, (int, float)) and not isinstance(override, bool):
            return float(override)
        return default
    if isinstance(default, int):
        if isinstance(override, int) and not isinstance(override, bool):
            return override
        return default
    if isinstance(default, str):
        if isinstance(override, str) and override.strip():
            return override.strip()
        return default
    if isinstance(default, list):
        return list(override) if isinstance(override, list) else list(default)
    return default if override is None else override


def _normalize_bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        norm = value.strip().lower()
        if norm in {"on", "true", "yes", "1"}:
            return True
        if norm in {"off", "false", "no", "0"}:
            return False
    return default


def _normalize_ohmygame_config(raw_omg: Any) -> dict[str, Any]:
    try:
        from . import state
    except ImportError:
        import state

    defaults = DEFAULTS["ohmygame"]
    src = raw_omg if isinstance(raw_omg, dict) else {}

    enabled = _normalize_bool(src.get("enabled"), default=False)
    cli_path = str(src.get("cli_path") or "").strip()
    shell_path = str(src.get("shell_path") or "").strip()
    lan_address = str(src.get("lan_address") or "").strip()

    raw_port = src.get("browser_port", 0)
    try:
        port = int(raw_port) if not isinstance(raw_port, bool) else 0
    except (TypeError, ValueError):
        port = 0
    if port < 0 or port > 65535:
        port = 0

    cls_raw = str(src.get("default_classification") or "ask").strip().lower()
    default_classification = cls_raw if cls_raw in OHMYGAME_CLASSIFICATIONS else "ask"

    providers_out: dict[str, dict[str, Any]] = {}
    raw_providers = src.get("providers")
    if isinstance(raw_providers, dict):
        for pid, pval in raw_providers.items():
            clean_id = str(pid or "").strip()
            if not clean_id or not isinstance(pval, dict):
                continue
            sanitized = state.strip_secret_fields(pval)
            kind_raw = str(sanitized.get("kind") or "provider").strip().lower()
            kind = kind_raw if kind_raw in OHMYGAME_PROVIDER_KINDS else "provider"
            caps = [
                str(c).strip().lower()
                for c in (sanitized.get("capabilities") or [])
                if str(c).strip()
            ] if isinstance(sanitized.get("capabilities"), list) else []
            enabled_models = [
                str(m).strip()
                for m in (sanitized.get("enabled_models") or [])
                if str(m).strip()
            ] if isinstance(sanitized.get("enabled_models"), list) else []
            entry: dict[str, Any] = {
                "enabled": _normalize_bool(sanitized.get("enabled"), default=False),
                "kind": kind,
                "capabilities": caps,
                "enabled_models": enabled_models,
            }
            base_url = str(sanitized.get("base_url") or "").strip()
            if base_url:
                entry["base_url"] = base_url
            api_key_env = str(sanitized.get("api_key_env") or "").strip()
            if api_key_env:
                entry["api_key_env"] = api_key_env
            providers_out[clean_id] = entry

    defaults_out: dict[str, dict[str, str]] = {}
    raw_defaults = src.get("defaults")
    raw_defaults = raw_defaults if isinstance(raw_defaults, dict) else {}
    for cat in OHMYGAME_MODEL_CATEGORIES:
        slot = raw_defaults.get(cat)
        if isinstance(slot, dict):
            clean_slot = state.strip_secret_fields(slot)
            prov = str(clean_slot.get("provider") or "").strip()
            mod = str(clean_slot.get("model") or "").strip()
            defaults_out[cat] = {"provider": prov, "model": mod} if (prov and mod) else {"provider": "", "model": ""}
        else:
            defaults_out[cat] = {"provider": "", "model": ""}

    raw_plugins = src.get("plugins")
    plugins_out: list[str] = []
    seen_plugins: set[str] = set()
    if isinstance(raw_plugins, list):
        for p in raw_plugins:
            name = str(p or "").strip()
            if name and name not in seen_plugins:
                seen_plugins.add(name)
                plugins_out.append(name)

    plugin_programs_out: dict[str, str] = {}
    raw_programs = src.get("plugin_programs")
    if isinstance(raw_programs, dict):
        for k, v in raw_programs.items():
            name = str(k or "").strip()
            path_val = str(v or "").strip()
            if name and path_val:
                plugin_programs_out[name] = path_val

    return {
        "enabled": enabled,
        "cli_path": cli_path,
        "shell_path": shell_path,
        "lan_address": lan_address,
        "browser_port": port,
        "default_classification": default_classification,
        "providers": providers_out,
        "defaults": defaults_out,
        "plugins": plugins_out,
        "plugin_programs": plugin_programs_out,
    } if defaults else {}


def load_superpowers_config(raw_config: dict[str, Any] | None = None) -> dict[str, Any]:
    """Overlay ``superpowers:`` from Hermes config onto typed defaults."""
    if raw_config is None:
        try:
            from . import _hermes
        except ImportError:
            import _hermes

        raw_config = _hermes.load_config()
    section = raw_config.get("superpowers") if isinstance(raw_config, dict) else None
    cfg = _merge(DEFAULTS, section if isinstance(section, dict) else {})

    if cfg["worker_review_failures_before_mom"] < 1:
        cfg["worker_review_failures_before_mom"] = DEFAULTS["worker_review_failures_before_mom"]
    if cfg["mom_failures_after_advice_before_human"] < 1:
        cfg["mom_failures_after_advice_before_human"] = DEFAULTS["mom_failures_after_advice_before_human"]
    if cfg["max_worker_verify_runs"] < 0:
        cfg["max_worker_verify_runs"] = DEFAULTS["max_worker_verify_runs"]
    raw_gate = section.get("calling_mom_verify_gate") if isinstance(section, dict) else None
    if isinstance(raw_gate, bool):
        cfg["calling_mom_verify_gate"] = "on" if raw_gate else "off"
    else:
        norm_gate = str(cfg.get("calling_mom_verify_gate") or "auto").strip().lower()
        if norm_gate in {"on", "true", "yes", "1"}:
            cfg["calling_mom_verify_gate"] = "on"
        elif norm_gate in {"off", "false", "no", "0"}:
            cfg["calling_mom_verify_gate"] = "off"
        else:
            cfg["calling_mom_verify_gate"] = "auto"
    cfg["ohmygame"] = _normalize_ohmygame_config(section.get("ohmygame") if isinstance(section, dict) else None)
    return cfg


def resolve_calling_mom_verify_gate(
    raw_config: dict[str, Any] | None = None,
    *,
    profile: str | None = None,
) -> tuple[bool, str]:
    """Return ``(enabled, source)`` for delegating a card's ``verify:`` gate to ``calling-mom``.

    - ``"on"``  -> ``(True, "config")``
    - ``"off"`` -> ``(False, "config")``
    - ``"auto"`` (default) -> True when ``calling-mom`` is installed (active or default profile)
      and not disabled in ``plugins.disabled``; False otherwise so Superpowers stays self-consistent.
    """
    try:
        from . import _hermes
    except ImportError:
        import _hermes

    if raw_config is None:
        raw_config = _hermes.load_profile_config(profile) if profile else _hermes.load_config()
    sp = load_superpowers_config(raw_config)
    mode = sp["calling_mom_verify_gate"]
    if mode == "on":
        return True, "config"
    if mode == "off":
        return False, "config"

    plugins_cfg = raw_config.get("plugins") if isinstance(raw_config, dict) else None
    disabled = plugins_cfg.get("disabled") if isinstance(plugins_cfg, dict) else None
    if isinstance(disabled, list) and any(str(x).strip().lower() == "calling-mom" for x in disabled):
        return False, "auto (calling-mom disabled)"

    target_prof = (profile or "").strip() or None
    installed = bool(
        _hermes.plugin_installed("calling-mom", profile=target_prof)
        or _hermes.plugin_installed("calling-mom", profile="default")
    )
    if installed:
        return True, "auto (calling-mom installed)"
    return False, "auto (standalone)"


def read_calling_mom_routes(raw_config: dict[str, Any] | None = None) -> dict[str, Any]:
    """Read-only view of Calling Mom's Mom model, reviewer, markers, and verify policy."""
    if raw_config is None:
        try:
            from . import _hermes
        except ImportError:
            import _hermes

        raw_config = _hermes.load_config()
    cm = raw_config.get("calling_mom") if isinstance(raw_config, dict) else None
    cm = cm if isinstance(cm, dict) else {}

    mom_block = cm.get("mom") if isinstance(cm.get("mom"), dict) else {}
    mom_model = str(mom_block.get("model") or "").strip()
    mom_provider = str(mom_block.get("provider") or "").strip()
    if not (mom_model and mom_provider):
        top_model = str(cm.get("model") or "").strip()
        top_provider = str(cm.get("provider") or "").strip()
        if top_model and top_provider:
            mom_model, mom_provider = top_model, top_provider
        else:
            mom_model, mom_provider = "", ""

    review = cm.get("review") if isinstance(cm.get("review"), dict) else {}
    reviewer_raw = review.get("reviewer") if "reviewer" in review else "reviewer"
    reviewer_profile = str(reviewer_raw or "").strip()
    review_marker = str(review.get("marker") or "[review]").strip()

    advisor = cm.get("advisor") if isinstance(cm.get("advisor"), dict) else {}
    advisor_enabled = bool(advisor.get("enabled", False))
    advisor_boards = list(advisor.get("boards") or []) if isinstance(advisor.get("boards"), list) else []

    verify = cm.get("verify") if isinstance(cm.get("verify"), dict) else {}
    trusted_creators = (
        list(verify.get("trusted_creators"))
        if isinstance(verify.get("trusted_creators"), list)
        else ["user"]
    )
    verify_allow = (
        list(verify.get("allow"))
        if isinstance(verify.get("allow"), list)
        else list(_DEFAULT_VERIFY_ALLOW)
    )

    fb_block = cm.get("mom_fallback") if isinstance(cm.get("mom_fallback"), dict) else {}
    fb_model = str(fb_block.get("model") or "").strip()
    fb_provider = str(fb_block.get("provider") or "").strip()
    if not (fb_model and fb_provider):
        fb_model, fb_provider = "", ""

    olymp_block = cm.get("olymp") if isinstance(cm.get("olymp"), dict) else {}
    olymp_model = str(olymp_block.get("model") or "").strip()
    olymp_provider = str(olymp_block.get("provider") or "").strip()
    if not (olymp_model and olymp_provider):
        olymp_model, olymp_provider = "", ""

    return {
        "mom_model": mom_model,
        "mom_provider": mom_provider,
        "mom_fallback_model": fb_model,
        "mom_fallback_provider": fb_provider,
        "olymp_model": olymp_model,
        "olymp_provider": olymp_provider,
        "reviewer_profile": reviewer_profile,
        "review_marker": review_marker,
        "crit_marker": str(cm.get("marker") or "[crit]").strip(),
        "human_marker": str(cm.get("human_marker") or "[human]").strip(),
        "local_only_marker": str(cm.get("local_only_marker") or "[local-only]").strip(),
        "advisor_enabled": advisor_enabled,
        "advisor_boards": advisor_boards,
        "verify_trusted_creators": trusted_creators,
        "verify_allow": verify_allow,
    }


def resolve_effective_mom_routes(raw_config: dict[str, Any] | None = None) -> dict[str, Any]:
    """Return effective Mom takeover route: ``superpowers.mom`` override takes precedence over ``calling_mom.mom``."""
    if raw_config is None:
        try:
            from . import _hermes
        except ImportError:
            import _hermes

        raw_config = _hermes.load_config()

    sp = load_superpowers_config(raw_config)
    routes = dict(read_calling_mom_routes(raw_config))

    sp_mom = sp.get("mom") if isinstance(sp.get("mom"), dict) else {}
    sp_mom_prov = str(sp_mom.get("provider") or "").strip()
    sp_mom_mod = str(sp_mom.get("model") or "").strip()
    if sp_mom_prov and sp_mom_mod:
        routes["mom_provider"] = sp_mom_prov
        routes["mom_model"] = sp_mom_mod
        routes["mom_source"] = "superpowers"
    else:
        routes["mom_source"] = "calling_mom" if (routes["mom_provider"] and routes["mom_model"]) else ""

    routes["mom_fallback_source"] = (
        "calling_mom" if (routes["mom_fallback_provider"] and routes["mom_fallback_model"]) else ""
    )

    return routes
