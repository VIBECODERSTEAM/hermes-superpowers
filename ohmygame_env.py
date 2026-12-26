"""Pure-stdlib read-only probing and secret-safe key forwarding for the OhMyGame CLI (`omg`)."""

from __future__ import annotations

import json
import os
import re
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
DEFAULT_BROWSER_PORT = 35847
DEFAULT_IDLE_TIMEOUT = 0
MEDIA_CATEGORIES: tuple[str, ...] = ("image", "video", "3d", "audio")
ALL_MODEL_CATEGORIES: tuple[str, ...] = ("language", "image", "video", "3d", "audio")
CUSTOM_API_PROTOCOLS: tuple[str, ...] = (
    "openai-completions",
    "openai-responses",
    "anthropic-messages",
    "google-generative-ai",
    "openai-images",
)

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


def check_tcp_port(host: str, port: int, *, timeout_s: float = 1.0) -> bool:
    """Return True when a TCP listener accepts connections at ``host:port``."""
    h = str(host or "").strip()
    try:
        p = int(port)
    except (TypeError, ValueError):
        return False
    if not h or p <= 0 or p > 65535:
        return False
    try:
        with socket.create_connection((h, p), timeout=timeout_s):
            return True
    except OSError:
        return False


def format_serve_instructions(
    lan_address: str,
    port: int,
    *,
    idle_timeout: int = DEFAULT_IDLE_TIMEOUT,
) -> list[str]:
    """Return copy-paste commands to open the firewall port and run ``omg serve`` on a fixed port."""
    host = str(lan_address or "<hermes-ip>").strip()
    parts = host.split(".")
    subnet = f"{parts[0]}.{parts[1]}.{parts[2]}.0/24" if len(parts) == 4 and all(x.isdigit() for x in parts) else "<lan-subnet>/24"
    return [
        "  Open a second SSH window and run these commands there:",
        f"  a) Allow LAN port {port} in ufw (run with admin rights):",
        f"     ufw allow from {subnet} to any port {port} proto tcp comment 'OhMyGame LAN'",
        "  b) Stop any auto-started random-port engine:",
        "     omg stop",
        f"  c) Start OhMyGame on fixed port {port} (idle-timeout {idle_timeout}):",
        f"     OMG_LAN_ADDRESS={host} OMG_NO_BROWSER=1 omg serve --port {port} --idle-timeout {idle_timeout}",
    ]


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
            stdin=subprocess.DEVNULL,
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
            stdin=subprocess.DEVNULL,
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
    timeout_s: float = 5.0,
) -> list[dict[str, Any]]:
    """Query ``omg device list --json`` and return paired LAN device entries."""
    dev = run_omg_json(omg_bin, ["device", "list"], timeout_s=timeout_s, lan_address=lan_address)
    if not dev.get("ok"):
        return []
    return _extract_list(dev.get("data"), "devices", "items")


def set_provider_enabled(
    omg_bin: str,
    provider_id: str,
    enabled: bool,
    *,
    timeout_s: float = 10.0,
) -> dict[str, Any]:
    """Enable or disable a provider in OhMyGame while keeping its key and models."""
    prov = str(provider_id or "").strip()
    if not prov:
        return {"ok": False, "error": "Provider ID is required."}
    sub_args = ["provider", "enable", prov] if enabled else ["provider", "enable", prov, "--off"]
    res = run_omg_json(omg_bin, sub_args, timeout_s=timeout_s)
    if res.get("ok"):
        return {"ok": True, "provider": prov, "enabled": enabled}
    return {"ok": False, "error": str(res.get("error") or "Failed to update provider state")}


def set_provider_url(
    omg_bin: str,
    provider_id: str,
    url: str,
    *,
    timeout_s: float = 10.0,
) -> dict[str, Any]:
    """Set or clear a custom Base URL for a built-in language provider via ``omg provider url``."""
    prov = str(provider_id or "").strip()
    if not prov:
        return {"ok": False, "error": "Provider ID is required."}
    try:
        proc = subprocess.run(
            [omg_bin, "provider", "url", prov, str(url or "").strip()],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            shell=False,
            env=_headless_env(),
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"omg provider url timed out after {timeout_s:g}s"}
    except OSError as exc:
        return {"ok": False, "error": str(exc)[:240]}
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()
        return {"ok": False, "returncode": proc.returncode, "error": err[:240]}
    return {"ok": True, "provider": prov, "url": str(url or "").strip()}


def parse_auth_respond_prompt(output: str) -> dict[str, Any] | None:
    """Parse ``Reply with: omg provider auth-respond <op_id> <prompt_id> <value>`` from omg output."""
    text = str(output or "")
    m = re.search(r"auth-respond\s+([0-9a-zA-Z_-]+)\s+([0-9a-zA-Z_-]+)", text)
    if not m:
        return None
    op_id, prompt_id = m.group(1), m.group(2)
    options: list[tuple[str, str]] = []
    opt_line = re.search(r"Options:\s*(.+)", text)
    if opt_line:
        raw_opts = opt_line.group(1).strip().rstrip(".")
        for part in raw_opts.split(","):
            pm = re.match(r"\s*([a-zA-Z0-9_.-]+)\s*\((.+)\)", part)
            if pm:
                options.append((pm.group(1).strip(), pm.group(2).strip()))
            else:
                tok = part.strip()
                if tok:
                    options.append((tok, tok))
    return {
        "op_id": op_id,
        "prompt_id": prompt_id,
        "options": options,
        "text": text.strip(),
    }


def run_provider_login(
    omg_bin: str,
    provider_id: str,
    *,
    method: str = "",
    timeout_s: float = 60.0,
) -> dict[str, Any]:
    """Run ``omg provider login <provider>`` and detect multi-step ``auth-respond`` prompts."""
    prov = str(provider_id or "").strip()
    if not prov:
        return {"ok": False, "error": "Provider ID is required."}
    argv = [omg_bin, "provider", "login", prov]
    if method:
        argv.extend(["--method", method])
    try:
        proc = subprocess.run(
            argv,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            shell=False,
            env=_headless_env(),
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"omg provider login timed out after {timeout_s:g}s"}
    except OSError as exc:
        return {"ok": False, "error": str(exc)[:240]}
    combined = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
    pending = parse_auth_respond_prompt(combined)
    if pending:
        return {
            "ok": False,
            "pending_auth": True,
            "provider": prov,
            "text": combined,
            **pending,
        }
    if proc.returncode != 0:
        err = combined or f"Login exited with code {proc.returncode}"
        return {"ok": False, "returncode": proc.returncode, "error": err[:240], "text": combined}
    return {"ok": True, "provider": prov, "text": combined}


def respond_provider_auth(
    omg_bin: str,
    op_id: str,
    prompt_id: str,
    value: str,
    *,
    timeout_s: float = 120.0,
) -> dict[str, Any]:
    """Answer an active prompt from ``omg provider login`` via ``omg provider auth-respond``."""
    try:
        proc = subprocess.run(
            [omg_bin, "provider", "auth-respond", str(op_id), str(prompt_id), str(value)],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            shell=False,
            env=_headless_env(),
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"omg provider auth-respond timed out after {timeout_s:g}s"}
    except OSError as exc:
        return {"ok": False, "error": str(exc)[:240]}
    combined = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
    pending = parse_auth_respond_prompt(combined)
    if pending:
        return {"ok": False, "pending_auth": True, "text": combined, **pending}
    if proc.returncode != 0:
        err = combined or f"auth-respond exited with code {proc.returncode}"
        return {"ok": False, "returncode": proc.returncode, "error": err[:240], "text": combined}
    return {"ok": True, "text": combined}


def cancel_provider_auth(omg_bin: str, op_id: str, *, timeout_s: float = 10.0) -> None:
    """Best-effort cancellation of an in-progress ``omg provider login`` operation."""
    try:
        subprocess.run(
            [omg_bin, "provider", "auth-cancel", str(op_id)],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            shell=False,
            env=_headless_env(),
        )
    except Exception:
        pass


def fetch_provider_models(
    omg_bin: str,
    *,
    provider_id: str = "",
    url: str = "",
    api: str = "",
    api_key: str = "",
    refresh: bool = False,
    timeout_s: float = 20.0,
) -> dict[str, Any]:
    """Fetch live models via ``omg provider fetch-models --json`` (redacting any key on error)."""
    sub_args = ["provider", "fetch-models"]
    if provider_id:
        sub_args.extend(["--provider", str(provider_id).strip()])
    if url:
        sub_args.extend(["--url", str(url).strip()])
    if api:
        sub_args.extend(["--api", str(api).strip()])
    secret = str(api_key or "").strip()
    if secret:
        sub_args.extend(["--key", secret])
    if refresh:
        sub_args.append("--refresh")
    res = run_omg_json(omg_bin, sub_args, timeout_s=timeout_s)
    if not res.get("ok"):
        err = str(res.get("error") or "Failed to fetch models")
        if secret:
            err = err.replace(secret, "[REDACTED]")
        return {"ok": False, "error": err[:240]}
    raw_data = _unwrap_omg_data(res.get("data"))
    models: list[str] = []
    raw_list: Any = None
    if isinstance(raw_data, list):
        raw_list = raw_data
    elif isinstance(raw_data, dict):
        for key in ("models", "items", "data", "discoveredModels", "catalog", "list", "available"):
            cand = raw_data.get(key)
            if isinstance(cand, list):
                raw_list = cand
                break
        if raw_list is None:
            raw_list = []
    if isinstance(raw_list, list):
        for item in raw_list:
            mid = str(item.get("id") or item.get("model") or item.get("name") or "") if isinstance(item, dict) else str(item or "")
            mid = mid.strip()
            if mid and mid not in models:
                models.append(mid)
    return {"ok": True, "models": models}


def add_custom_provider(
    omg_bin: str,
    *,
    name: str,
    url: str,
    api: str = "openai-completions",
    auth: str = "api_key",
    models: list[str] | None = None,
    api_key: str = "",
    timeout_s: float = 20.0,
) -> dict[str, Any]:
    """Add or update a custom provider via ``omg provider add`` (``shell=False``, key redacted on error)."""
    clean_name = str(name or "").strip()
    clean_url = str(url or "").strip()
    if not clean_name or not clean_url:
        return {"ok": False, "error": "Provider name and Base URL are required."}
    argv = [omg_bin, "provider", "add", clean_name, clean_url]
    if models:
        argv.extend([str(m).strip() for m in models if str(m).strip()])
    argv.extend(["--api", str(api or "openai-completions").strip()])
    argv.extend(["--auth", str(auth or "api_key").strip()])
    secret = str(api_key or "").strip()
    if secret:
        argv.extend(["--key", secret])
    try:
        proc = subprocess.run(
            argv,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            shell=False,
            env=_headless_env(),
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"omg provider add timed out after {timeout_s:g}s"}
    except OSError as exc:
        safe = str(exc).replace(secret, "[REDACTED]") if secret else str(exc)
        return {"ok": False, "error": safe[:240]}
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()
        if secret:
            err = err.replace(secret, "[REDACTED]")
        return {"ok": False, "returncode": proc.returncode, "error": err[:240]}
    return {"ok": True, "name": clean_name, "url": clean_url}


def get_omg_config_defaults(
    omg_bin: str,
    *,
    lan_address: str = "",
    timeout_s: float = 8.0,
) -> dict[str, str]:
    """Parse ``omg config list`` for ``gen.image``, ``gen.video``, ``gen.3d``, and ``gen.audio``."""
    out: dict[str, str] = {cat: "" for cat in MEDIA_CATEGORIES}
    try:
        proc = subprocess.run(
            [omg_bin, "config", "list"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            shell=False,
            env=_headless_env(lan_address),
        )
    except Exception:
        return out
    if proc.returncode != 0:
        return out
    for line in (proc.stdout or "").splitlines():
        if "=" not in line:
            continue
        k, _, rest = line.partition("=")
        key = k.strip()
        if not key.startswith("gen."):
            continue
        cat = key[4:]
        if cat not in out:
            continue
        val = rest.strip()
        if val.endswith("(default)"):
            val = val[:-9].strip()
        if val.startswith("(unset"):
            val = ""
        out[cat] = val
    return out


def set_omg_config_value(
    omg_bin: str,
    key: str,
    value: str,
    *,
    timeout_s: float = 10.0,
) -> dict[str, Any]:
    """Set a global OhMyGame setting via ``omg config set <key> <value>``."""
    k = str(key or "").strip()
    v = str(value or "").strip()
    if not k or not v:
        return {"ok": False, "error": "Config key and value are required."}
    try:
        proc = subprocess.run(
            [omg_bin, "config", "set", k, v],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            shell=False,
            env=_headless_env(),
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"omg config set timed out after {timeout_s:g}s"}
    except OSError as exc:
        return {"ok": False, "error": str(exc)[:240]}
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()
        return {"ok": False, "returncode": proc.returncode, "error": err[:240]}
    return {"ok": True, "key": k, "value": v}


_PLUGIN_INSTALL_HINTS: dict[str, str] = {
    "godot": "Install Godot 4 from https://godotengine.org/download/linux/ (or with admin rights: apt-get install -y godot4).",
    "blender": "Install Blender from https://www.blender.org/download/ (or with admin rights: apt-get install -y blender).",
    "aseprite": "Install Aseprite from https://www.aseprite.org/ (or with admin rights: apt-get install -y aseprite).",
    "tiled": "Install Tiled from https://www.mapeditor.org/ (or with admin rights: apt-get install -y tiled).",
    "unity": "Install Unity Hub & Editor from https://unity.com/download.",
    "unreal": "Install Unreal Engine from https://www.unrealengine.com/.",
    "cocos": "Install Cocos Creator from https://www.cocos.com/en/creator.",
}


def format_plugin_install_instructions(plugin_name: str) -> str:
    """Return user-facing install guidance for an engine/tool binary (no elevated commands executed)."""
    pname = str(plugin_name or "").strip().lower()
    hint = _PLUGIN_INSTALL_HINTS.get(
        pname,
        f"Install '{pname}' on this machine and ensure its binary is on PATH.",
    )
    return f"Open a second SSH session to install '{pname}': {hint}"


def install_plugin(
    omg_bin: str,
    plugin_name: str,
    *,
    timeout_s: float = 120.0,
) -> dict[str, Any]:
    """Install an OhMyGame plugin via ``omg plugin add <plugin_name>`` (no elevated privileges required)."""
    name = str(plugin_name or "").strip()
    if not name:
        return {"ok": False, "error": "Plugin name is required."}
    try:
        proc = subprocess.run(
            [omg_bin, "plugin", "add", name, "--yes"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            shell=False,
            env=_headless_env(),
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"omg plugin add {name} timed out after {timeout_s:g}s"}
    except OSError as exc:
        return {"ok": False, "error": str(exc)[:240]}
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()
        return {"ok": False, "returncode": proc.returncode, "error": err[:240]}
    return {"ok": True, "plugin": name}


def enable_plugin(
    omg_bin: str,
    plugin_name: str,
    *,
    timeout_s: float = 30.0,
) -> dict[str, Any]:
    """Enable an already-installed OhMyGame plugin via ``omg plugin enable <plugin_name>``."""
    name = str(plugin_name or "").strip()
    if not name:
        return {"ok": False, "error": "Plugin name is required."}
    try:
        proc = subprocess.run(
            [omg_bin, "plugin", "enable", name, "--yes"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            shell=False,
            env=_headless_env(),
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"omg plugin enable {name} timed out after {timeout_s:g}s"}
    except OSError as exc:
        return {"ok": False, "error": str(exc)[:240]}
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()
        return {"ok": False, "returncode": proc.returncode, "error": err[:240]}
    return {"ok": True, "plugin": name}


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


def extract_media_models(data: Any, category: str) -> list[dict[str, str]]:
    """Normalize ``omg models [category] [--all] --json`` output into ``[{"provider": ..., "model": ..., "label": ...}]``."""
    cat = str(category or "").strip().lower()
    unwrapped = _unwrap_omg_data(data)
    raw_items: list[Any] = []
    if isinstance(unwrapped, list):
        raw_items = unwrapped
    elif isinstance(unwrapped, dict):
        # OhMyGame v1 envelope: result.data.media = [{"media": "image", "models": [...]}, ...]
        media_groups = unwrapped.get("media")
        if isinstance(media_groups, list):
            for grp in media_groups:
                if isinstance(grp, dict) and str(grp.get("media") or grp.get("category") or "").strip().lower() == cat:
                    grp_models = grp.get("models")
                    if isinstance(grp_models, list):
                        raw_items = grp_models
                    break
        else:
            for key in (cat, "models", "items", "list", "available"):
                val = unwrapped.get(key)
                if isinstance(val, list):
                    raw_items = val
                    break
            if not raw_items:
                for val in unwrapped.values():
                    if isinstance(val, list) and val:
                        raw_items = val
                        break
    out: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for item in raw_items:
        if isinstance(item, str):
            raw_s = item.strip()
            if not raw_s:
                continue
            if "/" in raw_s:
                prov, mod = raw_s.split("/", 1)
                prov, mod = prov.strip(), mod.strip()
            else:
                prov, mod = "", raw_s
            label = f"{prov} / {mod}" if prov else mod
        elif isinstance(item, dict):
            item_cat = str(item.get("media") or item.get("category") or item.get("type") or "").strip().lower()
            if item_cat and item_cat != cat:
                continue
            node = item.get("node") if isinstance(item.get("node"), dict) else {}
            raw_name = str(item.get("name") or "").strip()
            prov = str(
                item.get("provider") or item.get("providerId") or item.get("vendor") or node.get("provider") or ""
            ).strip()
            mod = str(item.get("model") or item.get("id") or node.get("id") or "").strip()
            if raw_name and "/" in raw_name:
                name_prov, name_mod = (part.strip() for part in raw_name.split("/", 1))
                if not prov:
                    prov = name_prov
                if not mod:
                    mod = name_mod
            elif not mod:
                mod = raw_name
            if not mod:
                continue
            display = str(item.get("label") or item.get("displayName") or "").strip()
            label = display or (f"{prov} / {mod}" if prov else mod)
        else:
            continue
        key = (prov, mod)
        if key not in seen:
            seen.add(key)
            out.append({"provider": prov, "model": mod, "label": label})
    return out


_PROVIDER_ALIAS_GROUPS: tuple[frozenset[str], ...] = (
    frozenset({"google", "google-gemini", "gemini", "google-ai", "google-ai-studio", "google-generative-ai"}),
    frozenset({"openai", "openai-images", "openai-codex"}),
    frozenset({"zhipu", "zai"}),
    frozenset({"moonshot", "moonshotai-cn", "kimi", "kimi-coding"}),
    frozenset({"minimax", "minimax-cn"}),
    frozenset({"qwen", "qwen-token-plan", "qwen-token-plan-cn", "qwen-token-plan-individual", "qwen-token-plan-individual-cn"}),
)


def provider_matches_model(
    provider_id: str,
    model_provider: str,
    model_id: str = "",
    *,
    plugin_id: str = "",
) -> bool:
    """Return True if a media model belongs to ``provider_id`` (uses ``plugin_id`` from omg when present)."""
    pid = str(provider_id or "").strip().lower()
    plug = str(plugin_id or "").strip().lower()
    mp = str(model_provider or "").strip().lower()
    mid = str(model_id or "").strip().lower()
    if not pid:
        return False
    if not mp and "/" in mid:
        mp = mid.split("/", 1)[0].strip()
    if not mp:
        return False
    if mp == pid or (plug and mp == plug):
        return True
    if mp.startswith(f"{pid}-") or pid.startswith(f"{mp}-"):
        return True
    for group in _PROVIDER_ALIAS_GROUPS:
        if pid in group and mp in group:
            return True
    return False


def fetch_all_media_models(
    omg_bin: str,
    *,
    lan_address: str = "",
    include_hidden: bool = True,
    fallback_models: dict[str, Any] | None = None,
) -> dict[str, list[dict[str, str]]]:
    """Fetch ``omg models [--all] --json`` (with per-category fallback) for image, video, 3d, and audio."""
    raw_fallback = fallback_models if isinstance(fallback_models, dict) else {}
    if omg_bin:
        all_args = ["models", "--all"] if include_hidden else ["models"]
        all_res = run_omg_json(omg_bin, all_args, lan_address=lan_address)
        if all_res.get("ok"):
            unwrapped = _unwrap_omg_data(all_res.get("data"))
            if isinstance(unwrapped, dict) and isinstance(unwrapped.get("media"), list):
                return {cat: extract_media_models(all_res.get("data"), cat) for cat in MEDIA_CATEGORIES}
    out: dict[str, list[dict[str, str]]] = {}
    for cat in MEDIA_CATEGORIES:
        if omg_bin:
            args = ["models", cat]
            if include_hidden:
                args.append("--all")
            mres = run_omg_json(omg_bin, args, lan_address=lan_address)
            if mres.get("ok"):
                out[cat] = extract_media_models(mres.get("data"), cat)
                continue
        out[cat] = extract_media_models(raw_fallback.get(cat) or [], cat)
    return out


def _extract_provider_id(item: dict[str, Any]) -> str:
    return str(item.get("id") or item.get("slug") or item.get("provider") or item.get("name") or "").strip()


def _provider_is_configured(item: dict[str, Any]) -> bool:
    for key in (
        "configured",
        "connected",
        "has_key",
        "hasKey",
        "keySet",
        "set",
        "hasApiKey",
        "authenticated",
        "hasAuth",
        "signedIn",
        "signed_in",
        "ready",
    ):
        if key in item:
            return bool(item[key])
    for str_key in ("keySource", "authSource", "authType"):
        if str(item.get(str_key) or "").strip():
            return True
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
            stdin=subprocess.DEVNULL,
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
            is_gw = bool(item.get("gateway")) or raw_kind == "gateway" or pid in KNOWN_GATEWAY_IDS
            kind = "gateway" if is_gw else "provider"
            caps_raw = item.get("kinds") if isinstance(item.get("kinds"), list) else item.get("capabilities")
            caps = caps_raw if isinstance(caps_raw, list) else []
            models_raw = item.get("models") if isinstance(item.get("models"), list) else []
            models = [
                str(m.get("id") or m.get("name") or "") if isinstance(m, dict) else str(m)
                for m in models_raw
            ]
            models = [m for m in models if m]
            auth_methods_raw = item.get("authMethods") if isinstance(item.get("authMethods"), list) else []
            auth_types = [
                str(am.get("type") or "").strip().lower()
                for am in auth_methods_raw
                if isinstance(am, dict) and str(am.get("type") or "").strip()
            ]
            normalized_provs.append({
                "id": pid,
                "name": str(item.get("title") or item.get("name") or pid),
                "kind": kind,
                "configured": _provider_is_configured(item),
                "enabled": bool(item.get("enabled", _provider_is_configured(item))),
                "capabilities": [str(c).strip().lower() for c in caps if str(c).strip()],
                "models": models,
                "plugin": str(item.get("plugin") or "").strip(),
                "auth_methods": auth_types,
                "oauth_only": bool(item.get("oauthOnly")),
            })
        probe["providers"] = normalized_provs

    mres_all = run_omg_json(omg_bin, ["models", "--all"], lan_address=lan_addr)
    unwrapped_models = _unwrap_omg_data(mres_all.get("data")) if mres_all.get("ok") else None
    if isinstance(unwrapped_models, dict) and isinstance(unwrapped_models.get("media"), list):
        for cat in MEDIA_CATEGORIES:
            probe["models"][cat] = extract_media_models(mres_all.get("data"), cat)
    else:
        for cat in MEDIA_CATEGORIES:
            mres = run_omg_json(omg_bin, ["models", cat], lan_address=lan_addr)
            if mres.get("ok"):
                probe["models"][cat] = extract_media_models(mres.get("data"), cat)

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

    probe["omg_defaults"] = get_omg_config_defaults(omg_bin, lan_address=lan_addr)
    cfg_port = int(cfg.get("browser_port") or 0)
    eff_port = cfg_port or int(probe.get("engine_port") or 0)
    probe["port_open"] = check_tcp_port(lan_addr, eff_port) if (lan_addr and eff_port) else False
    probe["local_port_open"] = (
        True if probe["port_open"] else (check_tcp_port("127.0.0.1", eff_port) if eff_port else False)
    )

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

    # 3. LAN & Browser access (live TCP port check + pairing status)
    lan = str(omg_cfg.get("lan_address") or "").strip()
    cfg_port = int(omg_cfg.get("browser_port") or 0)
    eff_port = cfg_port or int(probe.get("engine_port") or 0)
    devices = probe.get("devices") or []
    if lan and eff_port:
        if "port_open" in probe:
            if probe["port_open"]:
                lines.append(f"[OK]   OhMyGame browser URL listening: http://{lan}:{eff_port}/p/<project>")
            elif probe.get("local_port_open"):
                lines.append(
                    f"[INFO] OhMyGame engine listening on 127.0.0.1:{eff_port} "
                    f"(LAN listener at {lan}:{eff_port} activates when a device is paired)"
                )
            else:
                lines.append(
                    f"[WARN] OhMyGame port {lan}:{eff_port} is not reachable — run: "
                    f"OMG_LAN_ADDRESS={lan} OMG_NO_BROWSER=1 omg serve --port {eff_port} --idle-timeout {DEFAULT_IDLE_TIMEOUT} "
                    f"(and allow {eff_port}/tcp in ufw)"
                )
        else:
            lines.append(f"[OK]   OhMyGame browser URL: http://{lan}:{eff_port}/p/<project>")
    elif lan:
        lines.append(f"[INFO] OhMyGame LAN host: {lan} (port not set; recommended fixed port {DEFAULT_BROWSER_PORT})")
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

    omg_defs = probe.get("omg_defaults") if isinstance(probe.get("omg_defaults"), dict) else {}
    img = defaults.get("image") or {}
    if img.get("provider") and img.get("model"):
        live_img = str(omg_defs.get("image") or "").strip()
        if live_img and live_img != img["model"] and live_img != f"{img['provider']}/{img['model']}":
            lines.append(
                f"[WARN] OhMyGame default image model mismatch: config={img['provider']}/{img['model']} vs omg={live_img}"
            )
        else:
            lines.append(f"[OK]   OhMyGame default image model: {img['provider']}/{img['model']}")
    elif omg_defs.get("image"):
        lines.append(f"[OK]   OhMyGame default image model (from omg config): {omg_defs['image']}")
    else:
        lines.append("[WARN] OhMyGame default image model is unset (required for visual generation in ohmygame-design)")

    for cat in ("video", "3d", "audio"):
        slot = defaults.get(cat) or {}
        if slot.get("provider") and slot.get("model"):
            lines.append(f"[OK]   OhMyGame default {cat} model: {slot['provider']}/{slot['model']}")
        elif omg_defs.get(cat):
            lines.append(f"[OK]   OhMyGame default {cat} model (from omg config): {omg_defs[cat]}")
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
