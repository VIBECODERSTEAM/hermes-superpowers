"""CLI subcommands for ``hermes superpowers {status, doctor, setup}``."""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path
from typing import Any, Callable

try:
    from . import _hermes, activity, bootstrap, config, ohmygame_env
except ImportError:
    import _hermes
    import activity
    import bootstrap
    import config
    import ohmygame_env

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
    sp_setup.add_argument(
        "--ohmygame",
        choices=["on", "off", "true", "false"],
        default=None,
        help="Enable or disable the optional ohmygame-design stage for this profile",
    )
    sp_setup.add_argument("--ohmygame-cli-path", default=None, help="Explicit path to the `omg` binary (blank = auto-detect)")
    sp_setup.add_argument("--ohmygame-shell-path", default=None, help="Explicit POSIX shell / Git Bash path for OhMyGame's built-in agent")
    sp_setup.add_argument(
        "--ohmygame-write-shell-path",
        action="store_true",
        help="Also write shellPath into ~/.pi/agent/settings.json (Pi / OhMyGame built-in agent settings)",
    )
    sp_setup.add_argument("--ohmygame-lan-address", default=None, help="Trusted-LAN IP/host for OhMyGame browser pairing (OMG_LAN_ADDRESS)")
    sp_setup.add_argument("--ohmygame-port", type=int, default=None, help="OhMyGame HTTP browser port (0 = auto-detected)")
    sp_setup.add_argument(
        "--ohmygame-default-classification",
        choices=["ask", "designed", "non-designed"],
        default=None,
        help="Default brainstorming routing classification for this profile (ask | designed | non-designed)",
    )
    sp_setup.add_argument(
        "--ohmygame-provider",
        action="append",
        default=None,
        help="Repeatable provider/gateway spec: ID:on|off[:gateway|provider][:m1,m2]",
    )
    sp_setup.add_argument("--ohmygame-language-model", default=None, help="Default language model PROVIDER/MODEL, or 'chat'/'none' to pick in chat")
    sp_setup.add_argument("--ohmygame-image-model", default=None, help="Default image model PROVIDER/MODEL, or 'none'")
    sp_setup.add_argument("--ohmygame-video-model", default=None, help="Default video model PROVIDER/MODEL, or 'none'")
    sp_setup.add_argument("--ohmygame-3d-model", dest="ohmygame_3d_model", default=None, help="Default 3D model PROVIDER/MODEL, or 'none'")
    sp_setup.add_argument("--ohmygame-audio-model", default=None, help="Default audio model PROVIDER/MODEL, or 'none'")
    sp_setup.add_argument("--ohmygame-plugins", default=None, help="Comma-separated OhMyGame engine/tool plugins (e.g. godot,blender), or 'none'")
    sp_setup.add_argument(
        "--ohmygame-plugin-program",
        action="append",
        default=None,
        help="Repeatable binary path override: PLUGIN=PATH",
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
    for line in ohmygame_env.format_status_lines(sp.get("ohmygame") or {}):
        print(line)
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

    sp = config.load_superpowers_config(raw)
    omg_lines, omg_ok = ohmygame_env.format_doctor_report(sp.get("ohmygame") or {})
    for line in omg_lines:
        print(line)
    if not omg_ok:
        ok = False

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
        "ohmygame",
        "ohmygame_cli_path",
        "ohmygame_shell_path",
        "ohmygame_lan_address",
        "ohmygame_port",
        "ohmygame_default_classification",
        "ohmygame_provider",
        "ohmygame_language_model",
        "ohmygame_image_model",
        "ohmygame_video_model",
        "ohmygame_3d_model",
        "ohmygame_audio_model",
        "ohmygame_plugins",
        "ohmygame_plugin_program",
    )
    return bool(getattr(args, "ohmygame_write_shell_path", False)) or any(
        getattr(args, a, None) is not None for a in flag_attrs
    )


def _parse_ohmygame_provider_spec(spec: str) -> tuple[str, dict[str, Any]]:
    """Parse ``ID:on|off[:gateway|provider][:m1,m2]`` into ``(id, entry)``."""
    parts = [p.strip() for p in str(spec or "").split(":")]
    if len(parts) < 2 or not parts[0]:
        raise ValueError(f"Expected ID:on|off[:gateway|provider][:m1,m2], got: {spec!r}")
    pid = parts[0]
    en_tok = parts[1].lower()
    if en_tok not in {"on", "off", "true", "false"}:
        raise ValueError(f"Invalid enable flag {parts[1]!r} in provider spec {spec!r} (expected on|off)")
    enabled = en_tok in {"on", "true"}
    kind = "gateway" if pid in ohmygame_env.KNOWN_GATEWAY_IDS else "provider"
    models: list[str] = []
    if len(parts) >= 3 and parts[2]:
        p2 = parts[2].lower()
        if p2 in {"gateway", "provider"}:
            kind = p2
            if len(parts) >= 4 and parts[3]:
                models = [m.strip() for m in parts[3].split(",") if m.strip()]
        else:
            models_raw = ":".join(parts[2:])
            models = [m.strip() for m in models_raw.split(",") if m.strip()]
    elif len(parts) >= 4 and parts[3]:
        models = [m.strip() for m in parts[3].split(",") if m.strip()]
    return pid, {
        "enabled": enabled,
        "kind": kind,
        "capabilities": [],
        "enabled_models": models,
    }


def _parse_plugin_program_spec(spec: str) -> tuple[str, str]:
    raw = str(spec or "").strip()
    if "=" not in raw:
        raise ValueError(f"Expected PLUGIN=PATH, got: {raw!r}")
    name, path_val = raw.split("=", 1)
    name, path_val = name.strip(), path_val.strip()
    if not name or not path_val:
        raise ValueError(f"Expected PLUGIN=PATH, got: {raw!r}")
    return name, path_val


def _parse_ohmygame_model_slot(spec: str, *, allow_chat: bool = False) -> dict[str, str]:
    raw = str(spec or "").strip()
    low = raw.lower()
    if not raw or low in {"none", "unset", "-", "clear"} or (allow_chat and low in {"chat", "pick"}):
        return {"provider": "", "model": ""}
    prov, mod = _parse_route_spec(raw)
    return {"provider": prov, "model": mod}


_OMG_PROVIDERS_FOOTER = (
    "Setting: OhMyGame Providers & Active Models (built-in OhMyGame agent).\n"
    "Effect: Connects providers/gateways and enables language, image, video, 3D, and audio models. "
    "Only models enabled here appear in Default Models."
)

_OMG_PLUGINS_CATALOG: tuple[str, ...] = (
    "godot",
    "unity",
    "unreal",
    "cocos",
    "blender",
    "aseprite",
    "tiled",
)


def _prompt_model_checkboxes(
    title: str,
    available_models: list[str],
    selected_models: list[str],
    *,
    display_labels: dict[str, str] | None = None,
    use_menu: bool = False,
    footer: str | None = None,
    ask: Callable[[str], str],
    say: Callable[[str], Any],
) -> list[str]:
    """Interactive checkbox selector (dedicated curses page when use_menu=True; SSH-safe fallback otherwise)."""
    ordered = list(dict.fromkeys([str(m).strip() for m in available_models if str(m).strip()]))
    if not ordered:
        return []
    labels = display_labels or {}
    if use_menu and _hermes.has_menu():
        shown_labels = [labels.get(m, m) for m in ordered]
        pre_selected = [idx for idx, m in enumerate(ordered) if m in set(selected_models)]
        picked_indices = _hermes.checkbox_menu(
            title,
            shown_labels,
            pre_selected,
            search=[f"{m} {labels.get(m, '')}" for m in ordered],
            footer=footer,
        )
        if picked_indices is None:
            return [m for m in ordered if m in set(selected_models)]
        return [ordered[i] for i in picked_indices if 0 <= i < len(ordered)]

    selected = {m for m in selected_models if m in ordered}
    while True:
        say(f"\n    {title} ({len(selected)}/{len(ordered)} selected):")
        for idx, name in enumerate(ordered, 1):
            mark = "x" if name in selected else " "
            shown = labels.get(name, name)
            say(f"      [{mark}] {idx:2d}) {shown}")
        raw = _safe_ask(ask, "    Toggle numbers/ranges (e.g. 1,3-5), 'a'=all, 'n'=none, Enter=done: ").strip().lower()
        if not raw:
            break
        if raw in {"a", "all"}:
            selected = set(ordered)
            continue
        if raw in {"n", "none", "clear"}:
            selected.clear()
            continue
        for part in raw.split(","):
            tok = part.strip()
            if not tok:
                continue
            if "-" in tok:
                bounds = tok.split("-", 1)
                if bounds[0].strip().isdigit() and bounds[1].strip().isdigit():
                    lo, hi = int(bounds[0].strip()), int(bounds[1].strip())
                    if lo > hi:
                        lo, hi = hi, lo
                    for i in range(max(1, lo), min(len(ordered), hi) + 1):
                        m = ordered[i - 1]
                        if m in selected:
                            selected.remove(m)
                        else:
                            selected.add(m)
            elif tok.isdigit():
                i = int(tok)
                if 1 <= i <= len(ordered):
                    m = ordered[i - 1]
                    if m in selected:
                        selected.remove(m)
                    else:
                        selected.add(m)
    return [m for m in ordered if m in selected]


def _prompt_model_table_picker(
    title: str,
    options: list[dict[str, str]],
    current: dict[str, str],
    *,
    allow_chat: bool = False,
    use_menu: bool = False,
    footer: str | None = None,
    ask: Callable[[str], str],
    say: Callable[[str], Any],
) -> dict[str, str]:
    """Select one ``provider/model`` from a numbered table (or dedicated curses page when use_menu=True)."""
    cur_prov = str(current.get("provider") or "").strip()
    cur_mod = str(current.get("model") or "").strip()
    cur_desc = f"{cur_prov}/{cur_mod}" if (cur_prov and cur_mod) else (
        cur_mod or ("pick in chat" if allow_chat else "none")
    )
    none_label = "Pick in OhMyGame chat session (default)" if allow_chat else "None / unset"

    if use_menu and _hermes.has_menu():
        menu_labels: list[str] = []
        menu_vals: list[dict[str, str] | str] = []
        default_idx = 0
        for opt in options:
            p = str(opt.get("provider") or "")
            m = str(opt.get("model") or "")
            lbl = str(opt.get("label") or m)
            if p == cur_prov and m == cur_mod and cur_mod:
                default_idx = len(menu_labels)
            menu_labels.append(lbl)
            menu_vals.append({"provider": p, "model": m})
        menu_labels.append(none_label)
        menu_vals.append({"provider": "", "model": ""})
        if not cur_mod:
            default_idx = len(menu_labels) - 1
        menu_labels.append("Enter PROVIDER/MODEL manually...")
        menu_vals.append("__manual__")
        idx = _hermes.menu(
            f"{title} [current: {cur_desc}]",
            menu_labels,
            default=default_idx,
            footer=footer,
        )
        if idx is None:
            raise SetupCancelled()
        picked_val = menu_vals[idx]
        if picked_val == "__manual__":
            return _prompt_ohmygame_model_slot(
                title, current, allow_chat=allow_chat, use_menu=True, footer=footer, ask=ask
            )
        return dict(picked_val)

    say(f"\n  {title} [current: {cur_desc}]:")
    if options:
        for idx, opt in enumerate(options, 1):
            mark = "*" if (opt.get("provider") == cur_prov and opt.get("model") == cur_mod and cur_mod) else " "
            say(f"    {mark}{idx:2d}) {opt.get('label') or opt.get('model')}")
    else:
        say("    (no models discovered for this category yet)")
    say("      m) Enter PROVIDER/MODEL manually")
    say(f"      0) {none_label}")
    raw = _safe_ask(ask, "  Select option [Enter=keep current]: ").strip()
    if not raw:
        return {"provider": cur_prov, "model": cur_mod} if cur_mod else {"provider": "", "model": ""}
    low = raw.lower()
    if low in {"0", "none", "unset", "-", "clear"} or (allow_chat and low in {"chat", "pick"}):
        return {"provider": "", "model": ""}
    if low == "m":
        return _prompt_ohmygame_model_slot(title, current, allow_chat=allow_chat, ask=ask)
    if raw.isdigit():
        idx = int(raw)
        if 1 <= idx <= len(options):
            picked = options[idx - 1]
            return {"provider": str(picked.get("provider") or ""), "model": str(picked.get("model") or "")}
    # Fall back gracefully if a user or test types PROVIDER/MODEL directly
    if "/" in raw:
        return _parse_ohmygame_model_slot(raw, allow_chat=allow_chat)
    return {"provider": cur_prov, "model": cur_mod} if cur_mod else {"provider": "", "model": ""}


def _prompt_ohmygame_model_slot(
    label: str,
    current: dict[str, str],
    *,
    allow_chat: bool = False,
    use_menu: bool = False,
    footer: str | None = None,
    ask: Callable[[str], str],
) -> dict[str, str]:
    cur_str = f"{current['provider']}/{current['model']}" if (current.get("provider") and current.get("model")) else (
        "pick in chat" if allow_chat else "none"
    )
    if use_menu and _hermes.has_menu():
        entered = _hermes.text_prompt(
            f"{label} (PROVIDER/MODEL)",
            default=f"{current['provider']}/{current['model']}" if (current.get("provider") and current.get("model")) else "",
            footer=footer or "Enter PROVIDER/MODEL, or leave blank to keep current value.",
        )
        if entered is None:
            return dict(current) if (current.get("provider") and current.get("model")) else {"provider": "", "model": ""}
        raw = entered.strip()
    else:
        hint = "PROVIDER/MODEL, 'chat' to pick in chat" if allow_chat else "PROVIDER/MODEL, 'none' to clear"
        raw = _safe_ask(ask, f"{label} ({hint}) [{cur_str}]: ").strip()
    if not raw:
        return dict(current) if (current.get("provider") and current.get("model")) else {"provider": "", "model": ""}
    return _parse_ohmygame_model_slot(raw, allow_chat=allow_chat)


def _run_ohmygame_setup_interactive(
    omg_cur: dict[str, Any],
    *,
    ask: Callable[[str], str],
    say: Callable[[str], Any],
    use_menu: bool = False,
) -> dict[str, Any]:
    """Walk through OhMyGame setup stages (CLI/shell, LAN, Providers + Gateways w/ Option A keys, Defaults, Plugins)."""
    omg = {
        "enabled": True,
        "cli_path": str(omg_cur.get("cli_path") or ""),
        "shell_path": str(omg_cur.get("shell_path") or ""),
        "lan_address": str(omg_cur.get("lan_address") or ""),
        "browser_port": int(omg_cur.get("browser_port") or 0),
        "default_classification": str(omg_cur.get("default_classification") or "ask"),
        "providers": {k: dict(v) for k, v in (omg_cur.get("providers") or {}).items() if isinstance(v, dict)},
        "defaults": {
            cat: dict((omg_cur.get("defaults") or {}).get(cat) or {"provider": "", "model": ""})
            for cat in config.OHMYGAME_MODEL_CATEGORIES
        },
        "plugins": list(omg_cur.get("plugins") or []),
        "plugin_programs": dict(omg_cur.get("plugin_programs") or {}),
    }

    say("\n--- OhMyGame Design Stage Setup (Built-in OhMyGame Agent) ---")

    # Stage 2A: Auto-detect CLI & shell first; if omg is missing, show docs link + check again / deactivate menu
    probe = ohmygame_env.probe_ohmygame_environment(omg)
    while not probe.get("cli_found"):
        say("  [WARN] OhMyGame CLI (`omg`) was not found on this machine.")
        say(f"         Install guide: {ohmygame_env.OHMYGAME_DOCS_URL}")
        say("  1) Check again (after installing `omg`)")
        say("  2) Deactivate OhMyGame and exit setup")
        choice = _safe_ask(ask, "  Select option [1/2]: ").strip() or "1"
        if choice == "2":
            omg["enabled"] = False
            say("  [INFO] OhMyGame stage deactivated; exiting setup.")
            return omg
        if choice == "1":
            probe = ohmygame_env.probe_ohmygame_environment(omg)
            continue
        say("  Please enter 1 or 2.")
    ver = f" ({probe['cli_version']})" if probe.get("cli_version") else ""
    say(f"  [OK] Detected omg: {probe['cli_path']}{ver}")

    resolved_shell = probe.get("shell_path") if probe.get("shell_found") else ohmygame_env.find_shell_path(omg["shell_path"])
    if resolved_shell:
        say(f"  [OK] Detected shell: {resolved_shell}")
    else:
        say("  [WARN] No bash shell found (needed for `omg play` and `omg gen image`).")
        if sys.platform != "win32":
            if _prompt_bool("  Try installing `bash` now via `apt-get install -y bash`?", False, ask):
                ires = ohmygame_env.install_bash_linux()
                if ires.get("ok"):
                    resolved_shell = ires.get("shell_path") or ohmygame_env.find_shell_path("")
                    if resolved_shell:
                        say(f"  [OK] Installed bash: {resolved_shell}")
                else:
                    say(f"  [WARN] Could not install bash: {ires.get('error')}")
        else:
            say("         Install Git for Windows (Git Bash) or enter an existing `bash.exe` path.")
        if not resolved_shell:
            manual_sh = _safe_ask(ask, "  Custom path to `bash` (Enter to skip): ").strip()
            if manual_sh:
                omg["shell_path"] = manual_sh
                resolved_shell = ohmygame_env.find_shell_path(manual_sh)
                if resolved_shell:
                    say(f"  [OK] Detected shell: {resolved_shell}")
                else:
                    say(f"  [WARN] Shell not found at `{manual_sh}`.")

    cur_setting_val = str(probe.get("shell_path_setting") or "")
    cur_setting_src = str(probe.get("shell_path_setting_source") or "")
    if not cur_setting_val:
        cur_setting_val, cur_setting_src = ohmygame_env.read_shell_path_setting()
    if resolved_shell and cur_setting_val == resolved_shell:
        say(f"  [OK] shellPath configured: {cur_setting_val} ({cur_setting_src})")
    else:
        if cur_setting_val:
            say(f"  [INFO] Current shellPath setting: {cur_setting_val} ({cur_setting_src})")
        else:
            say(f"  [INFO] shellPath is not yet defined in {ohmygame_env.pi_settings_path()}")
        if resolved_shell and _prompt_bool(
            f"  Write \"shellPath\": \"{resolved_shell}\" to {ohmygame_env.pi_settings_path()}?",
            True,
            ask,
        ):
            wres = ohmygame_env.write_pi_shell_path(resolved_shell)
            if wres.get("ok"):
                say(f"  [OK] Updated shellPath in {wres['path']}")
            else:
                say(f"  [WARN] Could not update shellPath: {wres.get('error')}")

    if use_menu and _hermes.has_menu():
        cls_labels = [
            "ask — Prompt after brainstorming for each project",
            "designed — Enter OhMyGame graphical design stage first",
            "non-designed — Skip OhMyGame and go straight to planning",
        ]
        cls_vals = ["ask", "designed", "non-designed"]
        cls_default = cls_vals.index(omg["default_classification"]) if omg["default_classification"] in cls_vals else 0
        cls_idx = _hermes.menu(
            "Default brainstorming routing classification",
            cls_labels,
            default=cls_default,
            footer=(
                "Setting: Default Brainstorming Route.\n"
                "Effect: Controls whether new projects enter the OhMyGame UI stage between brainstorming and planning."
            ),
        )
        if cls_idx is None:
            raise SetupCancelled()
        omg["default_classification"] = cls_vals[cls_idx]
    else:
        omg["default_classification"] = _prompt_choice(
            "Default brainstorming routing classification",
            omg["default_classification"],
            config.OHMYGAME_CLASSIFICATIONS,
            ask,
        )

    # Stage 2B: Trusted-LAN pairing (port auto-detected from OhMyGame; default 35847)
    lan_default = omg["lan_address"] or ohmygame_env.detect_lan_ip()
    if use_menu and _hermes.has_menu():
        lan_entered = _hermes.text_prompt(
            "Trusted-LAN host/IP for browser pairing (OMG_LAN_ADDRESS)",
            default=lan_default,
            footer=(
                "Setting: Trusted-LAN Address (OMG_LAN_ADDRESS).\n"
                "Effect: Used to build the OhMyGame browser URL and LAN pairing link on your local network."
            ),
        )
        if lan_entered is None:
            raise SetupCancelled()
        omg["lan_address"] = lan_entered or lan_default
    else:
        omg["lan_address"] = _prompt_str(
            "Trusted-LAN host/IP for browser pairing (OMG_LAN_ADDRESS)",
            lan_default,
            ask,
        )
    omg["browser_port"] = int(omg["browser_port"] or probe.get("engine_port") or ohmygame_env.DEFAULT_BROWSER_PORT)

    dev_count = len(probe.get("devices") or [])
    if probe.get("cli_found") and probe.get("cli_path"):
        if omg["lan_address"] and omg["browser_port"]:
            # Before pairing, `omg serve --port <n>` listens on 127.0.0.1:<n>;
            # `omg device pair` binds the LAN interface (10.10.10.x:<n>).
            lan_open = ohmygame_env.check_tcp_port(omg["lan_address"], omg["browser_port"])
            local_open = lan_open or ohmygame_env.check_tcp_port("127.0.0.1", omg["browser_port"])
            port_ready = local_open
            while not port_ready:
                say(f"\n  [WARN] Port {omg['browser_port']} is not listening on 127.0.0.1 or {omg['lan_address']} yet.")
                for inst in ohmygame_env.format_serve_instructions(
                    omg["lan_address"],
                    omg["browser_port"],
                    idle_timeout=ohmygame_env.DEFAULT_IDLE_TIMEOUT,
                ):
                    say(inst)
                say("\n  Actions in this window:")
                say("  1) Check port again")
                say("  2) Skip pairing for now and continue setup")
                pchoice = _safe_ask(ask, "  Select option [1/2]: ").strip() or "1"
                if pchoice == "2":
                    break
                lan_open = ohmygame_env.check_tcp_port(omg["lan_address"], omg["browser_port"])
                local_open = lan_open or ohmygame_env.check_tcp_port("127.0.0.1", omg["browser_port"])
                port_ready = local_open
            if lan_open:
                say(f"  [OK] Port {omg['lan_address']}:{omg['browser_port']} is open and listening on LAN.")
            elif port_ready:
                say(f"  [OK] Engine listening on 127.0.0.1:{omg['browser_port']} (LAN opens during `omg device pair`).")
        else:
            port_ready = False

        if dev_count:
            if use_menu and _hermes.has_menu():
                pidx = _hermes.menu(
                    f"LAN Browser Pairing ({dev_count} device(s) paired)",
                    ["Keep existing paired devices", "Create a new LAN pairing link"],
                    default=0,
                    footer=(
                        "Setting: OhMyGame LAN Browser Pairing.\n"
                        "Effect: Pairs your PC browser to the OhMyGame web UI over trusted LAN HTTP."
                    ),
                )
                if pidx is None:
                    raise SetupCancelled()
                want_pair = (pidx == 1)
            else:
                say(f"  [OK] Paired LAN devices: {dev_count}")
                want_pair = _prompt_bool("  Create a new LAN pairing link now?", False, ask)
        elif port_ready:
            if use_menu and _hermes.has_menu():
                pidx = _hermes.menu(
                    "LAN Browser Pairing (no devices paired yet)",
                    ["Pair a browser device on LAN now (runs `omg device pair`)", "Skip pairing for now"],
                    default=0,
                    footer=(
                        "Setting: OhMyGame LAN Browser Pairing.\n"
                        "Effect: Generates a 5-minute LAN pairing link to open OhMyGame in your browser."
                    ),
                )
                if pidx is None:
                    raise SetupCancelled()
                want_pair = (pidx == 0)
            else:
                say("  [INFO] No paired LAN devices yet.")
                want_pair = _prompt_bool("  Pair a browser device on your LAN now (runs `omg device pair`)?", True, ask)
        else:
            want_pair = False

        if want_pair:
            pres = ohmygame_env.pair_lan_device(str(probe["cli_path"]), lan_address=omg["lan_address"])
            if pres.get("ok"):
                if pres.get("port") and int(pres["port"]) != omg["browser_port"]:
                    say(f"  [INFO] Pairing reported port {pres['port']} (configured fixed port: {omg['browser_port']}).")
                    omg["browser_port"] = int(pres["port"])
                if pres.get("url"):
                    say("\n  Open this pairing link in your browser (expires in 5 min, trusted LAN HTTP):")
                    say(f"    {pres['url']}")
                elif pres.get("text"):
                    say(f"\n  {pres['text']}")
                _safe_ask(ask, "  Press Enter after opening the link in your browser to verify (or Enter to skip): ")
                say("  Checking paired devices...")
                refreshed = ohmygame_env.list_lan_devices(str(probe["cli_path"]), lan_address=omg["lan_address"])
                if refreshed:
                    say(f"  [OK] Paired LAN devices verified: {len(refreshed)}")
                else:
                    say("  [WARN] No paired device detected yet — check ufw/port and re-run setup when ready.")
            else:
                say(f"  [WARN] Pairing failed: {pres.get('error')}")
                say(
                    "         If OMG_LAN_ADDRESS changed from the running engine, run `omg stop` once first, "
                    "then re-run setup."
                )

    # Stage 2C: Providers & Gateways (live auth + fetch-models + custom provider add)
    say("\nProviders & Gateways (built-in OhMyGame agent uses models connected in Providers):")
    catalog: dict[str, dict[str, Any]] = {}
    for p in probe.get("providers") or []:
        pid = str(p.get("id") or "").strip()
        if pid:
            catalog[pid] = dict(p)
    for pid, existing in omg["providers"].items():
        if pid not in catalog:
            catalog[pid] = {
                "id": pid,
                "name": pid,
                "kind": existing.get("kind") or ("gateway" if pid in ohmygame_env.KNOWN_GATEWAY_IDS else "provider"),
                "configured": False,
                "enabled": bool(existing.get("enabled")),
                "capabilities": list(existing.get("capabilities") or []),
                "models": list(existing.get("enabled_models") or []),
            }
    if not probe.get("cli_found"):
        for gw in ohmygame_env.KNOWN_GATEWAYS:
            catalog.setdefault(gw["id"], {
                "id": gw["id"],
                "name": gw["name"],
                "kind": "gateway",
                "configured": False,
                "enabled": False,
                "capabilities": list(gw["capabilities"]),
                "models": [],
            })

    omg_bin_live = str(probe["cli_path"]) if (probe.get("cli_found") and probe.get("cli_path")) else ""
    raw_probe_models = probe.get("models") if isinstance(probe.get("models"), dict) else {}
    live_media_models = ohmygame_env.fetch_all_media_models(
        omg_bin_live,
        lan_address=omg["lan_address"],
        include_hidden=True,
        fallback_models=raw_probe_models,
    )

    def _collect_provider_models(
        pid: str,
        lang_models: list[str],
        media_by_cat: dict[str, list[dict[str, str]]],
    ) -> tuple[list[str], dict[str, str], dict[str, list[str]]]:
        ordered: list[str] = []
        display_labels: dict[str, str] = {}
        media_hits: dict[str, list[str]] = {}
        for mod in lang_models:
            m = str(mod).strip()
            if m and m not in display_labels:
                ordered.append(m)
                display_labels[m] = f"[language] {m}"
        for cat in ohmygame_env.MEDIA_CATEGORIES:
            for item in media_by_cat.get(cat) or []:
                mp = str(item.get("provider") or "")
                mm = str(item.get("model") or "").strip()
                if not mm:
                    continue
                if ohmygame_env.provider_matches_model(
                    pid,
                    mp,
                    mm,
                    plugin_id=str((catalog.get(pid) or {}).get("plugin") or ""),
                ):
                    media_hits.setdefault(cat, []).append(mm)
                    if mm not in display_labels:
                        ordered.append(mm)
                        tag = f"[{cat}]".ljust(10)
                        display_labels[mm] = f"{tag} {mm}"
        return ordered, display_labels, media_hits

    keys_updated = False
    done_providers: set[str] = set()
    total_models_by_pid: dict[str, int] = {
        pid: len(_collect_provider_models(pid, list(info.get("models") or []), live_media_models)[0])
        for pid, info in catalog.items()
    }
    while True:
        pid_list = list(catalog.keys())
        row_labels: list[str] = []
        row_actions: list[str] = []
        for pid in pid_list:
            info = catalog[pid]
            kind = str(info.get("kind") or ("gateway" if pid in ohmygame_env.KNOWN_GATEWAY_IDS else "provider"))
            existing = omg["providers"].get(pid) or {}
            caps = list(existing.get("capabilities") or info.get("capabilities") or [])
            caps_str = f" [{' · '.join(caps)}]" if caps else ""
            auth_str = "connected" if info.get("configured") else "needs auth"
            sel_count = len(existing.get("enabled_models") or [])
            tot_count = total_models_by_pid.get(pid, 0)
            if pid in done_providers or existing.get("enabled"):
                dis_count = max(0, tot_count - sel_count)
                summary = f" — {sel_count} selected, {dis_count} disabled - DONE" if tot_count else " - DONE"
            else:
                summary = ""
            row_labels.append(f"{pid} ({kind}){caps_str} [{auth_str}]{summary}")
            row_actions.append(pid)

        if use_menu and _hermes.has_menu():
            menu_labels = [*row_labels, "Add custom provider or gateway (Base URL + API key + fetch models)", "Done with providers -> go to Default Models"]
            menu_actions = [*row_actions, "__custom__", "__done__"]
            sel_idx = _hermes.menu(
                "OhMyGame Providers & Gateways",
                menu_labels,
                default=len(menu_labels) - 1,
                footer=_OMG_PROVIDERS_FOOTER,
            )
            if sel_idx is None:
                raise SetupCancelled()
            action = menu_actions[sel_idx]
            if action == "__done__":
                break
            pick = "c" if action == "__custom__" else str(pid_list.index(action) + 1)
        else:
            say("\n  Select a provider/gateway to configure:")
            for idx, rlabel in enumerate(row_labels, 1):
                say(f"    {idx:2d}) {rlabel}")
            say("     c) Add custom provider or gateway (Base URL + API key + fetch models)")
            say("     0) Done with providers -> go to Default Models")
            pick = _safe_ask(ask, "  Select option [0]: ").strip().lower() or "0"
            if pick in {"0", "done", "next", "q"}:
                break
        if pick == "c":
            new_id = _safe_ask(ask, "    Provider/gateway name (e.g. ollama, litellm, my-relay): ").strip()
            if not new_id:
                continue
            default_kind = "gateway" if new_id in ohmygame_env.KNOWN_GATEWAY_IDS else "provider"
            new_kind = _prompt_choice("    Type", default_kind, config.OHMYGAME_PROVIDER_KINDS, ask)
            base_url = _prompt_str("    Base URL (include /v1 if used, blank = built-in endpoint)", "", ask)
            api_proto = _prompt_choice("    API protocol", "openai-completions", ohmygame_env.CUSTOM_API_PROTOCOLS, ask)
            auth_mode = _prompt_choice("    Auth mode", "api_key", ("api_key", "none"), ask)
            caps_raw = _prompt_str("    Capabilities (comma-separated: language,image,video,3d,audio)", "language", ask)
            new_caps = [c.strip().lower() for c in caps_raw.split(",") if c.strip()]
            secret = ""
            if auth_mode == "api_key":
                if _prompt_bool(f"    Enter API key for '{new_id}' now (never saved in config.yaml)?", True, ask):
                    secret = _safe_ask(ask, f"    API key for {new_id}: ").strip()
            discovered: list[str] = []
            if omg_bin_live and base_url:
                fres = ohmygame_env.fetch_provider_models(
                    omg_bin_live,
                    url=base_url,
                    api=api_proto,
                    api_key=secret,
                )
                if fres.get("ok") and fres.get("models"):
                    discovered = fres["models"]
                    say(f"    [OK] Discovered {len(discovered)} model(s).")
                elif fres.get("error"):
                    say(f"    [WARN] Model discovery failed: {fres['error']}")
            if discovered:
                new_models = _prompt_model_checkboxes(
                    f"Enabled models for '{new_id}'",
                    discovered,
                    [],
                    use_menu=use_menu,
                    footer=_OMG_PROVIDERS_FOOTER,
                    ask=ask,
                    say=say,
                )
            else:
                new_models = []
            if omg_bin_live and base_url:
                ares = ohmygame_env.add_custom_provider(
                    omg_bin_live,
                    name=new_id,
                    url=base_url,
                    api=api_proto,
                    auth=auth_mode,
                    models=new_models or None,
                    api_key=secret,
                )
                if ares.get("ok"):
                    keys_updated = True
                    say(f"    [OK] Added custom provider '{new_id}' to OhMyGame.")
                else:
                    say(f"    [WARN] Could not add custom provider '{new_id}': {ares.get('error')}")
            elif omg_bin_live and secret:
                kres = ohmygame_env.set_provider_key(omg_bin_live, new_id, secret)
                if kres.get("ok"):
                    keys_updated = True
                    say(f"    [OK] Key forwarded to OhMyGame credential store for '{new_id}'.")
                else:
                    say(f"    [WARN] Failed to save key for '{new_id}': {kres.get('error')}")
            secret = ""
            entry: dict[str, Any] = {
                "enabled": True,
                "kind": new_kind,
                "capabilities": new_caps,
                "enabled_models": new_models,
            }
            if base_url:
                entry["base_url"] = base_url
            omg["providers"][new_id] = entry
            catalog[new_id] = {
                "id": new_id,
                "name": new_id,
                "kind": new_kind,
                "configured": True,
                "enabled": True,
                "capabilities": new_caps,
                "models": discovered or new_models,
            }
            total_models_by_pid[new_id] = len(discovered or new_models)
            done_providers.add(new_id)
            continue

        if not pick.isdigit() or not (1 <= int(pick) <= len(pid_list)):
            say("  Please enter a provider number, 'c', or '0'.")
            continue

        pid = pid_list[int(pick) - 1]
        info = catalog[pid]
        kind = str(info.get("kind") or ("gateway" if pid in ohmygame_env.KNOWN_GATEWAY_IDS else "provider"))
        existing = omg["providers"].get(pid) or {}
        caps = list(existing.get("capabilities") or info.get("capabilities") or [])
        lang_models = list(dict.fromkeys([*(info.get("models") or [])]))
        combined_models, combined_labels, media_hits = _collect_provider_models(pid, lang_models, live_media_models)
        enabled_models = list(existing.get("enabled_models") or [])
        available_models = list(dict.fromkeys([*combined_models, *enabled_models]))
        enabled = True

        if use_menu and _hermes.has_menu():
            if info.get("configured"):
                auth_menu_labels = [
                    "Replace API key",
                    "OAuth/cloud login (`omg provider login`)",
                    "Keep existing auth (default)",
                    f"Disable '{pid}'",
                ]
                auth_default_idx = 2
                auth_title = f"Configuring {kind} '{pid}' — auth already exists"
            else:
                auth_menu_labels = [
                    "Enter API key",
                    "OAuth/cloud login (`omg provider login`)",
                    "Skip auth for now",
                    f"Disable '{pid}'",
                ]
                auth_default_idx = 0
                auth_title = f"Configuring {kind} '{pid}' — no auth yet"
            aidx = _hermes.menu(
                auth_title,
                auth_menu_labels,
                default=auth_default_idx,
                footer=_OMG_PROVIDERS_FOOTER,
            )
            if aidx is None:
                continue
            auth_choice = str(aidx + 1)
        else:
            say(f"\n  Configuring {kind} '{pid}':")
            if info.get("configured"):
                say(f"    [OK] Auth data / API key already exists for '{pid}'.")
                say(f"    Auth: 1) Replace API key  2) OAuth/cloud login (`omg provider login`)  3) Keep existing auth (default)  4) Disable '{pid}'")
                auth_default = "3"
            else:
                say(f"    [INFO] No auth data configured for '{pid}' yet.")
                say(f"    Auth: 1) Enter API key  2) OAuth/cloud login (`omg provider login`)  3) Skip auth for now  4) Disable '{pid}'")
                auth_default = "1"
            auth_choice = _safe_ask(ask, f"    Select [1/2/3/4] (default {auth_default}): ").strip() or auth_default
        if auth_choice == "4":
            enabled = False
            enabled_models = []
        else:
            refreshed_auth = False
            fetch_err = ""
            if auth_choice == "1":
                if use_menu and _hermes.has_menu():
                    entered_key = _hermes.text_prompt(
                        f"API key for {pid}",
                        default="",
                        footer=_OMG_PROVIDERS_FOOTER,
                    )
                    secret = (entered_key or "").strip()
                else:
                    secret = _safe_ask(ask, f"    API key for {pid}: ").strip()
                if secret and omg_bin_live:
                    kres = ohmygame_env.set_provider_key(omg_bin_live, pid, secret)
                    if kres.get("ok"):
                        keys_updated = True
                        refreshed_auth = True
                        info["configured"] = True
                        say(f"    [OK] Key forwarded to OhMyGame credential store for '{pid}'.")
                        fres = ohmygame_env.fetch_provider_models(omg_bin_live, provider_id=pid, refresh=True)
                        if fres.get("ok") and fres.get("models"):
                            lang_models = list(fres["models"])
                            info["models"] = list(lang_models)
                            say(f"    [OK] Fetched {len(lang_models)} language model(s) from '{pid}'.")
                        elif not fres.get("ok"):
                            fetch_err = str(fres.get("error") or "")
                    else:
                        say(f"    [WARN] Failed to save key for '{pid}': {kres.get('error')}")
                elif secret:
                    say(f"    [INFO] `omg` binary unavailable; run later: omg provider key {pid} \"<API_KEY>\"")
                secret = ""
            elif auth_choice == "2" and omg_bin_live:
                lres = ohmygame_env.run_provider_login(omg_bin_live, pid)
                # Handle OhMyGame's multi-step `omg provider auth-respond <op_id> <prompt_id> <value>` flow
                for _step in range(5):
                    if not lres.get("pending_auth"):
                        break
                    op_id = str(lres.get("op_id") or "")
                    prompt_id = str(lres.get("prompt_id") or "")
                    prompt_text = str(lres.get("text") or "").strip()
                    opts = list(lres.get("options") or [])
                    chosen_val: str | None = None
                    if opts and use_menu and _hermes.has_menu():
                        opt_labels = [f"{val} — {desc}" if desc != val else val for val, desc in opts]
                        opt_labels.append("Cancel login")
                        oidx = _hermes.menu(
                            f"Login step for '{pid}'",
                            opt_labels,
                            default=len(opts) - 1 if any(v == "device_code" for v, _d in opts) else 0,
                            footer=prompt_text,
                        )
                        if oidx is None or oidx == len(opts):
                            ohmygame_env.cancel_provider_auth(omg_bin_live, op_id)
                            lres = {"ok": False, "error": "Login cancelled."}
                            break
                        chosen_val = opts[oidx][0]
                    elif use_menu and _hermes.has_menu():
                        entered = _hermes.text_prompt(
                            f"Login reply for '{pid}'",
                            default="",
                            footer=prompt_text,
                        )
                        if entered is None:
                            ohmygame_env.cancel_provider_auth(omg_bin_live, op_id)
                            lres = {"ok": False, "error": "Login cancelled."}
                            break
                        chosen_val = entered
                    else:
                        say(f"\n  {prompt_text}")
                        chosen_val = _safe_ask(ask, f"    Reply for '{pid}' (blank to cancel): ").strip()
                        if not chosen_val:
                            ohmygame_env.cancel_provider_auth(omg_bin_live, op_id)
                            lres = {"ok": False, "error": "Login cancelled."}
                            break
                    lres = ohmygame_env.respond_provider_auth(omg_bin_live, op_id, prompt_id, chosen_val)

                if lres.get("ok"):
                    def _check_provider_auth() -> bool:
                        check_prov = ohmygame_env.run_omg_json(
                            omg_bin_live, ["provider", "list"], lan_address=omg["lan_address"]
                        )
                        if not check_prov.get("ok"):
                            return True
                        for pitem in ohmygame_env._extract_list(check_prov.get("data"), "providers", "items"):
                            if ohmygame_env._extract_provider_id(pitem) == pid:
                                return ohmygame_env._provider_is_configured(pitem)
                        return False

                    verified_set = _check_provider_auth()
                    if not verified_set and use_menu and _hermes.has_menu():
                        msg = str(lres.get("text") or "Finish the login step in your browser, then check again.")
                        while not verified_set:
                            vidx = _hermes.menu(
                                f"Complete sign-in for '{pid}' in your browser",
                                [
                                    "Check login status again (after entering code / finishing sign-in)",
                                    "Back to Providers list",
                                ],
                                default=0,
                                footer=f"{msg}\n{_OMG_PROVIDERS_FOOTER}",
                            )
                            if vidx != 0:
                                break
                            verified_set = _check_provider_auth()

                    if verified_set:
                        keys_updated = True
                        refreshed_auth = True
                        info["configured"] = True
                        fres = ohmygame_env.fetch_provider_models(omg_bin_live, provider_id=pid, refresh=True)
                        if fres.get("ok") and fres.get("models"):
                            lang_models = list(fres["models"])
                            info["models"] = list(lang_models)
                        elif not fres.get("ok"):
                            fetch_err = str(fres.get("error") or "")
                        say(f"    [OK] Signed in to '{pid}'.")
                    else:
                        msg = str(lres.get("text") or "Finish the login step, then check again.")
                        if not (use_menu and _hermes.has_menu()):
                            say(f"    [WARN] Login for '{pid}' is not complete yet:\n{msg}")
                        continue
                else:
                    err_msg = str(lres.get("error") or "Login failed.")
                    extra_hint = (
                        f"Try running directly in SSH to see full output: omg provider login {pid}"
                    )
                    if use_menu and _hermes.has_menu():
                        _hermes.menu(
                            f"Login failed for '{pid}': {err_msg}",
                            ["Back to Providers list"],
                            default=0,
                            footer=f"{extra_hint}\n{_OMG_PROVIDERS_FOOTER}",
                        )
                    else:
                        say(f"    [WARN] Login failed for '{pid}': {err_msg}")
                        say(f"           {extra_hint}")
                    continue
            elif auth_choice == "3" and omg_bin_live and info.get("configured") and not lang_models:
                fres = ohmygame_env.fetch_provider_models(omg_bin_live, provider_id=pid, refresh=True)
                if fres.get("ok") and fres.get("models"):
                    lang_models = list(fres["models"])
                    info["models"] = list(lang_models)
                elif not fres.get("ok"):
                    fetch_err = str(fres.get("error") or "")

            if refreshed_auth and omg_bin_live:
                live_media_models = ohmygame_env.fetch_all_media_models(
                    omg_bin_live,
                    lan_address=omg["lan_address"],
                    include_hidden=True,
                    fallback_models=live_media_models,
                )

            combined_models, combined_labels, media_hits = _collect_provider_models(pid, lang_models, live_media_models)
            for cat in media_hits:
                if cat not in caps:
                    caps.append(cat)
            available_models = list(dict.fromkeys([*combined_models, *enabled_models]))
            if not media_hits:
                say(f"    [INFO] No media models (image/video/3d/audio) reported for '{pid}' by `omg models --all`.")
            if available_models:
                enabled_models = _prompt_model_checkboxes(
                    f"Enabled models for '{pid}' (language + media)",
                    available_models,
                    enabled_models,
                    display_labels=combined_labels,
                    use_menu=use_menu,
                    footer=_OMG_PROVIDERS_FOOTER,
                    ask=ask,
                    say=say,
                )
            else:
                reason = fetch_err or f"`omg provider fetch-models --provider {pid} --refresh --json` returned 0 models."
                if use_menu and _hermes.has_menu():
                    _hermes.menu(
                        f"No models returned for '{pid}'",
                        ["Back to Providers list"],
                        default=0,
                        footer=(
                            f"Reason: {reason}\n"
                            f"Check in SSH: omg provider fetch-models --provider {pid} --refresh --json\n"
                            + _OMG_PROVIDERS_FOOTER
                        ),
                    )
                else:
                    say(f"    [WARN] No models returned for '{pid}': {reason}")

        total_models_by_pid[pid] = len(available_models)
        entry = {
            "enabled": enabled,
            "kind": kind,
            "capabilities": caps,
            "enabled_models": enabled_models if enabled else [],
        }
        if existing.get("base_url"):
            entry["base_url"] = existing["base_url"]
        if existing.get("api_key_env"):
            entry["api_key_env"] = existing["api_key_env"]
        omg["providers"][pid] = entry
        if enabled:
            done_providers.add(pid)
        else:
            done_providers.discard(pid)

    # Stage 2D: Default models (filter strictly to enabled Stage 2C models; keep language & media separate)
    say("\nDefault OhMyGame models (image required; language defaults to pick in chat session):")
    if omg_bin_live and keys_updated:
        live_media_models = ohmygame_env.fetch_all_media_models(
            omg_bin_live,
            lan_address=omg["lan_address"],
            include_hidden=True,
            fallback_models=live_media_models,
        )

    enabled_provs = [
        (pid, pentry)
        for pid, pentry in omg["providers"].items()
        if isinstance(pentry, dict) and pentry.get("enabled")
    ]
    all_media_ids: set[str] = {
        str(item.get("model") or "").strip().lower()
        for cat_items in live_media_models.values()
        for item in (cat_items or [])
        if str(item.get("model") or "").strip()
    }
    any_provider_selected = any(bool(pentry.get("enabled_models")) for _pid, pentry in enabled_provs)

    for cat, label in (
        ("image", "Default Image model"),
        ("video", "Default Video model (optional)"),
        ("3d", "Default 3D model (optional)"),
        ("audio", "Default Audio model (optional)"),
    ):
        cat_live = list(live_media_models.get(cat) or [])
        if any_provider_selected:
            cat_options = [
                opt for opt in cat_live
                if any(
                    ohmygame_env.provider_matches_model(pid, str(opt.get("provider") or ""), str(opt.get("model") or ""))
                    and str(opt.get("model") or "").strip() in {str(m).strip() for m in (pentry.get("enabled_models") or [])}
                    for pid, pentry in enabled_provs
                )
            ]
        else:
            cat_options = cat_live
        chosen = _prompt_model_table_picker(
            label,
            cat_options,
            omg["defaults"][cat],
            use_menu=use_menu,
            footer=(
                f"Setting: {label} (synced via `omg config set gen.{cat}`).\n"
                "Effect: Sets the default model used for generation in OhMyGame. "
                "Only models enabled in Providers are listed here."
            ),
            ask=ask,
            say=say,
        )
        omg["defaults"][cat] = chosen
        if omg_bin_live and chosen.get("model"):
            cfg_val = chosen["model"] if not chosen.get("provider") else f"{chosen['provider']}/{chosen['model']}"
            cres = ohmygame_env.set_omg_config_value(omg_bin_live, f"gen.{cat}", cfg_val)
            if cres.get("ok"):
                say(f"    [OK] Synced `omg config set gen.{cat} {cfg_val}`")
            else:
                say(f"    [WARN] Could not sync `gen.{cat}`: {cres.get('error')}")

    lang_options: list[dict[str, str]] = []
    for pid, pentry in enabled_provs:
        for mod in (pentry.get("enabled_models") or []):
            mod_s = str(mod).strip()
            if not mod_s or mod_s.lower() in all_media_ids:
                continue
            lang_options.append({"provider": pid, "model": mod_s, "label": f"{pid} / {mod_s}"})
    omg["defaults"]["language"] = _prompt_model_table_picker(
        "Default Language model (optional; 0 = pick in chat)",
        lang_options,
        omg["defaults"]["language"],
        allow_chat=True,
        use_menu=use_menu,
        footer=(
            "Setting: Default Language Model for the built-in OhMyGame agent.\n"
            "Effect: Optional default chat model; choose 'Pick in OhMyGame chat session' to switch models inside chat."
        ),
        ask=ask,
        say=say,
    )

    # Stage 2E: Engine/tool plugins (optional; dedicated checkbox page when use_menu=True, auto-detect binaries)
    if use_menu and _hermes.has_menu():
        plugin_choices = list(dict.fromkeys([*_OMG_PLUGINS_CATALOG, *omg["plugins"]]))
        pre_plug = [idx for idx, p in enumerate(plugin_choices) if p in set(omg["plugins"])]
        picked_plug = _hermes.checkbox_menu(
            "Engine / Tool plugins (optional)",
            plugin_choices,
            pre_plug,
            footer=(
                "Setting: Optional Game Engine & Tool Plugins.\n"
                "Effect: Tracks selected plugins in `superpowers doctor` and auto-detects binaries on PATH."
            ),
        )
        if picked_plug is None:
            raise SetupCancelled()
        omg["plugins"] = [plugin_choices[i] for i in picked_plug if 0 <= i < len(plugin_choices)]
    else:
        say("\nEngine / Tool plugins (optional, e.g. godot, unity, unreal, cocos, blender, aseprite, tiled):")
        plugins_default = ",".join(omg["plugins"])
        plugins_raw = _safe_ask(ask, f"  Desired plugins (comma-separated, 'none' to clear) [{plugins_default}]: ").strip()
        if plugins_raw:
            if plugins_raw.lower() in {"none", "-"}:
                omg["plugins"] = []
            else:
                omg["plugins"] = [p.strip() for p in plugins_raw.split(",") if p.strip()]
    live_plugins_map = {
        str(p.get("name") or p.get("id") or "").strip().lower(): p
        for p in (probe.get("plugins") or [])
        if isinstance(p, dict)
    }
    _plugin_bin_aliases: dict[str, tuple[str, ...]] = {
        "godot": ("godot4", "godot"),
        "unity": ("unity-editor", "unity", "Unity"),
        "unreal": ("UnrealEditor", "UE4Editor", "unreal"),
        "blender": ("blender",),
        "aseprite": ("aseprite",),
        "tiled": ("tiled",),
    }
    new_programs: dict[str, str] = {}
    for pname in omg["plugins"]:
        pl_low = pname.lower()
        cur_prog = str(omg["plugin_programs"].get(pname) or "").strip()

        def _find_plugin_bin(plugin_key: str) -> str:
            for cand in _plugin_bin_aliases.get(plugin_key, (plugin_key,)):
                hit = shutil.which(cand)
                if hit:
                    return hit
            return ""

        # Step 1: Ensure the engine/tool binary is installed BEFORE installing its OhMyGame plugin.
        found_bin = cur_prog if (cur_prog and Path(cur_prog).expanduser().is_file()) else _find_plugin_bin(pl_low)
        if not found_bin and use_menu and _hermes.has_menu():
            install_hint = ohmygame_env.format_plugin_install_instructions(pname)
            while not found_bin:
                widx = _hermes.menu(
                    f"'{pname}' is not installed on this machine yet",
                    [
                        f"Check again (after installing '{pname}' in second SSH window)",
                        f"Skip '{pname}' plugin for now",
                    ],
                    default=0,
                    footer=(
                        f"{install_hint}\n"
                        f"The OhMyGame '{pname}' plugin will only be installed after '{pname}' itself is detected."
                    ),
                )
                if widx is None:
                    raise SetupCancelled()
                if widx != 0:
                    break
                found_bin = _find_plugin_bin(pl_low)

        if found_bin:
            new_programs[pname] = found_bin
            say(f"  [OK]   Detected '{pname}' binary: {found_bin}")
        else:
            say(
                f"  [INFO] '{pname}' binary not found — skipping `omg plugin add {pname}` until '{pname}' is installed."
            )
            say(f"         {ohmygame_env.format_plugin_install_instructions(pname)}")
            continue

        # Step 2: Engine binary is present — now install/enable the OhMyGame plugin if needed.
        lp = live_plugins_map.get(pl_low)
        if lp and lp.get("enabled", True):
            say(f"  [OK]   OhMyGame plugin '{pname}' is installed and enabled.")
        elif lp:
            do_enable = False
            if use_menu and _hermes.has_menu():
                eidx = _hermes.menu(
                    f"OhMyGame plugin '{pname}' is installed but disabled",
                    [f"Enable '{pname}' now (runs `omg plugin enable {pname}`)", "Skip for now"],
                    default=0,
                    footer=(
                        f"Setting: Enable OhMyGame '{pname}' plugin.\n"
                        f"Effect: Connects the detected '{pname}' binary to OhMyGame."
                    ),
                )
                do_enable = (eidx == 0)
            if do_enable and omg_bin_live:
                eres = ohmygame_env.enable_plugin(omg_bin_live, pname)
                if eres.get("ok"):
                    say(f"  [OK]   Enabled OhMyGame plugin '{pname}'.")
                else:
                    say(f"  [WARN] Could not enable OhMyGame plugin '{pname}': {eres.get('error')}")
            else:
                say(f"  [WARN] OhMyGame plugin '{pname}' is installed but disabled — run: omg plugin enable {pname} --json")
        elif omg_bin_live:
            do_install = False
            if use_menu and _hermes.has_menu():
                iidx = _hermes.menu(
                    f"Install OhMyGame plugin '{pname}'?",
                    [f"Install '{pname}' now (runs `omg plugin add {pname}`)", "Skip for now"],
                    default=0,
                    footer=(
                        f"Setting: Install OhMyGame '{pname}' plugin.\n"
                        f"Effect: Adds '{pname}' integration into OhMyGame now that '{found_bin}' is detected."
                    ),
                )
                do_install = (iidx == 0)
            if do_install:
                ires = ohmygame_env.install_plugin(omg_bin_live, pname)
                if ires.get("ok"):
                    say(f"  [OK]   Installed OhMyGame plugin '{pname}'.")
                else:
                    say(f"  [WARN] Could not install OhMyGame plugin '{pname}': {ires.get('error')}")
            else:
                say(f"  [INFO] OhMyGame plugin '{pname}' not installed yet — run in SSH: omg plugin add {pname}")
    omg["plugin_programs"] = new_programs

    return omg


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

    omg_cfg = config.load_superpowers_config(prof_raw).get("ohmygame") or {}
    if omg_cfg.get("enabled"):
        doc_lines, _ = ohmygame_env.format_doctor_report(omg_cfg)
        say("\nOhMyGame Health Check:")
        for line in doc_lines:
            say(f"  {line}")


def _format_setup_summary_lines(
    target_profile: str,
    sp_updates: dict[str, Any],
    cm_mom_label: str,
) -> list[str]:
    """Build grouped, formatted summary lines of all choices selected during setup."""
    lines: list[str] = []
    mom_val = sp_updates.get("mom")
    if isinstance(mom_val, dict) and mom_val.get("provider") and mom_val.get("model"):
        mom_str = f"{mom_val['provider']}/{mom_val['model']}"
    else:
        mom_str = cm_mom_label

    lines.append("Core Superpowers")
    lines.append(f"  Profile              : {target_profile}")
    lines.append(f"  Mom takeover model   : {mom_str}")
    lines.append(
        f"  Failure thresholds   : {sp_updates.get('worker_review_failures_before_mom')} worker / "
        f"{sp_updates.get('mom_failures_after_advice_before_human')} Mom"
    )
    lines.append(f"  DeepSeek off-peak    : {'on' if sp_updates.get('deepseek_offpeak_only') else 'off'}")
    lines.append(f"  Calling Mom verify   : {sp_updates.get('calling_mom_verify_gate')}")

    omg = sp_updates.get("ohmygame") if isinstance(sp_updates.get("ohmygame"), dict) else {}
    lines.append("")
    lines.append("OhMyGame Stage")
    if not omg.get("enabled"):
        lines.append("  Status               : disabled")
        return lines

    lan = str(omg.get("lan_address") or "auto")
    port = int(omg.get("browser_port") or 0)
    url = f"http://{lan}:{port}/p/<project>" if port else f"http://{lan}/p/<project>"
    lines.append(f"  Status               : enabled")
    lines.append(f"  Default routing      : {omg.get('default_classification') or 'ask'}")
    lines.append(f"  Browser URL          : {url}")

    lines.append("")
    lines.append("Providers & Default Models")
    provs = omg.get("providers") if isinstance(omg.get("providers"), dict) else {}
    enabled_provs = [
        (pid, p) for pid, p in provs.items() if isinstance(p, dict) and p.get("enabled")
    ]
    if enabled_provs:
        for pid, p in enabled_provs:
            mcount = len(p.get("enabled_models") or [])
            kind = str(p.get("kind") or "provider")
            lines.append(f"  Provider ({kind:8s})  : {pid} ({mcount} model(s) enabled)")
    else:
        lines.append("  Providers            : (none enabled)")

    defaults = omg.get("defaults") if isinstance(omg.get("defaults"), dict) else {}
    for cat in ("language", "image", "video", "3d", "audio"):
        slot = defaults.get(cat) if isinstance(defaults.get(cat), dict) else {}
        if slot.get("provider") and slot.get("model"):
            val = f"{slot['provider']}/{slot['model']}"
        elif slot.get("model"):
            val = str(slot["model"])
        else:
            val = "pick in chat" if cat == "language" else "(unset)"
        lines.append(f"  Default {cat:8s}     : {val}")

    lines.append("")
    lines.append("Engine / Tool Plugins")
    plugins = list(omg.get("plugins") or [])
    prog_map = omg.get("plugin_programs") if isinstance(omg.get("plugin_programs"), dict) else {}
    if plugins:
        for pname in plugins:
            bpath = str(prog_map.get(pname) or "not detected on PATH")
            lines.append(f"  {pname:21s}: {bpath}")
    else:
        lines.append("  Plugins              : (none selected)")
    return lines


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
                w_def = int(sp_cur["worker_review_failures_before_mom"])
                w_raw = _hermes.text_prompt(
                    "Worker failed reviews before Mom takeover",
                    default=str(w_def),
                    footer=(
                        f"Profile: {target_profile}\n"
                        "Setting: Worker review-failure threshold.\n"
                        "Effect: After this many failed code reviews on a card, Mom takes over with advice."
                    ),
                )
                if w_raw is None:
                    raise SetupCancelled()
                if w_raw.isdigit() and int(w_raw) >= 1:
                    sp_updates["worker_review_failures_before_mom"] = int(w_raw)
                else:
                    sp_updates["worker_review_failures_before_mom"] = w_def

                m_def = int(sp_cur["mom_failures_after_advice_before_human"])
                m_raw = _hermes.text_prompt(
                    "Mom failed reviews (after advice) before human pause",
                    default=str(m_def),
                    footer=(
                        f"Profile: {target_profile}\n"
                        "Setting: Mom review-failure threshold.\n"
                        "Effect: Pauses the card for human review if it fails again this many times after Mom advice."
                    ),
                )
                if m_raw is None:
                    raise SetupCancelled()
                if m_raw.isdigit() and int(m_raw) >= 1:
                    sp_updates["mom_failures_after_advice_before_human"] = int(m_raw)
                else:
                    sp_updates["mom_failures_after_advice_before_human"] = m_def

                ds_def = bool(sp_cur["deepseek_offpeak_only"])
                ds_idx = _hermes.menu(
                    "Defer next DeepSeek worker card during peak hours (Mon-Fri 01-04 & 06-10 UTC)?",
                    ["No — run DeepSeek cards immediately", "Yes — defer during peak hours"],
                    default=1 if ds_def else 0,
                    footer=(
                        f"Profile: {target_profile}\n"
                        "Setting: DeepSeek off-peak scheduling.\n"
                        "Effect: When enabled, holds the next DeepSeek worker card during weekday peak windows."
                    ),
                )
                if ds_idx is None:
                    raise SetupCancelled()
                sp_updates["deepseek_offpeak_only"] = (ds_idx == 1)

                vg_vals = ("auto", "on", "off")
                vg_def = str(sp_cur["calling_mom_verify_gate"])
                vg_idx = _hermes.menu(
                    "Delegate card verify: gate to calling-mom (skip duplicate manual run)",
                    [
                        "auto — Enable when calling-mom is installed",
                        "on — Always delegate verification to calling-mom",
                        "off — Always run verification manually",
                    ],
                    default=vg_vals.index(vg_def) if vg_def in vg_vals else 0,
                    footer=(
                        f"Profile: {target_profile}\n"
                        "Setting: Calling Mom Verify Gate.\n"
                        "Effect: Avoids duplicate verification runs when calling-mom already checks the card."
                    ),
                )
                if vg_idx is None:
                    raise SetupCancelled()
                sp_updates["calling_mom_verify_gate"] = vg_vals[vg_idx]
            else:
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

            omg_cur = dict(sp_cur.get("ohmygame") or {})
            if use_menu and _hermes.has_menu():
                en_idx = _hermes.menu(
                    "Enable OhMyGame graphical design stage (ohmygame-design)?",
                    ["Yes — configure OhMyGame now", "No — skip OhMyGame stage"],
                    default=0 if bool(omg_cur.get("enabled", False)) else 1,
                    footer=(
                        "Setting: OhMyGame Design Stage.\n"
                        "Effect: Adds an interactive graphical design step between brainstorming and planning."
                    ),
                )
                if en_idx is None:
                    raise SetupCancelled()
                enable_omg = (en_idx == 0)
            else:
                enable_omg = _prompt_bool(
                    "Enable OhMyGame graphical design stage (ohmygame-design)?",
                    bool(omg_cur.get("enabled", False)),
                    ask,
                )
            if enable_omg:
                sp_updates["ohmygame"] = _run_ohmygame_setup_interactive(
                    omg_cur, ask=ask, say=say, use_menu=use_menu
                )
            else:
                omg_disabled = dict(omg_cur)
                omg_disabled["enabled"] = False
                sp_updates["ohmygame"] = omg_disabled

            if use_menu and _hermes.has_menu():
                summary_lines = _format_setup_summary_lines(target_profile, sp_updates, cm_mom_label)
                sidx = _hermes.summary_menu(
                    f"Setup Summary — profile: {target_profile}",
                    summary_lines,
                    [
                        "Save configuration and exit setup",
                        "Cancel setup (discard changes)",
                    ],
                    default=0,
                    footer="Review all selected settings above before saving.",
                )
                if sidx != 0:
                    raise SetupCancelled()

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

            omg_flag_attrs = (
                "ohmygame",
                "ohmygame_cli_path",
                "ohmygame_shell_path",
                "ohmygame_lan_address",
                "ohmygame_port",
                "ohmygame_default_classification",
                "ohmygame_provider",
                "ohmygame_language_model",
                "ohmygame_image_model",
                "ohmygame_video_model",
                "ohmygame_3d_model",
                "ohmygame_audio_model",
                "ohmygame_plugins",
                "ohmygame_plugin_program",
            )
            if bool(getattr(args, "ohmygame_write_shell_path", False)) or any(
                getattr(args, a, None) is not None for a in omg_flag_attrs
            ):
                omg_cur = dict(sp_cur.get("ohmygame") or {})
                omg_next: dict[str, Any] = {
                    "enabled": bool(omg_cur.get("enabled", False)),
                    "cli_path": str(omg_cur.get("cli_path") or ""),
                    "shell_path": str(omg_cur.get("shell_path") or ""),
                    "lan_address": str(omg_cur.get("lan_address") or ""),
                    "browser_port": int(omg_cur.get("browser_port") or 0),
                    "default_classification": str(omg_cur.get("default_classification") or "ask"),
                    "providers": {k: dict(v) for k, v in (omg_cur.get("providers") or {}).items() if isinstance(v, dict)},
                    "defaults": {
                        cat: dict((omg_cur.get("defaults") or {}).get(cat) or {"provider": "", "model": ""})
                        for cat in config.OHMYGAME_MODEL_CATEGORIES
                    },
                    "plugins": list(omg_cur.get("plugins") or []),
                    "plugin_programs": dict(omg_cur.get("plugin_programs") or {}),
                }
                if getattr(args, "ohmygame", None) is not None:
                    omg_next["enabled"] = str(args.ohmygame).strip().lower() in {"on", "true"}
                if getattr(args, "ohmygame_cli_path", None) is not None:
                    omg_next["cli_path"] = str(args.ohmygame_cli_path).strip()
                if getattr(args, "ohmygame_shell_path", None) is not None:
                    omg_next["shell_path"] = str(args.ohmygame_shell_path).strip()
                if getattr(args, "ohmygame_write_shell_path", False):
                    target_sh = ohmygame_env.find_shell_path(omg_next["shell_path"])
                    if not target_sh:
                        raise ValueError("Cannot write shellPath: no valid bash shell binary found.")
                    wres = ohmygame_env.write_pi_shell_path(target_sh)
                    if not wres.get("ok"):
                        raise ValueError(str(wres.get("error") or "Failed to write shellPath"))
                if getattr(args, "ohmygame_lan_address", None) is not None:
                    omg_next["lan_address"] = str(args.ohmygame_lan_address).strip()
                if getattr(args, "ohmygame_port", None) is not None:
                    pv = int(args.ohmygame_port)
                    if pv < 0 or pv > 65535:
                        raise ValueError("--ohmygame-port must be between 0 and 65535")
                    omg_next["browser_port"] = pv
                if getattr(args, "ohmygame_default_classification", None) is not None:
                    omg_next["default_classification"] = str(args.ohmygame_default_classification).strip().lower()
                for spec in (getattr(args, "ohmygame_provider", None) or []):
                    pid, entry = _parse_ohmygame_provider_spec(spec)
                    prev = omg_next["providers"].get(pid) or {}
                    if prev.get("capabilities") and not entry.get("capabilities"):
                        entry["capabilities"] = list(prev["capabilities"])
                    if prev.get("base_url"):
                        entry["base_url"] = prev["base_url"]
                    if prev.get("api_key_env"):
                        entry["api_key_env"] = prev["api_key_env"]
                    omg_next["providers"][pid] = entry
                model_flag_map = (
                    ("ohmygame_language_model", "language", True),
                    ("ohmygame_image_model", "image", False),
                    ("ohmygame_video_model", "video", False),
                    ("ohmygame_3d_model", "3d", False),
                    ("ohmygame_audio_model", "audio", False),
                )
                for attr, cat, allow_chat in model_flag_map:
                    val = getattr(args, attr, None)
                    if val is not None:
                        omg_next["defaults"][cat] = _parse_ohmygame_model_slot(val, allow_chat=allow_chat)
                if getattr(args, "ohmygame_plugins", None) is not None:
                    raw_pl = str(args.ohmygame_plugins).strip()
                    omg_next["plugins"] = (
                        []
                        if raw_pl.lower() in {"", "none", "-"}
                        else [p.strip() for p in raw_pl.split(",") if p.strip()]
                    )
                for pspec in (getattr(args, "ohmygame_plugin_program", None) or []):
                    pname, ppath = _parse_plugin_program_spec(pspec)
                    omg_next["plugin_programs"][pname] = ppath
                sp_updates["ohmygame"] = omg_next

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
