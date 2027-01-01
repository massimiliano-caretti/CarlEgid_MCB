"""The AcademicMatrixTool tool."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path

from engine.domains.science.academic import evidence
from engine.coding.workspace.paths import resolve_code_path
from engine.tools.framework.base import PATH_SCOPE_READ, ToolContext, ToolResult, path_list
from engine.tools.framework.definition import ToolAnnotations
from engine.domains.framework.domain_tool import DomainTool

from engine.domains.science.academic.tools.common import _file, _finish, _output


# --------------------------------------------------------------------------- #
# Review matrix
# --------------------------------------------------------------------------- #

class AcademicMatrixTool(DomainTool):
    name = "academic_matrix"
    group = "documents"
    path_scope = PATH_SCOPE_READ
    reads_external_files = True
    description = (
        "Builds a literature-review matrix (papers x questions) from quotes the model proposes, keeping ONLY the "
        "quotes found verbatim in the source text (after normalising ligatures, quotes, dashes, hyphenation, spacing "
        "and case: a paraphrase is rejected). Give the papers (local PDF / DOCX / TeX / Markdown / text files), the "
        "questions and the cells; each quote is searched in its paper, the page given is checked (the real page is "
        "noted when it differs). Writes a NEW Markdown table and a NEW CSV in the outputs folder; returns the counts, "
        "the rejected quotes with the reason, the gaps (paper x question with no verified quote) and the "
        "contradictions (verified 'supports' and 'contradicts' on one question). Local files only; no network."
    )
    input_schema = {"type": "object", "properties": {
        "papers": {"type": "array", "description": "The sources", "items": {"type": "object", "properties": {
            "id": {"type": "string", "description": "Short id used by the cells (the file name without suffix "
                                                    "when absent)"},
            "path": {"type": "string", "description": "The paper's file (.pdf, .docx, .tex, .md, .txt)"}},
            "required": ["path"]}},
        "questions": {"type": "array", "items": {"type": "string"}, "description": "The review questions"},
        "cells": {"type": "array", "description": "The evidence proposed: one quote per cell",
                  "items": {"type": "object", "properties": {
                      "paper": {"type": "string", "description": "A paper's id"},
                      "question": {"type": ["string", "integer"],
                                   "description": "The question's text or its 1-based number"},
                      "quote": {"type": "string", "description": "The passage, verbatim from the source (12 characters "
                                                             "or more)"},
                      "page": {"type": "integer", "description": "Page where the quote is (checked)"},
                      "stance": {"type": "string",
                                 "description": "What the quote says about the question: supports, contradicts "
                                                "or neutral (case-insensitive; any other value is ignored)"}}}},
        "name": {"type": "string", "default": "review_matrix", "description": "Stem of the output file names"}},
        "required": ["papers", "questions"]}
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False)

    def target_paths(self, arguments: dict, context: ToolContext) -> list[Path]:
        papers = arguments.get("papers") if isinstance(arguments.get("papers"), list) else []
        raws = [str(p.get("path")) for p in papers if isinstance(p, dict) and str(p.get("path") or "").strip()]
        return [Path(os.path.realpath(resolve_code_path(raw, context))) for raw in raws]

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        papers_arg = arguments.get("papers") if isinstance(arguments.get("papers"), list) else []
        questions = [str(q).strip() for q in path_list(arguments.get("questions")) if str(q).strip()]
        cells = [c for c in (arguments.get("cells") or []) if isinstance(c, dict)]
        if not papers_arg or not questions:
            return ToolResult.failure("give papers [{id, path}] and questions")
        papers: dict[str, list[str]] = {}
        try:
            for number, item in enumerate(papers_arg, 1):
                if not isinstance(item, dict):
                    continue
                path = _file(item.get("path"), context, "source")
                papers[str(item.get("id") or path.stem or f"paper{number}")] = await asyncio.to_thread(
                    evidence.page_texts, path)
        except (OSError, PermissionError, evidence.EvidenceError) as exc:
            return ToolResult.failure(str(exc))
        result = evidence.review_matrix(papers, questions, cells)
        name = str(arguments.get("name") or "review_matrix")
        md = _output(context, name, ".md", evidence.matrix_markdown(result, questions))
        table = _output(context, name, ".csv", evidence.matrix_csv(result, questions))
        verified = sum(len(c) for row in result["matrix"].values() for c in row.values())
        lines = [f"Matrix {len(papers)} papers x {len(questions)} questions: {verified} quotes verified in the "
                 f"sources, {len(result['rejected'])} rejected. Files: {md}, {table}"]
        for item in result["rejected"][:30]:
            lines.append(f"- REJECTED ({item['reason']}): {item.get('paper')} / {str(item.get('question'))[:60]}: "
                         f"{str(item.get('quote'))[:120]!r}")
        for paper, row in result["matrix"].items():
            for question, items in row.items():
                for cell in items:
                    if cell["note"]:
                        lines.append(f"- {paper} / {question[:50]}: {cell['note']}")
        lines.append(f"Gaps (no verified evidence): {len(result['gaps'])}")
        for item in result["contradictions"]:
            lines.append(f"- contradiction on {item['question']!r}: supports {', '.join(item['supports'])} / "
                         f"contradicts {', '.join(item['contradicts'])}")
        return _finish(context, "\n".join(lines), [md, table])
