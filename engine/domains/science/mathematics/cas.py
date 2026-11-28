"""
External free computer-algebra programs of the Mathematics agent, the second engine next to SymPy (two CAS agreeing is
one of the item's independent checks) and the specialist for some areas:

    pari       PARI/GP      number theory, elliptic curves, very large integers
    gap        GAP          groups (presentations, character tables, permutation / matrix groups)
    singular   Singular     commutative algebra, Groebner bases, singularities
    macaulay2  Macaulay2    commutative algebra and algebraic geometry (Linux / macOS)
    maxima     Maxima       general symbolic computation (a second CAS for cross-checks)
    octave     GNU Octave   MATLAB-compatible numerics, .m scripts
    julia      Julia        fast numerical exploration (experimental mathematics)
    lean       Lean 4       formal proofs (optional, several GB with Mathlib)

The model writes the program's code; it runs in the task sandbox (network off, only the program's installation and
a fresh scratch folder readable / writable), stopped after mathematics.cas_timeout_s. An AREA instead of a program
name picks the best installed program for this operating system (AREA_PROGRAMS), and the answer says which one ran.
Nothing is ever installed: a missing program returns the install hint for this OS.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from engine.core.i18n import msg
from engine.core.service_views import SettingsView

MAX_CODE_CHARS = 60_000
MAX_OUTPUT_CHARS = 20_000


@dataclass(frozen=True)
class Program:
    key: str                                  # dependency key of the Mathematics agent
    suffix: str                               # script file suffix
    footer: str                               # appended so the program exits after the script
    label: str

    def argv(self, executable: str, script: Path) -> list[str]:
        name = Path(executable).name.lower()
        if self.key == "pari":
            return [executable, "-q", "-f", str(script)]
        if self.key == "gap":
            return [executable, "-q", "-b", str(script)]
        if self.key == "maxima":
            return [executable, "--very-quiet", f"--batch={script}"]
        if self.key == "octave":
            return [executable, "--no-gui", "--quiet", "--norc", str(script)] if "cli" not in name else \
                [executable, "--quiet", "--norc", str(script)]
        if self.key == "singular":
            return [executable, "-q", str(script)]
        if self.key == "macaulay2":
            return [executable, "--script", str(script)]
        if self.key == "julia":
            return [executable, "--startup-file=no", str(script)]
        if self.key == "lean":
            return [executable, str(script)]
        raise KeyError(self.key)


PROGRAMS = {
    "pari": Program("pari", ".gp", "\n\\q\n", "PARI/GP"),
    "gap": Program("gap", ".g", "\nQUIT;\n", "GAP"),
    "maxima": Program("maxima", ".mac", "\n", "Maxima"),
    "octave": Program("octave", ".m", "\n", "GNU Octave"),
    "singular": Program("singular", ".sing", "\nquit;\n", "Singular"),
    "macaulay2": Program("macaulay2", ".m2", "\n", "Macaulay2"),
    "julia": Program("julia", ".jl", "\n", "Julia"),
    "lean": Program("lean", ".lean", "\n", "Lean 4"),
}

# The best free program per area and operating system, first installed wins
AREA_PROGRAMS = {
    "number_theory": {"any": ("pari", "gap", "maxima")},
    "groups": {"any": ("gap",)},
    "commutative_algebra": {"linux": ("macaulay2", "singular"), "macos": ("macaulay2", "singular"),
                            "windows": ("singular",)},
    "symbolic": {"any": ("maxima",)},
    "matlab": {"any": ("octave",)},
    "numeric": {"any": ("julia", "octave")},
    "proofs": {"any": ("lean",)},
}


def candidates(area: str, os_name: str) -> tuple[str, ...]:
    table = AREA_PROGRAMS.get(area)
    if table is None:
        raise KeyError(area)
    return table.get(os_name) or table.get("any") or ()


def choose(area_or_program: str, agent: Any, settings: Any) -> tuple[Program | None, str, str]:
    """(program, executable, "") for the first installed program of an area (or the named program), else
    (None, "", the install hints of the candidates for this OS)."""
    from engine.domains.framework import dependencies

    os_name = dependencies.current_os()
    key = area_or_program.strip().lower()
    keys = (key,) if key in PROGRAMS else candidates(key, os_name)
    by_key = {dep.key: dep for dep in agent.dependencies}
    wanted = [by_key[k] for k in keys if k in by_key and dependencies.applies(by_key[k], os_name)]
    if not wanted:
        return None, "", f"no program for {area_or_program!r} on this operating system"
    statuses = dependencies.check(wanted, settings, os_name)
    for status in statuses:
        if status.installed:
            return PROGRAMS[status.dependency.key], status.found, ""
    if "octave" in keys:                          # also octave_run's places: octave.program, the carlegid_octave env
        from engine.tools.code.octave import find_octave
        found = find_octave(settings)
        if found:
            return PROGRAMS["octave"], found, ""
    return None, "", "\n".join(dependencies.missing_message(s.dependency, os_name) for s in statuses)


def _scratch(context: Any) -> Path:
    base = context.workspace / "math_cas"
    base.mkdir(parents=True, exist_ok=True)
    number = 1
    while True:                                   # mkdir is the claim: two runs at once never share a folder
        folder = base / f"run_{number}"
        try:
            folder.mkdir()
            return folder
        except FileExistsError:
            number += 1


async def run_code(context: Any, program: Program, executable: str, code: str,
                   timeout_s: float | None = None) -> tuple[int, str, bool]:
    """Runs `code` with the program, sandboxed and offline: (exit code, output, timed out)."""
    from engine.domains.science.mathematics import mathematics_settings
    from engine.sandbox.core import EXIT_TIMEOUT, PURPOSE_SCRIPT, plan_for, run_sandboxed

    if len(code) > MAX_CODE_CHARS:
        raise ValueError(f"code longer than {MAX_CODE_CHARS} characters")
    folder = _scratch(context)
    script = folder / f"script{program.suffix}"
    script.write_text(code + program.footer, encoding="utf-8")
    services: SettingsView = context.services
    limit = float(timeout_s or mathematics_settings(services.settings).cas_timeout_s)
    install, extra_env = Path(executable).resolve().parent.parent, None
    if program.key == "octave":                   # a conda Octave needs OCTAVE_HOME; no display (engine/tools/code/octave.py)
        from engine.tools.code.octave import install_root, octave_env
        install, extra_env = install_root(executable), octave_env(executable)
    plan = plan_for(context, purpose=PURPOSE_SCRIPT, readable=[install, folder], writable=[folder], cwd=folder,
                    network=False, include_project=False, timeout_s=limit)
    await context.status(msg("Mathematics: running {program}", program=program.label))
    run = await run_sandboxed(plan, program.argv(executable, script), folder, limit, workspace=context.workspace,
                              label=program.label, extra_env=extra_env)
    return run.code, (run.output or "")[-MAX_OUTPUT_CHARS:], run.exit_reason == EXIT_TIMEOUT
