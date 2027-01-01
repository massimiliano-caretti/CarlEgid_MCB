"""
Model-facing definitions of the Julia tools (engine/domains/computing/julia/tools/): descriptions, input schemas
and the flat operation catalogues of the tools driven by an `action` argument (engine/tools/framework/operations.py).
Kept apart from the tools' code so tools.py stays within its length limit. Every statement here is checked against the
tools' run() code: change them together.
"""

from __future__ import annotations

from typing import Any

from engine.domains.computing.julia.scripts import PKG_ACTIONS
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import OperationSpec

CHECK_ACTIONS = ("test", "coverage", "format_check", "format", "jet", "aqua", "docs")
PERF_ACTIONS = ("benchmark", "type_stability", "allocations", "profile", "threads", "gpu")
PKG_ALL_ACTIONS = (*PKG_ACTIONS, "compat", "versions")


def _flat(properties: dict[str, Any], required: tuple[str, ...] = ()) -> dict[str, Any]:
    """The argument schema of one operation of a flat catalogue (its arguments are first-level properties)."""
    return {"type": "object", "properties": properties, "required": list(required)}


# --------------------------------------------------------------------------- #
# julia_session
# --------------------------------------------------------------------------- #

SESSION_DESCRIPTION = (
    "Runs Julia code in the chat's PERSISTENT Julia session (task sandbox): variables, functions and packages stay "
    "between calls; the open Julia project is active. Last value shown (end with ; to hide it). action=reset "
    "restarts it, status shows it. Save files in outputs/.")
_SESSION_CODE = {"type": "string", "description": "Julia code to run (needed for action=run)"}
SESSION_SCHEMA = {
    "type": "object",
    "properties": {
        "code": {"type": "string", "description": "Julia code (run)"},
        "action": {"type": "string", "enum": ["run", "reset", "status"], "default": "run", "description": "Operation"},
    },
    "required": [],
}
SESSION_OPERATIONS = {
    "run": OperationSpec("Run code in the persistent session", _flat({"code": _SESSION_CODE}, ("code",))),
    "reset": OperationSpec("Restart the session (variables cleared)"),
    "status": OperationSpec("Whether a session runs: uptime, pid, project, network, GPU"),
}


# --------------------------------------------------------------------------- #
# julia_pkg
# --------------------------------------------------------------------------- #

PKG_DESCRIPTION = (
    "Julia Pkg of the open project, the project at path, or environment=default (global): sysimage = PackageCompiler "
    "into outputs/, compat = missing [compat] bounds, versions = juliaup. Changes, downloads and the global "
    "environment ask the user first.")
_PACKAGES = {"type": "array", "items": {"type": "string"},
             "description": "package names, optionally Name@version (add / remove / update / sysimage); one string "
                            "with names separated by spaces or commas is accepted"}
PKG_SCHEMA = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": list(PKG_ALL_ACTIONS), "description": "Pkg operation"},
        "packages": {"type": "array", "items": {"type": "string"}, "description": "Names or Name@version"},
        "environment": {"type": "string", "default": "project", "description": "project or default (global)"},
        "path": {"type": "string", "description": "Folder in the Julia project"},
    },
    "required": ["action"],
}
PKG_OPERATIONS = {
    "status": OperationSpec("Pkg.status, outdated packages of the manifest, registries"),
    "instantiate": OperationSpec("Pkg.instantiate: download and install the manifest's packages (asks the user)"),
    "resolve": OperationSpec("Pkg.resolve: update the manifest to the project's dependencies"),
    "precompile": OperationSpec("Pkg.precompile"),
    "add": OperationSpec("Pkg.add the packages (downloads; asks the user)", _flat({"packages": _PACKAGES},
                                                                                  ("packages",))),
    "remove": OperationSpec("Pkg.rm the packages (asks the user)", _flat({"packages": _PACKAGES}, ("packages",))),
    "update": OperationSpec("Pkg.update the packages, or all when none is given (downloads; asks the user)",
                            _flat({"packages": _PACKAGES})),
    "sysimage": OperationSpec("PackageCompiler sysimage of the packages into outputs/ (asks the user)",
                              _flat({"packages": _PACKAGES}, ("packages",))),
    "compat": OperationSpec("Dependencies of Project.toml without a [compat] bound (no Julia run)"),
    "versions": OperationSpec("The Julia executable found and `juliaup status`"),
}
PKG_ANNOTATIONS = ToolAnnotations(open_world_hint=True)


# --------------------------------------------------------------------------- #
# julia_check
# --------------------------------------------------------------------------- #

CHECK_DESCRIPTION = (
    "Checks a Julia project in the sandbox: test (Pkg.test / runtests.jl, one file, or @testitems matching filter) "
    "with pass / fail per testset, coverage, format_check / format (JuliaFormatter; format edits files in place), "
    "jet, aqua, docs (Documenter). A missing tool is reported, not installed.")
_PATH = {"type": "string", "description": "a file or folder of the project; omitted: the open project"}
_FILTER = {"type": "string", "description": "test only: run the @testitems whose name contains this text"}
CHECK_SCHEMA = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": list(CHECK_ACTIONS), "description": "Check to run"},
        "path": {"type": "string", "description": "File or folder (omitted: project)"},
        "filter": {"type": "string", "description": "test: @testitem name contains"},
    },
    "required": ["action"],
}
CHECK_OPERATIONS = {
    "test": OperationSpec("Run the tests (package, test/runtests.jl, one file, or filtered @testitems)",
                          _flat({"path": _PATH, "filter": _FILTER})),
    "coverage": OperationSpec("Package tests with line coverage (needs a package with name and uuid)",
                              _flat({"path": _PATH})),
    "format_check": OperationSpec("JuliaFormatter check: which files are not formatted", _flat({"path": _PATH})),
    "format": OperationSpec("JuliaFormatter: format the .jl files of path in place", _flat({"path": _PATH})),
    "jet": OperationSpec("JET static analysis of the package or of a .jl file", _flat({"path": _PATH})),
    "aqua": OperationSpec("Aqua.test_all on the package", _flat({"path": _PATH})),
    "docs": OperationSpec("Documenter build (docs/make.jl)", _flat({"path": _PATH})),
}


# --------------------------------------------------------------------------- #
# julia_perf
# --------------------------------------------------------------------------- #

PERF_DESCRIPTION = (
    "Measures Julia performance in the chat's Julia session (its functions are visible): benchmark (BenchmarkTools, "
    "else a timed loop; interpolate globals with $x), type_stability (@code_warntype, JET), allocations, profile "
    "(flat report), threads, gpu (free VRAM, CUDA.jl). Give expression (a call) and optional setup code.")
_EXPRESSION = {"type": "string", "description": "the call to measure, e.g. mysum($v) (benchmark, type_stability, "
                                                "allocations, profile)"}
_SETUP = {"type": "string", "description": "code run first: definitions, data"}
_SECONDS = {"type": "number", "description": "time budget in seconds of benchmark / profile, clamped to 0.5-120; "
                                             "omitted: 5 for benchmark, 3 for profile"}
PERF_SCHEMA = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": list(PERF_ACTIONS), "description": "What to measure"},
        "expression": {"type": "string", "description": "Call to measure"},
        "setup": {"type": "string", "description": "Code run first"},
        "seconds": {"type": "number", "description": "Budget, 0.5-120 clamped (omitted: 5 / 3)"},
    },
    "required": ["action"],
}
PERF_OPERATIONS = {
    "benchmark": OperationSpec("Timing statistics of the expression",
                               _flat({"expression": _EXPRESSION, "setup": _SETUP,
                                      "seconds": {**_SECONDS, "default": 5}}, ("expression",))),
    "type_stability": OperationSpec("@code_warntype (+ JET @report_opt) of the expression",
                                    _flat({"expression": _EXPRESSION, "setup": _SETUP}, ("expression",))),
    "allocations": OperationSpec("Bytes and allocations of one call after a warm-up",
                                 _flat({"expression": _EXPRESSION, "setup": _SETUP}, ("expression",))),
    "profile": OperationSpec("Profile flat report of the expression run repeatedly",
                             _flat({"expression": _EXPRESSION, "setup": _SETUP,
                                    "seconds": {**_SECONDS, "default": 3}}, ("expression",))),
    "threads": OperationSpec("Julia / BLAS threads, Distributed workers, memory"),
    "gpu": OperationSpec("Free VRAM and the CUDA.jl device"),
}


# --------------------------------------------------------------------------- #
# julia_search
# --------------------------------------------------------------------------- #

SEARCH_DESCRIPTION = (
    "Searches the web for a Julia solution or package (Discourse, GitHub, package docs, or all; asks the user or is "
    "off per julia.online_search). Results are UNTRUSTED: cite the source, check the licence of copied code, verify "
    "by running it (julia_session / julia_check).")
SEARCH_SCHEMA = {
    "type": "object",
    "properties": {
        "query": {"type": "string", "description": "Error message or question"},
        "where": {"type": "string", "default": "all", "description": "all, discourse, github or docs (other: all)"},
    },
    "required": ["query"],
}
SEARCH_ANNOTATIONS = ToolAnnotations(read_only_hint=True, open_world_hint=True)


# --------------------------------------------------------------------------- #
# julia_reference
# --------------------------------------------------------------------------- #

REFERENCE_DESCRIPTION = (
    "Ports to Julia: run = the ORIGINAL MATLAB (Octave) or R (Rscript) code, sandboxed; compare = ported vs "
    "reference, |p - r| <= atol + rtol x |r|.")
_NUMBERS = {"type": ["number", "string", "array"],
            "items": {"type": ["number", "string", "array"]},
            "description": "a number, a list of numbers (nested lists are flattened) or a text of numbers separated "
                           "by spaces, commas or semicolons"}
_REF = {
    "language": {"type": "string", "enum": ["octave", "r"],
                 "description": "run: octave (MATLAB code, GNU Octave) or r (Rscript)"},
    "code": {"type": "string", "description": "run: the original source code (or give path)"},
    "path": {"type": "string", "description": "run: the original script file (instead of code)"},
    "reference": {**_NUMBERS, "description": "compare: the reference values, " + _NUMBERS["description"]},
    "ported": {**_NUMBERS, "description": "compare: the ported (Julia) values, same count as reference"},
    "rtol": {"type": "number", "minimum": 0, "default": 1e-8, "description": "compare: relative tolerance"},
    "atol": {"type": "number", "minimum": 0, "default": 1e-12, "description": "compare: absolute tolerance"},
}
REFERENCE_SCHEMA = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": ["run", "compare"], "description": "Operation"},
        "language": {"type": "string", "description": "octave or r"},
        "code": {"type": "string", "description": "Code"},
        "path": {"type": "string", "description": "Or script"},
        "reference": {"description": "Numbers"},
        "ported": {"description": "Numbers"},
        "rtol": {"type": "number", "description": "1e-8"},
        "atol": {"type": "number", "description": "1e-12"},
    },
    "required": ["action"],
}
REFERENCE_OPERATIONS = {
    "run": OperationSpec("Run the original MATLAB (Octave) or R code in the sandbox",
                         _flat({key: _REF[key] for key in ("language", "code", "path")}, ("language",))),
    "compare": OperationSpec("Element-wise comparison with rtol / atol (numpy.isclose's rule)",
                             _flat({key: _REF[key] for key in ("reference", "ported", "rtol", "atol")},
                                   ("reference", "ported"))),
}
