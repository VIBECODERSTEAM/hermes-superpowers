"""CLI subcommands for ``hermes superpowers {status, doctor, setup}``."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any, Callable

try:
    from . import _hermes, activity, bootstrap, config
except ImportError:
    import _hermes
    import activity
    import bootstrap
    import config

_SUPERPOWERS_REPO = "https://github.com/VIBECODERSTEAM/hermes-superpowers"
_CALLING_MOM_REPO = "https://github.com/SlyBase/calling-mom"


class SetupCancelled(Exception):
    """ESC in a curses menu, Ctrl+C, or EOF: abort setup without writing config."""


def setup_parser(parser: argparse.ArgumentParser) -> None:
    sub = parser.add_subparsers(dest="superpowers_cmd")
    sub.add_parser("status", help="Show Superpowers config, effective Mom takeover route, and bootstrap sizes")
    sub.add_parser("doctor", help="Verify Hermes Kanban DB, reviewer profile, skills, and Mom escalation route")

    sp_setup = sub.add_parser(
        "setup",
        help="Configure Superpowers for one Hermes profile (review-failure Mom takeover model, thresholds, and health checks)",
    )
    sp_setup.add_argument(
        "--mom",
        default=None,
        help="Review-failure Mom takeover route as PROVIDER/MODEL (or 'inherit' to use calling-mom's Mom)",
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
        "--deepseek-offpeak-only",
        choices=["on", "off", "true", "false"],
        default=None,
        help="Defer next DeepSeek worker card during peak hours (Mon-Fri 01:00-04:00 & 06:00-10:00 UTC) on reviewer exit (default: off)",
    )
    sp_setup.add_argument(
        "--calling-mom-verify-gate",
        choices=["auto", "on", "off", "true", "false"],
        default=None,
        help="Delegate card verify: execution to calling-mom on kanban_complete instead of manual worker runs (auto/on/off; default: auto)",
    )
    sp_setup.add_argument(
        "--non-interactive",
        action="store_true",
        help="Apply flags without interactive prompts",
    )

    sp_log = sub.add_parser(
        "log",
        help="Sync and display the zero-LLM Superpowers execution & escalation log (and refresh the [execution-log] blocked card)",
    )
    sp_log.add_argument("--board", default=None, help="Kanban board slug (defaults to active board)")
    sp_log.add_argument("--project-dir", default=None, help="Explicit project root directory")
    sp_log.add_argument("--sync", action="store_true", help="Backfill existing board events/comments into execution-log.md and refresh the [execution-log] card")
    sp_log.add_argument("--reset-tokens", action="store_true", help="Reset the token usage summary counter to now (non-destructive; keeps DB history)")
    sp_log.add_argument("--tail", type=int, default=25, help="Show the last N log entries (default: 25)")

    sp_diag = sub.add_parser(
        "diagnose",
        help="Run zero-LLM card diagnostics (tokens, timing, verify duplication, isolation checks, and errors.log audit)",
    )
    sp_diag.add_argument(
        "cards",
        nargs="?",
        default=None,
        help="Card selector: number/range ('22', '1-15'), short/full task ID ('640728', 't_640728de'), 'final', or comma-separated mix (default: all executed cards)",
    )
    sp_diag.add_argument("--board", default=None, help="Kanban board slug (defaults to active board)")
    sp_diag.add_argument("--error-tail", type=int, default=400, help="Lines per errors.log to inspect (default: 400)")


def _skills_root() -> Path:
    here = Path(__file__).resolve().parent
    return here / "skills"


def _fmt_route(provider: str, model: str, source: str = "") -> str:
    if not (provider and model):
        return "(unset)"
    suffix = f" ({source})" if source else ""
    return f"{provider} / {model}{suffix}"


def _profile_cmd_prefix(profile: str) -> str:
    return "hermes" if profile == "default" else f"hermes -p {profile}"


def _cmd_status() -> int:
    raw = _hermes.load_config()
    sp = config.load_superpowers_config(raw)
    routes = config.resolve_effective_mom_routes(raw)
    print(f"Superpowers for Hermes (Hermes {_hermes.hermes_version()}, profile: {_hermes.current_profile()})")
    print(f"  Kanban DB boundary : {'ok' if _hermes.has_kanban_db() else f'ERROR ({_hermes.ERROR})'}")
    print(f"  Mom takeover route : {_fmt_route(routes['mom_provider'], routes['mom_model'], routes['mom_source'])}")
    print(f"  Reviewer profile   : {routes['reviewer_profile'] or '(unset)'}")
    print(f"  Project files      : .superpowers/{{attachments,handoffs,inbox,logs}}/")
    print(
        f"  Review escalation  : {sp['worker_review_failures_before_mom']} worker fails -> Mom takeover; "
        f"{sp['mom_failures_after_advice_before_human']} Mom fails after advice -> human pause"
    )
    print(
        f"  DeepSeek off-peak  : {'on (Mon-Fri 01-04 & 06-10 UTC peak)' if sp['deepseek_offpeak_only'] else 'off'}"
    )
    cm_v_on, cm_v_src = config.resolve_calling_mom_verify_gate(raw)
    print(f"  Calling Mom verify : {'on' if cm_v_on else 'off'} ({cm_v_src})")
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

    if routes["mom_model"] and routes["mom_provider"]:
        print(
            f"[OK]   Mom takeover route ready "
            f"({routes['mom_provider']}/{routes['mom_model']}, source: {routes['mom_source']})"
        )
    elif reviewer and _hermes.current_profile() == reviewer:
        print("[OK]   Reviewer profile (no Mom takeover route required)")
    else:
        print("[WARN] Mom model/provider not configured — run `hermes superpowers setup` or `hermes calling-mom setup`")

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
    footer: str | None = None,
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
        menu_kwargs: dict[str, Any] = {"search": labels}
        if footer:
            menu_kwargs["footer"] = footer
        idx = _hermes.menu(title, labels, min(max(0, default), max(0, len(labels) - 1)), **menu_kwargs)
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
    if footer:
        say("")
        for line in footer.splitlines():
            say(f"  {line}")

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
    footer: str | None = None,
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
        footer=footer,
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
        footer=footer,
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


def _prompt_choice(label: str, current: str, choices: tuple[str, ...], ask: Callable[[str], str]) -> str:
    ans = _safe_ask(ask, f"{label} ({'/'.join(choices)}) [{current}]: ").strip().lower()
    if not ans:
        return current
    if ans in {"y", "yes", "true", "1"} and "on" in choices:
        return "on"
    if ans in {"n", "no", "false", "0"} and "off" in choices:
        return "off"
    return ans if ans in choices else current


def _has_explicit_flags(args: Any) -> bool:
    flag_attrs = (
        "mom",
        "worker_fails_before_mom",
        "mom_fails_before_human",
        "deepseek_offpeak_only",
        "calling_mom_verify_gate",
    )
    return any(getattr(args, a, None) is not None for a in flag_attrs)


def _pick_single_profile_interactive(
    profiles: list[str],
    *,
    ask: Callable[[str], str],
    say: Callable[[str], Any],
    use_menu: bool,
) -> str:
    """Single-select one Hermes profile to configure (never touches other profiles)."""
    active = _hermes.current_profile()
    reviewer_names: set[str] = set()
    options: list[tuple[str, str]] = []
    default_idx = 0

    cfgs: dict[str, dict[str, Any]] = {}
    for name in profiles:
        cfg = _hermes.load_profile_config(name) or {}
        cfgs[name] = cfg
        cm_r = config.read_calling_mom_routes(cfg)
        if cm_r["reviewer_profile"]:
            reviewer_names.add(cm_r["reviewer_profile"])

    for idx, name in enumerate(profiles):
        cfg = cfgs[name]
        tags: list[str] = []
        if name == active:
            tags.append("active")
        enabled_list = ((cfg.get("plugins") or {}).get("enabled")) or []
        if isinstance(enabled_list, list) and "superpowers" in enabled_list:
            tags.append("enabled")
        sp_sec = cfg.get("superpowers")
        if isinstance(sp_sec, dict) and sp_sec:
            tags.append("configured")
        if name in reviewer_names:
            tags.append("reviewer")
        suffix = f"  ({', '.join(tags)})" if tags else ""
        options.append((f"{name}{suffix}", name))
        if name == active:
            default_idx = idx

    _, chosen = _pick_option(
        "Select ONE Hermes profile to configure with Superpowers (other profiles will not be modified):",
        options,
        ask=ask,
        say=say,
        default=default_idx,
        none_label=None,
        other_label=None,
        use_menu=use_menu,
    )
    return str(chosen)


def _resolve_target_profile(
    *,
    interactive: bool,
    ask: Callable[[str], str],
    say: Callable[[str], Any],
) -> str:
    """Resolve the single Hermes profile that setup will configure."""
    explicit = _hermes.explicit_cli_profile()
    if explicit:
        return explicit

    if interactive:
        available = _hermes.list_profiles()
        if len(available) > 1:
            use_menu = bool(ask is input and _hermes.has_menu())
            return _pick_single_profile_interactive(available, ask=ask, say=say, use_menu=use_menu)
        if available:
            return available[0]

    return _hermes.current_profile()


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


def _format_cmd_block(heading: str, commands: list[str]) -> str:
    indented = "\n".join(f"           {cmd}" for cmd in commands)
    return f"         {heading}\n\n{indented}"


def _print_setup_recommendations(
    target_profile: str,
    prof_raw: dict[str, Any],
    eff_routes: dict[str, Any],
    *,
    say: Callable[[str], Any],
) -> None:
    """Print read-only health checks & exact indented commands (never mutates other profiles, no '#' comments)."""
    notes: list[str] = []
    prefix = _profile_cmd_prefix(target_profile)

    # 1. Target profile superpowers install/enable status
    if not _hermes.plugin_installed("superpowers", profile=target_profile):
        notes.append(
            f"[WARN] Plugin 'superpowers' is not installed on '{target_profile}'.\n"
            + _format_cmd_block(
                f"To install superpowers on '{target_profile}' run:",
                [f"{prefix} plugins install {_SUPERPOWERS_REPO}"],
            )
        )
    else:
        enabled_list = ((prof_raw.get("plugins") or {}).get("enabled")) or []
        if not (isinstance(enabled_list, list) and "superpowers" in enabled_list):
            notes.append(
                f"[TIP]  Plugin 'superpowers' is not enabled on '{target_profile}'.\n"
                + _format_cmd_block(
                    f"To enable superpowers on '{target_profile}' run:",
                    [f"{prefix} plugins enable superpowers"],
                )
            )

    # 2. Reviewer profile checks (read-only recommendations)
    reviewer_name = eff_routes["reviewer_profile"] or "reviewer"
    if not _hermes.profile_exists(reviewer_name):
        notes.append(
            f"[WARN] Independent reviewer profile '{reviewer_name}' was not found (required for strict [review] plans).\n"
            + _format_cmd_block(
                f"To create and configure '{reviewer_name}' run:",
                [
                    f"hermes profile create {reviewer_name} --no-alias",
                    f"hermes -p {reviewer_name} config set model.provider <provider> --force",
                    f"hermes -p {reviewer_name} config set model.default <strong-model> --force",
                    f"hermes -p {reviewer_name} plugins install {_SUPERPOWERS_REPO}",
                ],
            )
            + "\n\n"
            + _format_cmd_block(
                f"To install mnemosyne on '{reviewer_name}' (optional) run:",
                [
                    "mnemosyne-hermes install",
                    f"hermes -p {reviewer_name} config set memory.provider mnemosyne",
                ],
            )
        )
    else:
        if not _hermes.plugin_installed("superpowers", profile=reviewer_name):
            notes.append(
                f"[WARN] Reviewer profile '{reviewer_name}' does not have 'superpowers' installed.\n"
                + _format_cmd_block(
                    f"To install superpowers on '{reviewer_name}' run:",
                    [f"hermes -p {reviewer_name} plugins install {_SUPERPOWERS_REPO}"],
                )
            )
        if not _hermes.plugin_installed("mnemosyne", profile=reviewer_name):
            notes.append(
                f"[TIP]  Reviewer profile '{reviewer_name}' does not have 'mnemosyne' installed.\n"
                + _format_cmd_block(
                    f"To install mnemosyne on '{reviewer_name}' run:",
                    [
                        "mnemosyne-hermes install",
                        f"hermes -p {reviewer_name} config set memory.provider mnemosyne",
                    ],
                )
            )
        if _hermes.plugin_installed("calling-mom", profile=reviewer_name):
            notes.append(
                f"[WARN] Plugin 'calling-mom' is installed on reviewer profile '{reviewer_name}'.\n"
                + _format_cmd_block(
                    f"To uninstall calling-mom from '{reviewer_name}' run:",
                    [f"hermes -p {reviewer_name} plugins remove calling-mom"],
                )
            )

    # 3. calling-mom checks on target profile (skipped if target profile itself is the reviewer profile)
    if target_profile.strip().lower() != reviewer_name.strip().lower():
        if not _hermes.plugin_installed("calling-mom", profile=target_profile):
            notes.append(
                f"[WARN] Plugin 'calling-mom' is not installed on '{target_profile}'.\n"
                + _format_cmd_block(
                    f"To install and configure calling-mom on '{target_profile}' run:",
                    [
                        f"{prefix} plugins install {_CALLING_MOM_REPO}",
                        f"{prefix} calling-mom setup",
                    ],
                )
            )
        else:
            cm = config.read_calling_mom_routes(prof_raw)
            missing_models: list[str] = []
            if not (cm["mom_provider"] and cm["mom_model"]):
                missing_models.append("Mom")
            if not (cm["mom_fallback_provider"] and cm["mom_fallback_model"]):
                missing_models.append("Alt Mom")
            if not (cm["olymp_provider"] and cm["olymp_model"]):
                missing_models.append("Olymp")

            if missing_models:
                sp_mom = (prof_raw.get("superpowers") or {}).get("mom") or {}
                hint_flags = ""
                if sp_mom.get("provider") and sp_mom.get("model"):
                    hint_flags += f" --mom {sp_mom['provider']}/{sp_mom['model']}"
                blocks = [
                    _format_cmd_block(
                        f"To configure calling-mom on '{target_profile}' interactively run:",
                        [f"{prefix} calling-mom setup"],
                    )
                ]
                if hint_flags:
                    blocks.append(
                        _format_cmd_block(
                            f"To configure calling-mom on '{target_profile}' pre-filled from superpowers.mom run:",
                            [f"{prefix} calling-mom setup{hint_flags}"],
                        )
                    )
                notes.append(
                    f"[WARN] Plugin 'calling-mom' is installed on '{target_profile}' but missing model configuration for: "
                    f"{', '.join(missing_models)}.\n" + "\n\n".join(blocks)
                )

    if notes:
        say("\nRecommendations & Health Check (no other profiles were modified):")
        for item in notes:
            say(f"  {item}\n")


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
        target_profile = _resolve_target_profile(interactive=interactive, ask=ask, say=say)
        prof_raw = dict(_hermes.load_profile_config(target_profile) or {})
        sp_cur = config.load_superpowers_config(prof_raw)
        cm_routes = config.read_calling_mom_routes(prof_raw)

        _UNSET = object()
        sp_updates: dict[str, Any] = {}

        if interactive:
            with _hermes.scope_profile(target_profile):
                providers = _hermes.list_providers(prof_raw)
            use_menu = bool(ask is input and _hermes.has_menu())
            model_picker_footer = (
                f"Profile: {target_profile}\n"
                "Mom chosen here is used for repeated code-review failure takeover only "
                "and does NOT modify calling_mom's config.\n"
                "Choose 'Inherit from calling-mom' to reuse this profile's existing calling_mom Mom model."
            )
            if not use_menu:
                say(f"\nSuperpowers setup -> profile: {target_profile}")

            cur_sp_mom = sp_cur.get("mom") or {}
            cm_mom_label = (
                f"Inherit from calling-mom ({cm_routes['mom_provider']}/{cm_routes['mom_model']})"
                if (cm_routes["mom_provider"] and cm_routes["mom_model"])
                else "Inherit from calling-mom (not set yet)"
            )
            mom_prov, mom_mod = _pick_route_interactive(
                "Review-failure Mom takeover model (used when a card fails code review repeatedly)",
                providers=providers,
                current_provider=str(cur_sp_mom.get("provider") or ""),
                current_model=str(cur_sp_mom.get("model") or ""),
                none_label=cm_mom_label,
                default_to_none=not (cur_sp_mom.get("provider") and cur_sp_mom.get("model")),
                ask=ask,
                say=say,
                use_menu=use_menu,
                footer=model_picker_footer,
            )
            sp_updates["mom"] = {"provider": mom_prov, "model": mom_mod} if (mom_prov and mom_mod) else _UNSET
            if use_menu:
                say(f"\nSuperpowers setup -> profile: {target_profile}")
                say(f"  Review-failure Mom takeover : {f'{mom_prov}/{mom_mod}' if (mom_prov and mom_mod) else cm_mom_label}")

            try:
                sys.stdout.flush()
            except Exception:
                pass
            say("\nOptional Superpowers settings (press Enter to keep default):")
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
            sp_updates["deepseek_offpeak_only"] = _prompt_bool(
                "Defer next DeepSeek worker card during peak hours (Mon-Fri 01-04 & 06-10 UTC)",
                bool(sp_cur["deepseek_offpeak_only"]),
                ask=ask,
            )
            sp_updates["calling_mom_verify_gate"] = _prompt_choice(
                "Delegate card verify: gate to calling-mom (skip duplicate manual run)",
                str(sp_cur["calling_mom_verify_gate"]),
                ("auto", "on", "off"),
                ask=ask,
            )

        elif args is not None and _has_explicit_flags(args):
            if args.mom is not None:
                if args.mom.strip().lower() in {"inherit", "none", ""}:
                    sp_updates["mom"] = _UNSET
                else:
                    p, m = _parse_route_spec(args.mom)
                    sp_updates["mom"] = {"provider": p, "model": m}
            if args.worker_fails_before_mom is not None:
                if args.worker_fails_before_mom < 1:
                    raise ValueError("--worker-fails-before-mom must be >= 1")
                sp_updates["worker_review_failures_before_mom"] = int(args.worker_fails_before_mom)
            if args.mom_fails_before_human is not None:
                if args.mom_fails_before_human < 1:
                    raise ValueError("--mom-fails-before-human must be >= 1")
                sp_updates["mom_failures_after_advice_before_human"] = int(args.mom_fails_before_human)
            if getattr(args, "deepseek_offpeak_only", None) is not None:
                sp_updates["deepseek_offpeak_only"] = str(args.deepseek_offpeak_only).strip().lower() in {"on", "true"}
            if getattr(args, "calling_mom_verify_gate", None) is not None:
                raw_v = str(args.calling_mom_verify_gate).strip().lower()
                sp_updates["calling_mom_verify_gate"] = (
                    "on" if raw_v in {"on", "true"} else ("off" if raw_v in {"off", "false"} else "auto")
                )

    except SetupCancelled:
        say("\nSetup cancelled; no changes written.")
        return 1
    except ValueError as exc:
        say(f"Setup error: {exc}")
        return 1

    if sp_updates:
        prof_sp = dict(prof_raw.get("superpowers") or {}) if isinstance(prof_raw.get("superpowers"), dict) else {}
        for legacy_key in (
            "mom_advice_on_first_review_failure",
            "mom_advice_timeout_s",
            "mom_advice_max_output_tokens",
            "mom_fallback",
        ):
            prof_sp.pop(legacy_key, None)
        for k, v in sp_updates.items():
            if v is _UNSET:
                prof_sp.pop(k, None)
            else:
                prof_sp[k] = v
        prof_raw["superpowers"] = prof_sp

    eff = config.resolve_effective_mom_routes(prof_raw)
    if not (eff["mom_provider"] and eff["mom_model"]) and not interactive and not (args is not None and _has_explicit_flags(args)):
        say(
            f"Profile '{target_profile}': no Mom provider/model configured yet. "
            "Run `hermes superpowers setup` interactively or `hermes calling-mom setup` first."
        )
        return 1

    _hermes.save_profile_config(prof_raw, profile=target_profile)

    eff_sp = config.load_superpowers_config(prof_raw)
    eff_mom_str = (
        f"{eff['mom_provider']}/{eff['mom_model']} ({eff['mom_source']})"
        if (eff["mom_provider"] and eff["mom_model"])
        else "(unset)"
    )
    offpeak_str = "on" if eff_sp["deepseek_offpeak_only"] else "off"
    cm_v_on, cm_v_src = config.resolve_calling_mom_verify_gate(prof_raw, profile=target_profile)
    cm_v_str = f"{'on' if cm_v_on else 'off'} ({cm_v_src})"
    say(
        f"Saved Superpowers config for profile '{target_profile}' "
        f"(Mom takeover: {eff_mom_str}; "
        f"thresholds: {eff_sp['worker_review_failures_before_mom']} worker / "
        f"{eff_sp['mom_failures_after_advice_before_human']} Mom; "
        f"DeepSeek off-peak only: {offpeak_str}; "
        f"Calling Mom verify gate: {cm_v_str})."
    )

    if interactive:
        _print_setup_recommendations(target_profile, prof_raw, eff, say=say)

    return 0


def _cmd_setup(args: Any | None = None) -> int:
    return run_setup(args)


def _cmd_log(args: Any | None = None) -> int:
    board = getattr(args, "board", None) if args is not None else None
    project_dir = getattr(args, "project_dir", None) if args is not None else None
    do_sync = bool(getattr(args, "sync", False)) if args is not None else False
    do_reset_tokens = bool(getattr(args, "reset_tokens", False)) if args is not None else False
    tail_n = max(1, int(getattr(args, "tail", 25) or 25)) if args is not None else 25

    if do_reset_tokens:
        res = activity.reset_token_usage(board=board, project_dir=project_dir)
    else:
        res = activity.sync_board_log(board=board, project_dir=project_dir) if do_sync else None
    if res is None:
        if not _hermes.has_kanban_db():
            print("Hermes Kanban DB unavailable.")
            return 1
        with _hermes.connect_board(board) as conn:
            resolved = activity.resolve_project_dir(conn, explicit_project_dir=project_dir)
        if resolved is None or not (resolved / ".superpowers" / "logs" / "execution-log.md").is_file():
            res = activity.sync_board_log(board=board, project_dir=project_dir)
        else:
            res = {
                "ok": True,
                "log_path": str(resolved / ".superpowers" / "logs" / "execution-log.md"),
                "project_dir": str(resolved),
                "events_synced": 0,
            }

    if not res.get("ok"):
        print(f"Superpowers log error: {res.get('error')}")
        return 1

    log_path = Path(res["log_path"])
    print(f"Execution log : {log_path}")
    if res.get("log_card_id"):
        print(f"Log card ID   : {res['log_card_id']} (blocked [execution-log] card on board '{board or 'default'}')")
    if res.get("events_synced"):
        print(f"Synced events : {res['events_synced']}")
    tok_rows = res.get("token_usage")
    if tok_rows is not None:
        print("")
        for line in activity._format_token_usage_markdown(
            tok_rows, since_ts=float(res.get("token_usage_since_ts") or 0.0)
        ):
            print(line)
    else:
        print("")
    if log_path.is_file():
        lines = log_path.read_text(encoding="utf-8", errors="ignore").splitlines()
        for line in lines[-tail_n:]:
            print(line)
    return 0


def _cmd_diagnose(args: Any | None = None) -> int:
    cards = getattr(args, "cards", None) if args is not None else None
    board = getattr(args, "board", None) if args is not None else None
    error_tail = int(getattr(args, "error_tail", 400) or 400) if args is not None else 400
    report = activity.diagnose_board(cards=cards, board=board, error_tail=error_tail)
    print(activity.format_diagnose_report(report))
    return 0 if report.get("ok") else 1


def handle_cli(args: Any) -> int:
    cmd = getattr(args, "superpowers_cmd", None) or "status"
    if cmd == "doctor":
        return _cmd_doctor()
    if cmd == "setup":
        return _cmd_setup(args)
    if cmd == "log":
        return _cmd_log(args)
    if cmd == "diagnose":
        return _cmd_diagnose(args)
    return _cmd_status()
