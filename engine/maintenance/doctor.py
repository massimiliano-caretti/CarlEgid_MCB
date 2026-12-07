"""
Health checks ("carlegid doctor", Settings > Health) and the owner's operations view.

Every check is DETERMINISTIC: it reads the state of this machine and of the engine (HTTP calls to Ollama,
nvidia-smi, the file system, `git`, the language-server and MCP registries); no model is asked anything and
nothing is installed, downloaded or changed. A check is a dict:

    {"id", "group", "status": ok | warn | fail | info, "title", "detail", "hint", "level"}

with the localization fields of title and detail (title_key/params, detail_key/params: engine/core/i18n.py),
so the web interface translates them and the CLI can (--lang). `hint` is a command or a setting to copy,
never translated. `level`: how far the check's evidence goes (off ... verified: doctor_evidence.py, F163 / E006).

Groups: system (engine, Ollama, models, GPU, RAM, Ollama tuning, model precision, sandbox, ports, disk, the domain agents'
optional backends: doctor_capabilities.py; telemetry, remote models: doctor_remote.py), blockers (GPU busy, permissions
denied, update blocked: doctor_blockers.py), coding (language servers, the open project's toolchains, tests, linters,
git), connectors (MCP, chat channels). The MCP "diagnose" (a TEST start of every connector, slow): only when mcp=True.

support_bundle(): checks + operations view + the effective settings, with every secret redacted twice:
the values of secret-looking keys are replaced, then the whole JSON goes through the secret scanner used by
the run bundle (engine/coding/verification/security/secret_scan.mask_secrets).

operations_view(): models loaded, GPU/RAM, users, turns running and queued, jobs, automations, MCP connectors,
backups, recent errors (the tail of <data_dir>/logs/engine.log written by scripts/launch/start_carlegid.sh).
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import logging
import os
import shutil
import socket
import subprocess
import time
from pathlib import Path
from typing import Any

from engine.core.i18n import localization_fields, msg
from engine.maintenance.doctor_container import container_check
from engine.maintenance.doctor_evidence import evidence_summary
from engine.core.service_views import EngineHealth, McpAccess, ModelAccess, SettingsView

logger = logging.getLogger(__name__)

OK, WARN, FAIL, INFO = "ok", "warn", "fail", "info"
STATUS_ORDER = {FAIL: 0, WARN: 1, INFO: 2, OK: 3}
# Disk: a share of the volume, never an absolute size (hardware-agnostic)
DISK_WARN_FREE_RATIO = 0.05
DISK_FAIL_FREE_RATIO = 0.01
RAM_WARN_AVAILABLE_RATIO = 0.10
PORT_PROBE_TIMEOUT_S = 0.5
GIT_TIMEOUT_S = 5
LOG_TAIL_BYTES = 256 * 1024
RECENT_ERRORS = 20
# Keys whose values never leave the computer in a support bundle (substring match, lower case)
SECRET_KEY_PARTS = ("key", "token", "secret", "password", "passphrase", "credential", "auth", "cookie", "private")
REDACTED = "[redacted]"


def check(check_id: str, group: str, status: str, title: str, detail: str = "", hint: str = "") -> dict[str, Any]:
    return {"id": check_id, "group": group, "status": status, "title": str(title), **localization_fields(title, "title_"),
            "detail": str(detail), **localization_fields(detail, "detail_"), "hint": hint}


def summary_of(checks: list[dict]) -> dict[str, Any]:
    counts = {status: sum(1 for item in checks if item["status"] == status) for status in (OK, WARN, FAIL, INFO)}
    worst = min((item["status"] for item in checks), key=lambda s: STATUS_ORDER.get(s, 9), default=OK)
    return {"status": worst if worst in (FAIL, WARN) else OK, "counts": counts, **evidence_summary(checks)}


# --------------------------------------------------------------------------- #
# System
# --------------------------------------------------------------------------- #

def _configured_models(settings) -> dict[str, str]:
    """Role -> model name of every model the settings refer to (empty and "auto" values skipped)."""
    roles = {
        "default": getattr(settings.ollama, "default_model", ""),
        "vision": getattr(settings.ollama, "vision_model", ""),
        "fast": getattr(settings.router, "fast_model", "") if getattr(settings.router, "enabled", True) else "",
        "agent": getattr(settings.router, "agent_model", "") if getattr(settings.router, "enabled", True) else "",
        "planner": getattr(settings.agent, "planner_model", ""),
        "embedding": getattr(getattr(settings, "memory", None), "embedding_model", ""),
    }
    return {role: str(name) for role, name in roles.items() if name and str(name).lower() not in ("auto", "off")}


def _installed(name: str, installed: set[str]) -> bool:
    return name in installed or f"{name}:latest" in installed or name.removesuffix(":latest") in installed


async def ollama_version(base_url: str) -> str | None:
    """Ollama's version ("" when it answers without one), None when it does not answer."""
    import httpx

    try:
        async with httpx.AsyncClient(timeout=5) as client:
            response = await client.get(f"{base_url.rstrip('/')}/api/version")
    except httpx.HTTPError:
        return None
    if response.status_code != 200:
        return None
    try:
        return str(response.json().get("version") or "")
    except ValueError:
        return ""


async def ollama_checks(services: ModelAccess) -> tuple[list[dict], set[str]]:
    """Ollama reachable, its version, the installed models and the configured ones that are missing."""
    checks: list[dict] = []
    base_url = services.settings.ollama.base_url
    version = await ollama_version(base_url)
    if version is None:
        checks.append(check("ollama", "system", FAIL, msg("Ollama"),
                            msg("Ollama does not answer at {url}", url=base_url), "ollama serve"))
        return checks, set()
    checks.append(check("ollama", "system", OK, msg("Ollama"), msg("Running at {url} (version {version})",
                                                                     url=base_url, version=version or "?")))
    try:
        installed = {str(entry.get("name") or entry.get("model")) for entry in await services.ollama.list_models()}
    except Exception as exc:                           # noqa: BLE001
        checks.append(check("models", "system", FAIL, msg("Models"), msg("The model list cannot be read: {error}",
                                                                          error=str(exc)[:200])))
        return checks, set()
    if not installed:
        checks.append(check("models", "system", FAIL, msg("Models"),
                            msg("No model is installed: open the model guide to choose one"), "ollama pull <model>"))
        return checks, installed
    missing = {role: name for role, name in _configured_models(services.settings).items() if not _installed(name, installed)}
    if missing:
        names = sorted(set(missing.values()))
        checks.append(check("models", "system", WARN, msg("Models"),
                            msg("{count} installed; configured but missing: {names}", count=len(installed),
                                names=", ".join(f"{name} ({role})" for role, name in sorted(missing.items()))),
                            " && ".join(f"ollama pull {name}" for name in names)))
    else:
        checks.append(check("models", "system", OK, msg("Models"),
                            msg("{count} installed; every configured model is present", count=len(installed))))
    return checks, installed


async def gpu_checks(services: ModelAccess) -> list[dict]:
    from engine.llm.residency.gpu_memory import query_ram_memory

    checks: list[dict] = []
    gpu = await services.memory_planner.gpu(fresh=True)
    if gpu.available:
        checks.append(check("gpu", "system", OK, msg("GPU"), msg("{total} MB of VRAM, {free} MB free",
                                                                total=gpu.total_mb, free=gpu.free_mb)))
    else:
        checks.append(check("gpu", "system", INFO, msg("GPU"),
                            msg("No NVIDIA GPU detected (nvidia-smi): models run on the CPU and the RAM")))
    ram = query_ram_memory()
    if ram.get("total_mb"):
        low = ram.get("available_mb", 0) < ram["total_mb"] * RAM_WARN_AVAILABLE_RATIO
        checks.append(check("ram", "system", WARN if low else OK, msg("RAM"),
                            msg("{total} MB, {available} MB available", total=ram["total_mb"],
                                available=ram.get("available_mb", 0))))
    return checks


async def tuning_check(services: ModelAccess) -> dict:
    from engine.llm.residency import ollama_tuning

    try:
        result = await ollama_tuning.check(services.ollama, services.settings.ollama.base_url)
    except Exception as exc:                           # noqa: BLE001
        return check("ollama_tuning", "system", INFO, msg("Ollama tuning"), msg("Not checked: {error}", error=str(exc)[:200]))
    status = {"tuned": OK, "not_tuned": WARN}.get(result.get("status"), INFO)
    message = result.get("message") or ""
    detail = msg(result["message_key"], **(result.get("message_params") or {})) if result.get("message_key") else message
    return check("ollama_tuning", "system", status, msg("Ollama tuning"), detail,
                 result.get("command", "") if status == WARN else "")


def sandbox_check(services: SettingsView) -> dict:
    from engine.sandbox.core.detection import apparmor_doctor_detail, sandbox_status

    status = sandbox_status(services.settings.agent)
    if status.get("profile") == "off":
        return check("sandbox", "system", WARN, msg("Sandbox"), msg("The sandbox is turned off (agent.sandbox: off)"))
    if status.get("isolation"):
        return check("sandbox", "system", OK, msg("Sandbox"), msg("Isolation through {backend}", backend=status["backend"]))
    hint = (status.get("container") or {}).get("hint", "")
    if status.get("warning_code") == "apparmor":                       # the bwrap AppArmor profile fix, never run
        return check("sandbox", "system", WARN, msg("Sandbox"), apparmor_doctor_detail(hint), status.get("fix_hint", ""))
    return check("sandbox", "system", WARN, msg("Sandbox"), status.get("warning") or msg("No isolation available"),
                 status.get("install_hint") or hint)


def platform_check() -> dict | None:
    """Windows / macOS: the shell, the desktop control and the process facts CarlEgid uses there (None on Linux)."""
    from engine.core.platform import os_support
    from engine.tools.desktop.backends import INSTALL_HINTS, desktop_backend

    system = os_support.current_os()
    if system == os_support.LINUX:
        return None
    shell = os_support.resolve_shell()
    backend = desktop_backend()
    detail = msg("Shell: {shell} ({path}); desktop control: {backend}", shell=shell.label, path=shell.program,
                 backend=backend or msg("none"))
    hints = []
    if not shell.posix:
        hints.append(msg("Install Git for Windows (Git Bash): with PowerShell every command asks for confirmation"))
    if not backend:
        hints.append(INSTALL_HINTS[system])
    if os_support._psutil() is None:
        hints.append("pip install psutil")
    status = OK if shell.posix and not hints else WARN
    return check("platform", "system", status, msg("Operating system"), detail, "; ".join(hints))


def port_open(host: str, port: int, timeout: float = PORT_PROBE_TIMEOUT_S) -> bool:
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except OSError:
        return False


async def port_checks(services: SettingsView) -> list[dict]:
    server = services.settings.server
    interface_up = await asyncio.to_thread(port_open, "127.0.0.1", server.interface_port)
    checks = [check("port_engine", "system", OK, msg("Engine"),
                    msg("Listening on port {port} ({scope})", port=server.engine_port,
                        scope="local network" if server.lan_access else "this computer only"))]
    checks.append(check("port_interface", "system", OK if interface_up else WARN, msg("Web interface"),
                        msg("Listening on port {port}", port=server.interface_port) if interface_up
                        else msg("Nothing answers on port {port}", port=server.interface_port),
                        "" if interface_up else "scripts/launch/start_carlegid.sh"))
    return checks


def disk_check(path: Path) -> dict:
    try:
        usage = shutil.disk_usage(path)
    except OSError as exc:
        return check("disk", "system", FAIL, msg("Disk space"), msg("Not readable: {error}", error=str(exc)[:200]))
    ratio = usage.free / usage.total if usage.total else 0
    status = FAIL if ratio < DISK_FAIL_FREE_RATIO else WARN if ratio < DISK_WARN_FREE_RATIO else OK
    return check("disk", "system", status, msg("Disk space"),
                 msg("{free} GB free of {total} GB ({percent}%) where the data is kept",
                     free=round(usage.free / 1e9, 1), total=round(usage.total / 1e9, 1), percent=round(ratio * 100)))


def archive_check() -> dict:
    """Which archive backends this computer has (engine/tools/files/inspect.py): 7z or bsdtar open most formats."""
    from engine.tools.files.inspect import archive_backends

    rows = archive_backends()
    available = [row["name"] for row in rows if row["available"]]
    missing = [row for row in rows if not row["available"]]
    broad = any(row["available"] for row in rows if row["name"] in ("7z", "bsdtar"))
    detail = msg("Available: {available}. Missing: {missing}", available=", ".join(available),
                 missing=", ".join(f"{row['name']} ({row['formats']})" for row in missing) or "-")
    hint = "" if broad else "sudo apt install p7zip-full libarchive-tools unrar zstd lz4"
    return check("archives", "system", OK if broad else WARN, msg("Archive formats"), detail, hint)


def document_formats_check() -> dict:
    """
    The document formats this computer reads (engine/knowledge/loaders/documents/) and the optional programs
    (LibreOffice, Calibre, MuPDF, DjVuLibre, 7-Zip, Tesseract: format_programs.py) that would add the missing ones.
    """
    from engine.knowledge.loaders.documents import supported_extensions, unavailable_formats
    from engine.formats.common.programs import program_status

    programs = program_status()
    missing_programs = [row for row in programs if not row["available"]]
    unavailable = unavailable_formats()
    params = {"count": len(supported_extensions()),
              "available": ", ".join(row["name"] for row in programs if row["available"]) or "-",
              "missing": ", ".join(row["name"] for row in missing_programs) or "-"}
    if unavailable:
        detail = msg("{count} formats readable; programs: {available}. Missing: {missing}. Formats not readable here: "
                     "{formats}", formats=", ".join(f"{extension} ({needs})" for extension, needs in sorted(unavailable.items())),
                     **params)
    else:
        detail = msg("{count} formats readable; programs: {available}. Missing: {missing}", **params)
    hint = "; ".join(row["install"] for row in missing_programs if row["key"] in ("libreoffice", "calibre"))
    return check("document_formats", "system", INFO if missing_programs or unavailable else OK,
                 msg("Document formats"), detail, hint)


AGENT_MODULE_TIMEOUT_S = 15
# Optional programs shown by the "Optional programs" check (command, label); every lookup is program_paths.which
OPTIONAL_PROGRAMS = (("fluidsynth", "FluidSynth"), ("djvutxt", "DjVuLibre"), ("dot", "Graphviz"),
                     ("lilypond", "LilyPond"), ("readpst", "readpst"), ("ffmpeg", "ffmpeg"), ("blender", "Blender"))
# Optional Python modules of the engine's environment (module, label)
ENGINE_MODULES = (("pillow_heif", "pillow-heif"), ("rawpy", "rawpy"), ("icalendar", "icalendar"))


def agent_has_module(python: str, module: str) -> bool | None:
    """Whether the agent's Python environment can import `module` (None when that interpreter cannot run)."""
    try:
        run = subprocess.run([python, "-c", f"import importlib.util; print(importlib.util.find_spec({module!r}) is not None)"],
                             capture_output=True, text=True, timeout=AGENT_MODULE_TIMEOUT_S, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return run.stdout.strip() == "True" if run.returncode == 0 else None


def optional_programs_check(services: SettingsView) -> dict:
    """
    Where the optional programs are looked for (PATH, tools.extra_program_dirs, the carlegid_tools conda environment:
    engine/core/platform/program_paths.py), the MIDI renderer that will be used (fluidsynth + SoundFont or the built-in synth)
    and pyreadstat in the agent's environment (SPSS / Stata / SAS files through carlegid_data).
    """
    import importlib.util

    from engine.core.platform.program_paths import extra_program_dirs, which
    from engine.formats.midi.render import fluidsynth_setup
    from engine.tools.media.midi import midi_settings

    folders = [str(folder) for folder in extra_program_dirs()]
    soundfont, fluidsynth = fluidsynth_setup(midi_settings(services.settings))
    if soundfont and fluidsynth:
        midi = f"fluidsynth {fluidsynth} + SoundFont {soundfont}"
    elif str(getattr(midi_settings(services.settings), "synth", "auto")).lower() == "builtin":
        midi = "built-in synthesizer (midi.synth = builtin)"
    else:
        midi = "built-in synthesizer (" + ("fluidsynth not found" if soundfont else "no SoundFont found") + ")"
    python = str(getattr(services.settings.agent, "python_executable", "") or "python3")
    readstat = agent_has_module(python, "pyreadstat")
    pyreadstat = "installed" if readstat else "not installed" if readstat is False else "agent Python not runnable"
    found = {label: which(name) for name, label in OPTIONAL_PROGRAMS}
    programs = "; ".join(f"{label} {path}" for label, path in found.items() if path) or "-"
    missing = ", ".join(label for label, path in found.items() if not path) or "-"
    modules = ", ".join(f"{name} {'installed' if importlib.util.find_spec(module) else 'not installed'}"
                        for module, name in ENGINE_MODULES)
    detail = msg("Program folders after the PATH: {folders}. MIDI: {midi}. Programs found: {programs}. Not found: "
                 "{missing}. Engine modules: {modules}. pyreadstat in the agent environment: {pyreadstat}",
                 folders=", ".join(folders) or "-", midi=midi, programs=programs, missing=missing, modules=modules,
                 pyreadstat=pyreadstat)
    complete = bool(soundfont and fluidsynth) and bool(readstat)
    return check("optional_programs", "system", OK if complete else INFO, msg("Optional programs"), detail,
                 "" if folders else "conda create -n carlegid_tools -c conda-forge fluidsynth djvulibre")


# --------------------------------------------------------------------------- #
# Coding
# --------------------------------------------------------------------------- #

async def language_server_checks(services: SettingsView, roots: list[str]) -> list[dict]:
    from engine.coding.lsp import get_manager, server_status

    manager = get_manager(services.settings)
    if not manager.enabled:
        return [check("lsp", "coding", INFO, msg("Language servers"), msg("Turned off (agent.lsp_enabled)"))]
    if not roots:
        return [check("lsp", "coding", INFO, msg("Language servers"), msg("No code project open yet"))]
    languages = await asyncio.to_thread(server_status, roots)
    checks = []
    for row in languages:
        if row.get("available"):
            checks.append(check(f"lsp_{row['language']}", "coding", OK, msg("Language server: {language}", language=row["language"]),
                                msg("{server} ({path})", server=row.get("server", ""), path=row.get("path", ""))))
        else:
            checks.append(check(f"lsp_{row['language']}", "coding", WARN, msg("Language server: {language}", language=row["language"]),
                                msg("None installed: navigation falls back to a text search"),
                                "; ".join(row.get("install") or [])))
    return checks or [check("lsp", "coding", INFO, msg("Language servers"), msg("No known language in the open projects"))]


def _git(root: Path, *args: str) -> tuple[int, str]:
    try:
        result = subprocess.run(["git", "-C", str(root), *args], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                stdin=subprocess.DEVNULL, timeout=GIT_TIMEOUT_S, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return -1, ""
    return result.returncode, result.stdout.decode("utf-8", "replace").strip()


def project_checks(root: Path, default_python: str) -> list[dict]:
    """Toolchains, tests, linters / formatters and git of one project folder (read-only, no command of the project run)."""
    from engine.coding.workspace.environment import collect_facts
    from engine.coding.knowledge.detection import detect_commands, linter_conventions

    name = root.name
    checks: list[dict] = []
    facts = collect_facts(root, default_python)
    if facts.runtimes:
        runtimes = "; ".join(f"{language} {runtime}" for language, runtime in facts.runtimes.items())
        checks.append(check("project_toolchains", "coding", WARN if facts.warnings else OK,
                            msg("Toolchains of {project}", project=name),
                            runtimes + ("; " + "; ".join(facts.warnings) if facts.warnings else "")))
    else:
        checks.append(check("project_toolchains", "coding", INFO, msg("Toolchains of {project}", project=name),
                            msg("No language runtime detected")))
    commands = detect_commands(root)
    if commands.get("test") or facts.tests:
        checks.append(check("project_tests", "coding", OK, msg("Tests of {project}", project=name),
                            commands.get("test") or facts.tests))
    else:
        checks.append(check("project_tests", "coding", WARN, msg("Tests of {project}", project=name),
                            msg("No test command detected: changes are verified without tests")))
    linters = [commands[kind] for kind in ("lint", "format") if commands.get(kind)] + linter_conventions(root)
    checks.append(check("project_linters", "coding", OK if linters else INFO, msg("Linters of {project}", project=name),
                        "; ".join(dict.fromkeys(linters)) if linters else msg("No linter or formatter configured")))
    if not shutil.which("git"):
        checks.append(check("project_git", "coding", WARN, msg("Git of {project}", project=name), msg("git is not installed")))
        return checks
    code, inside = _git(root, "rev-parse", "--is-inside-work-tree")
    if code != 0 or inside != "true":
        checks.append(check("project_git", "coding", INFO, msg("Git of {project}", project=name),
                            msg("Not a git repository: restore points still protect the changes"), "git init"))
        return checks
    _, branch = _git(root, "rev-parse", "--abbrev-ref", "HEAD")
    _, status = _git(root, "status", "--porcelain")
    changed = len([line for line in status.splitlines() if line.strip()])
    checks.append(check("project_git", "coding", OK, msg("Git of {project}", project=name),
                        msg("Branch {branch}, {changed} changed files", branch=branch or "?", changed=changed)))
    return checks


# --------------------------------------------------------------------------- #
# Connectors
# --------------------------------------------------------------------------- #

async def mcp_checks(services: McpAccess, diagnose: bool = False) -> list[dict]:
    configured = services.mcp_config.merged_with(services.settings.mcp_servers) if services.mcp_config else {}
    running = {item["name"]: item for item in (services.mcp.describe() if services.mcp else [])}
    if not configured and not running:
        return [check("mcp", "connectors", INFO, msg("MCP connectors"), msg("None configured"))]
    checks = []
    for name in sorted(set(configured) | set(running)):
        state = running.get(name) or {}
        status, error = str(state.get("status") or "not started"), str(state.get("error") or "")
        detail = msg("{status}, {tools} tools", status=status, tools=len(state.get("tools") or []))
        level = OK if status == "connected" else WARN
        if error:
            detail = msg("{status}: {error}", status=status, error=error[:200])
        if diagnose and isinstance(configured.get(name), dict):
            from engine.core.settings.loading import integration_options
            from engine.integrations.mcp_bridge import diagnose_server
            try:                                       # the handshake as the running connection opens it
                report = await diagnose_server(name, configured[name],
                                               options=integration_options(services.settings, "mcp_bridge"))
                level = OK if report.get("ok") else FAIL
                protocol = str((report.get("server") or {}).get("protocol") or "")
                result = (f"ok (protocol {protocol})" if protocol else "ok") if report.get("ok") \
                    else str(report.get("error") or report)[:200]
                detail = msg("Test start: {result}", result=result)
            except Exception as exc:                   # noqa: BLE001
                level, detail = FAIL, msg("Test start failed: {error}", error=str(exc)[:200])
        checks.append(check(f"mcp_{name}", "connectors", level, msg("MCP connector {name}", name=name), detail))
    return checks


# --------------------------------------------------------------------------- #
# All the checks
# --------------------------------------------------------------------------- #

async def run_checks(services: EngineHealth, project: str | None = None, mcp_diagnose: bool = False) -> dict[str, Any]:
    """Every check (see the module docstring). project: a folder to check; default: the most recent open project."""
    from engine.api.routes.system.system import open_code_roots
    from engine.maintenance.doctor_capabilities import (blocker_checks, capability_checks, integration_checks,
                                                        model3d_check, model_limit_checks, remote_checks, security_checks)

    started = time.monotonic()
    checks = [check("engine", "system", OK, msg("Engine"), msg("Running (process {pid})", pid=os.getpid()))]
    ollama, installed_models = await ollama_checks(services)
    checks += ollama
    checks += await gpu_checks(services)
    if ollama and ollama[0]["status"] != FAIL:
        checks += [await tuning_check(services), *await model_limit_checks(services, installed_models)]
    checks.append(await asyncio.to_thread(sandbox_check, services))      # then the container profile, Windows / macOS
    checks += [c for c in (await asyncio.to_thread(container_check, services), await asyncio.to_thread(platform_check)) if c]
    checks += await port_checks(services)
    checks.append(await asyncio.to_thread(disk_check, services.settings.paths.data_dir))
    checks.append(await asyncio.to_thread(archive_check))
    checks.append(await asyncio.to_thread(document_formats_check))
    checks += [await asyncio.to_thread(probe, services) for probe in (model3d_check, optional_programs_check)]
    checks += [*await capability_checks(services), *await remote_checks(services), *security_checks(services),
               *await blocker_checks(services)]          # GPU busy, permissions denied, update blocked
    roots = await asyncio.to_thread(open_code_roots, services)
    checks += await language_server_checks(services, roots)
    target = Path(project).expanduser() if project else (Path(roots[0]) if roots else None)
    if target is not None:
        if target.is_dir():
            checks += await asyncio.to_thread(project_checks, target.resolve(), str(services.settings.agent.python_executable))
        else:
            checks.append(check("project", "coding", FAIL, msg("Project"), msg("Folder not found: {path}", path=str(target))))
    checks += await mcp_checks(services, diagnose=mcp_diagnose) + integration_checks(services)   # connectors, channels
    return {"checks": checks, **summary_of(checks), "project": str(target) if target else None,
            "elapsed_ms": int((time.monotonic() - started) * 1000), "llm_used": False}


# --------------------------------------------------------------------------- #
# Operations view (owner)
# --------------------------------------------------------------------------- #

def recent_errors(data_dir: Path, limit: int = RECENT_ERRORS) -> list[str]:
    """The last ERROR / WARNING lines of the engine log (scripts/launch/start_carlegid.sh), secrets masked."""
    from engine.coding.verification.security.secret_scan import mask_secrets

    path = Path(data_dir) / "logs" / "engine.log"
    try:
        with path.open("rb") as handle:
            handle.seek(max(0, path.stat().st_size - LOG_TAIL_BYTES))
            text = handle.read().decode("utf-8", "replace")
    except OSError:
        return []
    lines = [line for line in text.splitlines() if "| ERROR " in line or "| WARNING " in line or "| CRITICAL " in line]
    return [mask_secrets(line[:500])[0] for line in lines[-limit:]]


def _queued_turns(runner) -> int:
    slots = getattr(runner, "_turn_slots", None)
    waiters = getattr(slots, "_waiters", None) if slots is not None else None
    return len(waiters) if waiters else 0


async def operations_view(services: EngineHealth, runner=None) -> dict[str, Any]:
    resources = await services.memory_planner.resources()
    users = [{key: user.get(key) for key in ("id", "username", "display_name", "role", "last_seen")}
             for user in services.users.list_users()]
    active = runner.active_conversations() if runner is not None else []
    gpu_queue = getattr(getattr(services.ollama, "gpu", None), "queued_generations", None)
    jobs = []
    if services.scheduler is not None:
        jobs = [{"id": job.id, "title": job.title, "kind": job.kind, "detail": job.detail,
                 "elapsed_s": int(time.time() - job.started_at)} for job in services.scheduler.running.values()]
    automations = [dict(row) for row in services.database.query(
        "SELECT id, user_id, title, kind, enabled, next_run_at, last_run_at, last_status FROM scheduled_tasks "
        "ORDER BY enabled DESC, next_run_at")]
    backups = services.backups.list_backups()
    return {
        "models": resources.get("models", []), "gpu": resources.get("gpu"), "ram": resources.get("ram"),
        "kv_cache": resources.get("kv_cache"), "users": users,
        "turns": {"running": len(active), "queued": _queued_turns(runner) if runner is not None else 0,
                  "gpu_queue": gpu_queue() if callable(gpu_queue) else 0,
                  "max_parallel": services.settings.server.max_parallel_turns},
        "jobs": jobs, "automations": automations, "mcp": services.mcp.describe() if services.mcp else [],
        "backups": {"count": len(backups), "latest": backups[:3],          # list_backups: newest first
                    "encryption": services.backups.encryption()},
        "recent_errors": await asyncio.to_thread(recent_errors, services.settings.paths.data_dir),
    }


# --------------------------------------------------------------------------- #
# Support bundle
# --------------------------------------------------------------------------- #

def redact(value: Any, key: str = "") -> Any:
    """The structure with every value under a secret-looking key replaced (non-empty values only)."""
    lowered = key.lower()
    if isinstance(value, dict):
        return {k: redact(v, str(k)) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact(item, key) for item in value]
    if lowered and isinstance(value, str) and value and any(part in lowered for part in SECRET_KEY_PARTS):
        return REDACTED                                # strings only: counts such as max_tokens stay readable
    if isinstance(value, Path):
        return str(value)
    return value


def settings_snapshot(settings) -> dict[str, Any]:
    """The effective settings as plain data (dataclasses to dicts), secrets redacted."""
    def plain(value: Any) -> Any:
        if dataclasses.is_dataclass(value) and not isinstance(value, type):
            return {f.name: plain(getattr(value, f.name)) for f in dataclasses.fields(value)}
        if isinstance(value, dict):
            return {str(k): plain(v) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [plain(item) for item in value]
        if isinstance(value, (str, int, float, bool)) or value is None:
            return value
        return str(value)

    return redact(plain(settings))


async def support_bundle(services: EngineHealth, runner=None, project: str | None = None) -> dict[str, Any]:
    """Checks + operations view + settings, secrets redacted (keys) and masked (scanner): safe to attach to a report."""
    import platform

    from engine.coding.verification.security.secret_scan import mask_secrets
    from engine.core.ids import utc_now_iso

    bundle = {
        "carlegid": "support bundle", "generated_at": utc_now_iso(),
        "platform": {"system": platform.system(), "release": platform.release(), "machine": platform.machine(),
                     "python": platform.python_version(), "cpus": os.cpu_count()},
        "doctor": await run_checks(services, project=project),
        "operations": await operations_view(services, runner),
        "settings": settings_snapshot(services.settings),
    }
    bundle["operations"]["users"] = [{"role": user.get("role"), "last_seen": user.get("last_seen")}
                                     for user in bundle["operations"]["users"]]   # no names in a bundle
    masked, hits = mask_secrets(json.dumps(redact(bundle), ensure_ascii=False, default=str))
    data = json.loads(masked)
    data["secrets_masked"] = len(hits)
    return data
