"""The AcademicLatexCheckTool tool."""

from __future__ import annotations

import asyncio

from engine.domains.science.academic import latex, venues
from engine.domains.framework import dependencies
from engine.coding.workspace.paths import resolve_code_path
from engine.tools.framework.base import PATH_SCOPE_READ, ToolContext, ToolResult, path_list
from engine.tools.framework.definition import ToolAnnotations
from engine.domains.framework.domain_tool import DomainTool
from engine.tools.files.files import is_sensitive_path

from engine.domains.science.academic.tools.common import (_agent, _bib_keys, _file, _finish, _program,
                                                          academic_settings, action_specs)
from engine.core.service_views import SettingsView


class AcademicLatexCheckTool(DomainTool):
    name = "academic_latex_check"
    group = "documents"
    read_only = True
    path_scope = PATH_SCOPE_READ
    path_arguments = ("path", "pdf")
    reads_external_files = True
    description = (
        "Checks the sources of a LaTeX paper and its last build, without compiling (academic_build compiles). action "
        "'check': \\cite keys missing from the .bib, entries never cited, \\ref without \\label, duplicate labels, "
        "missing figures and \\input files, TODO / FIXME left, and the .log next to the main .tex when present "
        "(errors, undefined references / citations with their line, overfull boxes; a log older than the sources is "
        "flagged); chktex warnings when asked and installed. action 'venue': the rules of one venue on the source "
        "(document class and options, required parts, abstract length, anonymity) and, when the PDF exists, on the "
        "PDF (pages against page_limit, paper size, embedded / Type 3 fonts, image dpi with poppler's pdfimages "
        "when installed); the call's own limits (page_limit, abstract_words, anonymous) come from the venue's call "
        "for papers. Returns the findings as text (ERROR / WARNING / INFO). Reads files only; no network."
    )
    input_schema = {"type": "object", "properties": {
        "action": {"type": "string", "enum": ["check", "venue"], "description": "Which check"},
        "path": {"type": "string", "description": "The main .tex file of the paper"},
        "pdf": {"type": "string", "description": "venue: the compiled PDF (the main .tex's name with .pdf when "
                                                "absent)"},
        "venue": {"type": "string", "enum": list(venues.VENUES), "description": "venue: the venue's template rules"},
        "page_limit": {"type": "integer", "minimum": 0, "default": 0,
                       "description": "venue: maximum pages from the call (0 = not checked)"},
        "count_references": {"type": "boolean", "default": True,
                             "description": "venue: whether the references count toward page_limit"},
        "abstract_words": {"type": "integer", "minimum": 0, "default": 0,
                           "description": "venue: maximum abstract words (0 = not checked)"},
        "anonymous": {"type": "boolean", "default": False,
                      "description": "venue: double-blind submission: look for author names, e-mails, "
                                     "acknowledgements, PDF author metadata"},
        "authors": {"type": "array", "items": {"type": "string"},
                    "description": "venue + anonymous: the authors' names to look for in the text"},
        "chktex": {"type": "boolean", "default": False, "description": "check: also run chktex (when installed)"}},
        "required": ["action", "path"]}
    operation_key = "action"
    operations = action_specs(input_schema, {
        "check": ("Citations, labels, figures, TODOs of the sources and the last .log",
                  ("path", "chktex"), ("path",)),
        "venue": ("A venue's rules on the source and on the compiled PDF",
                  ("path", "pdf", "venue", "page_limit", "count_references", "abstract_words", "anonymous",
                   "authors"), ("path", "venue"))})
    annotations = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        try:
            main = _file(arguments.get("path"), context, "main .tex")
            project = await asyncio.to_thread(latex.read_project, main)
        except (OSError, PermissionError) as exc:
            return ToolResult.failure(str(exc))
        if str(arguments.get("action") or "check") == "venue":
            return await self._venue(project, arguments, context)
        services: SettingsView = context.services
        settings = academic_settings(services.settings)
        keys, entries, bib_problems = _bib_keys(project)
        report = latex.source_report(project, keys)
        lines = [f"Sources: {len({f for f, _, _ in project.lines})} file(s), {len(project.lines)} lines; "
                 f"{report['citations']} distinct citation keys; bibliography entries: "
                 f"{entries if keys is not None else 'no .bib declared'}."]
        lines += [f"- {p}" for p in bib_problems]
        for title, items in (("\\cite keys missing from the .bib (NOT FOUND)", report["missing_keys"]),
                             ("\\ref without a \\label", report["undefined_refs"]),
                             ("labels defined twice", report["duplicate_labels"])):
            if items:
                lines.append(f"{title}:")
                lines += [f"- {key} at {', '.join(where[:4])}" for key, where in list(items.items())[:40]]
        for title, items in (("figures not found", report["figures_missing"]),
                             ("absolute figure paths", report["absolute_figures"]),
                             ("file names with spaces", report["spaces_in_names"]),
                             ("\\input files not found", report["missing_inputs"]),
                             ("TODO / FIXME left", report["todo"])):
            if items:
                lines.append(f"{title}:")
                lines += [f"- {item}" for item in items[:30]]
        if report["unused_entries"]:
            lines.append(f"bibliography entries never cited ({len(report['unused_entries'])}): "
                         + ", ".join(report["unused_entries"][:40]))
        log = main.with_suffix(".log")
        if log.is_file():
            stale = log.stat().st_mtime < max((f.stat().st_mtime for f in {f for f, _, _ in project.lines}), default=0)
            parsed = latex.parse_log(log.read_text(encoding="utf-8", errors="replace"), settings.overfull_min_pt)
            lines.append(f"Log {log.name}" + (" (OLDER than the sources: compile again)" if stale else "") + ":")
            for error in parsed["errors"][:10]:
                lines.append(f"- ERROR {error['file']}:{error['line'] or '?'}: {error['message']}")
            for item in parsed["undefined"][:30]:
                lines.append(f"- undefined {item['kind']} '{item['key']}' at {item['file']}:{item['line'] or '?'}")
            for box in parsed["overfull"][:20]:
                lines.append(f"- overfull {box['box']} {box['pt']:.1f} pt at {box['where']}")
            lines.append(f"- {len(parsed['overfull'])} overfull boxes >= {settings.overfull_min_pt} pt, "
                         f"{parsed['underfull']} underfull, {len(parsed['multiply_defined'])} labels multiply "
                         f"defined, missing files: {', '.join(parsed['missing_files']) or 'none'}"
                         + ("; LaTeX asks for another run" if parsed["rerun"] else ""))
        else:
            lines.append(f"No {log.name}: compile first (academic_build or compile_latex) to check boxes and "
                         "undefined references.")
        if arguments.get("chktex"):
            chktex = _program(context, "chktex")
            if not chktex:
                lines.append(dependencies.require(_agent(), ["chktex"], services.settings))
            else:
                from engine.tools.code.execution import run_process

                code, output = await run_process([chktex, "-q", "-v0", main.name], main.parent, 120)
                warnings = [line for line in output.splitlines() if line.strip()]
                lines.append(f"chktex: {len(warnings)} warnings" + ("\n" + "\n".join(warnings[:30]) if warnings else ""))
        return _finish(context, "\n".join(lines))

    async def _venue(self, project: latex.Project, arguments: dict, context: ToolContext) -> ToolResult:
        key = str(arguments.get("venue") or "")
        try:
            rules = venues.venue(key)
        except ValueError as exc:
            return ToolResult.failure(str(exc))
        raw_pdf = str(arguments.get("pdf") or "").strip()
        pdf = resolve_code_path(raw_pdf, context) if raw_pdf else project.main.with_suffix(".pdf")
        facts = None
        if pdf.is_file() and not is_sensitive_path(pdf):
            try:
                facts = await asyncio.to_thread(latex.pdf_facts, pdf, _program(context, "pdffonts"),
                                                _program(context, "pdfimages"))
            except Exception as exc:                     # pypdf raises many kinds of errors on damaged files
                return ToolResult.failure(f"{pdf.name}: not a readable PDF ({exc})")
        findings = venues.check(key, project, facts, page_limit=int(arguments.get("page_limit") or 0),
                                count_references=arguments.get("count_references") is not False,
                                abstract_words=int(arguments.get("abstract_words") or 0),
                                anonymous=bool(arguments.get("anonymous")),
                                author_names=path_list(arguments.get("authors")))
        lines = [f"{rules.label} checks on {project.main.name}"
                 + (f" and {pdf.name} ({facts['pages']} pages; measured with {', '.join(facts['tools'])})" if facts
                    else f" (no PDF at {pdf}: compile first for the page, font and figure checks)")]
        order = {"ERROR": 0, "WARNING": 1, "INFO": 2}
        lines += [f"- {severity}: {text}" for severity, text in sorted(findings, key=lambda f: order[f[0]])]
        if not any(severity != "INFO" for severity, _ in findings):
            lines.append("- no problem found by the checks")
        if facts and facts["images"] is None:
            services: SettingsView = context.services
            lines.append(dependencies.require(_agent(), ["pdfimages"], services.settings))
        lines += [f"Note: {note}" for note in rules.notes]
        return _finish(context, "\n".join(line for line in lines if line))
