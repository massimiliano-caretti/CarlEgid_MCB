"""
The social-science tools' schemas are their real contract under strict argument validation
(engine/domains/humanities/social_science/tools/): the call shapes the tools and their tests use pass, a list of
names may also come as one comma-separated string (the tools split it), each action's catalogue names what it
requires, and wrong shapes are refused before the tool runs.
"""

from __future__ import annotations

import pytest

from engine.domains.humanities.social_science.tools import (
    SocialCorpusTool, SocialDescribeGroupsTool, SocialElanTool, SocialExportTool, SocialFactorAnalysisTool,
    SocialModulesTool, SocialNetworkTool, SocialReadDataTool, SocialReinertTool, SocialRunRTool, SocialSpssTool,
    SocialTextAnalysisTool)
from engine.tools.framework.arguments import tool_argument_check


def _check(tool, arguments):
    return tool_argument_check(tool, arguments, strict=True)


@pytest.mark.parametrize("tool, arguments", [
    (SocialReinertTool(), {"path": "c.txt", "k": 2}),
    (SocialFactorAnalysisTool(), {"path": "d.csv", "method": "mca", "active": ["a", "b"], "classify": True}),
    (SocialFactorAnalysisTool(), {"path": "d.csv", "active": "likes, car"}),          # method defaults to mca
    (SocialFactorAnalysisTool(), {"path": "d.csv", "method": "ca", "rows": "area", "columns": "likes"}),
    (SocialSpssTool(), {"action": "run", "data": "d.csv", "syntax": "FREQUENCIES sex."}),
    (SocialSpssTool(), {"action": "run", "data": "d.csv", "steps": [
        {"procedure": "t-test", "group": "sex", "levels": [1, 2], "variables": ["score"]},
        {"procedure": "correlations", "method": "spearman", "variables": ["sex", "score"]}]}),
    (SocialSpssTool(), {"action": "syntax", "data": "d.csv",
                        "steps": [{"procedure": "descriptives", "variables": "score"}]}),
    (SocialSpssTool(), {"action": "read_output", "path": "out.spv"}),
    (SocialReadDataTool(), {"path": "d.sav", "variables": ["q1", "q2"], "labels": True}),
    (SocialDescribeGroupsTool(), {"path": "d.csv", "group": "group", "categorical": "a,b"}),
    (SocialCorpusTool(), {"action": "from_transcript", "path": "t.txt", "per": "turn", "extra": {"interview": "03"}}),
    (SocialCorpusTool(), {"action": "anonymise", "path": "c.txt", "names": ["Anna"]}),
    (SocialCorpusTool(), {"action": "from_documents", "paths": ["a.txt", "b.docx"]}),
    (SocialTextAnalysisTool(), {"action": "check", "text": "**** *a_1\nwords"}),
    (SocialTextAnalysisTool(), {"action": "specificities", "path": "c.txt", "variable": "*speaker", "top": "10"}),
    (SocialModulesTool(), {}),
    (SocialNetworkTool(), {"action": "convert", "path": "g.gexf", "to": "graphml"}),
    (SocialElanTool(), {"action": "to_corpus", "path": "a.eaf", "tiers": ["Anna"]}),
    (SocialExportTool(), {"path": "d.sav", "to": "spad", "variables": ["q1"]}),
    (SocialRunRTool(), {"code": "print(1)", "data": ["d.sav"]}),
])
def test_real_call_shapes_pass(tool, arguments):
    assert _check(tool, arguments).violations == []


def test_a_comma_separated_name_list_reaches_the_tool_as_written():
    check = _check(SocialDescribeGroupsTool(), {"path": "d.csv", "group": "g", "categorical": "a, b"})
    assert check.violations == [] and check.arguments["categorical"] == "a, b"     # _names splits it


@pytest.mark.parametrize("tool, arguments, field", [
    (SocialCorpusTool(), {"action": "from_table", "path": "d.csv"}, "text_column"),
    (SocialCorpusTool(), {"action": "from_documents"}, "paths"),
    (SocialTextAnalysisTool(), {"action": "concordance", "path": "c.txt"}, "form"),
    (SocialNetworkTool(), {"action": "convert", "path": "g.gexf"}, "to"),
    (SocialSpssTool(), {"action": "read_output"}, "path"),
    (SocialSpssTool(), {"action": "syntax", "data": "d.csv", "steps": [{"variables": ["x"]}]}, "procedure"),
    (SocialModulesTool(), {"module": "core"}, "module"),
    (SocialExportTool(), {"path": "d.sav", "to": "xlsx"}, "to"),
])
def test_wrong_shapes_are_refused_naming_the_field(tool, arguments, field):
    problems = _check(tool, arguments).violations
    assert problems and any(field in problem for problem in problems)
