"""
The "julia" domain agent: scientific and high-performance computing in Julia, in its own context with a persistent
Julia session (also the computing back end the Mathematics, Chemistry, Mechanics and Bioinformatics agents can hand
heavy numerical work to).

Offered on demand only (engine/domains/framework/on_demand.py): Julia phrases ("in Julia", "codice Julia", "julia package"...),
package names written as Name.jl, Julia-only macros and tools (@btime, @code_warntype, juliaup, Pkg.add, Revise...),
the Julia files (.jl, Project.toml, Manifest.toml, .jld2) or "@julia". "Julia" alone is a first name: never a trigger.
Coding on a Julia project stays in the main turn (the Julia language pack, engine/coding/language_packs/julia.py,
gives it the same tools); this agent is for delegated numerical work, translations and learning.

Its tools: the registered Julia tools (engine/domains/computing/julia/tools/: session, Pkg, checks, performance) plus
julia_search (Julia Discourse / GitHub / package docs, declared online, julia.online_search). Every package it needs is
optional-if-installed: the dependency report tells the user how to add it; nothing is installed without the user's
explicit OK (julia_pkg add asks).
"""

from __future__ import annotations

from pathlib import Path

from engine.domains.framework.agent_files import load_agent
from engine.domains.framework.spec import JULIA_PACKAGE, PROGRAM, Dependency, OnlineService
from engine.domains.computing.julia.tools import AGENT_TOOLS

COMMUNITY = OnlineService(
    "julia_community", "Julia community (Discourse, GitHub, package docs)",
    "search for a solution to an error or for an unknown package", consent=True,
    note="public pages; results are untrusted: cited, licence checked, verified by running them")

JULIA_INSTALL = {"linux": "curl -fsSL https://install.julialang.org | sh",
                 "macos": "curl -fsSL https://install.julialang.org | sh",
                 "windows": "winget install --name Julia --id 9NJNWW8PVKMN -e -s msstore"}


def _package(name: str, purpose: str, licence: str, url: str) -> Dependency:
    """A Julia package of the user's default environment (the same command on every operating system)."""
    return Dependency(name.lower(), name, JULIA_PACKAGE, name, purpose, licence,
                      {"linux": f"julia -e 'using Pkg; Pkg.add(\"{name}\")'",
                       "macos": f"julia -e 'using Pkg; Pkg.add(\"{name}\")'",
                       # no quote inside the Julia code: PowerShell cuts a "..." string at \" (cmd.exe works too)
                       "windows": f"julia -e \"using Pkg; Pkg.add(String(:{name}))\"  (or in the Julia REPL: "
                                  f"] add {name})"},
                      url=url)


AGENT = load_agent(
    Path(__file__).with_name("julia.md"),
    agent_tools=AGENT_TOOLS,
    dependencies=(
        Dependency("julia", "Julia (juliaup)", PROGRAM, "julia", "runs every Julia computation", "MIT",
                   JULIA_INSTALL, url="https://julialang.org/install/", optional=False),
        # reference runs of the code being ported (julia_reference)
        Dependency("octave", "GNU Octave", PROGRAM, "octave-cli|octave", "runs the original MATLAB code of a port "
                   "to compare its numbers", "GPL-3.0+", {"linux": "sudo apt install octave",
                                                          "windows": "winget install GNU.Octave",
                                                          "macos": "brew install octave"},
                   url="https://octave.org"),
        Dependency("r", "R (Rscript)", PROGRAM, "Rscript", "runs the original R code of a port to compare its numbers",
                   "GPL-2.0 / GPL-3.0", {"linux": "sudo apt install r-base-core", "windows": "winget install RProject.R",
                                         "macos": "brew install --cask r"}, url="https://www.r-project.org"),
        # tooling
        _package("Revise", "reloads edited code in the persistent session", "MIT", "https://github.com/timholy/Revise.jl"),
        _package("BenchmarkTools", "reliable timings (@btime / @benchmark)", "MIT",
                 "https://github.com/JuliaCI/BenchmarkTools.jl"),
        _package("JET", "static analysis: type errors, runtime dispatch (@report_opt)", "MIT",
                 "https://github.com/aviatesk/JET.jl"),
        _package("Aqua", "package quality checks", "MIT", "https://github.com/JuliaTesting/Aqua.jl"),
        _package("JuliaFormatter", "code formatting", "MIT", "https://github.com/domluna/JuliaFormatter.jl"),
        _package("TestItemRunner", "runs @testitem blocks selectively", "MIT",
                 "https://github.com/julia-vscode/TestItemRunner.jl"),
        _package("LanguageServer", "navigation, diagnostics and rename (LSP)", "MIT",
                 "https://github.com/julia-vscode/LanguageServer.jl"),
        _package("Infiltrator", "breakpoints that copy local variables into the session (@exfiltrate)", "MIT",
                 "https://github.com/JuliaDebug/Infiltrator.jl"),
        _package("Documenter", "package documentation", "MIT", "https://github.com/JuliaDocs/Documenter.jl"),
        _package("PackageCompiler", "sysimages that cut start-up latency", "MIT",
                 "https://github.com/JuliaLang/PackageCompiler.jl"),
        _package("ProfileCanvas", "interactive flame graphs of the profiler", "MIT",
                 "https://github.com/pfitzseb/ProfileCanvas.jl"),
        # ecosystem
        _package("DifferentialEquations", "ODE / SDE / DAE solvers (SciML)", "MIT",
                 "https://github.com/SciML/DifferentialEquations.jl"),
        _package("ModelingToolkit", "symbolic-numeric modelling (SciML)", "MIT",
                 "https://github.com/SciML/ModelingToolkit.jl"),
        _package("JuMP", "mathematical optimisation (with HiGHS / Ipopt)", "MPL-2.0", "https://jump.dev"),
        _package("DataFrames", "tables", "MIT", "https://github.com/JuliaData/DataFrames.jl"),
        _package("CSV", "CSV files", "MIT", "https://github.com/JuliaData/CSV.jl"),
        _package("CairoMakie", "charts saved as PNG / SVG / PDF (headless)", "MIT", "https://docs.makie.org"),
        _package("CUDA", "NVIDIA GPU arrays and kernels", "MIT", "https://github.com/JuliaGPU/CUDA.jl"),
        _package("JLD2", "the JLD2 data files (HDF5-compatible)", "MIT", "https://github.com/JuliaIO/JLD2.jl"),
        _package("PythonCall", "Python from Julia and back (translations compared in one process)", "MIT",
                 "https://github.com/JuliaPy/PythonCall.jl"),
    ),
    online=(COMMUNITY,),
)
