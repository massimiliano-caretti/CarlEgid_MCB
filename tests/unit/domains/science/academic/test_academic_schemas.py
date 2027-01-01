"""The academic tools' schemas are their real contract under strict validation (flat catalogues: action_specs)."""

from __future__ import annotations

from engine.domains.science.academic.tools import (
    AGENT_TOOLS, AcademicBuildTool, AcademicDoiTool, AcademicLatexCheckTool, AcademicMatrixTool, AcademicPaperTool,
    AcademicReviewTool, AcademicSearchTool, AcademicVenueTool, AcademicZoteroTool)
from engine.tools.framework.arguments import tool_argument_check
from engine.tools.framework.operations import operation_specs


def violations(tool, arguments):
    return tool_argument_check(tool, arguments, True).violations


def test_every_action_has_a_catalogue_entry():
    for cls in AGENT_TOOLS:
        tool = cls()
        specs = operation_specs(tool)
        if "action" in tool.input_schema["properties"]:
            assert set(specs) == set(tool.input_schema["properties"]["action"]["enum"]), tool.name
            assert tool.operation_key == "action", tool.name


def test_calls_that_work_pass_and_wrong_ones_are_refused():
    assert violations(AcademicSearchTool(), {"action": "search", "query": "graph neural networks",
                                             "sources": ["openalex", "arxiv"], "limit": 80}) == []
    assert violations(AcademicSearchTool(), {"action": "search", "sources": ["openalex"]})          # no query
    assert violations(AcademicSearchTool(), {"action": "cited_by", "id": "10.1000/xyz"}) == []
    assert violations(AcademicLatexCheckTool(), {"action": "venue", "path": "main.tex"})          # no venue
    assert violations(AcademicLatexCheckTool(), {"action": "venue", "path": "main.tex", "venue": "IEEE",
                                                 "page_limit": 8, "anonymous": True}) == []
    assert violations(AcademicPaperTool(), {"action": "figure", "data": "r.csv", "x": "epoch", "ys": "loss",
                                            "errors": {"loss": "loss_sd"}, "kind": "errorbar"}) == []
    assert violations(AcademicPaperTool(), {"action": "table", "data": "r.csv", "decimals": -1})   # format error
    assert violations(AcademicPaperTool(), {"action": "template", "venue": "neurips"})   # venues.venue() refuses
    assert violations(AcademicPaperTool(), {"action": "template"}) == []
    assert violations(AcademicVenueTool(), {"action": "deadlines", "items": [
        {"label": "paper", "date": "2026-11-20", "zone": "UTC+2"}]}) == []
    assert violations(AcademicVenueTool(), {"action": "cfp"})                                     # no query
    assert violations(AcademicZoteroTool(), {"action": "export", "format": "biblatex", "limit": 5000}) == []
    assert violations(AcademicDoiTool(), {"id": "arXiv:2301.01234v2"}) == []


def test_matrix_cells_are_optional_and_described():
    assert violations(AcademicMatrixTool(), {"papers": [{"id": "a", "path": "a.pdf"}], "questions": ["q"]}) == []
    assert violations(AcademicMatrixTool(), {"papers": [{"id": "a", "path": "a.pdf"}], "questions": ["q"], "cells": [
        {"paper": "a", "question": 1, "quote": "a long enough verbatim quote", "page": 3,
         "stance": "Supports"}]}) == []
    assert violations(AcademicMatrixTool(), {"papers": [{"id": "a"}], "questions": ["q"]})       # no path


def test_open_world_is_declared_where_the_network_or_zotero_is_reached():
    hints = {cls().name: cls().definition().annotations.to_mcp().get("openWorldHint")
             for cls in (*AGENT_TOOLS, AcademicDoiTool)}
    assert {name for name, hint in hints.items() if hint} == {
        "academic_search", "academic_doi", "academic_references", "academic_venue", "academic_zotero"}
    assert all(hint is False for name, hint in hints.items() if name not in {
        "academic_search", "academic_doi", "academic_references", "academic_venue", "academic_zotero"})


def test_values_the_code_falls_back_on_are_not_refused():
    """Unknown values run() ignores or replaces by its default pass the strict check (clamp / fallback rule)."""
    assert violations(AcademicPaperTool(), {"action": "table", "data": "r.csv", "bold": {"acc": "best"}}) == []
    assert violations(AcademicMatrixTool(), {"papers": [{"id": "a", "path": "a.pdf"}], "questions": ["q"], "cells": [
        {"paper": "a", "question": "q", "quote": "a long enough verbatim quote", "stance": "mixed"}]}) == []
    assert violations(AcademicSearchTool(), {"action": "search", "query": "x", "sources": ["scopus"],
                                             "sort": "date"}) == []
    assert violations(AcademicReviewTool(), {"action": "self_review", "path": "main.tex", "venue": "neurips"}) == []
    assert violations(AcademicReviewTool(), {"action": "rebuttal", "comments": "R1: ...", "format": "docx"}) == []
    assert violations(AcademicZoteroTool(), {"action": "export", "format": "endnote", "source": "local"}) == []
    assert violations(AcademicBuildTool(), {"path": "main.tex", "to": "html"}) == []
    assert violations(AcademicBuildTool(), {"path": "main.tex", "engine": "xelatex"})      # the program run: closed
