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
        help="Mom advice timeout in seconds (default: 15.0)",
    )
    sp_setup.add_argument(
        "--max-tokens",
        type=int,
        default=None,
        help="Max output tokens for Mom advice (default: 500)",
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
        "mom",
        "alt_mom",
        "brainstorming_dir",
        "mom_advice_on_first_review_failure",
        "timeout",
        "max_tokens",
        "worker_fails_before_mom",
        "mom_fails_before_human",
    )
    return any(getattr(args, a, None) is not None for a in flag_attrs)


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


def run_setup(
    args: Any | None = None,
    *,
    ask: Callable[[str], str] = input,
    say: Callable[[str], Any] = print,
    interactive: bool | None = None,
) -> int:
    raw = dict(_hermes.load_config() or {})
    sp_cur = config.load_superpowers_config(raw)
    cm_routes = config.read_calling_mom_routes(raw)
    sp_section = dict(raw.get("superpowers") or {}) if isinstance(raw.get("superpowers"), dict) else {}

    non_interactive_flag = bool(getattr(args, "non_interactive", False)) if args is not None else False
    if interactive is None:
        if non_interactive_flag or (args is not None and _has_explicit_flags(args)):
            interactive = False
        else:
            interactive = bool(sys.stdin.isatty() and sys.stdout.isatty())

    try:
        if interactive:
            profile = _hermes.current_profile()
            say(f"Superpowers setup (profile: {profile})")
            say("Tip: run `hermes -p <profile> superpowers setup` to configure a specific profile.\n")

            providers = _hermes.list_providers(raw)
            use_menu = bool(ask is input and _hermes.has_menu())

            cur_sp_mom = sp_cur.get("mom") or {}
            cm_mom_label = (
                f"Inherit from calling-mom ({cm_routes['mom_provider']}/{cm_routes['mom_model']})"
                if (cm_routes["mom_provider"] and cm_routes["mom_model"])
                else "Keep unset (inherit calling-mom when configured)"
            )
            mom_prov, mom_mod = _pick_route_interactive(
                "Mom (1st-review advice & 2nd-failure takeover)",
                providers=providers,
                current_provider=str(cur_sp_mom.get("provider") or ""),
                current_model=str(cur_sp_mom.get("model") or ""),
                none_label=cm_mom_label,
                default_to_none=not (cur_sp_mom.get("provider") and cur_sp_mom.get("model")),
                ask=ask,
                say=say,
                use_menu=use_menu,
            )
            if mom_prov and mom_mod:
                sp_section["mom"] = {"provider": mom_prov, "model": mom_mod}
            else:
                sp_section.pop("mom", None)

            cur_sp_fb = sp_cur.get("mom_fallback") or {}
            fb_none_label = (
                f"Inherit from calling-mom ({cm_routes['mom_fallback_provider']}/{cm_routes['mom_fallback_model']})"
                if (cm_routes["mom_fallback_provider"] and cm_routes["mom_fallback_model"])
                else "None (no Alt Mom fallback)"
            )
            fb_prov, fb_mod = _pick_route_interactive(
                "Alt Mom fallback (used if primary Mom fails on 1st-review advice)",
                providers=providers,
                current_provider=str(cur_sp_fb.get("provider") or ""),
                current_model=str(cur_sp_fb.get("model") or ""),
                none_label=fb_none_label,
                default_to_none=not (cur_sp_fb.get("provider") and cur_sp_fb.get("model")),
                ask=ask,
                say=say,
                use_menu=use_menu,
            )
            if fb_prov and fb_mod:
                sp_section["mom_fallback"] = {"provider": fb_prov, "model": fb_mod}
            else:
                sp_section.pop("mom_fallback", None)

            say("\nOptional Superpowers settings (press Enter to keep default):")
            sp_section["brainstorming_dir"] = _prompt_str(
                "Brainstorming directory", str(sp_cur["brainstorming_dir"]), ask
            )
            sp_section["mom_advice_on_first_review_failure"] = _prompt_bool(
                "Mom advice on 1st failed review", bool(sp_cur["mom_advice_on_first_review_failure"]), ask
            )
            sp_section["mom_advice_timeout_s"] = _prompt_float(
                "Mom advice timeout (seconds)", float(sp_cur["mom_advice_timeout_s"]), minimum=0.05, ask=ask
            )
            sp_section["mom_advice_max_output_tokens"] = _prompt_int(
                "Mom advice max output tokens", int(sp_cur["mom_advice_max_output_tokens"]), minimum=32, ask=ask
            )
            sp_section["worker_review_failures_before_mom"] = _prompt_int(
                "Worker failed reviews before Mom takeover",
                int(sp_cur["worker_review_failures_before_mom"]),
                minimum=1,
                ask=ask,
            )
            sp_section["mom_failures_after_advice_before_human"] = _prompt_int(
                "Mom failed reviews (after advice) before human pause",
                int(sp_cur["mom_failures_after_advice_before_human"]),
                minimum=1,
                ask=ask,
            )
            raw["superpowers"] = sp_section

        elif args is not None and _has_explicit_flags(args):
            if args.mom is not None:
                if args.mom.strip().lower() in {"inherit", "none", ""}:
                    sp_section.pop("mom", None)
                else:
                    p, m = _parse_route_spec(args.mom)
                    sp_section["mom"] = {"provider": p, "model": m}
            if args.alt_mom is not None:
                if args.alt_mom.strip().lower() in {"inherit", "none", ""}:
                    sp_section.pop("mom_fallback", None)
                else:
                    p, m = _parse_route_spec(args.alt_mom)
                    sp_section["mom_fallback"] = {"provider": p, "model": m}
            if args.brainstorming_dir is not None and args.brainstorming_dir.strip():
                sp_section["brainstorming_dir"] = args.brainstorming_dir.strip()
            if args.mom_advice_on_first_review_failure is not None:
                sp_section["mom_advice_on_first_review_failure"] = bool(args.mom_advice_on_first_review_failure)
            if args.timeout is not None:
                if args.timeout < 0.05:
                    raise ValueError("--timeout must be >= 0.05")
                sp_section["mom_advice_timeout_s"] = float(args.timeout)
            if args.max_tokens is not None:
                if args.max_tokens < 32:
                    raise ValueError("--max-tokens must be >= 32")
                sp_section["mom_advice_max_output_tokens"] = int(args.max_tokens)
            if args.worker_fails_before_mom is not None:
                if args.worker_fails_before_mom < 1:
                    raise ValueError("--worker-fails-before-mom must be >= 1")
                sp_section["worker_review_failures_before_mom"] = int(args.worker_fails_before_mom)
            if args.mom_fails_before_human is not None:
                if args.mom_fails_before_human < 1:
                    raise ValueError("--mom-fails-before-human must be >= 1")
                sp_section["mom_failures_after_advice_before_human"] = int(args.mom_fails_before_human)
            raw["superpowers"] = sp_section

    except SetupCancelled:
        say("\nSetup cancelled; no changes written.")
        return 1
    except ValueError as exc:
        say(f"Setup error: {exc}")
        return 1

    eff = config.resolve_effective_mom_routes(raw)
    routes_to_allow: list[tuple[str, str]] = []
    if eff["mom_provider"] and eff["mom_model"]:
        routes_to_allow.append((eff["mom_provider"], eff["mom_model"]))
    if eff["mom_fallback_provider"] and eff["mom_fallback_model"]:
        routes_to_allow.append((eff["mom_fallback_provider"], eff["mom_fallback_model"]))

    if not routes_to_allow and not interactive and not (args is not None and _has_explicit_flags(args)):
        say("No Mom provider/model configured yet. Run `hermes superpowers setup` interactively or `hermes calling-mom setup` first.")
        return 1

    if routes_to_allow:
        _sync_llm_allowlist(raw, routes_to_allow)
    _hermes.save_config(raw)

    summary_routes = ", ".join(f"{p}/{m}" for p, m in routes_to_allow) if routes_to_allow else "(none)"
    say(f"Saved Superpowers config (LLM allowlist: {summary_routes}).")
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
