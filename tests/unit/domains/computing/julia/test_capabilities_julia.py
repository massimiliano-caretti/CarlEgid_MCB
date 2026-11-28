"""
Julia: ports from MATLAB / R checked against the ORIGINAL code (julia_reference): GNU Octave and Rscript declared
with their install commands per OS, the original run in the task sandbox, the numeric comparison computed
(numpy.isclose's rule) — never an eyeballed "the numbers look the same".
"""

from __future__ import annotations

import asyncio
import shutil

import pytest

from engine.domains.computing.julia.tools import JuliaReferenceTool, compare_values
from tests.unit.domains.humanities.geography.test_geography_agent import context_for


def test_compare_values():
    same = compare_values([1.0, 2.0, 3.0], "1.0 2.000000001 3")
    assert same["equal"] and same["max_abs_error"] == pytest.approx(1e-9)
    off = compare_values([[1, 2], [3, 4]], [1, 2, 3, 4.1], rtol=1e-6)
    assert not off["equal"] and off["failing_indices"] == [3] and off["max_abs_error"] == pytest.approx(0.1)
    assert compare_values([0.0], [1e-13])["equal"]                          # atol near zero
    assert compare_values([1, 2], [1])["reason"].startswith("different lengths")
    with pytest.raises(ValueError):
        compare_values([True], [1])


def test_compare_action(services):
    result = asyncio.run(JuliaReferenceTool().run({"action": "compare", "reference": [1, 2], "ported": [1, 2.5]},
                                                  context_for(services)))
    assert result.ok and '"equal": false' in result.output
    bad = asyncio.run(JuliaReferenceTool().run({"action": "compare", "reference": "x", "ported": [1]},
                                               context_for(services)))
    assert not bad.ok


def test_dependencies_declared_per_os():
    from engine.domains.framework import dependencies, registry

    agent = registry.get("julia")
    assert registry.validate(agent) == []
    deps = {d.key: d for d in agent.dependencies}
    assert "sudo apt install octave" in dependencies.missing_message(deps["octave"], "linux")
    assert "winget install GNU.Octave" in dependencies.missing_message(deps["octave"], "windows")
    assert "brew install --cask r" in dependencies.missing_message(deps["r"], "macos")
    assert "julia_reference" not in agent.auto_tools                       # it runs code


def test_missing_program_reported(services, monkeypatch):
    from engine.domains.framework import dependencies

    monkeypatch.setattr(dependencies, "_program", lambda target: "")
    dependencies.clear_cache()
    result = asyncio.run(JuliaReferenceTool().run({"action": "run", "language": "octave", "code": "disp(1)"},
                                                  context_for(services)))
    dependencies.clear_cache()
    assert not result.ok and "GNU Octave" in result.output and "install" in result.output
    wrong = asyncio.run(JuliaReferenceTool().run({"action": "run", "language": "fortran", "code": "x"},
                                                 context_for(services)))
    assert not wrong.ok and "octave" in wrong.output


@pytest.mark.skipif(shutil.which("Rscript") is None, reason="R is not installed")
def test_r_reference_runs_in_the_sandbox(services):
    from engine.domains.framework import dependencies

    dependencies.clear_cache()
    context = context_for(services)
    result = asyncio.run(JuliaReferenceTool().run({"action": "run", "language": "r",
                                                   "code": "x <- c(1, 2, 3)\ncat(sum(x^2), '\\n')"}, context))
    assert result.ok, result.output
    assert "Rscript exit code 0" in result.output and "14" in result.output
    scripts = list((context.workspace / "reference_runs").glob("reference*.R"))
    assert scripts                                                           # the script kept, never overwritten
