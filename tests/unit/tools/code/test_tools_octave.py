"""
octave_run (D109, the owner's YES 2026-10-19) with a FAKE sandbox runner: how Octave is found on any OS (setting,
PATH, conda environment, else the install hint and nothing run), the run folder (inputs copied in, produced files
listed, bounded output), the wrapper (sources in order, errors marked, figures printed), the structured result,
timeouts and syntax errors reported, refusal without an isolated network-off sandbox, keyword-only selection, policy,
the agents that list it and the MCP exposure. The real Octave runs in tests/integration/test_octave_run_live.py.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

import pytest

from engine.tools.code import octave as oc


def make_context(services, conversation_id: str = "octave-chat"):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    return ToolContext(conversation_id=conversation_id, model_name="m", services=services, emit=emit)


def fake_octave(tmp_path: Path) -> Path:
    program = tmp_path / "env" / "bin" / "octave-cli"
    program.parent.mkdir(parents=True)
    program.write_text("#!/bin/sh\nexit 0\n")
    program.chmod(0o755)
    (tmp_path / "env" / "conda-meta").mkdir()
    return program


class FakeRunner:
    """Stands in for run_sandboxed: records the call, writes files into the job folder, returns a canned output."""

    def __init__(self, output: str = "", code: int = 0, reason: str = "", writes: dict[str, bytes] | None = None):
        self.output, self.code, self.reason, self.writes = output, code, reason, writes or {}
        self.calls: list[dict] = []

    async def __call__(self, plan, command, cwd, timeout_s, **kwargs):
        from engine.sandbox.core import SandboxRun

        self.calls.append({"plan": plan, "command": command, "cwd": Path(cwd), "timeout_s": timeout_s, **kwargs})
        for name, data in self.writes.items():
            (Path(cwd) / name).write_bytes(data)
        return SandboxRun(self.code, self.output, plan, self.reason)


@pytest.fixture()
def octave_setup(services, tmp_path, monkeypatch):
    from engine.sandbox import core as sandbox
    from engine.sandbox.core import SandboxPlan

    program = fake_octave(tmp_path)
    services.settings.octave.program = str(program)
    plans = []

    def plan_for(context, **kwargs):
        plans.append(kwargs)
        return SandboxPlan("task", "script", False, False, True, None)

    monkeypatch.setattr(sandbox.plan, "plan_for", plan_for)

    def install(runner: FakeRunner) -> FakeRunner:
        monkeypatch.setattr(sandbox.runner, "run_sandboxed", runner)
        return runner
    return services, program, plans, install


def run(services, arguments: dict):
    return asyncio.run(oc.OctaveRunTool().run(arguments, make_context(services)))


# --------------------------------------------------------------------------- #
# Finding Octave
# --------------------------------------------------------------------------- #

def test_configured_program_wins_and_a_wrong_path_finds_nothing(services, tmp_path):
    program = fake_octave(tmp_path)
    services.settings.octave.program = str(program)
    assert oc.find_octave(services.settings) == str(program)
    services.settings.octave.program = str(tmp_path / "missing" / "octave-cli")
    assert oc.find_octave(services.settings) == ""


def test_path_then_conda_environment(services, tmp_path, monkeypatch):
    from engine.core.platform import program_paths

    program = fake_octave(tmp_path)
    monkeypatch.setattr(program_paths, "which_any", lambda *names: "/usr/bin/octave-cli")
    assert oc.find_octave(services.settings) == "/usr/bin/octave-cli"
    monkeypatch.setattr(program_paths, "which_any", lambda *names: None)
    monkeypatch.setattr(program_paths, "autodetect_enabled", lambda: True)
    monkeypatch.setattr(program_paths, "conda_env_prefix", lambda name: tmp_path / "env" if name == "carlegid_octave"
                        else None)
    assert oc.find_octave(services.settings) == str(program)
    services.settings.octave.conda_env = ""
    monkeypatch.setattr(program_paths, "find_installed", lambda *args, **kwargs: None)
    assert oc.find_octave(services.settings) == ""


def test_conda_octave_gets_its_home_and_no_display(tmp_path):
    program = fake_octave(tmp_path)
    env = oc.octave_env(str(program))
    assert env["OCTAVE_HOME"] == str((tmp_path / "env").resolve()) or sys.platform.startswith("win")
    assert env["DISPLAY"] == "" and env["PATH"].startswith(str(program.parent.resolve()))
    assert oc.install_root(str(program)) == (tmp_path / "env").resolve()
    assert oc.argv(str(program), Path("w.m"))[1:] == ["--quiet", "--norc", "--no-history", "--no-window-system", "w.m"]
    assert "--no-gui" in oc.argv("/usr/bin/octave", Path("w.m"))


@pytest.mark.parametrize("platform,hint", [("linux", "apt install octave"), ("darwin", "brew install octave"),
                                           ("win32", "winget install GNU.Octave")])
def test_missing_octave_says_how_to_install_and_runs_nothing(services, monkeypatch, platform, hint):
    from engine.sandbox import core as sandbox

    runner = FakeRunner()
    monkeypatch.setattr(sandbox.runner, "run_sandboxed", runner)
    monkeypatch.setattr(oc, "find_octave", lambda settings=None: "")
    monkeypatch.setattr(oc.sys, "platform", platform)
    result = run(services, {"code": "1+1"})
    assert not result.ok and "not installed" in result.output and hint in result.output
    assert "Nothing was run" in result.output and not runner.calls


# --------------------------------------------------------------------------- #
# A run (fake runner)
# --------------------------------------------------------------------------- #

def test_expression_gives_a_structured_result(octave_setup):
    services, program, plans, install = octave_setup
    runner = install(FakeRunner(f"{oc.MARKER} version 10.3.0\n{oc.NOISE[0]}\nans = 4\n"))
    result = run(services, {"code": "2+2"})
    assert result.ok, result.output
    assert result.structured["output"] == "ans = 4" and result.structured["version"] == "10.3.0"
    assert result.structured["ok"] and result.structured["exit_code"] == 0 and not result.structured["timed_out"]
    assert oc.MARKER not in result.output and "GraphicsMagick" not in result.output
    call = runner.calls[0]
    folder = Path(result.structured["folder"])
    assert call["cwd"] == folder and folder.parent.name == "outputs" and folder.name.startswith("octave_run")
    assert plans[0]["network"] is False and plans[0]["writable"] == [folder]
    assert plans[0]["include_project"] is False
    wrapper = Path(call["command"][-1])
    assert wrapper.name == "carlegid_run.m" and wrapper.parent != folder           # never in the writable folder
    assert "source('" + str(wrapper.parent / "carlegid_code.m") + "')" in wrapper.read_text()
    assert (wrapper.parent / "carlegid_code.m").read_text() == "2+2\n"
    assert call["extra_env"]["OCTAVE_HOME"] and call["timeout_s"] == services.settings.octave.timeout_s
    from engine.tools.framework.validation import OUTPUT_STRICT, check_structured

    assert check_structured(oc.OctaveRunTool(), result, OUTPUT_STRICT).ok             # conforms to the output schema


def test_script_inputs_and_produced_files(octave_setup, tmp_path):
    services, program, plans, install = octave_setup
    project = tmp_path / "work"
    project.mkdir()
    script = project / "model.m"
    script.write_text("load data.mat\nsave('-v7', 'out.mat', 'x')\n")
    data = project / "data.mat"
    data.write_bytes(b"MATLAB 5.0")
    runner = install(FakeRunner("done\n", writes={"out.mat": b"MATLAB 5.0 out", "figure_1.png": b"\x89PNG"}))
    result = run(services, {"script": str(script), "inputs": [str(data)], "code": "disp(x)", "timeout_s": 5})
    assert result.ok, result.output
    folder = Path(result.structured["folder"])
    assert (folder / "data.mat").read_bytes() == b"MATLAB 5.0"                    # copied in, the original untouched
    assert sorted(Path(f).name for f in result.structured["files"]) == ["figure_1.png", "out.mat"]
    assert [p.name for p in result.files] == ["figure_1.png"]                     # the images shown in the chat
    text = Path(runner.calls[0]["command"][-1]).read_text()
    assert f"addpath('{project}')" in text
    assert text.index(f"source('{script}')") < text.index("carlegid_code.m")         # the script first, then the code
    assert runner.calls[0]["timeout_s"] == 5
    assert str(project) in [str(p) for p in plans[0]["readable"]]                   # its folder: read-only


def test_octave_error_and_syntax_error_are_reported(octave_setup):
    services, program, plans, install = octave_setup
    install(FakeRunner(f"{oc.MARKER} version 10.3.0\n{oc.MARKER} error parse error: syntax error near line 2\n",
                       code=1))
    result = run(services, {"code": "x = [1 2\ny = (4"})
    assert not result.ok and "Error: parse error: syntax error near line 2" in result.output
    assert result.structured["error"].startswith("parse error") and result.structured["exit_code"] == 1


def test_timeout_is_reported(octave_setup):
    from engine.sandbox.core import EXIT_TIMEOUT

    services, program, plans, install = octave_setup
    install(FakeRunner("Timed out after 2 seconds: process terminated.", code=-1, reason=EXIT_TIMEOUT))
    result = run(services, {"code": "while true; end", "timeout_s": 2})
    assert not result.ok and result.structured["timed_out"] and "stopped after 2 s" in result.output


def test_output_and_files_are_bounded(octave_setup):
    services, program, plans, install = octave_setup
    services.settings.octave.max_output_chars = 600
    services.settings.octave.max_files = 2
    install(FakeRunner("x" * 5000, writes={f"f{i}.csv": b"1" for i in range(5)}))
    result = run(services, {"code": "1"})
    assert len(result.structured["output"]) < 1200 and "characters omitted" in result.structured["output"]
    assert len(result.structured["files"]) == 2 and "(+3 more)" in result.output


def test_bad_arguments_never_run(octave_setup, tmp_path):
    services, program, plans, install = octave_setup
    runner = install(FakeRunner())
    (tmp_path / "notes.txt").write_text("x")
    assert "give the Octave code" in run(services, {}).output
    assert "existing .m file" in run(services, {"script": str(tmp_path / "notes.txt")}).output
    assert "inputs not found" in run(services, {"code": "1", "inputs": [str(tmp_path / "nope.mat")]}).output
    assert "longer than" in run(services, {"code": "x" * (oc.MAX_CODE_CHARS + 1)}).output
    assert not runner.calls


def test_refused_without_an_isolated_offline_sandbox(services, tmp_path, monkeypatch):
    from engine.sandbox import core as sandbox
    from engine.sandbox.core import SandboxPlan

    services.settings.octave.program = str(fake_octave(tmp_path))
    runner = FakeRunner()
    monkeypatch.setattr(sandbox.runner, "run_sandboxed", runner)
    for plan in (SandboxPlan("off", "script", False, False, False, None),          # no isolation
                 SandboxPlan("task", "script", True, False, True, None)):           # network on
        monkeypatch.setattr(sandbox.plan, "plan_for", lambda context, plan=plan, **kwargs: plan)
        result = run(services, {"code": "1"})
        assert not result.ok and "isolated sandbox with the network off" in result.output
    assert not runner.calls


def test_wrapper_marks_errors_and_prints_open_figures():
    text = oc.wrapper_code([Path("/a/it's.m")], Path("/a"))
    assert "source('/a/it''s.m');" in text and "addpath('/a');" in text
    assert 'graphics_toolkit("gnuplot")' in text and '"defaultfigurevisible", "off"' in text
    assert f'{oc.MARKER} error' in text and 'print(carlegid__figs(carlegid__k), "-dpng"' in text
    assert text.rstrip().endswith("exit(carlegid__status);")
    output, version, error, plots = oc.parse_output(f"a\n{oc.MARKER} plot no gnuplot\n{oc.MARKER} error boom (f, line 3)")
    assert (output, version, error, plots) == ("a", "", "boom (f, line 3)", ["no gnuplot"])


# --------------------------------------------------------------------------- #
# Declaration, selection, agents, MCP
# --------------------------------------------------------------------------- #

def test_declaration_policy_and_settings(services):
    from engine.core.settings import OctaveSettings, get_settings

    tool = services.tools.get("octave_run")
    assert tool is not None and tool.group == "code" and not tool.read_only and tool.keyword_only
    assert services.permissions.policy_for("octave_run") == "ask"                   # it runs code
    annotations = tool.definition().to_mcp()["annotations"]
    assert annotations["openWorldHint"] is False and annotations["readOnlyHint"] is False
    assert OctaveSettings().conda_env == "carlegid_octave" and get_settings().octave.timeout_s == 120
    assert len(json.dumps(tool.schema())) < 700                                     # schema tokens are expensive


@pytest.mark.parametrize("text", ["run my MATLAB script with Octave", "esegui simulazione.m con octave",
                                  "load results.mat and plot the signal", "GNU Octave: invert this matrix",
                                  "write an octave script for a low-pass filter"])
def test_octave_requests_get_the_tool(services, text):
    assert "octave_run" in services.tool_selector.optional_keyword_tools(text.lower())


@pytest.mark.parametrize("text", ["play it an octave higher", "ci vediamo alle 9 a.m.", "transpose down one octave",
                                  "scrivi una poesia", "the format.m3u playlist"])
def test_unrelated_requests_never_get_it(services, text):
    assert "octave_run" not in services.tool_selector.optional_keyword_tools(text.lower())
    from engine.agents.tool_choice.tool_selector import KEYWORD_ONLY_TOOLS, CORE_TOOLS

    assert "octave_run" not in CORE_TOOLS and "octave_run" not in KEYWORD_ONLY_TOOLS   # keyword_only attribute


def test_engineering_and_physics_agents_list_it():
    from engine.domains.framework import registry

    for name in ("physics", "electrical", "mechanics"):
        assert "octave_run" in registry.get(name).tools, name


def test_mcp_serve_offers_it_only_when_allowed(services):
    from engine.integrations import mcp_server

    services.settings.integrations["mcp_serve"] = {"tools": ["octave_run"]}
    assert "octave_run" not in mcp_server.exposed_tools(services)                   # it writes its job folder
    services.settings.integrations["mcp_serve"] = {"tools": ["octave_run"], "allow_modifying": ["octave_run"]}
    offered = mcp_server.exposed_tools(services)
    described = mcp_server.describe({"octave_run": offered["octave_run"]})[0]
    assert described["outputSchema"]["required"] == ["ok", "exit_code", "output", "files"]
    assert described["inputSchema"]["properties"]["script"]["type"] == "string"


def test_math_cas_also_finds_the_octave_environment(services, tmp_path, monkeypatch):
    from engine.domains.framework import registry
    from engine.domains.science.mathematics import cas

    program = fake_octave(tmp_path)
    services.settings.octave.program = str(program)
    chosen, executable, problem = cas.choose("matlab", registry.get("mathematics"), services.settings)
    assert chosen is cas.PROGRAMS["octave"] and problem == ""
    assert executable == str(program) or os.access(executable, os.X_OK)
