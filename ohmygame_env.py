"""Pure-stdlib read-only probing and secret-safe key forwarding for the OhMyGame CLI (`omg`)."""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

try:
    from . import state
except ImportError:
    import state

OHMYGAME_DOCS_URL = "https://www.ohmygame.ai/docs"
MEDIA_CATEGORIES: tuple[str, ...] = ("image", "video", "3d", "audio")
ALL_MODEL_CATEGORIES: tuple[str, ...] = ("language", "image", "video", "3d", "audio")

# Gateways shown in OhMyGame Settings > Providers > Gateways.
KNOWN_GATEWAYS: tuple[dict[str, Any], ...] = (
    {"id": "openrouter", "name": "OpenRouter", "kind": "gateway", "capabilities": ["language", "image", "video"]},
    {"id": "opencode-zen", "name": "OpenCode Zen", "kind": "gateway", "capabilities": ["language"]},
    {"id": "opencode-go", "name": "OpenCode Go", "kind": "gateway", "capabilities": ["language"]},
    {"id": "vercel-ai-gateway", "name": "Vercel AI Gateway", "kind": "gateway", "capabilities": ["language"]},
    {"id": "cloudflare-ai-gateway", "name": "Cloudflare AI Gateway", "kind": "gateway", "capabilities": ["language"]},
)
KNOWN_GATEWAY_IDS: frozenset[str] = frozenset(g["id"] for g in KNOWN_GATEWAYS)


def find_omg_binary(cli_path: str = "") -> str | None:
    """Locate the ``omg`` executable from explicit config, ``PATH``, or ``~/.local/bin/omg``."""
    explicit = str(cli_path or "").strip()
    if explicit:
        p = Path(explicit).expanduser()
        return str(p) if p.is_file() else None
    found = shutil.which("omg")
    if found:
        return found
    for cand in (
        Path.home() / ".local" / "bin" / "omg",
        Path.home() / ".local" / "bin" / "omg.exe",
    ):
        if cand.is_file():
            return str(cand)
    return None


def find_shell_path(shell_path: str = "") -> str | None:
    """Locate a POSIX shell (Git Bash on Windows or ``bash`` on POSIX) required by OhMyGame's built-in agent."""
    explicit = str(shell_path or "").strip()
    if explicit:
        p = Path(explicit).expanduser()
        return str(p) if p.is_file() else None

    found = shutil.which("bash")
    if found:
        return found

    if os.name == "nt":
        local_app = os.environ.get("LOCALAPPDATA", "")
        candidates: list[Path] = [
            Path(r"C:\Program Files\Git\bin\bash.exe"),
            Path(r"C:\Program Files (x86)\Git\bin\bash.exe"),
        ]
        if local_app:
            la = Path(local_app)
            candidates.append(la / "Programs" / "Git" / "bin" / "bash.exe")
            tools_dir = la / "hermes" / "tools"
            if tools_dir.is_dir():
                for child in sorted(tools_dir.glob("git-*/bin/bash.exe"), reverse=True):
                    candidates.append(child)
        for cand in candidates:
            if cand.is_file():
                return str(cand)
        return None

    for posix_cand in (Path("/bin/bash"), Path("/usr/bin/bash"), Path("/bin/sh")):
        if posix_cand.is_file():
            return str(posix_cand)
    return None


def pi_settings_path() -> Path:
    """Return the global Pi / OhMyGame built-in agent ``settings.json`` path."""
    override = os.environ.get("PI_CODING_AGENT_DIR", "").strip()
    if override:
        return Path(override).expanduser() / "settings.json"
    return Path.home() / ".pi" / "agent" / "settings.json"


def _candidate_shell_settings_paths() -> list[Path]:
    paths: list[Path] = [pi_settings_path()]
    omg_home = os.environ.get("OMG_HOME", "").strip()
    paths.append((Path(omg_home).expanduser() if omg_home else (Path.home() / ".ohmygame")) / "settings.json")
    return paths


def read_shell_path_setting() -> tuple[str, str]:
    """Read ``shellPath`` from Pi / OhMyGame ``settings.json``; returns ``(value, source_path)``."""
    for cand in _candidate_shell_settings_paths():
        if not cand.is_file():
            continue
        try:
            data = json.loads(cand.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict):
            val = str(data.get("shellPath") or "").strip()
            if val:
                return val, str(cand)
    return "", ""


def write_pi_shell_path(shell_path: str, settings_path: Path | None = None) -> dict[str, Any]:
    """Atomically set ``shellPath`` in Pi / OhMyGame ``settings.json`` while preserving existing keys."""
    raw = str(shell_path or "").strip()
    if not raw or not Path(raw).expanduser().is_file():
        return {"ok": False, "error": f"Shell binary not found at: {raw!r}"}
    target = settings_path or pi_settings_path()
    data: dict[str, Any] = {}
    if target.is_file():
        try:
            loaded = json.loads(target.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = dict(loaded)
        except (OSError, ValueError):
            return {"ok": False, "error": f"Cannot parse existing JSON in {target}"}
    data["shellPath"] = raw
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".omg-settings-", suffix=".tmp", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, target)
    except Exception as exc:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        return {"ok": False, "error": f"Failed to write {target}: {exc}"}
    return {"ok": True, "path": str(target), "shellPath": raw}


def install_bash_linux(*, timeout_s: float = 120.0) -> dict[str, Any]:
    """Install ``bash`` on Debian/Ubuntu via ``apt-get`` when running with package-install rights."""
    if os.name == "nt":
        return {"ok": False, "error": "Automatic bash install is for Linux/Ubuntu only; install Git for Windows."}
    apt = shutil.which("apt-get")
    if not apt:
        return {"ok": False, "error": "apt-get not found; install bash with your OS package manager."}
    if hasattr(os, "geteuid") and os.geteuid() != 0:
        return {
            "ok": False,
            "error": "Package installation requires admin privileges — run `apt-get install -y bash` in an elevated terminal, then re-run setup.",
        }
    try:
        proc = subprocess.run([apt, "install", "-y", "bash"], timeout=timeout_s, shell=False)
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"bash install timed out after {timeout_s:g}s"}
    except OSError as exc:
        return {"ok": False, "error": f"Failed to run bash installer: {exc}"}
    if proc.returncode != 0:
        return {"ok": False, "returncode": proc.returncode, "error": f"Installer exited with code {proc.returncode}"}
    found = find_shell_path("")
    return {"ok": True, "shell_path": found or ""}


def detect_lan_ip() -> str:
    """Best-effort detection of the primary outbound LAN IPv4 address (no packets sent)."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("10.255.255.255", 1))
        ip = str(sock.getsockname()[0] or "").strip()
        if ip and not ip.startswith("127."):
            return ip
    except OSError:
        return ""
    finally:
        sock.close()
    return ""


def _headless_env(lan_address: str = "") -> dict[str, str]:
    env = dict(os.environ)
    env["OMG_NO_BROWSER"] = "1"
    if lan_address:
        env["OMG_LAN_ADDRESS"] = str(lan_address).strip()
    return env


def run_omg_json(
    omg_bin: str,
    sub_args: list[str],
    *,
    timeout_s: float = 8.0,
    lan_address: str = "",
) -> dict[str, Any]:
    """Run ``<omg_bin> <sub_args...> --json`` headless and return sanitized JSON data."""
    argv = [omg_bin, *sub_args, "--json"]
    try:
        proc = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            shell=False,
            env=_headless_env(lan_address),
        )
    except FileNotFoundError:
        return {"ok": False, "error": f"omg binary not found: {omg_bin}"}
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"omg command timed out after {timeout_s:g}s"}
    except OSError as exc:
        return {"ok": False, "error": f"Failed to run omg: {exc}"}

    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()
        return {"ok": False, "returncode": proc.returncode, "error": err[:240]}

    raw = (proc.stdout or "").strip()
    if not raw:
        return {"ok": True, "data": {}}
    try:
        parsed = json.loads(raw)
    except ValueError:
        return {"ok": False, "error": "omg returned malformed JSON output"}
    return {"ok": True, "data": state.strip_secret_fields(parsed)}


def set_provider_key(
    omg_bin: str,
    provider_id: str,
    api_key: str,
    *,
    timeout_s: float = 10.0,
) -> dict[str, Any]:
    """Forward an API key to OhMyGame's credential store via ``omg provider key`` (never logs or echoes the key)."""
    prov = str(provider_id or "").strip()
    secret = str(api_key or "").strip()
    if not prov or not secret:
        return {"ok": False, "error": "Provider ID and API key are required."}
    try:
        proc = subprocess.run(
            [omg_bin, "provider", "key", prov, secret],
            capture_output=True,
            text=True,
            timeout=timeout_s,
            shell=False,
            env=_headless_env(),
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"omg provider key timed out after {timeout_s:g}s"}
    except OSError as exc:
        safe_msg = str(exc).replace(secret, "[REDACTED]")
        return {"ok": False, "error": safe_msg[:240]}

    if proc.returncode != 0:
        raw_err = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()
        safe_err = raw_err.replace(secret, "[REDACTED]")
        return {"ok": False, "returncode": proc.returncode, "error": safe_err[:240]}
    return {"ok": True, "provider": prov}


def pair_lan_device(
    omg_bin: str,
    *,
    lan_address: str = "",
    timeout_s: float = 10.0,
) -> dict[str, Any]:
    """Run ``OMG_LAN_ADDRESS=<lan> omg device pair --json`` and extract pairing URL, port, and text."""
    res = run_omg_json(omg_bin, ["device", "pair"], timeout_s=timeout_s, lan_address=lan_address)
    if not res.get("ok"):
        return {"ok": False, "error": str(res.get("error") or "Failed to generate pairing link")}
    raw = res.get("data")
    text = ""
    if isinstance(raw, dict) and isinstance(raw.get("result"), dict):
        text = str(raw["result"].get("text") or "").strip()
    data = _unwrap_omg_data(raw)
    url = ""
    port = 0
    if isinstance(data, dict):
        for key in ("url", "pairUrl", "pairingUrl", "pair_url", "pairing_url"):
            cand = str(data.get(key) or "").strip()
            if cand:
                url = cand
                break
        if data.get("port"):
            try:
                port = int(data["port"])
            except (TypeError, ValueError):
                port = 0
    if not url and text:
        for tok in text.split():
            if tok.startswith("http://") or tok.startswith("https://"):
                url = tok.strip("()[]<>.,")
                break
    if url and not port:
        try:
            parsed = urlparse(url)
            if parsed.port:
                port = int(parsed.port)
        except ValueError:
            port = 0
    return {"ok": True, "url": url, "port": port, "text": text}


def list_lan_devices(
    omg_bin: str,
    *,
    lan_address: str = "",
    timeout_s: float = 8.0,
) -> list[dict[str, Any]]:
    """Query ``omg device list --json`` and return paired LAN device entries."""
    dev = run_omg_json(omg_bin, ["device", "list"], timeout_s=timeout_s, lan_address=lan_address)
    if not dev.get("ok"):
        return []
    return _extract_list(dev.get("data"), "devices", "items")


def _unwrap_omg_data(data: Any) -> Any:
    """Unwrap OhMyGame v1 envelope ``{"ok": true, "result": {"data": ..., "text": ...}}``."""
    if isinstance(data, dict) and isinstance(data.get("result"), dict):
        inner = data["result"]
        if "data" in inner:
            return inner["data"]
        return inner
    return data


def _extract_list(data: Any, *keys: str) -> list[dict[str, Any]]:
    unwrapped = _unwrap_omg_data(data)
    if isinstance(unwrapped, list):
        return [item for item in unwrapped if isinstance(item, dict)]
    if isinstance(unwrapped, dict):
        for k in keys:
            val = unwrapped.get(k)
            if isinstance(val, list):
                return [item for item in val if isinstance(item, dict)]
    return []


def _extract_provider_id(item: dict[str, Any]) -> str:
    return str(item.get("id") or item.get("slug") or item.get("provider") or item.get("name") or "").strip()


def _provider_is_configured(item: dict[str, Any]) -> bool:
    for key in ("configured", "connected", "has_key", "hasKey", "ready"):
        if key in item:
            return bool(item[key])
    status = str(item.get("status") or "").strip().lower()
    if status in {"ready", "connected", "configured", "ok", "active"}:
        return True
    if status in {"missing_key", "unconfigured", "configuration_required", "disconnected", "disabled"}:
        return False
    return False


def _probe_version(omg_bin: str) -> str:
    try:
        proc = subprocess.run(
            [omg_bin, "--version"],
            capture_output=True,
            text=True,
            timeout=5.0,
            shell=False,
            env=_headless_env(),
        )
        if proc.returncode == 0:
            return (proc.stdout or proc.stderr or "").strip().splitlines()[0][:64]
    except Exception:
        pass
    return ""


def probe_ohmygame_environment(omg_cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """Perform read-only probing of OhMyGame CLI, shell, engine, LAN devices, providers, models, plugins, and account."""
    cfg = omg_cfg if isinstance(omg_cfg, dict) else {}
    omg_bin = find_omg_binary(str(cfg.get("cli_path") or ""))
    shell_bin = find_shell_path(str(cfg.get("shell_path") or ""))
    lan_addr = str(cfg.get("lan_address") or "")

    shell_setting_val, shell_setting_src = read_shell_path_setting()
    shell_setting_valid = bool(shell_setting_val and Path(shell_setting_val).expanduser().is_file())

    probe: dict[str, Any] = {
        "cli_found": bool(omg_bin),
        "cli_path": omg_bin,
        "cli_version": "",
        "shell_found": bool(shell_bin),
        "shell_path": shell_bin,
        "shell_path_setting": shell_setting_val,
        "shell_path_setting_source": shell_setting_src,
        "shell_path_setting_valid": shell_setting_valid,
        "engine_running": False,
        "engine_port": 0,
        "devices": [],
        "providers": [],
        "models": {cat: [] for cat in MEDIA_CATEGORIES},
        "plugins": [],
        "account": {"signed_in": False},
        "errors": [],
    }
    if not omg_bin:
        return probe

    probe["cli_version"] = _probe_version(omg_bin)

    st = run_omg_json(omg_bin, ["status"], lan_address=lan_addr)
    if st.get("ok") and isinstance(st.get("data"), dict):
        raw_st = st["data"]
        d = _unwrap_omg_data(raw_st)
        if isinstance(d, dict):
            probe["engine_running"] = bool(
                d.get("running")
                or str(d.get("status") or "").lower() in {"running", "ok", "online"}
                or (raw_st.get("ok") is True and (d.get("pid") or d.get("engineVersion")))
            )
            if d.get("engineVersion") and not probe["cli_version"]:
                probe["cli_version"] = str(d["engineVersion"])[:64]
            raw_port = d.get("port") or d.get("httpPort") or d.get("http_port") or 0
            try:
                probe["engine_port"] = int(raw_port)
            except (TypeError, ValueError):
                probe["engine_port"] = 0
            if d.get("home"):
                probe["omg_home"] = str(d["home"])
    elif st.get("error"):
        probe["errors"].append(f"status: {st['error']}")

    dev = run_omg_json(omg_bin, ["device", "list"], lan_address=lan_addr)
    if dev.get("ok"):
        probe["devices"] = _extract_list(dev.get("data"), "devices", "items")

    prov = run_omg_json(omg_bin, ["provider", "list"], lan_address=lan_addr)
    if prov.get("ok"):
        raw_provs = _extract_list(prov.get("data"), "providers", "items")
        normalized_provs: list[dict[str, Any]] = []
        for item in raw_provs:
            pid = _extract_provider_id(item)
            if not pid:
                continue
            raw_kind = str(item.get("kind") or item.get("type") or "").strip().lower()
            kind = "gateway" if (raw_kind == "gateway" or pid in KNOWN_GATEWAY_IDS) else "provider"
            caps = item.get("capabilities") if isinstance(item.get("capabilities"), list) else []
            models_raw = item.get("models") if isinstance(item.get("models"), list) else []
            models = [
                str(m.get("id") or m.get("name") or "") if isinstance(m, dict) else str(m)
                for m in models_raw
            ]
            models = [m for m in models if m]
            normalized_provs.append({
                "id": pid,
                "name": str(item.get("name") or pid),
                "kind": kind,
                "configured": _provider_is_configured(item),
                "enabled": bool(item.get("enabled", _provider_is_configured(item))),
                "capabilities": [str(c).strip().lower() for c in caps if str(c).strip()],
                "models": models,
            })
        probe["providers"] = normalized_provs

    for cat in MEDIA_CATEGORIES:
        mres = run_omg_json(omg_bin, ["models", cat], lan_address=lan_addr)
        if mres.get("ok"):
            probe["models"][cat] = _extract_list(mres.get("data"), "models", "items", cat)

    plug = run_omg_json(omg_bin, ["plugin", "list"], lan_address=lan_addr)
    if plug.get("ok"):
        probe["plugins"] = _extract_list(plug.get("data"), "plugins", "items")

    acct = run_omg_json(omg_bin, ["account", "status"], lan_address=lan_addr)
    if acct.get("ok") and isinstance(acct.get("data"), dict):
        ad = _unwrap_omg_data(acct["data"])
        if isinstance(ad, dict):
            probe["account"] = {
                "signed_in": bool(ad.get("signed_in") or ad.get("signedIn") or ad.get("authenticated")),
            }

    return probe


def format_status_lines(omg_cfg: dict[str, Any]) -> list[str]:
    """Compact summary lines for ``hermes superpowers status``."""
    if not omg_cfg.get("enabled"):
        return ["  OhMyGame stage     : disabled (run `hermes superpowers setup` to enable)"]

    defaults = omg_cfg.get("defaults") or {}
    lang = defaults.get("language") or {}
    lang_str = f"{lang['provider']}/{lang['model']}" if (lang.get("provider") and lang.get("model")) else "(pick in chat)"
    img = defaults.get("image") or {}
    img_str = f"{img['provider']}/{img['model']}" if (img.get("provider") and img.get("model")) else "(unset)"

    providers = omg_cfg.get("providers") or {}
    enabled_provs = [pid for pid, p in providers.items() if isinstance(p, dict) and p.get("enabled")]
    gw_count = sum(
        1 for pid in enabled_provs
        if str((providers.get(pid) or {}).get("kind") or "") == "gateway" or pid in KNOWN_GATEWAY_IDS
    )
    host = omg_cfg.get("lan_address") or "auto"
    port = int(omg_cfg.get("browser_port") or 0)
    endpoint = f"{host}:{port}" if port else f"{host} (auto port)"
    plugins = omg_cfg.get("plugins") or []

    return [
        f"  OhMyGame stage     : enabled (default routing: {omg_cfg.get('default_classification') or 'ask'}, endpoint: {endpoint})",
        f"  OhMyGame providers : {len(enabled_provs)} enabled ({gw_count} gateway) | language: {lang_str} | image: {img_str}",
        f"  OhMyGame plugins   : {', '.join(plugins) if plugins else '(none)'}",
    ]


def format_doctor_report(
    omg_cfg: dict[str, Any],
    *,
    probe: dict[str, Any] | None = None,
) -> tuple[list[str], bool]:
    """Format read-only OhMyGame health checks for ``hermes superpowers doctor``.

    Returns ``(lines, ok)`` where ``ok`` is ``False`` only on hard failures (e.g. ``omg`` binary missing while enabled).
    """
    if not omg_cfg.get("enabled"):
        return (["[INFO] OhMyGame stage disabled (run `hermes superpowers setup` to enable)"], True)

    if probe is None:
        probe = probe_ohmygame_environment(omg_cfg)

    lines: list[str] = []
    ok = True

    # 1. CLI & Engine
    if not probe.get("cli_found"):
        lines.append(f"[FAIL] OhMyGame CLI (`omg`) not found — install from {OHMYGAME_DOCS_URL} and verify with `omg --version`")
        ok = False
    else:
        ver = f" ({probe['cli_version']})" if probe.get("cli_version") else ""
        lines.append(f"[OK]   OhMyGame CLI found: {probe.get('cli_path')}{ver}")
        if probe.get("engine_running"):
            ep = int(probe.get("engine_port") or 0)
            port_note = f" on port {ep}" if ep else ""
            lines.append(f"[OK]   OhMyGame engine running{port_note}")
        else:
            lines.append("[WARN] OhMyGame engine is not running (auto-starts on first `omg` command or run `omg status`)")

    # 2. POSIX Shell (bash on Ubuntu/Linux or Git Bash on Windows) & shellPath setting
    if probe.get("shell_found"):
        lines.append(f"[OK]   OhMyGame shell (Git Bash / bash) found: {probe.get('shell_path')}")
    else:
        install_hint = (
            "Install Git Bash (Windows) or set `shellPath` in OhMyGame Settings."
            if os.name == "nt"
            else "Install bash (`sudo apt-get install -y bash`) or set `shellPath` in OhMyGame Settings."
        )
        lines.append(
            f"[WARN] No POSIX shell found for OhMyGame built-in agent (needed for `omg play` / `omg gen image`). {install_hint}"
        )

    sp_val = str(probe.get("shell_path_setting") or "").strip()
    sp_src = str(probe.get("shell_path_setting_source") or "").strip()
    if sp_val:
        if probe.get("shell_path_setting_valid"):
            lines.append(f"[OK]   OhMyGame shellPath configured: {sp_val} ({sp_src})")
        else:
            lines.append(
                f"[WARN] OhMyGame shellPath points to missing file: {sp_val} ({sp_src}) — "
                "run `hermes superpowers setup --ohmygame-shell-path /bin/bash --ohmygame-write-shell-path`"
            )
    elif "shell_path_setting" in probe:
        default_bash = probe.get("shell_path") or ("/bin/bash" if os.name != "nt" else "<Git Bash path>")
        lines.append(
            f"[WARN] OhMyGame shellPath is not defined in {pi_settings_path()} — "
            f"run `hermes superpowers setup` (recommended: {default_bash})"
        )

    # 3. LAN & Browser access
    lan = str(omg_cfg.get("lan_address") or "").strip()
    cfg_port = int(omg_cfg.get("browser_port") or 0)
    eff_port = cfg_port or int(probe.get("engine_port") or 0)
    devices = probe.get("devices") or []
    if lan and eff_port:
        lines.append(f"[OK]   OhMyGame browser URL: http://{lan}:{eff_port}/p/<project>")
    elif lan:
        lines.append(f"[INFO] OhMyGame LAN host: {lan} (port auto-detected once engine runs)")
    else:
        lines.append("[WARN] OhMyGame LAN address not configured (set `lan_address` in setup or pass OMG_LAN_ADDRESS)")
    if devices:
        lines.append(f"[OK]   OhMyGame paired LAN devices: {len(devices)}")
    elif probe.get("cli_found"):
        pair_hint = f"OMG_LAN_ADDRESS={lan or '<hermes-ip>'} omg device pair --json"
        lines.append(f"[WARN] No paired LAN devices — pair your browser with: {pair_hint}")

    # 4. Providers & Gateways (built-in OhMyGame agent uses connected Providers)
    cfg_providers = omg_cfg.get("providers") or {}
    probe_provs = {str(p.get("id") or ""): p for p in (probe.get("providers") or []) if isinstance(p, dict)}
    enabled_cfg_provs = [pid for pid, p in cfg_providers.items() if isinstance(p, dict) and p.get("enabled")]
    if not enabled_cfg_provs:
        if probe_provs:
            ready_cnt = sum(1 for p in probe_provs.values() if p.get("configured"))
            lines.append(f"[INFO] OhMyGame providers in config: none selected ({ready_cnt} configured in `omg`)")
        else:
            lines.append("[WARN] No OhMyGame providers or gateways enabled (run `hermes superpowers setup` or `omg provider list`)")
    else:
        for pid in enabled_cfg_provs:
            p_cfg = cfg_providers[pid]
            kind = str(p_cfg.get("kind") or ("gateway" if pid in KNOWN_GATEWAY_IDS else "provider"))
            label = f"{pid} ({kind})"
            api_env = str(p_cfg.get("api_key_env") or "").strip()
            env_note = ""
            if api_env:
                env_note = f" [env {api_env}: {'set' if os.environ.get(api_env) else 'missing'}]"
            p_live = probe_provs.get(pid)
            if p_live and p_live.get("configured"):
                lines.append(f"[OK]   OhMyGame {label} ready{env_note}")
            elif probe.get("cli_found"):
                lines.append(
                    f"[WARN] OhMyGame {label} missing credentials{env_note} — run: omg provider key {pid} \"<API_KEY>\""
                )
            else:
                lines.append(f"[INFO] OhMyGame {label} configured in Hermes{env_note}")

    # 5. Default Models (language optional / pick in chat; image required; video/3d/audio optional)
    defaults = omg_cfg.get("defaults") or {}
    lang = defaults.get("language") or {}
    if lang.get("provider") and lang.get("model"):
        lines.append(f"[OK]   OhMyGame default language model: {lang['provider']}/{lang['model']} (built-in OhMyGame agent)")
    else:
        lines.append("[INFO] OhMyGame default language model: pick in chat session (built-in OhMyGame agent)")

    img = defaults.get("image") or {}
    if img.get("provider") and img.get("model"):
        lines.append(f"[OK]   OhMyGame default image model: {img['provider']}/{img['model']}")
    else:
        lines.append("[WARN] OhMyGame default image model is unset (required for visual generation in ohmygame-design)")

    for cat in ("video", "3d", "audio"):
        slot = defaults.get(cat) or {}
        if slot.get("provider") and slot.get("model"):
            lines.append(f"[OK]   OhMyGame default {cat} model: {slot['provider']}/{slot['model']}")
        else:
            lines.append(f"[INFO] OhMyGame default {cat} model: unset (optional)")

    # 6. Plugins & binary overrides
    desired_plugins = list(omg_cfg.get("plugins") or [])
    plugin_programs = dict(omg_cfg.get("plugin_programs") or {})
    live_plugins = {
        str(p.get("name") or p.get("id") or "").strip().lower(): p
        for p in (probe.get("plugins") or [])
        if isinstance(p, dict)
    }
    for pname in desired_plugins:
        lp = live_plugins.get(pname.lower())
        if lp and lp.get("enabled", True):
            lines.append(f"[OK]   OhMyGame plugin '{pname}' installed and enabled")
        elif lp:
            lines.append(f"[WARN] OhMyGame plugin '{pname}' installed but disabled — run: omg plugin enable {pname} --json")
        elif probe.get("cli_found"):
            lines.append(f"[WARN] OhMyGame plugin '{pname}' not installed — run: omg plugin add {pname}")
        else:
            lines.append(f"[INFO] OhMyGame plugin '{pname}' configured")
        prog = plugin_programs.get(pname)
        if prog:
            if Path(prog).expanduser().is_file():
                lines.append(f"[OK]   OhMyGame plugin '{pname}' binary: {prog}")
            else:
                lines.append(f"[WARN] OhMyGame plugin '{pname}' binary not found at: {prog}")

    # 7. Account (informational only)
    acct = probe.get("account") or {}
    if probe.get("cli_found"):
        lines.append(
            f"[INFO] OhMyGame account: {'signed in' if acct.get('signed_in') else 'signed out (optional — use BYOK providers or run `omg account login`)'}"
        )

    return (lines, ok)
