"""
engine/domains/computing/julia/tools/perf.py (L5.3c): julia_perf on a light tool context with Julia's boundary
faked (find_julia, the packages available, the chat's session and nvidia-smi): the program sent for every action
(BenchmarkTools or the fallback, JET, ProfileCanvas, setup lines), the seconds bounds, the reports built from the
"@@JULIA_RESULT@@" lines Julia prints, the GPU checks before any run (CUDA missing, too little VRAM), a failing
run, the refusals (unknown action, no expression, no Julia).
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.domains.computing.julia import runtime, safety
from engine.domains.computing.julia.scripts import RESULT
from engine.domains.computing.julia.tools import common, perf
from engine.domains.computing.julia.tools.perf import JuliaPerfTool
from engine.tools.framework.base import ToolContext


def light_context(tmp_path: Path, project_root: Path | None = None) -> ToolContext:
    async def emit(event):
        return None

    settings = SimpleNamespace(paths=SimpleNamespace(data_dir=tmp_path / "data", workspace_dir=tmp_path / "ws"),
                               agent=SimpleNamespace(max_tool_output_chars=50_000), julia=None)
    return ToolContext(conversation_id="chat1", model_name="test", services=SimpleNamespace(settings=settings),
                       emit=emit, project_root=project_root)


def lines(**values) -> str:
    return "\n".join(f"{RESULT} {key} {value}" for key, value in values.items())


@pytest.fixture
def julia(monkeypatch):
    """Julia "installed" with the packages in `state["packages"]`; the session answers `state["reply"]`."""
    state = {"packages": set(), "reply": {"ok": True, "output": ""}, "programs": [], "guards": []}
    monkeypatch.setattr(runtime, "find_julia", lambda settings=None: "/opt/julia/bin/julia")
    monkeypatch.setattr(runtime, "available_packages", lambda settings=None, project=None: set(state["packages"]))

    async def run_in_session(tool, arguments, context, code, *, guard_text=None):
        state["programs"].append(code)
        state["guards"].append(guard_text)
        reply = state["reply"](code) if callable(state["reply"]) else state["reply"]
        return reply, None, None

    monkeypatch.setattr(perf, "run_in_session", run_in_session)
    monkeypatch.setattr(common, "gpu_memory", lambda: safety.parse_nvidia_smi("RTX 4070, 9000, 12000"))
    return state


def run(context, **arguments):
    return asyncio.run(JuliaPerfTool().run(arguments, context))


def test_refusals_before_julia_runs(tmp_path, julia, monkeypatch):
    context = light_context(tmp_path)
    assert "unknown action 'fast'" in run(context, action="fast").output
    assert "benchmark needs the expression" in run(context, action="benchmark", expression="  ").output
    monkeypatch.setattr(runtime, "find_julia", lambda settings=None: "")
    assert not run(context, action="threads").ok and julia["programs"] == []
    assert JuliaPerfTool().permission_summary({"action": "benchmark", "expression": "f(1)"}).endswith("benchmark f(1)")


def test_benchmark_with_benchmarktools_and_the_report(tmp_path, julia):
    julia["packages"] = {"BenchmarkTools"}
    julia["reply"] = {"ok": True, "output": lines(method="BenchmarkTools", min_ns=1500, median_ns=2_500_000,
                                                  mean_ns=3e9, max_ns=12, memory_bytes=4096, allocs=3, samples=1000,
                                                  evals=10)}
    result = run(light_context(tmp_path), action="benchmark", expression="sum(x)", setup="x = rand(100)")
    assert result.ok and result.output.splitlines() == [
        "Benchmark of sum(x) (BenchmarkTools):",
        "- min 1.500 μs, median 2.500 ms, mean 3.000 s, max 12.0 ns",
        "- memory 4.00 KiB, 3 allocations",
        "- 1000 samples x 10 evaluations"]
    program = julia["programs"][0]
    assert program.startswith("x = rand(100)\n") and "using BenchmarkTools" in program
    assert julia["guards"][0] == "x = rand(100)\nsum(x)"


def test_benchmark_fallback_and_seconds_bounds(tmp_path, julia):
    julia["reply"] = {"ok": True, "output": lines(method="timed_loop", min_ns=10, samples=5)}
    result = run(light_context(tmp_path), action="benchmark", expression="f()", seconds=999)
    assert "using BenchmarkTools" not in julia["programs"][0] and "120.0" in julia["programs"][0]
    assert "- memory ?" in result.output and "- 5 samples" in result.output and "evaluations" not in result.output
    run(light_context(tmp_path), action="benchmark", expression="f()", seconds=0.01)
    assert "0.5" in julia["programs"][1]


def test_type_stability_flags_capitals_and_jet(tmp_path, julia):
    julia["packages"] = {"JET"}
    julia["reply"] = {"ok": True, "output": "Body::UNION{FLOAT64, INT64}\n  x::Int64\n" + lines(jet_opt_reports=2)}
    unstable = run(light_context(tmp_path), action="type_stability", expression="g(1)", setup="using Foo")
    assert unstable.output.startswith("TYPE-UNSTABLE: 1 line(s)") and "JET @report_opt: 2 runtime-dispatch" in \
        unstable.output and "Body::UNION" in unstable.output
    assert julia["programs"][0].startswith("using Foo\n") and "JET.@report_opt g(1)" in julia["programs"][0]
    julia["packages"], julia["reply"] = set(), {"ok": True, "output": "Body::Float64\n"}
    stable = run(light_context(tmp_path), action="type_stability", expression="g(1)")
    assert stable.output.startswith("Type-stable: every inferred type is concrete.") and "JET" not in stable.output


def test_allocations_report(tmp_path, julia):
    julia["reply"] = {"ok": True, "output": lines(allocated_bytes=3 * 2 ** 20, allocations=7)}
    result = run(light_context(tmp_path), action="allocations", expression="h()", setup="using LinearAlgebra")
    assert result.output == "h(): 3.00 MiB allocated in 7 allocation(s) (after a warm-up call)"
    julia["reply"] = {"ok": True, "output": lines(allocated_bytes=0)}
    assert run(light_context(tmp_path), action="allocations", expression="h()").output == \
        "h(): 0 bytes allocated (after a warm-up call)"


def test_profile_with_a_flame_graph_file(tmp_path, julia):
    julia["packages"] = {"ProfileCanvas"}
    context = light_context(tmp_path)

    def reply(code):
        canvas = context.workspace / "outputs" / "julia_flamegraph.html"
        canvas.write_text("<html></html>")
        return {"ok": True, "output": "  12 work.jl:3; inner\n" + lines(samples=120, runs=4, flamegraph=canvas)}

    julia["reply"] = reply
    result = run(context, action="profile", expression="work()", seconds=2)
    assert result.output.startswith("Profile of work(): 120 samples over 4 runs")
    assert "inner" in result.output and "Flame graph:" in result.output
    assert [f.name for f in result.files] == ["julia_flamegraph.html"]
    again = run(context, action="profile", expression="work()")
    assert "julia_flamegraph_2.html" in julia["programs"][1] and again.ok          # never overwrites a graph


def test_profile_without_profilecanvas(tmp_path, julia):
    julia["reply"] = {"ok": True, "output": lines(samples=3, runs=1)}
    result = run(light_context(tmp_path), action="profile", expression="w()")
    assert result.ok and result.files == [] and "Flame graph" not in result.output


def test_threads_report(tmp_path, julia):
    julia["reply"] = {"ok": True, "output": lines(threads=8, cpu_threads=16, blas_threads=4, workers=1,
                                                  total_memory_gb=31.2)}
    assert run(light_context(tmp_path), action="threads").output == (
        "Julia threads 8 of 16 CPU threads; BLAS threads 4; Distributed workers 1; memory 31.2 GB")


def test_gpu_needs_cuda_and_enough_vram(tmp_path, julia, monkeypatch):
    context = light_context(tmp_path)
    missing = run(context, action="gpu")
    assert missing.ok and missing.output.startswith("VRAM: RTX 4070: 9000 MB free of 12000 MB")
    assert "CUDA is not installed" in missing.output and julia["programs"] == []
    julia["packages"] = {"CUDA"}
    monkeypatch.setattr(common, "gpu_memory", lambda: safety.parse_nvidia_smi("RTX 4070, 600, 12000"))
    low = run(context, action="gpu")
    assert not low.ok and "GPU run not started" in low.output and julia["programs"] == []
    monkeypatch.setattr(common, "gpu_memory", lambda: safety.parse_nvidia_smi("RTX 4070, 9000, 12000"))
    julia["reply"] = {"ok": True, "output": lines(cuda_functional="true", device="RTX_4070", device_free_mb=8800,
                                                  device_total_mb=12000)}
    working = run(context, action="gpu")
    assert working.output.startswith("VRAM before: RTX 4070") and \
        "CUDA device RTX_4070: 8800.0 MB free of 12000.0 MB" in working.output
    julia["reply"] = {"ok": True, "output": lines(cuda_functional="false")}
    assert "CUDA.functional() is false" in run(context, action="gpu").output


def test_a_failing_run_shows_the_session_text(tmp_path, julia):
    julia["reply"] = {"ok": False, "output": "partial\n", "error": "UndefVarError: f not defined", "seconds": 0.25}
    result = run(light_context(tmp_path), action="allocations", expression="f()")
    assert not result.ok and result.output.startswith("ERROR: allocations failed:")
    assert "UndefVarError" in result.output and "(0.250 s)" in result.output


def test_a_guard_refusal_is_returned_as_it_is(tmp_path, julia, monkeypatch):
    from engine.tools.framework.base import ToolResult

    async def refused(tool, arguments, context, code, *, guard_text=None):
        return None, ToolResult.failure("refused by the guard"), None

    monkeypatch.setattr(perf, "run_in_session", refused)
    assert run(light_context(tmp_path), action="threads").output == "ERROR: refused by the guard"
