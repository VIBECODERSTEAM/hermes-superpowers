"""Typed configuration loader for hermes-superpowers and read-only Calling Mom inspection."""

from __future__ import annotations

from typing import Any

DEFAULTS: dict[str, Any] = {
    "brainstorming_dir": "brainstorming",
    "mom_advice_on_first_review_failure": True,
    "mom_advice_timeout_s": 15.0,
    "mom_advice_max_output_tokens": 500,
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
            return dict(default)
        merged = {
            k: _merge(v, override[k]) if k in override else v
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

    return {
        "mom_model": mom_model,
        "mom_provider": mom_provider,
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
