"""
Tools of the Legal domain agent (engine/domains/professional/legal/agent.py; the computations are in engine/domains/professional/legal).

  legal_deadline         the deadline calculator with the rule applied (also a keyword-only main-loop read)
  legal_source           the text of an act / article in force at a date: Normattiva (Italian law), EUR-Lex (EU law),
                         or the right one among local versions (Akoma Ntoso / NIR files); public reads, declared
  legal_contract_review  a contract (.docx / .pdf / .odt / .txt / signed .p7m) against the checklist of its type, unfair
                         terms of consumer contracts, the legal bounds of a lease
  legal_letter           a letter from a template with the provisions cited (diffida, messa in mora, recesso,
                         reclamo, GDPR access / erasure), written as a NEW .docx (or .txt) in the chat's outputs folder
  legal_employment       TFR year by year and notice periods from the collective agreement's table

Every result is computed by code, carries the notice "technical reading, not legal advice", and is what the agent may
cite (its reports are checked against these outputs: engine/domains/professional/legal/citations.py). The documents read (contracts) and
the letters written (personal data) mark the chat as confidential legal data; nothing of them is sent anywhere: the
online sources receive only the act's identifier. Owner only.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from engine.domains.framework import dependencies, online
from engine.core.i18n import msg
from engine.domains.professional.legal import NOTICE  # noqa: F401
from engine.domains.professional.legal import tools_schemas as defs
from engine.tools.framework.base import PATH_SCOPE_READ, ToolContext, ToolResult, resolve_target
from engine.domains.framework.domain_tool import DomainTool, finish, to_json  # noqa: F401
from engine.tools.files.files import is_sensitive_path
from engine.tools.media.subtitles import unique_output
from engine.domains.professional.legal.main_tools import (  # noqa: F401  (re-exported: every old name stays here)
    LegalDeadlineTool, _agent, _finish, _LegalTool)
from engine.core.service_views import SettingsView


def _mark_legal(context: ToolContext, source: str) -> None:
    from engine.security.privacy.sensitive import mark_sensitive

    mark_sensitive(context, "legal", source)


def _readable(raw: str, context: ToolContext) -> Path:
    path = resolve_target(str(raw or ""), context.code_root)
    if is_sensitive_path(path):
        raise ValueError(f"{path.name} is a protected file")
    if not path.is_file():
        raise FileNotFoundError(f"file not found: {path}")
    return path


# --------------------------------------------------------------------------- #
# Sources
# --------------------------------------------------------------------------- #

class LegalSourceTool(_LegalTool):
    name = "legal_source"
    path_scope = PATH_SCOPE_READ
    reads_external_files = True
    path_arguments = ("paths",)
    description = defs.SOURCE_DESCRIPTION
    input_schema = defs.SOURCE_SCHEMA
    operation_key = "source"
    operations = defs.SOURCE_OPERATIONS
    annotations = defs.SOURCE_ANNOTATIONS

    def permission_summary(self, arguments: dict) -> str:
        return msg("Read the law {path}", path=arguments.get("act") or arguments.get("number") or "")

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.professional.legal import sources

        source = str(arguments.get("source") or "")
        article = str(arguments.get("article") or "").strip()
        day = str(arguments.get("date") or "").strip()
        try:
            if source == "local":
                return await self._local(arguments, article, day, context)
            if source == "eurlex":
                act = sources.find_act(str(arguments.get("act") or ""))
                celex = act.celex if act and act.celex else sources.celex_number(
                    str(arguments.get("eu_kind") or ""), int(arguments.get("year") or 0),
                    int(arguments.get("number") or 0))
                url = sources.eurlex_url(celex, str(arguments.get("language") or "IT"), consolidated_on=day)
                service, eu = _service("eurlex"), True
                label = act.label if act else f"EU act CELEX {celex}"
            elif source == "normattiva":
                act = sources.find_act(str(arguments.get("act") or ""))
                urn = act.urn if act and act.urn else sources.nir_urn(
                    str(arguments.get("kind") or ""), str(arguments.get("act_date") or ""),
                    str(arguments.get("number") or ""))
                url = sources.normattiva_url(urn, article, day)
                service, eu = _service("normattiva"), False
                label = act.label if act else urn
            else:
                return ToolResult.failure("legal_source: source must be normattiva, eurlex or local")
        except (sources.SourceError, ValueError, TypeError) as exc:
            return ToolResult.failure(f"legal_source: {exc}")
        refusal = await online.ensure_online(context, service, f"text of {label}" + (f", article {article}" if article else ""))
        if refusal:
            return ToolResult.failure(refusal)
        try:
            text, isolated = await sources.fetch_act(url, article, eu=eu)
        except sources.SourceError as exc:
            return ToolResult.failure(f"legal_source: {exc}. Address tried: {url}")
        line = sources.citation_line(act, label, article if isolated else "", day, url)
        note = "" if isolated or not article else (f"\nArticle {article} was not isolated in the page: the beginning "
                                                   "of the page follows; do not cite the article from it.")
        return _finish(context, f"{line}{note}\n\n{text}")

    async def _local(self, arguments: dict, article: str, day: str, context: ToolContext) -> ToolResult:
        from engine.domains.professional.legal.sources import SourceError, version_at
        from engine.formats.legislation import LegislationError, render_view

        raw = arguments.get("paths") or []
        paths = [_readable(p, context) for p in (raw if isinstance(raw, list) else [raw])]
        if not paths:
            return ToolResult.failure("legal_source local: give the files of the act's versions (paths)")
        try:
            if day:
                path, document = await asyncio.to_thread(version_at, paths, day)
            else:
                from engine.formats.legislation import read_legislation
                path, document = paths[0], await asyncio.to_thread(read_legislation, paths[0])
        except (SourceError, LegislationError, OSError) as exc:
            return ToolResult.failure(f"legal_source local: {exc}")
        view = render_view(document, article=article)
        version = document.version_date or document.date or "unknown"
        head = (f"Source: local file {path.name} — {document.title or '(untitled act)'}"
                + (f" — art. {article}" if article else "")
                + f" — version of {version}" + (f", the one in force on {day}" if day else ""))
        return _finish(context, f"{head}\n\n{view}")


def _service(key: str):
    return next(s for s in _agent().online if s.key == key)


# --------------------------------------------------------------------------- #
# Contracts
# --------------------------------------------------------------------------- #

class LegalContractReviewTool(_LegalTool):
    name = "legal_contract_review"
    path_scope = PATH_SCOPE_READ
    reads_external_files = True
    path_arguments = ("path",)
    description = defs.CONTRACT_DESCRIPTION
    input_schema = defs.CONTRACT_SCHEMA
    annotations = defs.OFFLINE_COMPUTE

    def permission_summary(self, arguments: dict) -> str:
        return msg("Review the contract {path}", path=arguments.get("path", ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.knowledge.loaders.documents import load_document_full
        from engine.domains.professional.legal.contracts import render, review
        from engine.security.privacy.sensitive import identifiers_requested, mask_identifiers

        try:
            path = _readable(str(arguments.get("path") or ""), context)
            await context.status(msg("Reviewing the contract {name}", name=path.name))
            document = await asyncio.to_thread(load_document_full, path)
            text = "\n".join(section.text for section in document.sections)
            _mark_legal(context, path.name)
            result = review(text, str(arguments.get("contract_type") or ""))
        except (ValueError, OSError) as exc:
            return ToolResult.failure(f"legal_contract_review: {exc}")
        except Exception as exc:                          # a reader of an optional format (FormatUnavailable...)
            return ToolResult.failure(f"legal_contract_review: {path.name} not read: {exc}")
        masked = mask_identifiers(render(result), show=identifiers_requested(arguments))
        return _finish(context, f"Contract {path.name}\n{masked.text}")


# --------------------------------------------------------------------------- #
# Letters
# --------------------------------------------------------------------------- #

class LegalLetterTool(_LegalTool):
    name = "legal_letter"
    read_only = False
    description = defs.LETTER_DESCRIPTION
    input_schema = defs.LETTER_SCHEMA
    operation_key = "kind"
    operations = defs.LETTER_OPERATIONS
    annotations = defs.LETTER_ANNOTATIONS

    def permission_summary(self, arguments: dict) -> str:
        return msg("Draft the letter {kind}", kind=arguments.get("kind", ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.professional.legal.letters import draft

        fields = arguments.get("fields") or {}
        if not isinstance(fields, dict):
            return ToolResult.failure("legal_letter: fields must be an object")
        try:
            letter = draft(str(arguments.get("kind") or ""), fields, str(arguments.get("language") or "it"))
        except ValueError as exc:
            return ToolResult.failure(f"legal_letter: {exc}")
        _mark_legal(context, f"letter {letter.kind}")
        folder = context.workspace / "outputs"
        wanted = str(arguments.get("format") or "docx")
        notes = []
        if wanted == "docx":
            services: SettingsView = context.services
            problem = dependencies.require(_agent(), ["python_docx"], services.settings)
            if problem:
                notes.append(problem + "\nThe letter was written as .txt instead.")
                wanted = "txt"
        target = unique_output(folder, f"lettera_{letter.kind}", f".{wanted}")
        await asyncio.to_thread(_write_letter, target, letter.text)
        lines = [f"Letter '{letter.kind}' written to {target}"]
        if letter.missing:
            lines.append("Fields still to complete (placeholders in the text): " + ", ".join(letter.missing))
        lines += [f"Check: {check}" for check in letter.checks]
        lines += notes
        lines.append("Send it by PEC or registered mail with return receipt to prove the date of receipt.")
        lines.append("Text:\n" + letter.text)
        return _finish(context, "\n".join(lines), files=[target])


def _write_letter(target: Path, text: str) -> None:
    if target.suffix == ".docx":
        import docx

        document = docx.Document()
        for block in text.split("\n\n"):
            document.add_paragraph(block.strip("\n"))
        document.save(str(target))
    else:
        target.write_text(text, encoding="utf-8")


# --------------------------------------------------------------------------- #
# Employment
# --------------------------------------------------------------------------- #

class LegalEmploymentTool(_LegalTool):
    name = "legal_employment"
    description = defs.EMPLOYMENT_DESCRIPTION
    input_schema = defs.EMPLOYMENT_SCHEMA
    operation_key = "action"
    operations = defs.EMPLOYMENT_OPERATIONS
    annotations = defs.OFFLINE_COMPUTE

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.professional.legal import employment

        action = str(arguments.get("action") or "")
        try:
            if action == "tfr":
                years = arguments.get("years") or []
                result = employment.compute_tfr(list(years), float(arguments.get("opening_fund") or 0))
                return _finish(context, "TFR (gross)\n" + to_json(result.as_dict()))
            if action == "notice":
                days, months = int(arguments.get("days") or 0), int(arguments.get("months") or 0)
                row = None
                if arguments.get("table"):
                    row = employment.pick_notice(list(arguments["table"]), str(arguments.get("level") or ""),
                                                 float(arguments.get("seniority_years") or 0))
                    days, months = int(row.get("days") or 0), int(row.get("months") or 0)
                data = employment.compute_notice(arguments.get("received"), days=days, months=months,
                                                 monthly_pay=float(arguments.get("monthly_pay") or 0),
                                                 divisor=int(arguments.get("divisor") or employment.DEFAULT_DIVISOR))
                if row is not None:
                    data["table_row"] = row
                return _finish(context, "Notice period\n" + to_json(data))
        except (ValueError, TypeError) as exc:
            return ToolResult.failure(f"legal_employment {action}: {exc}")
        return ToolResult.failure("legal_employment: action must be tfr or notice")
