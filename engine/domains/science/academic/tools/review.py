"""The AcademicReviewTool tool."""

from __future__ import annotations

import asyncio

from engine.domains.science.academic import evidence, latex, review, venues
from engine.tools.framework.base import PATH_SCOPE_READ, ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.domains.framework.domain_tool import DomainTool

from engine.domains.science.academic.tools.common import _bib_keys, _file, _finish, _output, action_specs


# --------------------------------------------------------------------------- #
# Peer review
# --------------------------------------------------------------------------- #

class AcademicReviewTool(DomainTool):
    name = "academic_review"
    group = "documents"
    path_scope = PATH_SCOPE_READ
    path_arguments = ("path", "comments_path")
    reads_external_files = True
    description = (
        "Peer-review documents, written as NEW files in the outputs folder. action 'self_review' (path: the main "
        ".tex): a Markdown review form with the general criteria (plus the venue's, when given) and the paper's facts "
        "measured by CarlEgid's code: words, abstract words, sections, figures, tables, equations, citations, "
        "bibliography entries, and which statements (limitations, data availability, ethics, reproducibility...) "
        "were found. The judgement in the form is left to fill. action 'rebuttal' (the reviews as text in "
        "comments, or a file in comments_path): the response letter (.md or .tex) with every reviewer point quoted and an empty Response / "
        "Changes slot for each; the responses are not written by the tool. Local only; no network."
    )
    input_schema = {"type": "object", "properties": {
        "action": {"type": "string", "enum": ["self_review", "rebuttal"], "description": "What to write"},
        "path": {"type": "string", "description": "self_review: the main .tex file of the paper"},
        "venue": {"type": "string",
                  "description": "self_review: adds the venue's criteria (" + ", ".join(venues.VENUES)
                                 + "); general criteria only when absent or unknown"},
        "comments": {"type": "string", "description": "rebuttal: the reviews' text"},
        "comments_path": {"type": "string", "description": "rebuttal: a file with the reviews (.txt, .md, .pdf, "
                                                           ".docx), read when comments is empty"},
        "title": {"type": "string", "default": "the manuscript", "description": "rebuttal: the paper's title"},
        "format": {"type": "string", "default": "md",
                   "description": "rebuttal: format of the letter, 'md' or 'tex' (any other value: md)"}},
        "required": ["action"]}
    operation_key = "action"
    operations = action_specs(input_schema, {
        "self_review": ("A review form with the paper's measured facts", ("path", "venue"), ("path",)),
        "rebuttal": ("The response letter with every reviewer point quoted",
                     ("comments", "comments_path", "title", "format"), ())})
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        try:
            if str(arguments.get("action") or "") == "self_review":
                main = _file(arguments.get("path"), context, "main .tex")
                project = await asyncio.to_thread(latex.read_project, main)
                _, entries, _ = _bib_keys(project)
                facts = review.paper_facts(project, entries if latex.bib_files(project) else None)
                form = review.self_review_form(str(arguments.get("venue") or "generic"), facts)
                out = _output(context, f"self_review_{main.stem}", ".md", form)
                return _finish(context, f"Self-review form with the measured facts: {out}\n\n{form}", [out])
            if str(arguments.get("action") or "") == "rebuttal":
                text = str(arguments.get("comments") or "")
                if not text.strip() and arguments.get("comments_path"):
                    source = _file(arguments.get("comments_path"), context, "reviews")
                    text = "\n".join(await asyncio.to_thread(evidence.page_texts, source))
                if not text.strip():
                    return ToolResult.failure("give the reviews (comments or comments_path)")
                points = review.split_points(text)
                fmt = "tex" if arguments.get("format") == "tex" else "md"
                letter = review.response_letter(points, str(arguments.get("title") or "the manuscript"), fmt)
                out = _output(context, "response_letter", f".{fmt}", letter)
                reviewers = sorted({p["reviewer"] for p in points})
                return _finish(context, f"{len(points)} points from {len(reviewers)} review(s) ({', '.join(reviewers)})"
                                        f" quoted in {out}. Write each response with the change and where it is "
                                        f"(section / line).\n\n" + letter[:4000], [out])
        except (OSError, PermissionError, evidence.EvidenceError) as exc:
            return ToolResult.failure(str(exc))
        return ToolResult.failure("action: self_review or rebuttal")
