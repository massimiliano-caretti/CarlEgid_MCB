"""
L5.3c: the external computer-algebra programs of the Mathematics agent (engine/domains/science/mathematics/cas.py):
the command line of every program, the choice by name or area (a program not used on this OS, the Octave fallback),
the scratch folder claimed per run, and run_code with the sandbox faked (script + exit footer written, timeout
from the settings, output tail, the timeout flag, Octave's own install root and environment, the code-size limit).
Nothing is executed and nothing is installed.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.domains.science.mathematics import cas


def _agent():
    from engine.domains.framework import registry

    return registry.get("mathematics")


@pytest.fixture
def no_programs(monkeypatch):
    from engine.domains.framework import dependencies

    dependencies.clear_cache()
    monkeypatch.setattr(dependencies, "_program", lambda target: "")
    monkeypatch.setattr(dependencies, "_agent_env_program", lambda python, target: "")
    yield dependencies
    dependencies.clear_cache()


# --------------------------------------------------------------------------- #
# Command lines and choice
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("key,expected", [
    ("pari", ["/x/gp", "-q", "-f", "/s/script.gp"]),
    ("gap", ["/x/gp", "-q", "-b", "/s/script.gp"]),
    ("maxima", ["/x/gp", "--very-quiet", "--batch=/s/script.gp"]),
    ("octave", ["/x/gp", "--no-gui", "--quiet", "--norc", "/s/script.gp"]),
    ("singular", ["/x/gp", "-q", "/s/script.gp"]),
    ("macaulay2", ["/x/gp", "--script", "/s/script.gp"]),
    ("julia", ["/x/gp", "--startup-file=no", "/s/script.gp"]),
    ("lean", ["/x/gp", "/s/script.gp"]),
])
def test_argv_of_every_program(key, expected):
    assert cas.PROGRAMS[key].argv("/x/gp", Path("/s/script.gp")) == expected


def test_octave_cli_has_no_gui_flag_and_unknown_keys_fail():
    assert cas.PROGRAMS["octave"].argv("/usr/bin/octave-cli", Path("/s/a.m")) == [
        "/usr/bin/octave-cli", "--quiet", "--norc", "/s/a.m"]
    with pytest.raises(KeyError):
        cas.Program("mathematica", ".wl", "", "Mathematica").argv("/x/math", Path("/s/a.wl"))


def test_choose_by_program_name(no_programs, monkeypatch):
    monkeypatch.setattr(no_programs, "_program", lambda target: "/usr/bin/gp" if "gp" in target.split("|") else "")
    monkeypatch.setattr(no_programs, "current_os", lambda: "linux")
    program, executable, problem = cas.choose(" PARI ", _agent(), None)
    assert program.key == "pari" and executable == "/usr/bin/gp" and problem == ""


def test_choose_a_program_not_used_on_this_os(no_programs, monkeypatch):
    monkeypatch.setattr(no_programs, "current_os", lambda: "windows")
    program, executable, problem = cas.choose("macaulay2", _agent(), None)
    assert program is None and executable == "" and "no program for 'macaulay2'" in problem


def test_choose_octave_falls_back_to_find_octave(no_programs, monkeypatch):
    import engine.tools.code.octave as octave

    monkeypatch.setattr(no_programs, "current_os", lambda: "linux")
    monkeypatch.setattr(octave, "find_octave", lambda settings: "/env/carlegid_octave/bin/octave")
    program, executable, problem = cas.choose("matlab", _agent(), None)
    assert program.key == "octave" and executable == "/env/carlegid_octave/bin/octave" and problem == ""
    monkeypatch.setattr(octave, "find_octave", lambda settings: "")
    program, _executable, problem = cas.choose("octave", _agent(), None)
    assert program is None and "GNU Octave is not installed" in problem


def test_candidates_any_os_fallback():
    assert cas.candidates("number_theory", "windows") == ("pari", "gap", "maxima")
    assert cas.candidates("commutative_algebra", "macos") == ("macaulay2", "singular")


# --------------------------------------------------------------------------- #
# run_code with a fake sandbox
# --------------------------------------------------------------------------- #

def _context(tmp_path, settings=None):
    statuses = []

    async def status(text):
        statuses.append(text)

    context = SimpleNamespace(workspace=tmp_path, services=SimpleNamespace(settings=settings), status=status)
    return context, statuses


@pytest.fixture
def fake_sandbox(monkeypatch):
    from engine.sandbox import core as sandbox_core       # lazy names: patch the submodules, never the package

    seen = SimpleNamespace(plans=[], runs=[], result=SimpleNamespace(code=0, output="2^64+1 = 274177 * 67280421310721",
                                                                     exit_reason="exited"))

    def plan_for(context, **kwargs):
        seen.plans.append(kwargs)
        return kwargs

    async def run_sandboxed(plan, command, cwd, timeout_s, **kwargs):
        seen.runs.append({"command": command, "cwd": cwd, "timeout_s": timeout_s, **kwargs})
        return seen.result

    monkeypatch.setattr(sandbox_core.plan, "plan_for", plan_for)
    monkeypatch.setattr(sandbox_core.runner, "run_sandboxed", run_sandboxed)
    return seen


def test_run_code_writes_the_script_and_runs_it_offline(tmp_path, fake_sandbox):
    context, statuses = _context(tmp_path)
    program = cas.PROGRAMS["pari"]
    code, output, timed_out = asyncio.run(cas.run_code(context, program, "/opt/pari/bin/gp", "factor(2^64+1)"))
    assert (code, timed_out) == (0, False) and "274177" in output
    run = fake_sandbox.runs[0]
    folder = tmp_path / "math_cas" / "run_1"
    assert run["cwd"] == folder and (folder / "script.gp").read_text() == "factor(2^64+1)\n\\q\n"
    assert run["command"] == ["/opt/pari/bin/gp", "-q", "-f", str(folder / "script.gp")]
    from engine.core.settings import MathematicsSettings
    assert run["timeout_s"] == float(MathematicsSettings().cas_timeout_s) and run["extra_env"] is None
    plan = fake_sandbox.plans[0]
    assert plan["network"] is False and plan["writable"] == [folder] and not plan["include_project"]
    assert plan["readable"] == [Path("/opt/pari").resolve(), folder]
    assert statuses and "PARI/GP" in statuses[0]


def test_each_run_claims_a_new_folder_and_keeps_the_output_tail(tmp_path, fake_sandbox):
    import engine.sandbox.core as sandbox_core

    context, _ = _context(tmp_path)
    fake_sandbox.result = SimpleNamespace(code=124, output="x" * (cas.MAX_OUTPUT_CHARS + 50) + "END",
                                          exit_reason=sandbox_core.EXIT_TIMEOUT)
    asyncio.run(cas.run_code(context, cas.PROGRAMS["gap"], "/opt/gap/bin/gap", "1+1;", timeout_s=3))
    code, output, timed_out = asyncio.run(cas.run_code(context, cas.PROGRAMS["gap"], "/opt/gap/bin/gap", "2+2;",
                                                       timeout_s=3))
    assert code == 124 and timed_out and len(output) == cas.MAX_OUTPUT_CHARS and output.endswith("END")
    assert [r["cwd"].name for r in fake_sandbox.runs] == ["run_1", "run_2"]
    assert fake_sandbox.runs[1]["timeout_s"] == 3.0
    fake_sandbox.result = SimpleNamespace(code=0, output=None, exit_reason="exited")
    assert asyncio.run(cas.run_code(context, cas.PROGRAMS["gap"], "/opt/gap/bin/gap", "3;", timeout_s=1))[1] == ""


def test_run_code_octave_uses_its_install_root_and_env(tmp_path, fake_sandbox, monkeypatch):
    import engine.tools.code.octave as octave

    monkeypatch.setattr(octave, "install_root", lambda executable: Path("/env/oct"))
    monkeypatch.setattr(octave, "octave_env", lambda executable: {"OCTAVE_HOME": "/env/oct", "DISPLAY": ""})
    context, _ = _context(tmp_path)
    asyncio.run(cas.run_code(context, cas.PROGRAMS["octave"], "/env/oct/bin/octave", "disp(1)", timeout_s=2))
    assert fake_sandbox.plans[0]["readable"][0] == Path("/env/oct")
    assert fake_sandbox.runs[0]["extra_env"] == {"OCTAVE_HOME": "/env/oct", "DISPLAY": ""}


def test_run_code_refuses_too_long_code(tmp_path, fake_sandbox):
    context, _ = _context(tmp_path)
    with pytest.raises(ValueError, match="longer than"):
        asyncio.run(cas.run_code(context, cas.PROGRAMS["maxima"], "/x/maxima", "x" * (cas.MAX_CODE_CHARS + 1)))
    assert fake_sandbox.runs == [] and not (tmp_path / "math_cas").exists()
