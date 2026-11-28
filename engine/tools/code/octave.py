"""
octave_run (D109, the owner's YES 2026-10-19): GNU Octave runs MATLAB-compatible code, existing .m scripts as they
are, .mat files read and written, plots saved as files, with a structured result.

Where it runs: the task sandbox with the network OFF (bubblewrap or a container); without real isolation the call is
refused instead of run with fewer guarantees, so the tool never reaches the network. The only writable place is a NEW
job folder of the chat's outputs (outputs/octave_run, octave_run_2...), which is also the working folder: relative
names written by the code (save("-v7", "out.mat", ...), csvwrite, print) land there. A script given by path is read
where it is (its folder is added to Octave's path, read-only, so its helper functions are found); input files are
copied into the job folder so `load data.mat` works as in MATLAB. Both go through the path permission rules of a read
(path_scope file_read). Every figure still open at the end is printed to figure_<n>.png (headless: the gnuplot
toolkit, the window system is off).

Which Octave (any OS, never installed by CarlEgid): the setting octave.program (a path or a name), then the PATH
(with tools.extra_program_dirs and the carlegid_tools environment, engine/core/platform/program_paths.py), then the
conda environment octave.conda_env (default carlegid_octave), then the usual folders of the Windows installer and the
macOS application. A conda Octave needs OCTAVE_HOME (its activation script sets it): it is set to the environment.
Absent: the failure says how to install it on this OS. Octave packages (signal, control, statistics...) are never
installed by the tool (`pkg install` needs the network, which is off).

Output bounded: the printed output (head and tail, octave.max_output_chars), at most octave.max_files files listed.
Policy "ask" (it runs code, like run_python). Main loop: keyword only (KEYWORDS); the Physics, Electrical and
Mechanics agents list it among their tools. MCP: offered by `carlegid mcp-serve` when named in
integrations.mcp_serve.tools AND allow_modifying (it writes its job folder).
"""

from __future__ import annotations

import os
import shutil
import sys
import time
from pathlib import Path

from engine.core.i18n import msg
from engine.tools.framework.base import PATH_SCOPE_READ, Tool, ToolContext, ToolResult, resolve_target, truncate
from engine.tools.framework.definition import ToolAnnotations
from engine.core.service_views import SettingsView

PROGRAM_NAMES = ("octave-cli", "octave")
# Offered in the main loop only when the request names Octave / MATLAB code, a .m script or a .mat file (added to the
# tool selector at start-up, engine/app/container.py). "octave" alone is also the musical interval: only with a word of
# computing; "a.m." / "p.m." are not .m files
KEYWORDS = (r"\bgnu[ -]?octave\b|\boctave[ -](script|code|cli|function|session|package|toolbox|run)|"
            r"\b(in|with|using|con|usando|mit|avec|en) octave\b|\bmatlab\b|\.mat\b|\b\w{2,}\.m\b(?!\.)")
MARKER = "@@CARLEGID_OCTAVE@@"
NOISE = ("warning: your version of GraphicsMagick limits images to 8 bits per pixel",)
MAX_CODE_CHARS = 60_000
MAX_SCRIPT_BYTES = 2_000_000
MAX_INPUTS = 20
INSTALL_HINTS = {
    "linux": "sudo apt install octave (Debian / Ubuntu; dnf / pacman elsewhere), or without administrator rights: "
             "conda create -n carlegid_octave -c conda-forge octave",
    "macos": "brew install octave, or: conda create -n carlegid_octave -c conda-forge octave",
    "windows": "winget install GNU.Octave (or the installer from https://octave.org/download)",
}
# Installed outside the PATH by the official installers: the newest version first
INSTALLER_FOLDERS = ("C:/Program Files/GNU Octave/Octave-*/mingw64/bin", "~/AppData/Local/Programs/GNU Octave/Octave-*/mingw64/bin",
                     "/Applications/Octave-*.app/Contents/Resources/usr/bin")

OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "ok": {"type": "boolean"},
        "exit_code": {"type": "integer"},
        "timed_out": {"type": "boolean"},
        "error": {"type": "string"},
        "output": {"type": "string"},
        "files": {"type": "array", "items": {"type": "string"}},
        "folder": {"type": "string"},
        "version": {"type": "string"},
        "seconds": {"type": "number"},
    },
    "required": ["ok", "exit_code", "output", "files"],
}


def octave_settings(settings):
    from engine.core.settings import OctaveSettings

    return getattr(settings, "octave", None) or OctaveSettings()


def current_os() -> str:
    return "windows" if sys.platform.startswith("win") else "macos" if sys.platform == "darwin" else "linux"


def install_hint() -> str:
    return (f"GNU Octave is not installed (or not found). Ask the user to install it (free, GPL): "
            f"{INSTALL_HINTS[current_os()]}; or set octave.program to its octave-cli. Nothing was run.")


def find_octave(settings=None) -> str:
    """The Octave executable: the setting, the PATH (+ extra folders), the conda env, the installers' folders; ""."""
    from engine.core.platform import program_paths as paths

    options = octave_settings(settings)
    configured = str(options.program or "").strip()
    if configured:
        return paths.find_configured(configured) or ""
    found = paths.which_any(*PROGRAM_NAMES)
    if found:
        return found
    if not paths.autodetect_enabled():
        return ""
    prefix = paths.conda_env_prefix(str(options.conda_env or "").strip())
    if prefix is not None:
        for folder in paths.env_program_dirs(prefix):
            for name in PROGRAM_NAMES:
                for candidate in (folder / name, folder / f"{name}.exe"):
                    if candidate.is_file() and os.access(candidate, os.X_OK):
                        return str(candidate)
    names = tuple(f"{name}.exe" for name in PROGRAM_NAMES) if current_os() == "windows" else PROGRAM_NAMES
    return paths.find_installed(names, INSTALLER_FOLDERS) or ""


def conda_prefix(executable: str) -> Path | None:
    """The conda environment an executable belongs to (…/env/bin/octave-cli, …/env/Library/bin/...), else None."""
    real = Path(os.path.realpath(executable))
    for parent in list(real.parents)[:3]:
        if (parent / "conda-meta").is_dir():
            return parent
    return None


def install_root(executable: str) -> Path:
    """What the sandbox must be able to read of the installation (the conda env, or the folder above bin)."""
    prefix = conda_prefix(executable)
    if prefix is not None:
        return prefix
    real = Path(os.path.realpath(executable))
    return real.parent.parent if real.parent.name == "bin" else real.parent


def octave_env(executable: str) -> dict[str, str]:
    """Variables of a run: OCTAVE_HOME of a conda Octave, its bin folder first on the PATH (gnuplot), no display."""
    env = {"DISPLAY": "", "WAYLAND_DISPLAY": ""}
    folder = str(Path(os.path.realpath(executable)).parent)
    env["PATH"] = folder + os.pathsep + os.environ.get("PATH", "")
    prefix = conda_prefix(executable)
    if prefix is not None:
        env["OCTAVE_HOME"] = str(prefix / "Library" if current_os() == "windows" else prefix)
    return env


def argv(executable: str, wrapper: Path) -> list[str]:
    flags = ["--quiet", "--norc", "--no-history", "--no-window-system"]
    if "cli" not in Path(executable).name.lower():
        flags.insert(0, "--no-gui")
    return [executable, *flags, str(wrapper)]


def _quoted(path: Path | str) -> str:
    """An Octave single-quoted string literal (no escape processing; ' doubled)."""
    return "'" + str(path).replace("'", "''") + "'"


def wrapper_code(sources: list[Path], script_dir: Path | None) -> str:
    """The run: headless figures, the sources in order (errors caught and marked), open figures to PNG, exit code."""
    lines = ["more off;", 'warning("off", "Octave:gnuplot-graphics");',
             f'printf("{MARKER} version %s\\n", version());',
             'if any(strcmp(available_graphics_toolkits(), "gnuplot")) && '
             '(!isempty(file_in_path(getenv("PATH"), "gnuplot")) || !isempty(file_in_path(getenv("PATH"), "gnuplot.exe")))',
             '  graphics_toolkit("gnuplot");', "end",
             'set(0, "defaultfigurevisible", "off");']
    if script_dir is not None:
        lines.append(f"addpath({_quoted(script_dir)});")
    lines.append("carlegid__status = 0;")
    for source in sources:
        lines += ["if carlegid__status == 0", "  try", f"    source({_quoted(source)});",
                  "  catch carlegid__err",
                  '    carlegid__where = "";',
                  "    if !isempty(carlegid__err.stack)",
                  '      carlegid__where = sprintf(" (%s, line %d)", carlegid__err.stack(1).name, '
                  "carlegid__err.stack(1).line);",
                  "    end",
                  f'    fprintf(2, "{MARKER} error %s%s\\n", strrep(carlegid__err.message, "\\n", " "), carlegid__where);',
                  "    carlegid__status = 1;", "  end", "end"]
    lines += ['carlegid__figs = sort(findall(0, "type", "figure"));',
              "for carlegid__k = 1:numel(carlegid__figs)",
              "  try",
              '    print(carlegid__figs(carlegid__k), "-dpng", sprintf("figure_%d.png", carlegid__figs(carlegid__k)));',
              "  catch carlegid__err",
              f'    fprintf(2, "{MARKER} plot %s\\n", strrep(carlegid__err.message, "\\n", " "));',
              "  end", "end", "exit(carlegid__status);", ""]
    return "\n".join(lines)


def parse_output(raw: str) -> tuple[str, str, str, list[str]]:
    """(printed output without the markers and known noise, version, first error, plot problems)."""
    kept, version, errors, plots = [], "", [], []
    for line in (raw or "").splitlines():
        stripped = line.strip()
        if stripped.startswith(MARKER):
            kind, _, text = stripped[len(MARKER):].strip().partition(" ")
            if kind == "version":
                version = text.strip()
            elif kind == "error":
                errors.append(text.strip())
            elif kind == "plot":
                plots.append(text.strip())
            continue
        if stripped in NOISE:
            continue
        kept.append(line)
    return "\n".join(kept).strip("\n"), version, (errors[0] if errors else ""), plots


def _snapshot(folder: Path) -> dict[Path, tuple[int, int]]:
    found = {}
    for path in folder.rglob("*"):
        if path.is_file():
            stat = path.stat()
            found[path] = (stat.st_mtime_ns, stat.st_size)
    return found


class OctaveRunTool(Tool):
    name = "octave_run"
    title = "GNU Octave"
    group = "code"                          # runs code: only with computer access (like run_python)
    path_scope = PATH_SCOPE_READ            # the script and the inputs are read; it writes only its new job folder
    path_arguments = ("script", "inputs")
    reads_external_files = True             # the output may echo a downloaded script / data file
    offline_only = True                     # network off in the sandbox, refused without isolation
    keyword_only = True                     # main loop: only through KEYWORDS, never a semantic extra
    description = (
        "GNU Octave (MATLAB-compatible) offline in the sandbox: code and/or an existing .m script; inputs (.mat, .csv) "
        "copied into a new job folder where outputs and open figures (PNG) are saved."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "code": {"type": "string", "description": "Octave code"},
            "script": {"type": "string", "description": ".m file to run"},
            "inputs": {"type": "array", "items": {"type": "string"}, "description": "Files to copy in"},
            "timeout_s": {"type": "number", "description": "Seconds"},
        },
    }
    output_schema = OUTPUT_SCHEMA
    annotations = ToolAnnotations(destructive_hint=False, open_world_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        what = str(arguments.get("script") or "") or str(arguments.get("code") or "")
        return msg("Run {command} (sandboxed, network off, results in a new outputs folder)",
                   command=f"GNU Octave: {what[:300]}")

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        services: SettingsView = context.services
        settings = services.settings
        options = octave_settings(settings)
        code = str(arguments.get("code") or "")
        raw_script = str(arguments.get("script") or "").strip()
        if not code.strip() and not raw_script:
            return ToolResult.failure("give the Octave code (code) or a .m file (script)")
        if len(code) > MAX_CODE_CHARS:
            return ToolResult.failure(f"code longer than {MAX_CODE_CHARS} characters: save it as a .m file (script)")
        base = self.path_base(context)
        script = resolve_target(raw_script, base) if raw_script else None
        if script is not None:
            if script.suffix.lower() != ".m" or not script.is_file():
                return ToolResult.failure(f"script must be an existing .m file: {script}")
            if script.stat().st_size > MAX_SCRIPT_BYTES:
                return ToolResult.failure(f"script larger than {MAX_SCRIPT_BYTES // 1_000_000} MB")
        raw_inputs = arguments.get("inputs") or []
        if not isinstance(raw_inputs, list) or len(raw_inputs) > MAX_INPUTS:
            return ToolResult.failure(f"inputs is a list of at most {MAX_INPUTS} file paths")
        inputs = [resolve_target(str(item), base) for item in raw_inputs if str(item).strip()]
        missing = [str(path) for path in inputs if not path.is_file()]
        if missing:
            return ToolResult.failure("inputs not found (files only): " + ", ".join(missing))
        if sum(path.stat().st_size for path in inputs) > float(options.max_input_mb) * 1_000_000:
            return ToolResult.failure(f"inputs larger than {options.max_input_mb:g} MB in total (octave.max_input_mb)")
        executable = find_octave(settings)
        if not executable:
            return ToolResult.failure(install_hint())
        limit = float(options.timeout_s)
        try:
            asked = float(arguments.get("timeout_s") or 0)
        except (TypeError, ValueError):
            asked = 0.0
        if asked > 0:
            limit = max(1.0, min(asked, limit))
        return await self._run(context, options, executable, code, script, inputs, limit)

    async def _run(self, context: ToolContext, options, executable: str, code: str, script: Path | None,
                   inputs: list[Path], limit: float) -> ToolResult:
        from engine.sandbox.core import EXIT_TIMEOUT, PURPOSE_SCRIPT, plan_for, run_sandboxed
        from engine.storage.output_names import free_folder

        folder = free_folder(context.workspace / "outputs", "octave_run")
        control = context.workspace / "octave" / folder.name          # readable only: the wrapper and the code
        control.mkdir(parents=True, exist_ok=True)
        sources: list[Path] = [script] if script is not None else []
        if code.strip():
            code_file = control / "carlegid_code.m"
            code_file.write_text(code + "\n", encoding="utf-8")
            sources.append(code_file)
        wrapper = control / "carlegid_run.m"
        wrapper.write_text(wrapper_code(sources, script.parent if script is not None else None), encoding="utf-8")
        for path in inputs:
            shutil.copy2(path, folder / path.name)
        before = _snapshot(folder)
        readable = [install_root(executable), control] + ([script.parent] if script is not None else [])
        plan = plan_for(context, purpose=PURPOSE_SCRIPT, readable=readable, writable=[folder], cwd=folder,
                        network=False, include_project=False, timeout_s=limit)
        if not plan.refusal and (not plan.isolated or plan.network):
            return ToolResult.failure(
                "octave_run runs only in an isolated sandbox with the network off (bubblewrap on Linux, or a container "
                "backend: Settings > agent.sandbox), which is not available here; nothing was run")
        await context.status(msg("Running {name}", name="GNU Octave"))
        started = time.monotonic()
        run = await run_sandboxed(plan, argv(executable, wrapper), folder, limit, extra_env=octave_env(executable),
                                  workspace=context.workspace, label="octave_run")
        seconds = round(time.monotonic() - started, 2)
        output, version, error, plot_problems = parse_output(run.output)
        timed_out = run.exit_reason == EXIT_TIMEOUT
        if timed_out:
            error = f"stopped after {limit:g} s (timeout; octave.timeout_s is the limit)"
        elif run.code != 0 and not error:
            error = (output.strip().splitlines() or [f"exit code {run.code}"])[-1][:500]
        if plot_problems:
            output += "\n" + "\n".join(f"plot not saved: {problem}" for problem in plot_problems)
        after = _snapshot(folder)
        produced = sorted(path for path, stamp in after.items() if before.get(path) != stamp)
        listed = produced[:max(0, int(options.max_files))]
        shown = truncate(output, max(500, int(options.max_output_chars)))
        ok = run.code == 0 and not timed_out and not error
        structured = {"ok": ok, "exit_code": int(run.code), "timed_out": timed_out, "error": error, "output": shown,
                      "files": [str(path) for path in listed], "folder": str(folder), "version": version,
                      "seconds": seconds}
        lines = [f"GNU Octave {version or '?'} ({executable}), sandboxed, network off: "
                 f"{'finished' if ok else 'FAILED'} (exit {run.code}, {seconds:g} s)"]
        if error:
            lines.append(f"Error: {error}")
        lines.append("Output:\n" + (shown.strip() or "(none)"))
        if listed:
            more = f" (+{len(produced) - len(listed)} more)" if len(produced) > len(listed) else ""
            lines.append(f"Files in {folder}{more}:\n" + "\n".join(f"- {path.name}" for path in listed))
        if run.note():
            lines.append(run.note())
        text = "\n".join(lines)
        images = [path for path in listed if path.suffix.lower() in (".png", ".svg", ".jpg", ".jpeg")]
        if ok:
            return ToolResult(text, files=images, structured=structured)
        failure = ToolResult.failure(text)
        failure.files, failure.structured = images, structured
        return failure
