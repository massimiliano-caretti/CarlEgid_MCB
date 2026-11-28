"""
Julia tools (engine/domains/computing/julia): offered to the coding turns of a Julia project by the Julia language pack
(engine/coding/language_packs/julia.py) and used by the "julia" domain agent. Never offered elsewhere: they are
keyword-only tools without keywords (no semantic extra), so an unrelated turn never sees them.

  julia_session   code in the chat's PERSISTENT Julia process (compile once; Revise when installed); reset / status
  julia_pkg       Pkg: status, instantiate, resolve, precompile, add, remove, update, a PackageCompiler sysimage,
                  missing [compat] bounds, juliaup versions. Downloads and changes of an environment ask the user's
                  explicit OK (the dialog even with full access)
  julia_check     tests (Pkg.test / runtests.jl / @testitem filter) with parsed results, line coverage computed from the
                  .cov files, JuliaFormatter check / format, JET static analysis, Aqua package quality, Documenter docs
  julia_perf      BenchmarkTools timings (fallback: a timed loop), type stability (@code_warntype + JET @report_opt),
                  allocations, the Profile report, threads, the GPU (free VRAM measured first: the GPU is shared)
  julia_search    (agent only) Julia Discourse / GitHub / the package docs, declared online (julia.online_search)
  julia_reference (agent only) the ORIGINAL MATLAB (GNU Octave) or R (Rscript) code of a port run in the sandbox, and
                  the numeric comparison of reference and ported values (numpy.isclose's rule)

Safety, as run_python / python_session: the task sandbox (network off unless approved; the user's depot read-only,
compiled caches in a private depot of the chat), the destructive guard on the code (engine/domains/computing/julia/safety.py), the
deletion snapshot of the user's trees around every run, GPU runs refused when too little VRAM is free. Every number
comes from Julia's own output (engine/domains/computing/julia/scripts.py result lines), never from the model.
"""

from __future__ import annotations

# Split by responsibility into: common, check, perf, pkg, reference, search, session, catalog. Every name of the old
# module stays importable from here: its imports, then its definitions (re-exports).
# Each name is imported from its own module only when it is first read (engine/domains/framework/lazy_exports.py,
# I217 M2 g): loading one tool class loads that tool's module, not every tool of the agent.
from engine.domains.framework.lazy_exports import lazy_exports

__getattr__, __dir__ = lazy_exports(__name__, {
    "pathlib": ("Path",),
    "typing": ("Any",),
    "engine.core.i18n": ("msg",),
    "engine.domains.computing.julia": ("runtime", "scripts", "testing", "tool_schemas as defs"),
    "engine.domains.computing.julia.project": ("compat_report", "is_julia_project", "project_facts"),
    "engine.domains.computing.julia.safety": ("guard_julia", "gpu_report", "uses_gpu", "vram_refusal"),
    "engine.domains.computing.julia.session": ("idle_seconds", "julia_argv", "manager"),
    "engine.domains.computing.julia.tool_schemas": ("CHECK_ACTIONS", "PERF_ACTIONS"),
    "engine.security.guards.deletion_runtime": ("net_guard", "settle_into"),
    "engine.tools.framework.base": ("Tool", "ToolContext", "ToolResult", "truncate"),
    "engine.domains.framework.domain_tool": ("DomainTool", "finish"),
    "engine.domains.computing.julia.tools.common": (
        "KERNEL_WINDOW_S", "OUTPUT_TAIL_LINES", "_flat_numbers", "_no_julia", "_plan", "_readable", "_setting",
        "_tail", "_threads", "_unique", "julia_project", "julia_settings", "missing_package", "run_in_session",
        "session_text", "_run_program", "gpu_memory",
    ),
    "engine.domains.computing.julia.tools.check": ("JuliaCheckTool", "_digest"),
    "engine.domains.computing.julia.tools.perf": ("JuliaPerfTool",),
    "engine.domains.computing.julia.tools.pkg": ("JuliaPkgTool", "package_names"),
    "engine.domains.computing.julia.tools.reference": ("JuliaReferenceTool", "REFERENCE_PROGRAMS", "compare_values"),
    "engine.domains.computing.julia.tools.search": ("JuliaSearchTool", "SEARCH_SITES"),
    "engine.domains.computing.julia.tools.session": ("JuliaSessionTool", "_new_outputs", "_outputs_snapshot"),
    "engine.domains.computing.julia.tools.catalog": ("AGENT_TOOLS", "PACK_TOOLS"),
}, modules=("hashlib", "json", "os", "re", "shutil", "time"))
