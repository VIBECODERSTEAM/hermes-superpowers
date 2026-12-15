"""Typed configuration loader for hermes-superpowers and read-only Calling Mom inspection."""

from __future__ import annotations

from typing import Any

DEFAULTS: dict[str, Any] = {
    "brainstorming_dir": "brainstorming",
    "mom": {"provider": "", "model": ""},
    "mom_fallback": {"provider": "", "model": ""},
    "mom_advice_on_first_review_failure": True,
    "mom_advice_timeout_s": 120.0,
    "mom_advice_max_output_tokens": 4000,
    "worker_review_failures_before_mom": 2,
    "mom_failures_after_advice_before_human": 2,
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

    if cfg["mom_advice_timeout_s"] < 0.05:
        cfg["mom_advice_timeout_s"] = DEFAULTS["mom_advice_timeout_s"]
    if cfg["mom_advice_max_output_tokens"] < 32:
        cfg["mom_advice_max_output_tokens"] = DEFAULTS["mom_advice_max_output_tokens"]
    if cfg["worker_review_failures_before_mom"] < 1:
        cfg["worker_review_failures_before_mom"] = DEFAULTS["worker_review_failures_before_mom"]
    if cfg["mom_failures_after_advice_before_human"] < 1:
        cfg["mom_failures_after_advice_before_human"] = DEFAULTS["mom_failures_after_advice_before_human"]
    return cfg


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
    """Return effective Mom & Alt Mom routes: ``superpowers.*`` overrides take precedence over ``calling_mom.*``."""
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

    sp_fb = sp.get("mom_fallback") if isinstance(sp.get("mom_fallback"), dict) else {}
    sp_fb_prov = str(sp_fb.get("provider") or "").strip()
    sp_fb_mod = str(sp_fb.get("model") or "").strip()
    if sp_fb_prov and sp_fb_mod:
        routes["mom_fallback_provider"] = sp_fb_prov
        routes["mom_fallback_model"] = sp_fb_mod
        routes["mom_fallback_source"] = "superpowers"
    else:
        routes["mom_fallback_source"] = (
            "calling_mom" if (routes["mom_fallback_provider"] and routes["mom_fallback_model"]) else ""
        )

    return routes
