"""CLI subcommands for ``hermes superpowers {status, doctor, setup}``."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any, Callable

try:
    from . import _hermes, bootstrap, config
except ImportError:
    import _hermes
    import bootstrap
    import config


_SUPERPOWERS_REPO = "https://github.com/VIBECODERSTEAM/hermes-superpowers"
_CALLING_MOM_REPO = "https://github.com/SlyBase/calling-mom"


class SetupCancelled(Exception):
    """ESC in a curses menu, Ctrl+C, or EOF: abort setup without writing config."""


def setup_parser(parser: argparse.ArgumentParser) -> None:
    sub = parser.add_subparsers(dest="superpowers_cmd")
    sub.add_parser("status", help="Show Superpowers config, effective Mom routes, and bootstrap sizes")
    sub.add_parser("doctor", help="Verify Hermes Kanban DB, reviewer profile, skills, and LLM override permissions")

    sp_setup = sub.add_parser(
        "setup",
        help="Configure Mom / Alt Mom provider+model, Superpowers settings, and LLM permissions",
    )
    sp_setup.add_argument(
        "--profiles",
        default=None,
        help="Comma-separated Hermes profile names to configure (default: interactive checkbox selector when -p is omitted)",
    )
    sp_setup.add_argument(
        "--mom",
        default=None,
        help="Mom route as PROVIDER/MODEL (or 'inherit' to use calling-mom's Mom)",
    )
    sp_setup.add_argument(
        "--alt-mom",
        default=None,
        help="Alt Mom fallback route as PROVIDER/MODEL (or 'none' to clear)",
    )
    sp_setup.add_argument(
        "--brainstorming-dir",
        default=None,
        help="Directory for IDEA.MD brainstorming logs (default: brainstorming)",
    )
    advice_grp = sp_setup.add_mutually_exclusive_group()
    advice_grp.add_argument(
        "--first-review-advice",
        dest="mom_advice_on_first_review_failure",
        action="store_true",
        default=None,
        help="Enable Mom second-opinion advice after the 1st failed review",
    )
    advice_grp.add_argument(
        "--no-first-review-advice",
        dest="mom_advice_on_first_review_failure",
        action="store_false",
        default=None,
        help="Disable Mom second-opinion advice after the 1st failed review",
    )
    sp_setup.add_argument(
        "--timeout",
        type=float,
        default=None,
        help="Mom advice timeout in seconds (default: 120.0)",
    )
    sp_setup.add_argument(
        "--max-tokens",
        type=int,
        default=None,
        help="Max output tokens for Mom advice (default: 4000)",
    )
    sp_setup.add_argument(
        "--worker-fails-before-mom",
        type=int,
        default=None,
        help="Failed reviews before escalating card execution to Mom (default: 2)",
    )
    sp_setup.add_argument(
        "--mom-fails-before-human",
        type=int,
        default=None,
        help="Failed reviews on Mom after advisory before pausing for human (default: 2)",
    )
    sp_setup.add_argument(
        "--create-reviewer",
        action="store_true",
        help="Create a clean independent reviewer profile if missing (no cloning)",
    )
    sp_setup.add_argument(
        "--reviewer-model",
        default=None,
        help="Provider/model (PROVIDER/MODEL) for the newly created reviewer profile",
    )
    sp_setup.add_argument(
        "--non-interactive",
        action="store_true",
        help="Apply flags and sync plugins.entries.superpowers.llm without interactive prompts",
    )


def _skills_root() -> Path:
    here = Path(__file__).resolve().parent
    return here / "skills"


def _fmt_route(provider: str, model: str, source: str = "") -> str:
    if not (provider and model):
        return "(unset)"
    suffix = f" ({source})" if source else ""
    return f"{provider} / {model}{suffix}"


def _cmd_status() -> int:
    raw = _hermes.load_config()
    sp = config.load_superpowers_config(raw)
    routes = config.resolve_effective_mom_routes(raw)
    print(f"Superpowers for Hermes (Hermes {_hermes.hermes_version()}, profile: {_hermes.current_profile()})")
    print(f"  Kanban DB boundary : {'ok' if _hermes.has_kanban_db() else f'ERROR ({_hermes.ERROR})'}")
    print(f"  Mom route          : {_fmt_route(routes['mom_provider'], routes['mom_model'], routes['mom_source'])}")
    print(
        f"  Alt Mom fallback   : "
        f"{_fmt_route(routes['mom_fallback_provider'], routes['mom_fallback_model'], routes['mom_fallback_source'])}"
    )
    print(f"  Reviewer profile   : {routes['reviewer_profile'] or '(unset)'}")
    print(f"  Brainstorming dir  : {sp['brainstorming_dir']}")
    print(
        f"  1st-review advice  : {'enabled' if sp['mom_advice_on_first_review_failure'] else 'disabled'} "
        f"(timeout {sp['mom_advice_timeout_s']}s, max {sp['mom_advice_max_output_tokens']} tokens, "
        f"hook budget {_hermes.hook_budget(raw)}s)"
    )
    print(
        f"  Review escalation  : {sp['worker_review_failures_before_mom']} worker fails -> Mom takeover; "
        f"{sp['mom_failures_after_advice_before_human']} Mom fails after advice -> human pause"
    )
    skills_dir = _skills_root()
    if (skills_dir / "using-superpowers" / "SKILL.md").is_file():
        bs = bootstrap.build_role_bootstraps(str(skills_dir))
        for role, text in bs.items():
            print(f"  Bootstrap [{role:11s}]: {len(text)} / {bootstrap.MAX_BOOTSTRAP_CHARS} chars")
    return 0


def _cmd_doctor() -> int:
    ok = True
    raw = _hermes.load_config()
    routes = config.resolve_effective_mom_routes(raw)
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

    llm = (((raw.get("plugins") or {}).get("entries") or {}).get("superpowers") or {}).get("llm") or {}
    allowed_models = set(llm.get("allowed_models") or [])
    allowed_providers = set(llm.get("allowed_providers") or [])

    if routes["mom_model"] and routes["mom_provider"]:
        if (
            llm.get("allow_model_override")
            and llm.get("allow_provider_override")
            and routes["mom_model"] in allowed_models
            and routes["mom_provider"] in allowed_providers
        ):
            print(
                f"[OK]   plugins.entries.superpowers.llm allows Mom "
                f"({routes['mom_provider']}/{routes['mom_model']})"
            )
        else:
            print("[WARN] plugins.entries.superpowers.llm not configured for Mom advice — run `hermes superpowers setup`")
    else:
        print("[WARN] Mom model/provider not configured — run `hermes superpowers setup` or `hermes calling-mom setup`")

    if routes["mom_fallback_model"] and routes["mom_fallback_provider"]:
        if (
            llm.get("allow_model_override")
            and llm.get("allow_provider_override")
            and routes["mom_fallback_model"] in allowed_models
            and routes["mom_fallback_provider"] in allowed_providers
        ):
            print(
                f"[OK]   plugins.entries.superpowers.llm allows Alt Mom "
                f"({routes['mom_fallback_provider']}/{routes['mom_fallback_model']})"
            )
        else:
            print("[WARN] plugins.entries.superpowers.llm missing Alt Mom — run `hermes superpowers setup`")

    return 0 if ok else 1


def _parse_route_spec(spec: str) -> tuple[str, str]:
    raw = str(spec or "").strip()
    if "/" not in raw:
        raise ValueError(f"Expected PROVIDER/MODEL, got: {raw!r}")
    provider, model = raw.split("/", 1)
    provider, model = provider.strip(), model.strip()
    if not (provider and model):
        raise ValueError(f"Expected PROVIDER/MODEL, got: {raw!r}")
    return provider, model


def _safe_ask(ask: Callable[[str], str], prompt: str) -> str:
    try:
        return ask(prompt)
    except (EOFError, KeyboardInterrupt) as exc:
        raise SetupCancelled() from exc


def _pick_option(
    title: str,
    options: list[tuple[str, Any]],
    *,
    ask: Callable[[str], str],
    say: Callable[[str], Any],
    default: int = 0,
    none_label: str | None = None,
    other_label: str | None = "other (type manually)",
    use_menu: bool = False,
) -> tuple[str, Any]:
    """Select one item from ``options`` = [(label, value)].

    Returns ``("selected", value)``, ``("none", None)``, or ``("other", None)``.
    """
    if use_menu:
        labels = [label for label, _ in options]
        if none_label:
            labels.append(none_label)
        if other_label:
            labels.append(other_label)
        idx = _hermes.menu(title, labels, min(max(0, default), max(0, len(labels) - 1)), search=labels)
        if idx is None:
            raise SetupCancelled()
        if idx < len(options):
            return ("selected", options[idx][1])
        if none_label and idx == len(options):
            return ("none", None)
        return ("other", None)

    say(title)
    for i, (label, _) in enumerate(options, 1):
        say(f"  {i}) {label}")
    none_num = len(options) + 1 if none_label else None
    if none_label:
        say(f"  {none_num}) {none_label}")
    if other_label:
        say(f"  o) {other_label}")

    shown_default = default + 1
    for _ in range(3):
        ans = _safe_ask(ask, f"[{shown_default}] > ").strip()
        if not ans:
            if default < len(options):
                return ("selected", options[default][1])
            if none_label and default == len(options):
                return ("none", None)
            return ("other", None)
        if other_label and ans.lower() == "o":
            return ("other", None)
        if ans.isdigit():
            n = int(ans)
            if 1 <= n <= len(options):
                return ("selected", options[n - 1][1])
            if none_num is not None and n == none_num:
                return ("none", None)
        say("  Please enter a listed number, 'o', or press Enter for default.")
    if default < len(options):
        return ("selected", options[default][1])
    return ("none", None)


def _pick_route_interactive(
    role_label: str,
    *,
    providers: list[dict[str, Any]],
    current_provider: str,
    current_model: str,
    none_label: str,
    default_to_none: bool,
    ask: Callable[[str], str],
    say: Callable[[str], Any],
    use_menu: bool,
) -> tuple[str, str]:
    """Prompt user for a ``(provider, model)`` pair or empty ``("", "")`` when cleared/inherited."""
    if not providers:
        cur_hint = f"{current_provider}/{current_model}" if (current_provider and current_model) else none_label
        raw = _safe_ask(ask, f"{role_label} (PROVIDER/MODEL, 'none' to clear) [{cur_hint}]: ").strip()
        if not raw:
            return ("", "") if default_to_none else (current_provider, current_model)
        if raw.lower() in {"none", "inherit", "-"}:
            return ("", "")
        return _parse_route_spec(raw)

    prov_options: list[tuple[str, dict[str, Any]]] = []
    default_idx = len(providers) if default_to_none else 0
    for idx, p in enumerate(providers):
        slug = str(p["slug"])
        name = str(p.get("name") or slug)
        label = f"{name} ({slug})" if name.lower() != slug.lower() else slug
        prov_options.append((label, p))
        if current_provider and slug == current_provider:
            default_idx = idx

    kind, chosen_prov = _pick_option(
        f"{role_label} provider:",
        prov_options,
        ask=ask,
        say=say,
        default=default_idx,
        none_label=none_label,
        other_label="other (type PROVIDER/MODEL manually)",
        use_menu=use_menu,
    )
    if kind == "none":
        return ("", "")
    if kind == "other":
        manual = _safe_ask(ask, f"{role_label} PROVIDER/MODEL > ").strip()
        return _parse_route_spec(manual) if manual else ("", "")

    slug = str(chosen_prov["slug"])
    models = [str(m) for m in (chosen_prov.get("models") or []) if str(m).strip()]
    if not models:
        mod = _safe_ask(ask, f"{role_label} model for {slug} [{current_model or ''}]: ").strip() or current_model
        return (slug, mod) if mod else ("", "")

    model_default = 0
    if current_provider == slug and current_model in models:
        model_default = models.index(current_model)
    m_kind, chosen_model = _pick_option(
        f"{role_label} model ({slug}):",
        [(m, m) for m in models],
        ask=ask,
        say=say,
        default=model_default,
        none_label=None,
        other_label="other (type model id)",
        use_menu=use_menu,
    )
    if m_kind == "other":
        typed = _safe_ask(ask, f"{role_label} model id for {slug} > ").strip()
        return (slug, typed) if typed else ("", "")
    return (slug, str(chosen_model))


def _prompt_str(label: str, current: str, ask: Callable[[str], str]) -> str:
    ans = _safe_ask(ask, f"{label} [{current}]: ").strip()
    return ans if ans else current


def _prompt_bool(label: str, current: bool, ask: Callable[[str], str]) -> bool:
    hint = "Y/n" if current else "y/N"
    ans = _safe_ask(ask, f"{label} [{hint}]: ").strip().lower()
    if not ans:
        return current
    if ans in {"y", "yes", "true", "1"}:
        return True
    if ans in {"n", "no", "false", "0"}:
        return False
    return current


def _prompt_float(label: str, current: float, *, minimum: float, ask: Callable[[str], str]) -> float:
    ans = _safe_ask(ask, f"{label} [{current:g}]: ").strip()
    if not ans:
        return current
    try:
        val = float(ans)
        return val if val >= minimum else current
    except ValueError:
        return current


def _prompt_int(label: str, current: int, *, minimum: int, ask: Callable[[str], str]) -> int:
    ans = _safe_ask(ask, f"{label} [{current}]: ").strip()
    if not ans:
        return current
    try:
        val = int(ans)
        return val if val >= minimum else current
    except ValueError:
        return current


def _has_explicit_flags(args: Any) -> bool:
    flag_attrs = (
        "profiles",
        "mom",
        "alt_mom",
        "brainstorming_dir",
        "mom_advice_on_first_review_failure",
        "timeout",
        "max_tokens",
        "worker_fails_before_mom",
        "mom_fails_before_human",
        "reviewer_model",
    )
    return bool(getattr(args, "create_reviewer", False)) or any(
        getattr(args, a, None) is not None for a in flag_attrs
    )


def _pick_profiles_interactive(
    profiles: list[str],
    *,
    ask: Callable[[str], str],
    say: Callable[[str], Any],
    use_checklist: bool,
) -> list[str]:
    """Show a checkbox menu of installed Hermes profiles and return the selected profile names."""
    active = _hermes.current_profile()
    reviewer_names: set[str] = set()
    configured_indices: set[int] = set()
    profile_cfgs: dict[str, dict[str, Any]] = {}

    for idx, name in enumerate(profiles):
        cfg = _hermes.load_profile_config(name) or {}
        profile_cfgs[name] = cfg
        cm_routes = config.read_calling_mom_routes(cfg)
        if cm_routes["reviewer_profile"]:
            reviewer_names.add(cm_routes["reviewer_profile"])
        sp_sec = cfg.get("superpowers")
        if isinstance(sp_sec, dict) and sp_sec:
            configured_indices.add(idx)

    if configured_indices:
        preselected = set(configured_indices)
    elif active in profiles and active != "default" and active not in reviewer_names:
        preselected = {profiles.index(active)}
    else:
        preselected = set()

    labels: list[str] = []
    for idx, name in enumerate(profiles):
        tags: list[str] = []
        if name == active:
            tags.append("active")
        enabled_list = ((profile_cfgs[name].get("plugins") or {}).get("enabled")) or []
        if isinstance(enabled_list, list) and "superpowers" in enabled_list:
            tags.append("enabled")
        if idx in configured_indices:
            tags.append("configured")
        if name in reviewer_names:
            tags.append("reviewer")
        suffix = f"  ({', '.join(tags)})" if tags else ""
        labels.append(f"{name}{suffix}")

    title = "Select Hermes profiles to configure with Superpowers"
    if use_checklist:
        picked = _hermes.checklist(title, labels, preselected)
        if picked is None:
            raise SetupCancelled()
        return [profiles[i] for i in picked]

    say(f"{title}:")
    for idx, label in enumerate(labels, 1):
        mark = "x" if (idx - 1) in preselected else " "
        say(f"  {idx}) [{mark}] {label}")
    ans = _safe_ask(
        ask,
        "Profiles (comma/space numbers e.g. 2,3, 'all', 'none', or Enter to keep checked) > ",
    ).strip().lower()
    if not ans:
        return [profiles[i] for i in sorted(preselected)]
    if ans == "all":
        return list(profiles)
    if ans == "none":
        return []

    chosen_idx: list[int] = []
    for token in ans.replace(",", " ").split():
        if token.isdigit():
            n = int(token)
            if 1 <= n <= len(profiles) and (n - 1) not in chosen_idx:
                chosen_idx.append(n - 1)
        elif token in profiles:
            i = profiles.index(token)
            if i not in chosen_idx:
                chosen_idx.append(i)
    return [profiles[i] for i in chosen_idx]


def _resolve_target_profiles(
    args: Any | None,
    *,
    interactive: bool,
    ask: Callable[[str], str],
    say: Callable[[str], Any],
) -> list[str]:
    """Determine which Hermes profile(s) setup will modify."""
    profiles_flag = getattr(args, "profiles", None) if args is not None else None
    if profiles_flag:
        requested = [p.strip() for p in str(profiles_flag).replace(" ", ",").split(",") if p.strip()]
        available = _hermes.list_profiles()
        unknown = [p for p in requested if p not in available]
        if unknown:
            raise ValueError(
                f"Unknown profile(s): {', '.join(unknown)}. Available: {', '.join(available)}"
            )
        return list(dict.fromkeys(requested))

    explicit = _hermes.explicit_cli_profile()
    if explicit:
        return [explicit]

    if interactive:
        available = _hermes.list_profiles()
        if len(available) > 1:
            use_checklist = bool(ask is input and _hermes.has_checklist())
            return _pick_profiles_interactive(
                available, ask=ask, say=say, use_checklist=use_checklist
            )
        return available[:1] if available else [_hermes.current_profile()]

    return [_hermes.current_profile()]


def _sync_llm_allowlist(raw: dict[str, Any], routes_to_allow: list[tuple[str, str]]) -> None:
    plugins = dict(raw.get("plugins") or {})
    entries = dict(plugins.get("entries") or {})
    sp_entry = dict(entries.get("superpowers") or {})
    llm = dict(sp_entry.get("llm") or {})

    allowed_models = list(llm.get("allowed_models") or [])
    allowed_providers = list(llm.get("allowed_providers") or [])
    for prov, mod in routes_to_allow:
        if mod and mod not in allowed_models:
            allowed_models.append(mod)
        if prov and prov not in allowed_providers:
            allowed_providers.append(prov)

    llm["allow_model_override"] = True
    llm["allow_provider_override"] = True
    llm["allowed_models"] = allowed_models
    llm["allowed_providers"] = allowed_providers
    sp_entry["llm"] = llm
    entries["superpowers"] = sp_entry
    plugins["entries"] = entries
    raw["plugins"] = plugins


def _warn_if_mnemosyne_missing_on_reviewer(
    reviewer_name: str,
    *,
    baseline_profile: str,
    interactive: bool,
    say: Callable[[str], Any],
) -> bool:
    """Warn and skip auto-install when mnemosyne is on the worker profile but not on reviewer."""
    if not interactive:
        return False
    if _hermes.plugin_installed("mnemosyne", profile=reviewer_name):
        return True
    if _hermes.plugin_installed("mnemosyne", profile=baseline_profile):
        say(
            f"[WARN] Plugin 'mnemosyne' is installed on '{baseline_profile}' but not on '{reviewer_name}' — "
            "skipping auto-install (optional; mnemosyne uses its own installer, e.g. `mnemosyne-hermes install`)."
        )
    return False


def _setup_missing_reviewer_profile(
    reviewer_name: str,
    *,
    baseline_profile: str,
    providers: list[dict[str, Any]],
    default_mom: tuple[str, str] | None,
    reviewer_model_flag: str | None,
    create_flag: bool,
    interactive: bool,
    ask: Callable[[str], str],
    say: Callable[[str], Any],
    use_menu: bool,
) -> None:
    """Create a clean, non-cloned reviewer profile (or install missing required plugins on an existing one)."""
    if not reviewer_name:
        return

    if _hermes.profile_exists(reviewer_name):
        if interactive and not _hermes.plugin_installed("superpowers", profile=reviewer_name):
            say(
                f"\nReviewer profile '{reviewer_name}' exists but does not have 'superpowers' installed "
                "(needed for the Reviewer role prompt and review skills)."
            )
            if _prompt_bool(f"Install & enable 'superpowers' on '{reviewer_name}' now?", True, ask):
                ok = _hermes.install_plugin(_SUPERPOWERS_REPO, profile=reviewer_name)
                if ok:
                    say(f"Installed 'superpowers' on reviewer profile '{reviewer_name}'.")
                else:
                    say(
                        f"[WARN] Could not auto-install 'superpowers' on '{reviewer_name}' — skipping. "
                        f"Install manually: hermes -p {reviewer_name} plugins install {_SUPERPOWERS_REPO}"
                    )
        _warn_if_mnemosyne_missing_on_reviewer(
            reviewer_name,
            baseline_profile=baseline_profile,
            interactive=interactive,
            say=say,
        )
        return

    if not interactive and not create_flag:
        return

    if interactive and not create_flag:
        say(f"\nIndependent reviewer profile '{reviewer_name}' was not found (required for strict [review] plans).")
        if not _prompt_bool(
            f"Create clean '{reviewer_name}' profile now (no cloning; installs superpowers, leaves calling-mom off)?",
            True,
            ask,
        ):
            return

    if reviewer_model_flag:
        rev_prov, rev_mod = _parse_route_spec(reviewer_model_flag)
    elif interactive:
        cur_p, cur_m = default_mom if default_mom else ("", "")
        rev_prov, rev_mod = _pick_route_interactive(
            f"Reviewer profile '{reviewer_name}' model (independent strong reviewer)",
            providers=providers,
            current_provider=cur_p,
            current_model=cur_m,
            none_label="Skip setting model for now",
            default_to_none=not (cur_p and cur_m),
            ask=ask,
            say=say,
            use_menu=use_menu,
        )
    elif default_mom and all(default_mom):
        rev_prov, rev_mod = default_mom
    else:
        rev_prov, rev_mod = "", ""

    _hermes.create_profile(reviewer_name, no_alias=True, seed_model=False)
    rev_cfg = dict(_hermes.load_profile_config(reviewer_name) or {})
    if rev_prov and rev_mod:
        model_cfg = dict(rev_cfg.get("model") or {})
        model_cfg["provider"] = rev_prov
        model_cfg["default"] = rev_mod
        for stale in ("base_url", "api_key", "api_mode"):
            model_cfg.pop(stale, None)
        rev_cfg["model"] = model_cfg
        _hermes.save_profile_config(rev_cfg, profile=reviewer_name)

    if _hermes.plugin_installed("superpowers", profile=reviewer_name):
        sp_ok = _hermes.enable_plugin("superpowers", profile=reviewer_name)
    else:
        sp_ok = _hermes.install_plugin(_SUPERPOWERS_REPO, profile=reviewer_name)
        if not sp_ok:
            say(
                f"[WARN] Could not auto-install 'superpowers' on '{reviewer_name}' — skipping. "
                f"Install manually: hermes -p {reviewer_name} plugins install {_SUPERPOWERS_REPO}"
            )

    if _hermes.plugin_installed("calling-mom", profile=reviewer_name):
        _hermes.disable_plugin("calling-mom", profile=reviewer_name)

    mnem_ok = _warn_if_mnemosyne_missing_on_reviewer(
        reviewer_name,
        baseline_profile=baseline_profile,
        interactive=interactive,
        say=say,
    )

    model_desc = f"{rev_prov}/{rev_mod}" if (rev_prov and rev_mod) else "(unset — run `hermes -p reviewer model`)"
    sp_note = "superpowers: enabled" if sp_ok else "superpowers: skipped (install manually)"
    mnem_note = "mnemosyne: enabled" if mnem_ok else "mnemosyne: optional/not installed"
    say(
        f"Created clean reviewer profile '{reviewer_name}' "
        f"(model: {model_desc}; {sp_note}; {mnem_note}; calling-mom & advanced-delegation: intentionally omitted)."
    )
    if rev_prov:
        say(f"  Tip: verify reviewer auth with: hermes -p {reviewer_name} auth status {rev_prov}")


def _setup_calling_mom_step(
    target_profiles: list[str],
    *,
    reviewer_profiles: set[str],
    default_mom: tuple[str, str] | None,
    default_fallback: tuple[str, str] | None,
    interactive: bool,
    ask: Callable[[str], str],
    say: Callable[[str], Any],
) -> None:
    """Check if calling-mom is installed; prompt to install and tune it using superpowers.mom defaults.

    Reviewer profiles (and profiles where ``calling-mom`` is explicitly disabled) are always
    excluded so an independent reviewer never supervises itself.
    """
    if not interactive:
        return

    excluded_lower = {p.strip().lower() for p in reviewer_profiles if p and p.strip()}
    eligible_profiles: list[str] = []
    for prof in target_profiles:
        cfg = _hermes.load_profile_config(prof) or {}
        cm_r = config.read_calling_mom_routes(cfg)
        if cm_r["reviewer_profile"]:
            excluded_lower.add(cm_r["reviewer_profile"].strip().lower())
    for prof in target_profiles:
        if prof.strip().lower() in excluded_lower:
            continue
        cfg = _hermes.load_profile_config(prof) or {}
        disabled_plugins = ((cfg.get("plugins") or {}).get("disabled")) or []
        if isinstance(disabled_plugins, list) and "calling-mom" in disabled_plugins:
            continue
        eligible_profiles.append(prof)

    if not eligible_profiles:
        return

    missing_cm = [p for p in eligible_profiles if not _hermes.plugin_installed("calling-mom", profile=p)]
    just_installed_profiles: set[str] = set()

    if missing_cm:
        say(
            f"\nPlugin 'calling-mom' is not installed on {', '.join(missing_cm)} "
            "(handles worker supervision, review routing, and Olymp advisory)."
        )
        if _prompt_bool(f"Install 'calling-mom' now from {_CALLING_MOM_REPO}?", True, ask):
            for prof in missing_cm:
                ok = _hermes.install_plugin(_CALLING_MOM_REPO, profile=prof)
                if ok and _hermes.plugin_installed("calling-mom", profile=prof):
                    just_installed_profiles.add(prof)
                else:
                    prefix = "hermes" if prof == "default" else f"hermes -p {prof}"
                    say(
                        f"[WARN] Could not auto-install 'calling-mom' on '{prof}' — skipping. "
                        f"Install manually: {prefix} plugins install {_CALLING_MOM_REPO}"
                    )

    # Determine which eligible (non-reviewer) target profiles have calling-mom installed and need tuning
    profiles_to_tune: list[str] = []
    for prof in eligible_profiles:
        if not _hermes.plugin_installed("calling-mom", profile=prof):
            continue
        if prof in just_installed_profiles:
            profiles_to_tune.append(prof)
            continue
        cfg = _hermes.load_profile_config(prof) or {}
        cm_r = config.read_calling_mom_routes(cfg)
        if not (cm_r["mom_provider"] and cm_r["mom_model"]):
            profiles_to_tune.append(prof)

    if not profiles_to_tune:
        return

    mom_desc = f"{default_mom[0]}/{default_mom[1]}" if (default_mom and all(default_mom)) else "(interactive)"
    fb_desc = (
        f", Alt Mom={default_fallback[0]}/{default_fallback[1]}"
        if (default_fallback and all(default_fallback))
        else ""
    )
    if not _prompt_bool(
        f"Tune 'calling-mom' on {', '.join(profiles_to_tune)} using Mom={mom_desc}{fb_desc} from superpowers.mom?",
        True,
        ask,
    ):
        return

    for prof in profiles_to_tune:
        _hermes.enable_plugin("calling-mom", profile=prof)
        use_interactive_cm = not (default_mom and all(default_mom))
        ok = _hermes.run_calling_mom_setup(
            prof,
            mom=default_mom if not use_interactive_cm else None,
            fallback=default_fallback if (not use_interactive_cm and default_fallback and all(default_fallback)) else None,
            interactive=use_interactive_cm,
        )
        if ok:
            say(f"Configured 'calling-mom' on profile '{prof}' (Mom: {mom_desc}{fb_desc}).")
        else:
            prefix = "hermes" if prof == "default" else f"hermes -p {prof}"
            flags = f" --mom {default_mom[0]}/{default_mom[1]}" if (default_mom and all(default_mom)) else ""
            if default_fallback and all(default_fallback):
                flags += f" --fallback {default_fallback[0]}/{default_fallback[1]}"
            say(f"Could not auto-run calling-mom setup on '{prof}'. Run manually: {prefix} calling-mom setup{flags}")
    say("  Tip: run `hermes [-p <profile>] calling-mom setup` anytime to also configure Olymp or notifications.")


def run_setup(
    args: Any | None = None,
    *,
    ask: Callable[[str], str] = input,
    say: Callable[[str], Any] = print,
    interactive: bool | None = None,
) -> int:
    non_interactive_flag = bool(getattr(args, "non_interactive", False)) if args is not None else False
    if interactive is None:
        if non_interactive_flag or (args is not None and _has_explicit_flags(args)):
            interactive = False
        else:
            interactive = bool(sys.stdin.isatty() and sys.stdout.isatty())

    try:
        target_profiles = _resolve_target_profiles(args, interactive=interactive, ask=ask, say=say)
        if not target_profiles:
            say("No profiles selected; no changes written.")
            return 0

        baseline_profile = target_profiles[0]
        baseline_raw = dict(_hermes.load_profile_config(baseline_profile) or {})
        sp_cur = config.load_superpowers_config(baseline_raw)
        cm_routes = config.read_calling_mom_routes(baseline_raw)

        # Track updates to apply across all target profiles (None = untouched key, _UNSET = remove key)
        _UNSET = object()
        sp_updates: dict[str, Any] = {}
        providers: list[dict[str, Any]] = []
        use_menu = False

        if interactive:
            say(f"\nSuperpowers setup -> target profile(s): {', '.join(target_profiles)}")
            say(
                "Note: Mom / Alt Mom chosen here are used for code-review failures only "
                "(1st-failure advice & 2nd-failure takeover) and do NOT modify calling_mom's config."
            )
            say("Choose 'Inherit from calling-mom' to reuse each profile's existing calling_mom Mom model.\n")

            with _hermes.scope_profile(baseline_profile):
                providers = _hermes.list_providers(baseline_raw)
            use_menu = bool(ask is input and _hermes.has_menu())

            cur_sp_mom = sp_cur.get("mom") or {}
            cm_mom_label = (
                f"Inherit from calling-mom ({cm_routes['mom_provider']}/{cm_routes['mom_model']})"
                if (cm_routes["mom_provider"] and cm_routes["mom_model"])
                else "Inherit from calling-mom (not set yet)"
            )
            mom_prov, mom_mod = _pick_route_interactive(
                "Review-failure Mom (review failures only: 1st-failure advice & 2nd-failure takeover)",
                providers=providers,
                current_provider=str(cur_sp_mom.get("provider") or ""),
                current_model=str(cur_sp_mom.get("model") or ""),
                none_label=cm_mom_label,
                default_to_none=not (cur_sp_mom.get("provider") and cur_sp_mom.get("model")),
                ask=ask,
                say=say,
                use_menu=use_menu,
            )
            sp_updates["mom"] = {"provider": mom_prov, "model": mom_mod} if (mom_prov and mom_mod) else _UNSET

            cur_sp_fb = sp_cur.get("mom_fallback") or {}
            fb_none_label = (
                f"Inherit from calling-mom ({cm_routes['mom_fallback_provider']}/{cm_routes['mom_fallback_model']})"
                if (cm_routes["mom_fallback_provider"] and cm_routes["mom_fallback_model"])
                else "None (no Alt Mom fallback)"
            )
            fb_prov, fb_mod = _pick_route_interactive(
                "Review-failure Alt Mom fallback (review failures only: used if primary Mom fails)",
                providers=providers,
                current_provider=str(cur_sp_fb.get("provider") or ""),
                current_model=str(cur_sp_fb.get("model") or ""),
                none_label=fb_none_label,
                default_to_none=not (cur_sp_fb.get("provider") and cur_sp_fb.get("model")),
                ask=ask,
                say=say,
                use_menu=use_menu,
            )
            sp_updates["mom_fallback"] = {"provider": fb_prov, "model": fb_mod} if (fb_prov and fb_mod) else _UNSET

            say("\nOptional Superpowers settings (press Enter to keep default):")
            sp_updates["brainstorming_dir"] = _prompt_str(
                "Brainstorming directory", str(sp_cur["brainstorming_dir"]), ask
            )
            sp_updates["mom_advice_on_first_review_failure"] = _prompt_bool(
                "Mom advice on 1st failed review", bool(sp_cur["mom_advice_on_first_review_failure"]), ask
            )
            sp_updates["mom_advice_timeout_s"] = _prompt_float(
                "Mom advice timeout (seconds)", float(sp_cur["mom_advice_timeout_s"]), minimum=0.05, ask=ask
            )
            sp_updates["mom_advice_max_output_tokens"] = _prompt_int(
                "Mom advice max output tokens", int(sp_cur["mom_advice_max_output_tokens"]), minimum=32, ask=ask
            )
            sp_updates["worker_review_failures_before_mom"] = _prompt_int(
                "Worker failed reviews before Mom takeover",
                int(sp_cur["worker_review_failures_before_mom"]),
                minimum=1,
                ask=ask,
            )
            sp_updates["mom_failures_after_advice_before_human"] = _prompt_int(
                "Mom failed reviews (after advice) before human pause",
                int(sp_cur["mom_failures_after_advice_before_human"]),
                minimum=1,
                ask=ask,
            )

        elif args is not None and _has_explicit_flags(args):
            if args.mom is not None:
                if args.mom.strip().lower() in {"inherit", "none", ""}:
                    sp_updates["mom"] = _UNSET
                else:
                    p, m = _parse_route_spec(args.mom)
                    sp_updates["mom"] = {"provider": p, "model": m}
            if args.alt_mom is not None:
                if args.alt_mom.strip().lower() in {"inherit", "none", ""}:
                    sp_updates["mom_fallback"] = _UNSET
                else:
                    p, m = _parse_route_spec(args.alt_mom)
                    sp_updates["mom_fallback"] = {"provider": p, "model": m}
            if args.brainstorming_dir is not None and args.brainstorming_dir.strip():
                sp_updates["brainstorming_dir"] = args.brainstorming_dir.strip()
            if args.mom_advice_on_first_review_failure is not None:
                sp_updates["mom_advice_on_first_review_failure"] = bool(args.mom_advice_on_first_review_failure)
            if args.timeout is not None:
                if args.timeout < 0.05:
                    raise ValueError("--timeout must be >= 0.05")
                sp_updates["mom_advice_timeout_s"] = float(args.timeout)
            if args.max_tokens is not None:
                if args.max_tokens < 32:
                    raise ValueError("--max-tokens must be >= 32")
                sp_updates["mom_advice_max_output_tokens"] = int(args.max_tokens)
            if args.worker_fails_before_mom is not None:
                if args.worker_fails_before_mom < 1:
                    raise ValueError("--worker-fails-before-mom must be >= 1")
                sp_updates["worker_review_failures_before_mom"] = int(args.worker_fails_before_mom)
            if args.mom_fails_before_human is not None:
                if args.mom_fails_before_human < 1:
                    raise ValueError("--mom-fails-before-human must be >= 1")
                sp_updates["mom_failures_after_advice_before_human"] = int(args.mom_fails_before_human)

    except SetupCancelled:
        say("\nSetup cancelled; no changes written.")
        return 1
    except ValueError as exc:
        say(f"Setup error: {exc}")
        return 1

    saved_summaries: list[str] = []
    not_enabled_profiles: list[str] = []
    for prof in target_profiles:
        prof_raw = dict(_hermes.load_profile_config(prof) or {})
        if sp_updates:
            prof_sp = dict(prof_raw.get("superpowers") or {}) if isinstance(prof_raw.get("superpowers"), dict) else {}
            for k, v in sp_updates.items():
                if v is _UNSET:
                    prof_sp.pop(k, None)
                else:
                    prof_sp[k] = v
            prof_raw["superpowers"] = prof_sp

        eff = config.resolve_effective_mom_routes(prof_raw)
        routes_to_allow: list[tuple[str, str]] = []
        if eff["mom_provider"] and eff["mom_model"]:
            routes_to_allow.append((eff["mom_provider"], eff["mom_model"]))
        if eff["mom_fallback_provider"] and eff["mom_fallback_model"]:
            routes_to_allow.append((eff["mom_fallback_provider"], eff["mom_fallback_model"]))

        if not routes_to_allow and not interactive and not (args is not None and _has_explicit_flags(args)):
            say(
                f"Profile '{prof}': no Mom provider/model configured yet. "
                "Run `hermes superpowers setup` interactively or `hermes calling-mom setup` first."
            )
            return 1

        if routes_to_allow:
            _sync_llm_allowlist(prof_raw, routes_to_allow)
        _hermes.save_profile_config(prof_raw, profile=prof)
        enabled_list = ((prof_raw.get("plugins") or {}).get("enabled")) or []
        if not (isinstance(enabled_list, list) and "superpowers" in enabled_list):
            not_enabled_profiles.append(prof)
        summary_routes = ", ".join(f"{p}/{m}" for p, m in routes_to_allow) if routes_to_allow else "(none)"
        saved_summaries.append(f"{prof} [{summary_routes}]")

    say(f"Saved Superpowers config for {len(saved_summaries)} profile(s): {'; '.join(saved_summaries)}.")
    if interactive:
        missing_sp = [p for p in target_profiles if not _hermes.plugin_installed("superpowers", profile=p)]
        if missing_sp:
            say(f"\nPlugin 'superpowers' is not installed on: {', '.join(missing_sp)}.")
            try:
                if _prompt_bool(f"Install & enable 'superpowers' on {', '.join(missing_sp)} now?", True, ask):
                    for prof in missing_sp:
                        ok = _hermes.install_plugin(_SUPERPOWERS_REPO, profile=prof)
                        if ok:
                            if prof in not_enabled_profiles:
                                not_enabled_profiles.remove(prof)
                        else:
                            prefix = "hermes" if prof == "default" else f"hermes -p {prof}"
                            say(
                                f"[WARN] Could not auto-install 'superpowers' on '{prof}' — skipping. "
                                f"Install manually: {prefix} plugins install {_SUPERPOWERS_REPO}"
                            )
            except SetupCancelled:
                say("\nSkipped installing superpowers on target profile(s).")

        for prof in not_enabled_profiles:
            prefix = "hermes" if prof == "default" else f"hermes -p {prof}"
            if _hermes.plugin_installed("superpowers", profile=prof):
                say(f"  Tip: enable the plugin on '{prof}' with: {prefix} plugins enable superpowers")
            else:
                say(f"  Tip: install & enable superpowers on '{prof}' with: {prefix} plugins install {_SUPERPOWERS_REPO}")

    # Effective Mom / Alt Mom defaults from superpowers.mom (falling back to effective route)
    updated_baseline = dict(_hermes.load_profile_config(baseline_profile) or {})
    eff_baseline = config.resolve_effective_mom_routes(updated_baseline)
    default_mom = (
        (eff_baseline["mom_provider"], eff_baseline["mom_model"])
        if (eff_baseline["mom_provider"] and eff_baseline["mom_model"])
        else None
    )
    default_fallback = (
        (eff_baseline["mom_fallback_provider"], eff_baseline["mom_fallback_model"])
        if (eff_baseline["mom_fallback_provider"] and eff_baseline["mom_fallback_model"])
        else None
    )
    reviewer_name = eff_baseline["reviewer_profile"] or "reviewer"

    try:
        _setup_missing_reviewer_profile(
            reviewer_name,
            baseline_profile=baseline_profile,
            providers=providers,
            default_mom=default_mom,
            reviewer_model_flag=getattr(args, "reviewer_model", None) if args is not None else None,
            create_flag=bool(getattr(args, "create_reviewer", False)) if args is not None else False,
            interactive=interactive,
            ask=ask,
            say=say,
            use_menu=use_menu,
        )
        _setup_calling_mom_step(
            target_profiles,
            reviewer_profiles={reviewer_name},
            default_mom=default_mom,
            default_fallback=default_fallback,
            interactive=interactive,
            ask=ask,
            say=say,
        )
    except SetupCancelled:
        say("\nOptional follow-up step cancelled (Superpowers config already saved).")
    except ValueError as exc:
        say(f"Setup error: {exc}")
        return 1

    return 0


def _cmd_setup(args: Any | None = None) -> int:
    return run_setup(args)


def handle_cli(args: Any) -> int:
    cmd = getattr(args, "superpowers_cmd", None) or "status"
    if cmd == "doctor":
        return _cmd_doctor()
    if cmd == "setup":
        return _cmd_setup(args)
    return _cmd_status()
