"""The AcademicDoiTool tool."""

from __future__ import annotations


from engine.domains.science.academic import bibliography, scholarly
from engine.domains.framework import online
from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.domains.framework.domain_tool import DomainTool

from engine.domains.science.academic.tools.common import (
    _finish,
    _register_sources,
    _services,
    _session,
    academic_settings,
)
from engine.core.service_views import SettingsView


# --------------------------------------------------------------------------- #
# Main loop: one DOI / arXiv id
# --------------------------------------------------------------------------- #

class AcademicDoiTool(DomainTool):
    name = "academic_doi"
    group = "web"
    read_only = True
    description = (
        "Looks up one DOI or arXiv id online and returns its record (title, authors, year, venue, citation count), a "
        "BibTeX entry built from that record and, for a DOI, the retraction notice Crossref lists. Use it to check or "
        "cite one known work; for a literature search, snowballing or a whole .bib file the Academic agent has "
        "academic_search and academic_references. A DOI is read from Crossref (sent: the identifier, and "
        "academic.contact_email when set), an arXiv id from arXiv; an id they do not know is reported NOT FOUND, never completed by guessing. Writes "
        "nothing; the record's URL is registered as a citable source of the conversation."
    )
    input_schema = {"type": "object", "properties": {"id": {
        "type": "string", "description": "A DOI (10.xxxx/..., also inside a doi.org URL or a text) or an arXiv id "
                                         "(2301.01234, arXiv:2301.01234v2, hep-th/9901001)"}}, "required": ["id"]}
    annotations = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=True)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.integrations.science_databases.client import ScienceDbError

        identifier = str(arguments.get("id") or "").strip()
        match = bibliography.DOI_IN_TEXT.search(identifier)
        doi = bibliography.normal_doi(identifier) or (bibliography.normal_doi(match.group(1)) if match else "")
        services: SettingsView = context.services
        settings = academic_settings(services.settings)
        session = _session(context, self.name)
        try:
            if doi:
                refusal = await online.ensure_online(context, _services()["crossref"], f"DOI {doi}")
                if refusal:
                    return ToolResult.failure(refusal)
                item = await scholarly.crossref_doi(session, doi, settings.contact_email)
                if item is None:
                    return ToolResult(f"{doi}: NOT FOUND on Crossref (not a registered DOI, or registered with "
                                      "another agency such as DataCite).")
                record = scholarly.parse_crossref(item)
                notice = scholarly.crossref_retraction(item)
            elif scholarly.ARXIV_ID.match(identifier):
                refusal = await online.ensure_online(context, _services()["arxiv"], f"arXiv {identifier}")
                if refusal:
                    return ToolResult.failure(refusal)
                found = await scholarly.get_arxiv(session, identifier)
                if not found:
                    return ToolResult(f"arXiv:{identifier}: NOT FOUND.")
                record, notice = found[0], ""
            else:
                return ToolResult.failure("give a DOI (10.xxxx/...) or an arXiv id (2301.01234)")
        except (scholarly.ScholarlyError, ScienceDbError) as exc:
            return ToolResult.failure(str(exc))
        lines = [scholarly.format_record(record)]
        if notice:
            lines.append(f"RETRACTED: retraction notice {notice}")
        lines += ["", bibliography.write_bibtex([scholarly.to_bibtex_entry(record)])]
        return _finish(context, "\n".join(lines) + _register_sources(context, [record]))
