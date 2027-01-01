"""Helpers shared by the tools."""

from __future__ import annotations

import asyncio
import os
import sys
import zipfile
from pathlib import Path

from engine.core.i18n import msg
from engine.tools.framework.base import ToolContext, ToolResult, truncate
from engine.domains.framework.domain_tool import DomainTool, to_json
from engine.core.service_views import SettingsView


MAX_RESULT_CHARS = 24_000


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

def electronics_settings(context: ToolContext):
    from engine.core.settings import ElectronicsSettings

    services: SettingsView = context.services
    return getattr(services.settings, "electronics", None) or ElectronicsSettings()


def _agent():
    from engine.domains.engineering.electronics.agent import AGENT

    return AGENT


def _require(context: ToolContext, keys: list[str]) -> str:
    from engine.domains.framework import dependencies

    services: SettingsView = context.services
    return dependencies.require(_agent(), keys, services.settings)


def _program(context: ToolContext, key: str, configured: str = "") -> tuple[str, str]:
    """(path of the program, "") or ("", the not-installed message with the install command for this OS)."""
    from engine.domains.framework import dependencies
    from engine.core.platform.program_paths import find_configured

    if configured:
        found = find_configured(configured)
        if found:
            return found, ""
    problem = _require(context, [key])
    if problem:
        return "", problem
    dependency = next(dep for dep in _agent().dependencies if dep.key == key)
    services: SettingsView = context.services
    status = dependencies.check([dependency], services.settings)
    return (status[0].found if status else ""), ""


def _json(data) -> str:
    return to_json(data, limit=MAX_RESULT_CHARS)


def _path(arguments: dict, context: ToolContext, key: str = "path", required: bool = True,
          folder_ok: bool = False) -> Path | None:
    from engine.coding.workspace.paths import resolve_code_path
    from engine.domains.engineering.electronics import ElectronicsError

    raw = str(arguments.get(key) or "").strip()
    if not raw:
        if required:
            raise ElectronicsError(f"{key} is required")
        return None
    path = resolve_code_path(raw, context)
    if not (path.is_file() or (folder_ok and path.is_dir())):
        raise ElectronicsError(f"{path} does not exist" + ("" if folder_ok else " or is not a file"))
    return path


def _outputs(context: ToolContext) -> Path:
    folder = context.workspace / "outputs"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _output(context: ToolContext, stem: str, suffix: str) -> Path:
    from engine.tools.media.subtitles import unique_output

    return unique_output(_outputs(context), stem, suffix)


def _output_dir(context: ToolContext, stem: str) -> Path:
    target = _output(context, stem, "")
    target.mkdir(parents=True)
    return target


def _target(name: str, context: ToolContext, required: bool = True):
    """The compilable target named by the user: (its text, its pin map or None).

    A known board gives its pin map; an FQBN of a board without one is still a valid build target, so it comes back
    with None. Anything else is an unknown board (ElectronicsError)."""
    from engine.domains.engineering.electronics import ElectronicsError, boards

    text = str(name or "").strip() or electronics_settings(context).default_board
    if not text:
        if required:
            raise ElectronicsError("which board? (uno, nano, mega, esp32, esp8266, pico, nano_33_iot... or an FQBN)")
        return "", None
    try:
        return text, boards.get(text)
    except ElectronicsError:
        if ":" in text:
            return text, None                            # an FQBN of a board without a pin map: still buildable
        raise


def _board(name: str, context: ToolContext):
    """The pin map of the named board; an FQBN without one is a handled ElectronicsError, never None."""
    from engine.domains.engineering.electronics import ElectronicsError, boards

    text, board = _target(name, context)
    if board is None:
        raise ElectronicsError(f"no pin map for {text!r}: it compiles by its FQBN (elx_build), but pin checks need "
                               "one of these boards: " + ", ".join(b["key"] for b in boards.listing()))
    return board


def _fqbn(arguments: dict, context: ToolContext) -> tuple[str, object]:
    from engine.domains.engineering.electronics import ElectronicsError

    text, board = _target(arguments.get("board"), context, required=False)
    fqbn = str(arguments.get("fqbn") or "").strip() or (board.fqbn if board is not None else text)
    if not fqbn or ":" not in fqbn:
        raise ElectronicsError("give the board (uno, esp32, ...) or its FQBN (arduino:avr:uno)")
    return fqbn, board


def arduino_dirs() -> list[Path]:
    """arduino-cli's data, user and cache folders on this OS (only the ones that exist)."""
    home = Path.home()
    if sys.platform.startswith("win"):
        candidates = [Path(os.environ.get("LOCALAPPDATA", str(home))) / "Arduino15", home / "Documents" / "Arduino"]
    elif sys.platform == "darwin":
        candidates = [home / "Library" / "Arduino15", home / "Documents" / "Arduino",
                      home / "Library" / "Caches" / "arduino"]
    else:
        candidates = [home / ".arduino15", home / "Arduino", home / ".cache" / "arduino"]
    return [path for path in candidates if path.exists()]


def kicad_dirs() -> list[Path]:
    home = Path.home()
    candidates = [home / ".config" / "kicad", home / ".local" / "share" / "kicad", home / ".cache" / "kicad",
                  home / "Library" / "Preferences" / "kicad", home / "Documents" / "KiCad"]
    return [path for path in candidates if path.exists()]


async def _sandboxed(context: ToolContext, command: list[str], readable: list[Path], writable: list[Path],
                     timeout_s: float, label: str, network: bool = False, require_isolation: str = ""):
    """
    A program in the task sandbox: only the given paths, time limit, network off unless an install needs it.
    require_isolation: why the input can run commands of its own (e.g. an ngspice .control block with `shell`): then
    the run is refused where no sandbox can isolate it, instead of running on the host with the limits only.
    """
    from engine.domains.engineering.electronics import ElectronicsError
    from engine.sandbox.core import PURPOSE_INSTALL, PURPOSE_SCRIPT, plan_for, run_sandboxed

    program = Path(command[0]).resolve()
    plan = plan_for(context, purpose=PURPOSE_INSTALL if network else PURPOSE_SCRIPT,
                    readable=[*readable, program.parent.parent], writable=writable, cwd=context.workspace,
                    network=network, include_project=False, timeout_s=timeout_s,
                    network_reason=label if network else "")
    if require_isolation and not plan.isolated:
        raise ElectronicsError(f"{require_isolation}: it runs only in an isolated sandbox (bubblewrap), which is not "
                               "available here. Remove the block (give the analysis instead) or run it yourself.")
    return await run_sandboxed(plan, command, context.workspace, timeout_s, workspace=context.workspace, label=label)


async def _host(context: ToolContext, command: list[str], timeout_s: float) -> tuple[int, str]:
    """A confirmed hardware action: it needs the USB / serial devices, so it runs outside the sandbox."""
    from engine.tools.code.execution import run_process

    return await run_process(command, context.workspace, timeout_s)


def _write_svg(context: ToolContext, stem: str, svg: str) -> Path:
    target = _output(context, stem, ".svg")
    target.write_text(svg, encoding="utf-8")
    return target


def _hardware_refusal(arguments: dict, context: ToolContext) -> str:
    """Why a write to a real board / device may not happen now ("" = it may, the dialog already said yes)."""
    if not electronics_settings(context).board_writes:
        return "writing to boards and devices is turned off (electronics.board_writes: false)"
    if not arguments.get("user_asked"):
        return "a board or device is written only when the user explicitly asks for it"
    if not getattr(context, "interactive", False):
        return ("boards and devices are written only in a chat turn with the user present (never from automations, "
                "schedules or remote channels)")
    return ""


class _ElecTool(DomainTool):
    """Runs compute() in a thread; the errors of the electronics package become a failure text."""

    owner_only = True

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.engineering.electronics import ElectronicsError

        try:
            return await asyncio.to_thread(self.compute, arguments, context)
        except (ElectronicsError, ValueError, OSError, KeyError, TypeError, zipfile.BadZipFile) as exc:
            return ToolResult.failure(str(exc))

    def compute(self, arguments: dict, context: ToolContext) -> ToolResult:
        raise NotImplementedError


class _AsyncElecTool(DomainTool):
    """Tools that run programs: run_async(); package errors become a failure text."""

    owner_only = True

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.engineering.electronics import ElectronicsError

        try:
            return await self.run_async(arguments, context)
        except (ElectronicsError, ValueError, OSError, KeyError, TypeError) as exc:
            return ToolResult.failure(str(exc))

    async def run_async(self, arguments: dict, context: ToolContext) -> ToolResult:
        raise NotImplementedError


# --------------------------------------------------------------------------- #
# elx_build
# --------------------------------------------------------------------------- #

async def compile_sketch(arguments: dict, context: ToolContext) -> tuple[dict, list[Path]]:
    """arduino-cli (or PlatformIO for a platformio.ini project) in the sandbox; (result, files)."""
    from engine.domains.engineering.electronics import ElectronicsError, arduino, sketch_check

    path = _path(arguments, context, folder_ok=True)
    settings = electronics_settings(context)
    project = arduino.is_platformio(path)
    if project is not None:
        pio, problem = _program(context, "platformio")
        if not pio:
            raise ElectronicsError(problem)
        await context.status(msg("Building the PlatformIO project"))
        run = await _sandboxed(context, arduino.platformio_command(pio, project, environment=str(
            arguments.get("environment") or "")), [project], [project / ".pio", Path.home() / ".platformio"],
            float(settings.process_timeout_s), f"pio run {project.name}")
        result = {"builder": "PlatformIO", "project": str(project), "ok": run.code == 0,
                  **arduino.parse_compile(run.output)}
        if run.code != 0 and not result["errors"]:
            result["output"] = truncate(run.output.strip(), 3000)
        return result, []
    cli, problem = _program(context, "arduino_cli", settings.arduino_cli)
    if not cli:
        raise ElectronicsError(problem)
    fqbn, board = _fqbn(arguments, context)
    folder, copied = arduino.prepare_sketch(path, _outputs(context))
    build = _output_dir(context, f"{folder.name}_build")
    await context.status(msg("Compiling the sketch for {fqbn}", fqbn=fqbn))
    run = await _sandboxed(context, arduino.compile_command(cli, folder, fqbn, build),
                           [folder, *arduino_dirs()], [build, *arduino_dirs()], float(settings.process_timeout_s),
                           f"arduino-cli compile {folder.name}")
    result = {"builder": "arduino-cli", "fqbn": fqbn, "sketch_folder": str(folder), "copied_to_outputs": copied,
              "build_path": str(build), "ok": run.code == 0, **arduino.parse_compile(run.output)}
    if run.code != 0 and not result["errors"]:
        result["output"] = truncate(run.output.strip(), 3000)
    images = sorted(p for p in build.glob("*") if p.suffix in (".hex", ".bin", ".uf2", ".elf"))
    result["images"] = [p.name for p in images]
    if board is not None:
        main = next(iter(sorted(folder.glob("*.ino"))), None)
        if main is not None:
            checked = sketch_check.check(main.read_text(encoding="utf-8", errors="replace"), board)
            result["pin_check"] = {"errors": checked["errors"], "findings": checked["findings"][:20]}
    return result, []
