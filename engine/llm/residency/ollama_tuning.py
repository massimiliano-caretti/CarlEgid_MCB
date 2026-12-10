"""
Is Ollama running with the recommended settings (scripts/install/ollama_tuning.sh)?

The settings that matter most for CarlEgid are flash attention and the 8-bit context cache
(OLLAMA_KV_CACHE_TYPE=q8_0: the same memory holds about twice the context). Ollama does not
report its configuration through the API, so the check uses, in this order:

  1. the environment of the Ollama server process, when it is readable (same user, Linux);
  2. the service definition (systemd unit Environment=, macOS launchctl, Windows user variables);
  3. the observed behaviour: for a loaded model, /api/ps reports the memory it takes and its
     context; compared with the model file size and the cache size computed from the model
     architecture (/api/show), it tells a 16-bit cache from a compressed one.

When none of these gives an answer (no model loaded, a remote Ollama, an architecture whose cache
cannot be estimated) the result says "unknown" instead of guessing.
"""

from __future__ import annotations

import asyncio
import logging
import platform
import re
import shlex
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from engine.core.i18n import localization_fields, msg
from engine.core.platform import spawn

logger = logging.getLogger(__name__)

PROJECT_DIR = Path(__file__).resolve().parents[3]
TUNING_SCRIPT = PROJECT_DIR / "scripts" / "install" / "ollama_tuning.sh"
RECOMMENDED = {"OLLAMA_FLASH_ATTENTION": "1", "OLLAMA_KV_CACHE_TYPE": "q8_0"}
ADVISORY = ("OLLAMA_KEEP_ALIVE", "OLLAMA_MAX_LOADED_MODELS", "OLLAMA_NUM_PARALLEL")
COMPRESSED_CACHE_TYPES = {"q8_0", "q4_0"}
CACHE_SECONDS = 60
# Below this cache size (short context) the measured overhead cannot tell 16-bit from 8-bit
MIN_MEASURABLE_CACHE = 256 * 1024 * 1024
# Measured overhead / expected 16-bit cache: below -> compressed cache, above -> 16-bit, between -> unknown
COMPRESSED_BELOW = 0.8
FULL_ABOVE = 0.95
# Below this ratio the reading is implausible (a q4_0 cache alone is ~0.28 of a 16-bit one): e.g. an embedding model,
# whose /api/ps size is smaller than its file, would otherwise look "compressed"
IMPLAUSIBLE_BELOW = 0.2

_cache: tuple[float, dict] | None = None


def _truthy(value: str | None) -> bool:
    return str(value or "").strip().lower() in ("1", "true", "yes", "on")


# ---------------------------------------------------------------------------
# Where Ollama runs and how it was configured (local server only)
# ---------------------------------------------------------------------------

def is_local_server(base_url: str) -> bool:
    host = (urlsplit(base_url).hostname or "").lower()
    return host in ("127.0.0.1", "localhost", "::1", "0.0.0.0") or host.startswith("127.")


def _server_pids() -> list[int]:
    """PIDs of `ollama serve` processes (Linux /proc; the command line is readable by everyone)."""
    pids = []
    proc = Path("/proc")
    if not proc.is_dir():
        return pids
    for entry in proc.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            argv = (entry / "cmdline").read_bytes().split(b"\0")
        except OSError:
            continue
        if argv and argv[0] and Path(argv[0].decode(errors="replace")).name == "ollama" and b"serve" in argv[1:]:
            pids.append(int(entry.name))
    return sorted(pids)


# Last runner flags seen, per server process: a restarted server (new PID) may have new settings
_last_runner: tuple[int, dict[str, str]] | None = None


def _parent_pid(pid: int) -> int | None:
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(errors="replace")
        return int(stat.rsplit(")", 1)[1].split()[1])        # the name may contain spaces: fields after ")"
    except (OSError, ValueError, IndexError):
        return None


def _runner_environment(server_pid: int) -> dict[str, str] | None:
    """
    Cache settings read from the command line of the model runners started by the server (llama-server /
    `ollama runner`, children of `ollama serve`). The command line is readable by everyone, unlike the process
    environment of a snap or root service: e.g. "--cache-type-k q8_0 --flash-attn auto". None if no runner runs.
    """
    proc = Path("/proc")
    if not proc.is_dir():
        return None
    for entry in proc.iterdir():
        if not entry.name.isdigit() or _parent_pid(int(entry.name)) != server_pid:
            continue
        try:
            argv = [a.decode(errors="replace") for a in (entry / "cmdline").read_bytes().split(b"\0") if a]
        except OSError:
            continue
        values = dict(zip(argv, argv[1:]))
        cache_type = values.get("--cache-type-k") or values.get("--kv-cache-type")
        if not cache_type:
            continue
        env = {"OLLAMA_KV_CACHE_TYPE": cache_type.lower()}
        flash = values.get("--flash-attn")
        if flash is not None or "--flash-attn" in argv:
            env["OLLAMA_FLASH_ATTENTION"] = "0" if (flash or "").lower() in ("off", "0", "false") else "1"
        return env
    return None


def _install_from_cgroup(cgroup: str) -> tuple[str, str | None]:
    """Installation type and systemd unit from the control group of the server process."""
    if "snap.ollama" in cgroup:
        return "snap", None
    if any(marker in cgroup for marker in ("docker", "containerd", "libpod", "kubepods", "lxc")):
        return "docker", None
    units = re.findall(r"([\w@.-]*ollama[\w@.-]*\.service)", cgroup)
    if units and "user@" in cgroup:
        return "systemd-user", units[-1]
    if units:
        return "systemd", units[-1]
    return "manual", None


def _read_process_env(pid: int) -> dict[str, str] | None:
    try:
        raw = Path(f"/proc/{pid}/environ").read_bytes()
    except OSError:                       # another user (root service, snap): not readable
        return None
    pairs = (item.decode(errors="replace").split("=", 1) for item in raw.split(b"\0") if b"=" in item)
    return {key: value for key, value in pairs if key.startswith("OLLAMA_")}


async def _run(*command: str) -> str | None:
    try:
        process = await spawn.start(*command, stdout=asyncio.subprocess.PIPE,
                                    stderr=asyncio.subprocess.DEVNULL)
    except OSError:
        return None
    try:
        output, _ = await asyncio.wait_for(process.communicate(), timeout=5)
    except asyncio.TimeoutError:
        process.kill()                    # a hung systemctl / launchctl is not left behind
        await process.wait()
        return None
    return output.decode(errors="replace") if process.returncode == 0 else None


async def _systemd_env(unit: str, user: bool) -> dict[str, str] | None:
    """Environment= of a systemd unit (readable without root)."""
    command = ["systemctl", *(["--user"] if user else []), "show", unit, "-p", "Environment", "--value"]
    output = await _run(*command)
    if output is None:
        return None
    try:
        items = shlex.split(output)
    except ValueError:
        items = output.split()
    return {key: value for key, _, value in (item.partition("=") for item in items) if key.startswith("OLLAMA_")}


async def _launchctl_env() -> dict[str, str] | None:
    found = {}
    for key in (*RECOMMENDED, *ADVISORY):
        value = await _run("launchctl", "getenv", key)
        if value and value.strip():
            found[key] = value.strip()
    return found


def _windows_env() -> dict[str, str] | None:
    try:
        import winreg  # type: ignore[import-not-found]
    except ImportError:
        return None
    found = {}
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            for name in (*RECOMMENDED, *ADVISORY):
                try:
                    found[name] = str(winreg.QueryValueEx(key, name)[0])
                except OSError:
                    pass
    except OSError:
        return None
    return found


async def configured_environment(base_url: str) -> tuple[str, str, dict[str, str] | None]:
    """(installation, source, OLLAMA_* variables or None when they cannot be read)."""
    if not is_local_server(base_url):
        return "remote", "none", None
    system = platform.system()
    if system == "Darwin":
        return "macos", "launchctl", await _launchctl_env()
    if system == "Windows":
        return "windows", "user-environment", _windows_env()
    pids = await asyncio.to_thread(_server_pids)     # a /proc walk: up to 438 ms on the loop under load (2026-10-24)
    if not pids:
        return "unknown", "none", None
    pid = pids[0]
    try:
        cgroup = Path(f"/proc/{pid}/cgroup").read_text(errors="replace")
    except OSError:
        cgroup = ""
    install, unit = _install_from_cgroup(cgroup)
    env = await asyncio.to_thread(_read_process_env, pid)
    if env is not None:
        return install, "process", env
    if install in ("systemd", "systemd-user") and unit:
        return install, "service", await _systemd_env(unit, install == "systemd-user")
    # Snap and other services whose environment is not readable: the flags of a running model runner
    global _last_runner
    runner = await asyncio.to_thread(_runner_environment, pid)
    if runner is not None:
        _last_runner = (pid, runner)
    elif _last_runner and _last_runner[0] == pid:
        runner = _last_runner[1]                 # no model loaded now: same server, same settings as last seen
    if runner is not None:
        return install, "runner", runner
    return install, "none", None


# ---------------------------------------------------------------------------
# Observed behaviour: memory of a loaded model vs. its expected context cache
# ---------------------------------------------------------------------------

def _architecture_value(model_info: dict, suffix: str) -> Any:
    for key, value in model_info.items():
        if key.endswith(suffix):
            return value
    return None


def expected_f16_cache_bytes(model_info: dict, context: int) -> int | None:
    """Size of a 16-bit context cache for `context` tokens, from the architecture; None if not estimable."""
    if any(marker in key for key in model_info for marker in ("sliding_window", ".ssm.", "shortconv", "rwkv")):
        return None                       # sliding-window / recurrent layers: the simple formula does not hold
    layers = _architecture_value(model_info, ".block_count")
    heads = _architecture_value(model_info, ".attention.head_count")
    kv_heads = _architecture_value(model_info, ".attention.head_count_kv") or heads
    embedding = _architecture_value(model_info, ".embedding_length")
    key_length = _architecture_value(model_info, ".attention.key_length")
    value_length = _architecture_value(model_info, ".attention.value_length")
    if isinstance(kv_heads, list):
        kv_heads = max(kv_heads) if kv_heads else None
    if isinstance(heads, list):
        heads = max(heads) if heads else None
    try:
        if not key_length or not value_length:
            key_length = value_length = int(embedding) // int(heads)
        per_token = int(layers) * int(kv_heads) * (int(key_length) + int(value_length)) * 2
    except (TypeError, ValueError, ZeroDivisionError):
        return None
    return per_token * int(context) if per_token > 0 and context > 0 else None


async def observed_cache_type(ollama) -> tuple[str | None, dict]:
    """("compressed" | "f16" | None, details) from a loaded model."""
    try:
        running = await ollama.list_running()
        installed = {m.get("name"): m.get("size") for m in await ollama.list_models()}
    except Exception as exc:                              # Ollama not reachable
        return None, {"reason": f"ollama: {exc}"}
    for model in running:
        name, context, size = model.get("name"), int(model.get("context_length") or 0), int(model.get("size") or 0)
        weights = int(installed.get(name) or 0)
        if not (name and context and size and weights) or size <= weights:
            continue                                      # nothing beyond the weights: no cache to measure
        try:
            info = (await ollama.show_model(name)).get("model_info") or {}
        except Exception:
            continue
        if any(key.endswith(".pooling_type") for key in info):
            continue                                      # embedding model: no context cache
        expected = expected_f16_cache_bytes(info, context)
        if not expected or expected < MIN_MEASURABLE_CACHE:
            continue
        ratio = (size - weights) / expected
        details = {"model": name, "context": context, "overhead_mb": (size - weights) // 2**20,
                   "expected_f16_cache_mb": expected // 2**20, "ratio": round(ratio, 2)}
        if ratio < IMPLAUSIBLE_BELOW:
            continue
        if ratio < COMPRESSED_BELOW:
            return "compressed", details
        if ratio >= FULL_ABOVE:
            return "f16", details
        return None, {**details, "reason": "ambiguous"}
    return None, {"reason": "no loaded model with a measurable context cache"}


# ---------------------------------------------------------------------------
# Result
# ---------------------------------------------------------------------------

def tuning_command(install: str) -> str:
    script = str(TUNING_SCRIPT)
    needs_root = install in ("systemd", "snap")
    return f"{'sudo ' if needs_root else ''}{shlex.quote(script)}"


def known_cache_type() -> str | None:
    """KV cache type from the last check, without any I/O (None until a check has run or when undetectable)."""
    if not _cache:
        return None
    result = _cache[1]
    if result.get("status") == "tuned":
        configured = (result.get("environment") or {}).get("OLLAMA_KV_CACHE_TYPE", "").lower()
        return configured if configured in COMPRESSED_CACHE_TYPES else "q8_0"   # q8_0: the conservative compressed size
    if result.get("status") == "not_tuned":
        return "f16"
    return None


async def check(ollama, base_url: str, force: bool = False) -> dict:
    """Result for System/Settings (cached for a minute)."""
    global _cache
    if not force and _cache and time.monotonic() - _cache[0] < CACHE_SECONDS:
        return _cache[1]
    result = await _check(ollama, base_url)
    _cache = (time.monotonic(), result)
    return result


async def _check(ollama, base_url: str) -> dict:
    install, source, env = await configured_environment(base_url)
    observed, details = await observed_cache_type(ollama)
    status = "unknown"
    missing: list[str] = []
    if env is not None:
        # P2-7: unset = automatic in current Ollama (on where the GPU supports it): only an explicit "0" is missing
        flash = env.get("OLLAMA_FLASH_ATTENTION") in (None, "") or _truthy(env.get("OLLAMA_FLASH_ATTENTION"))
        cache_type = (env.get("OLLAMA_KV_CACHE_TYPE") or "f16").lower()
        missing = [key for key, ok in (("OLLAMA_FLASH_ATTENTION", flash),
                                       ("OLLAMA_KV_CACHE_TYPE", cache_type in COMPRESSED_CACHE_TYPES)) if not ok]
        # The cache type decides: recent Ollama versions turn flash attention on by themselves, and
        # without it the compressed cache falls back to 16 bits (which the observation below reveals)
        status = "tuned" if cache_type in COMPRESSED_CACHE_TYPES else "not_tuned"
    if status == "tuned" and observed == "f16":
        status = "not_tuned"                  # configured, but the loaded model still uses a 16-bit cache
    elif status != "tuned" and observed == "compressed":
        status, source = "tuned", ("observed" if env is None else source)   # applied in a way we cannot read
        missing = []
    elif env is None and observed == "f16":
        status, source = "not_tuned", "observed"
        missing = list(RECOMMENDED)
    command = tuning_command(install)
    if status == "tuned":
        text = msg("Ollama tuning detected (compressed context cache).")
    elif status == "not_tuned":
        text = msg("Ollama tuning not detected: the context cache uses 16 bits. Run {command} (preview with --dry-run) "
                   "for about twice the context in the same memory, then restart Ollama and CarlEgid.", command=command)
    elif install == "remote":
        text = msg("Ollama runs on another computer: its tuning cannot be checked from here. "
                   "On that computer run {command}.", command=str(TUNING_SCRIPT.name))
    else:
        text = msg("Ollama tuning cannot be detected yet (it is measured on a loaded model). "
                   "To apply it run {command} (preview with --dry-run).", command=command)
    return {
        "status": status, "install": install, "source": source,
        "environment": {key: value for key, value in (env or {}).items() if key in (*RECOMMENDED, *ADVISORY)},
        "missing": missing, "observed": observed, "details": details,
        "command": command, "dry_run": f"{shlex.quote(str(TUNING_SCRIPT))} --dry-run",
        "message": text, **localization_fields(text, "message_"),
    }
