"""The AcademicIntegrityTool tool."""

from __future__ import annotations

import asyncio
from pathlib import Path

from engine.domains.science.academic import evidence, latex
from engine.coding.workspace.paths import resolve_code_path
from engine.tools.framework.base import PATH_SCOPE_READ, ToolContext, ToolResult, path_list
from engine.tools.framework.definition import ToolAnnotations
from engine.domains.framework.domain_tool import DomainTool
from engine.tools.files.files import is_sensitive_path

from engine.domains.science.academic.tools.common import _bib_keys, _file, _finish, academic_settings, action_specs
from engine.core.service_views import SettingsView


MAX_OVERLAP_FILES = 200


# --------------------------------------------------------------------------- #
# Integrity: claims and overlap
# --------------------------------------------------------------------------- #

OVERLAP_SUFFIXES = (".tex", ".md", ".txt", ".pdf", ".docx")


class AcademicIntegrityTool(DomainTool):
    name = "academic_integrity"
    group = "documents"
    read_only = True
    path_scope = PATH_SCOPE_READ
    path_arguments = ("path", "sources", "against")
    reads_external_files = True
    description = (
        "Integrity checks of a paper, computed locally by CarlEgid's code. action 'claims' (path: the main .tex): "
        "every number in the prose looked up in the paper's own tables and in the source files given (data / log / "
        "result files: CSV, JSON, logs...), matched at its printed precision; lists the numbers NOT TRACED and the "
        "\\cite keys missing from the .bib (small integers and years are skipped). It does not judge whether a "
        "claim is true, and it does not verify the references (academic_references action 'verify'). action "
        "'overlap' (path: .tex, .pdf, .docx, .md or .txt): shared 8-word passages between the paper and the user's "
        "own earlier texts (against, or the folders of academic.previous_texts), with the share of the paper in "
        "each; not a plagiarism check against other authors. Reads files only; writes nothing; no network."
    )
    input_schema = {"type": "object", "properties": {
        "action": {"type": "string", "enum": ["claims", "overlap"], "description": "Which check"},
        "path": {"type": "string", "description": "The paper: the main .tex (claims), or .tex / .pdf / .docx / "
                                                  ".md / .txt (overlap)"},
        "sources": {"type": "array", "items": {"type": "string"},
                    "description": "claims: data / log / result files the numbers may come from"},
        "against": {"type": "array", "items": {"type": "string"},
                    "description": "overlap: files or folders of the user's earlier texts (.tex .md .txt .pdf "
                                   ".docx, up to 200 files); academic.previous_texts when absent"},
        "min_value": {"type": "number", "default": 10, "description": "claims: integers below this value (counts "
                                                                     "such as '3 layers') are not checked"}},
        "required": ["action", "path"]}
    operation_key = "action"
    operations = action_specs(input_schema, {
        "claims": ("Numbers of the prose traced to the paper's tables and to source files; \\cite keys missing "
                   "from the .bib", ("path", "sources", "min_value"), ("path",)),
        "overlap": ("Shared 8-word passages with the user's own earlier texts",
                    ("path", "against"), ("path",))})
    annotations = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        try:
            paper = _file(arguments.get("path"), context, "paper")
            if str(arguments.get("action") or "claims") == "overlap":
                return await self._overlap(paper, arguments, context)
            if paper.suffix.lower() != ".tex":
                return ToolResult.failure("the claim check reads the LaTeX source (.tex)")
            project = await asyncio.to_thread(latex.read_project, paper)
            sources = [_file(raw, context, "source") for raw in path_list(arguments.get("sources"))]
            result = await asyncio.to_thread(evidence.claim_check, project, sources,
                                             10.0 if arguments.get("min_value") is None else float(arguments["min_value"]))
        except (OSError, PermissionError, evidence.EvidenceError) as exc:
            return ToolResult.failure(str(exc))
        keys, _, problems = _bib_keys(project)
        report = latex.source_report(project, keys)
        lines = [f"Claim check of {paper.name}: {len(result['traced'])} numbers traced, {len(result['untraced'])} NOT "
                 f"TRACED, {result['skipped']} small integers / years not checked; {result['tables']} tables of the "
                 f"paper and {len(sources)} source file(s) used."]
        lines += [f"- NOT TRACED {u['number']} at {u['where']}: {u['context']}" for u in result["untraced"][:60]]
        lines += [f"- traced {t['number']} at {t['where']} -> {', '.join(t['source'])}" for t in result["traced"][:30]]
        if report["missing_keys"]:
            lines.append("Citations NOT FOUND in the .bib: " + ", ".join(
                f"{k} ({', '.join(v[:2])})" for k, v in report["missing_keys"].items()))
        lines += [f"- {p}" for p in problems]
        if keys is not None:
            lines.append("Verify the cited entries themselves with academic_references action 'verify'.")
        return _finish(context, "\n".join(lines))

    async def _overlap(self, paper: Path, arguments: dict, context: ToolContext) -> ToolResult:
        services: SettingsView = context.services
        settings = academic_settings(services.settings)
        raws = path_list(arguments.get("against")) or [str(p) for p in settings.previous_texts]
        if not raws:
            return ToolResult.failure("give 'against' (files or folders of the user's earlier texts) or set "
                                      "academic.previous_texts")
        files: list[Path] = []
        for raw in raws:
            target = resolve_code_path(raw, context)
            if is_sensitive_path(target):
                continue
            if target.is_dir():
                files += [p for p in sorted(target.rglob("*")) if p.suffix.lower() in OVERLAP_SUFFIXES
                          and p.is_file() and not is_sensitive_path(p)]
            elif target.is_file():
                files.append(target)
        files = [f for f in files if f.resolve() != paper.resolve()][:MAX_OVERLAP_FILES]
        if not files:
            return ToolResult.failure("no earlier text found (.tex, .md, .txt, .pdf, .docx)")
        mine = await asyncio.to_thread(evidence.words_of, paper)
        rows, unreadable = [], []
        for other in files:
            try:
                theirs = await asyncio.to_thread(evidence.words_of, other)
            except (OSError, evidence.EvidenceError, ValueError) as exc:
                unreadable.append(f"{other.name} ({exc})")
                continue
            result = evidence.overlap(mine, theirs)
            if result["passages"]:
                rows.append((result["share"], other, result["passages"]))
        rows.sort(key=lambda row: -row[0])
        lines = [f"Overlap of {paper.name} ({len(mine)} words) with {len(files)} earlier text(s), 8-word sequences:"]
        if not rows:
            lines.append("- no shared passage")
        for share, other, passages in rows[:15]:
            lines.append(f"- {other.name}: {share:.1%} of the paper's words in shared passages")
            lines += [f"    {length} words: \"{text[:220]}\"" for _, length, text in passages[:3]]
        if unreadable:
            lines.append("Not read: " + "; ".join(unreadable[:10]))
        lines.append("Shares and passages are computed; whether reuse is allowed depends on the venue's policy on "
                     "self-plagiarism (cite and rephrase).")
        return _finish(context, "\n".join(lines))
