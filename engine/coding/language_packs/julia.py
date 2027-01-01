"""
The Julia language pack: a Julia project's coding turns get the Julia tools (engine/domains/computing/julia/tools/: the
persistent session, Pkg, tests / format / JET / Aqua, performance) and a short note with what is installed here.

Detection (engine/domains/computing/julia/project.is_julia_project): a Project.toml / JuliaProject.toml with Julia content, or a folder
whose code is mostly .jl files. Setting: julia.pack (default on; off = Julia projects are treated as before).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from engine.coding.language_packs import LanguagePack

TOOLS = ("julia_session", "julia_pkg", "julia_check", "julia_perf")
# Development tools the note reports as missing (optional: the tools say how to add them when needed)
DEV_PACKAGES = ("Revise", "BenchmarkTools", "JET", "JuliaFormatter", "Aqua", "TestItemRunner", "LanguageServer")
NOTE_TITLE = "## Julia project (Julia language pack)"


def enabled(settings: Any) -> bool:
    return bool(getattr(getattr(settings, "julia", None), "pack", True))


def detect(root: Path) -> bool:
    from engine.domains.computing.julia.project import is_julia_project
    return is_julia_project(root)


def note(root: Path, settings: Any) -> str:
    from engine.domains.computing.julia import runtime
    from engine.domains.computing.julia.project import project_facts

    facts = project_facts(root)
    executable = runtime.find_julia(settings)
    lines = [NOTE_TITLE]
    if executable:
        version = runtime.version_text(runtime.julia_version(executable))
        threads = str(getattr(getattr(settings, "julia", None), "threads", "auto") or "1")
        lines.append(f"- Julia {version} ({executable}, threads {threads}).")
    else:
        lines.append(f"- {runtime.missing_julia_message()}")
    project = f"{facts.name} {facts.version}".strip() or root.name
    parts = [f"project {project}" + (" (package)" if facts.is_package else ""),
             f"{len(facts.deps)} dependencies"]
    if facts.manifest:
        parts.append(f"{facts.manifest}" + (f" for Julia {facts.manifest_julia}" if facts.manifest_julia else ""))
    else:
        parts.append("no Manifest (julia_pkg instantiate after the user's OK)")
    tests = facts.tests or "no test/runtests.jl"
    if facts.testitems:
        tests += ", @testitem blocks"
    parts.append(f"tests: {tests}")
    if facts.docs:
        parts.append(f"docs: {facts.docs}")
    lines.append("- " + "; ".join(parts) + ".")
    if facts.missing_compat:
        lines.append(f"- No [compat] bound for: {', '.join(facts.missing_compat[:10])} (julia_pkg action=compat).")
    lines += [
        "- Run Julia in julia_session (ONE persistent process: compile once, Revise reloads edited files), not "
        "`julia` in run_shell for every step.",
        "- julia_check: test (per-testset results), coverage, format_check / format, jet, aqua, docs. julia_pkg: "
        "status, instantiate / add / update (the user confirms), compat. julia_perf: benchmark, type_stability, "
        "allocations, profile, threads, gpu (free VRAM checked first).",
        "- Numbers and timings come from running the code, never estimated.",
    ]
    if executable:
        available = runtime.available_packages(settings, root)
        missing = [name for name in DEV_PACKAGES if name not in available]
        if missing:
            lines.append(f"- Not installed here: {', '.join(missing)} (only with the user's OK: julia_pkg add).")
    return "\n".join(lines)


PACK = LanguagePack("julia", "Julia", detect, TOOLS, note, enabled)
