"""
The Julia programs the Julia tools run, and the result lines they print.

Every number the tools report is printed by Julia itself on a line "@@JULIA_RESULT@@ <key> <value>" and read back
here (results(), never estimated). Package and file names that enter a program are validated first (valid_package /
julia_string), so a tool argument can never inject code.

  pkg_program(action, packages)      Pkg: status, instantiate, resolve, precompile, add, remove, update, sysimage
  test_program(...)                  Pkg.test (coverage optional), test/runtests.jl, TestItemRunner with a filter
  format_program(path, write)        JuliaFormatter: check (overwrite=false) or format in place
  jet_program(...) / aqua_program()  JET static analysis (report_package / report_file), Aqua package quality
  benchmark_program(expr, setup)     BenchmarkTools @benchmark (fallback: a timed loop of the standard library)
  warntype_program(expr)             @code_warntype (+ JET @report_opt when installed): type stability
  allocations_program(expr)          @allocated / @allocations after a warm-up call
  profile_program(expr, seconds)     the Profile standard library, flat report sorted by samples
  threads_program()                  threads, CPU threads, BLAS threads, Distributed workers
  cuda_program()                     CUDA.functional(), device name and memory (only when asked: it loads CUDA)
"""

from __future__ import annotations

import re

RESULT = "@@JULIA_RESULT@@"
PACKAGE_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(?:@[0-9][0-9A-Za-z.+\-]*)?$")
PKG_ACTIONS = ("status", "instantiate", "resolve", "precompile", "add", "remove", "update", "sysimage")
# Actions that download packages or change the environment's files: the user's explicit OK first (requires_confirmation)
PKG_CHANGES = frozenset({"instantiate", "add", "remove", "update", "sysimage"})
PKG_NETWORK = frozenset({"instantiate", "add", "update"})


# Inside the sandbox the user's depot (~/.julia) is read-only (a compiled cache written there would be loaded later by
# the user's own Julia, outside the sandbox): when its first entry cannot be written, a private depot in the chat's
# scratch folder is put first (compiled caches, logs, temporary environments go there; the packages are still read
# from ~/.julia), also for the Julia processes Pkg.test starts (JULIA_DEPOT_PATH)
DEPOT_PRELUDE = """let first = isempty(DEPOT_PATH) ? "" : DEPOT_PATH[1]
    writable = try
        mkpath(joinpath(first, "logs")); touch(joinpath(first, "logs", ".carlegid_probe")); true
    catch
        false
    end
    if !writable
        overlay = joinpath(get(ENV, "CARLEGID_SCRATCH", tempdir()), "julia_depot")
        mkpath(overlay); pushfirst!(DEPOT_PATH, overlay)
        ENV["JULIA_DEPOT_PATH"] = join(DEPOT_PATH, Sys.iswindows() ? ";" : ":")
    end
end
"""


def with_prelude(program: str) -> str:
    return DEPOT_PRELUDE + program


def valid_package(name: str) -> bool:
    return bool(PACKAGE_NAME.match(name or ""))


def julia_string(text: str) -> str:
    """A Julia string literal of the text ($ and quotes escaped: nothing is interpolated)."""
    escaped = str(text).replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$")
    return f'"{escaped}"'


def _specs(packages: list[str]) -> str:
    specs = []
    for package in packages:
        name, _, version = package.partition("@")
        specs.append(f"Pkg.PackageSpec(name={julia_string(name)}" + (f", version={julia_string(version)}" if version
                                                                        else "") + ")")
    return "[" + ", ".join(specs) + "]"


def pkg_program(action: str, packages: list[str] | None = None, sysimage_path: str = "") -> str:
    packages = list(packages or [])
    bad = [p for p in packages if not valid_package(p)]
    if bad:
        raise ValueError(f"not a valid Julia package name: {', '.join(bad)}")
    head = "using Pkg\n"
    if action == "status":
        return head + "Pkg.status()\nprintln()\nPkg.status(; mode = Pkg.PKGMODE_MANIFEST, outdated = true)\n" \
                      "println()\nPkg.Registry.status()\n"
    if action in ("instantiate", "resolve", "precompile"):
        return head + f"Pkg.{action}()\nprintln(\"{RESULT} done {action}\")\n"
    if action in ("add", "remove", "update"):
        if not packages and action != "update":
            raise ValueError(f"{action} needs the package names")
        call = {"add": "Pkg.add", "remove": "Pkg.rm", "update": "Pkg.update"}[action]
        return head + (f"{call}({_specs(packages)})\n" if packages else f"{call}()\n") + \
            f"println(\"{RESULT} done {action}\")\nPkg.status()\n"
    if action == "sysimage":
        if not packages or not sysimage_path:
            raise ValueError("sysimage needs the packages to put in it and an output path")
        names = ", ".join(f":{p.partition('@')[0]}" for p in packages)
        return ("using PackageCompiler\n"
                f"create_sysimage([{names}]; sysimage_path = {julia_string(sysimage_path)})\n"
                f"println(\"{RESULT} sysimage \", filesize({julia_string(sysimage_path)}))\n")
    raise ValueError(f"unknown Pkg action {action!r}: one of {', '.join(PKG_ACTIONS)}")


def test_program(*, package: bool, coverage: bool = False, file: str = "", testitem_filter: str = "",
                 root: str = "") -> str:
    """Tests of the project: a test file, the @testitems matching a filter, Pkg.test, or test/runtests.jl."""
    if file:
        return f"using Test\ninclude({julia_string(file)})\n"
    if testitem_filter:
        return ("using TestItemRunner\n"
                f"TestItemRunner.run_tests({julia_string(root or '.')}; "
                f"filter = ti -> occursin({julia_string(testitem_filter)}, ti.name))\n")
    if package:
        return f"using Pkg\nPkg.test(; coverage = {'true' if coverage else 'false'})\n"
    return 'using Test\ninclude(joinpath("test", "runtests.jl"))\n'


def format_program(path: str, write: bool) -> str:
    target = julia_string(path)
    if write:
        return f"using JuliaFormatter\nformat({target})\nprintln(\"{RESULT} formatted true\")\n"
    return ("using JuliaFormatter\n"
            f"target = {target}\n"
            "files = isfile(target) ? [target] : [joinpath(d, f) for (d, _, fs) in walkdir(target) for f in fs\n"
            "        if endswith(f, \".jl\") && !occursin(\"/.\", joinpath(d, f))]\n"
            "for f in files\n"
            f"    format_file(f; overwrite = false) || println(\"{RESULT} unformatted \", f)\n"
            "end\n"
            f"println(\"{RESULT} checked \", length(files))\n")


def jet_program(*, package_name: str = "", file: str = "") -> str:
    if package_name:
        if not valid_package(package_name):
            raise ValueError(f"not a valid Julia package name: {package_name}")
        target = f"report_package({julia_string(package_name)})"
    else:
        target = f"report_file({julia_string(file)})"
    return (f"using JET\nresult = {target}\nshow(stdout, MIME(\"text/plain\"), result)\nprintln()\n"
            f"println(\"{RESULT} jet_reports \", length(JET.get_reports(result)))\n")


def aqua_program(package_name: str) -> str:
    if not valid_package(package_name):
        raise ValueError(f"not a valid Julia package name: {package_name}")
    return (f"using Test, Aqua, {package_name}\n"
            f"@testset \"Aqua {package_name}\" begin\n    Aqua.test_all({package_name})\nend\n")


def _wrapped(expression: str) -> str:
    return f"begin\n{expression}\nend"


def benchmark_program(expression: str, setup: str = "", seconds: float = 5.0, benchmarktools: bool = True) -> str:
    prefix = f"{setup}\n" if setup.strip() else ""
    if benchmarktools:
        return (prefix + "using BenchmarkTools, Statistics\n"
                f"__carlegid_b = @benchmark {_wrapped(expression)} seconds = {float(seconds)}\n"
                f"println(\"{RESULT} method BenchmarkTools\")\n"
                f"println(\"{RESULT} min_ns \", minimum(__carlegid_b).time)\n"
                f"println(\"{RESULT} median_ns \", median(__carlegid_b).time)\n"
                f"println(\"{RESULT} mean_ns \", mean(__carlegid_b).time)\n"
                f"println(\"{RESULT} max_ns \", maximum(__carlegid_b).time)\n"
                f"println(\"{RESULT} allocs \", __carlegid_b.allocs)\n"
                f"println(\"{RESULT} memory_bytes \", __carlegid_b.memory)\n"
                f"println(\"{RESULT} samples \", length(__carlegid_b.times))\n"
                f"println(\"{RESULT} evals \", __carlegid_b.params.evals)\n"
                "nothing;")
    return (prefix + "using Statistics\n"
            f"__carlegid_f() = {_wrapped(expression)}\n"
            "__carlegid_f()                                  # compile first: the timings are of the compiled code\n"
            "__carlegid_t = Float64[]; __carlegid_m = Int[]; __carlegid_s = time()\n"
            f"while (time() - __carlegid_s < {float(seconds)} || length(__carlegid_t) < 3) && length(__carlegid_t) < 10_000\n"
            "    s = @timed __carlegid_f()\n"
            "    push!(__carlegid_t, s.time * 1e9); push!(__carlegid_m, s.bytes)\n"
            "end\n"
            f"println(\"{RESULT} method timed loop (BenchmarkTools not installed)\")\n"
            f"println(\"{RESULT} min_ns \", minimum(__carlegid_t))\n"
            f"println(\"{RESULT} median_ns \", median(__carlegid_t))\n"
            f"println(\"{RESULT} mean_ns \", mean(__carlegid_t))\n"
            f"println(\"{RESULT} max_ns \", maximum(__carlegid_t))\n"
            f"println(\"{RESULT} memory_bytes \", minimum(__carlegid_m))\n"
            f"println(\"{RESULT} samples \", length(__carlegid_t))\n"
            "nothing;")


def warntype_program(expression: str, jet: bool = False) -> str:
    code = f"using InteractiveUtils\n@code_warntype {expression}\n"
    if jet:
        code += (f"using JET\n__carlegid_opt = JET.@report_opt {expression}\n"
                 "show(stdout, MIME(\"text/plain\"), __carlegid_opt)\nprintln()\n"
                 f"println(\"{RESULT} jet_opt_reports \", length(JET.get_reports(__carlegid_opt)))\n")
    return code + "nothing;"


def allocations_program(expression: str) -> str:
    return (f"__carlegid_g() = {_wrapped(expression)}\n__carlegid_g()\n"
            f"println(\"{RESULT} allocated_bytes \", @allocated __carlegid_g())\n"
            + (f"println(\"{RESULT} allocations \", @allocations __carlegid_g())\n")
            + "nothing;")


def profile_program(expression: str, seconds: float = 3.0, canvas_path: str = "") -> str:
    code = (f"using Profile\n__carlegid_p() = {_wrapped(expression)}\n__carlegid_p()\nProfile.clear()\n"
            f"__carlegid_s = time(); __carlegid_n = 0\n"
            f"Profile.@profile while time() - __carlegid_s < {float(seconds)} || __carlegid_n == 0\n"
            "    __carlegid_p(); global __carlegid_n += 1\nend\n"
            f"println(\"{RESULT} runs \", __carlegid_n)\n"
            f"println(\"{RESULT} samples \", length(Profile.fetch()))\n"
            "Profile.print(IOContext(stdout, :displaysize => (60, 160)); format = :flat, sortedby = :count, "
            "mincount = 2, noisefloor = 2.0)\n")
    if canvas_path:
        code += (f"using ProfileCanvas\nProfileCanvas.html_file({julia_string(canvas_path)})\n"
                 f"println(\"{RESULT} flamegraph \", {julia_string(canvas_path)})\n")
    return code + "nothing;"


def threads_program() -> str:
    return ("using LinearAlgebra, Distributed\n"
            f"println(\"{RESULT} threads \", Threads.nthreads())\n"
            f"println(\"{RESULT} cpu_threads \", Sys.CPU_THREADS)\n"
            f"println(\"{RESULT} blas_threads \", BLAS.get_num_threads())\n"
            f"println(\"{RESULT} workers \", nworkers())\n"
            f"println(\"{RESULT} total_memory_gb \", round(Sys.total_memory() / 2^30; digits = 1))\n"
            "nothing;")


def cuda_program() -> str:
    return ("using CUDA\n"
            f"println(\"{RESULT} cuda_functional \", CUDA.functional())\n"
            "if CUDA.functional()\n"
            f"    println(\"{RESULT} device \", CUDA.name(CUDA.device()))\n"
            f"    println(\"{RESULT} device_free_mb \", round(CUDA.available_memory() / 2^20))\n"
            f"    println(\"{RESULT} device_total_mb \", round(CUDA.total_memory() / 2^20))\n"
            "end\nnothing;")


def results(output: str) -> dict[str, list[str]]:
    """The result lines of a program's output: {key: [values in order]}."""
    found: dict[str, list[str]] = {}
    for line in (output or "").splitlines():
        if line.startswith(RESULT):
            key, _, value = line[len(RESULT):].strip().partition(" ")
            if key:
                found.setdefault(key, []).append(value.strip())
    return found


def without_results(output: str) -> str:
    return "\n".join(line for line in (output or "").splitlines() if not line.startswith(RESULT))


def first_number(found: dict[str, list[str]], key: str) -> float | None:
    try:
        return float(found[key][0])
    except (KeyError, IndexError, ValueError):
        return None


def human_time(ns: float | None) -> str:
    if ns is None:
        return "?"
    for unit, size in (("s", 1e9), ("ms", 1e6), ("μs", 1e3)):
        if ns >= size:
            return f"{ns / size:.3f} {unit}"
    return f"{ns:.1f} ns"


def human_bytes(size: float | None) -> str:
    if size is None:
        return "?"
    for unit, scale in (("GiB", 2 ** 30), ("MiB", 2 ** 20), ("KiB", 2 ** 10)):
        if size >= scale:
            return f"{size / scale:.2f} {unit}"
    return f"{size:.0f} bytes"


def instability(warntype_output: str) -> list[str]:
    """Lines of @code_warntype that show a type instability. Without colours Julia writes the types it would paint
    (non-concrete: Any, abstract, unions) in CAPITALS ("Body::UNION{FLOAT64, INT64}", "x::ANY"); ::Any is matched too
    for outputs with colours stripped."""
    flagged = []
    for line in (warntype_output or "").splitlines():
        text = line.strip()
        if not text or text.startswith(RESULT):
            continue
        if re.search(r"::[A-Z][A-Z0-9_]{2,}\b", text) or re.search(r"::Any\b", text):
            flagged.append(text)
    return flagged[:30]
