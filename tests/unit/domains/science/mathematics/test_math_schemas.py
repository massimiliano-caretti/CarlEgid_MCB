"""The mathematics tools' schemas and catalogues (tool_specs.py: read from carlegid_math's source, nothing run)."""

from __future__ import annotations

from engine.domains.science.mathematics import cas, tool_specs
from engine.domains.science.mathematics.tools import (
    AREA_OF, COMPUTE_AREAS, FIGURE_OPERATIONS, READ_OPERATION, MathCasTool, MathFigureTool, MathLabTool)
from engine.tools.framework.arguments import tool_argument_check
from engine.tools.framework.operations import operation_help, operation_specs


def violations(tool, arguments):
    return tool_argument_check(tool, arguments, True).violations


def test_the_catalogues_cover_every_operation_with_its_arguments():
    found = tool_specs.carlegid_operations()
    assert set(found) == set(AREA_OF) | set(FIGURE_OPERATIONS) | {READ_OPERATION}
    assert all(found[name][2] for name in found)                       # every operation lists its arguments
    lab = operation_specs(MathLabTool())
    assert set(lab) == {"catalogue", *AREA_OF}
    assert set(operation_specs(MathFigureTool())) == set(FIGURE_OPERATIONS)
    assert "variable" in lab["integral"].summary
    assert "integral" in operation_help(MathLabTool(), "integral")
    listing = MathLabTool().input_schema["properties"]["operation"]["description"]
    assert all(name in listing for ops in COMPUTE_AREAS.values() for name in ops)


def test_calls_that_work_pass_and_wrong_ones_are_refused():
    assert violations(MathLabTool(), {"operation": "integral", "args": {"expression": "exp(-x^2)", "variable": "x",
                                                                       "lower": "-oo", "upper": "oo"}}) == []
    assert violations(MathLabTool(), {"operation": "catalogue", "args": {"area": "analysis"}}) == []
    assert violations(MathLabTool(), {"operation": "catalogue", "args": {"area": "topology"}})
    assert violations(MathFigureTool(), {"operation": "plot_function", "args": {"expression": "sin(x)",
                                                                                "x_range": [0, 6]}}) == []
    assert violations(MathFigureTool(), {"operation": "plot_volume", "args": {}})
    assert violations(MathCasTool(), {"program": "PARI", "code": "print(2^64)"}) == []
    assert violations(MathCasTool(), {"program": "number_theory", "code": "factor(91)"}) == []
    assert violations(MathCasTool(), {"program": "mathematica", "code": "1+1"})
    assert set(MathCasTool().input_schema["properties"]["program"]["enum"]) == {*cas.PROGRAMS, *cas.AREA_PROGRAMS}
