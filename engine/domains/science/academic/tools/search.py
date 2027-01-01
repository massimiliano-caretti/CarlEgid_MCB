"""The AcademicSearchTool tool."""

from __future__ import annotations


from engine.domains.science.academic import bibliography, scholarly
from engine.tools.framework.base import ToolContext, ToolResult, path_list
from engine.tools.framework.definition import ToolAnnotations
from engine.domains.framework.domain_tool import DomainTool

from engine.domains.science.academic.tools.common import (
    _Declared,
    _finish,
    _register_sources,
    _session,
    academic_settings,
    action_specs,
)
from engine.core.service_views import SettingsView

S2_KEY_FILE, S2_KEY_ENV = "semantic_scholar_key", "CARLEGID_S2_KEY"


def _s2_key(context: ToolContext) -> str:
    from engine.integrations.channels.base import SecretStore

    services: SettingsView = context.services
    return SecretStore(services.settings.paths.data_dir / "secrets", S2_KEY_FILE, S2_KEY_ENV).token()


# --------------------------------------------------------------------------- #
# Literature search
# --------------------------------------------------------------------------- #

class AcademicSearchTool(DomainTool):
    name = "academic_search"
    group = "web"
    read_only = True
    description = (
        "Searches the scholarly literature online through public APIs and returns records with title, authors, year, "
        "venue, DOI / URL and citation count (retractions flagged when OpenAlex or Crossref mark them). action "
        "'search': query on the chosen sources (academic.sources when absent), results merged and deduplicated by "
        "DOI / arXiv id / title. 'work': one record from OpenAlex. 'references' / 'cited_by': the works a paper "
        "cites / the works citing it, from OpenAlex, most cited first (snowballing). year_from / year_to and sort "
        "are applied to the records returned. bibtex=true appends BibTeX built from the records' metadata. Sent: "
        "the query or identifier (and academic.contact_email to Crossref / OpenAlex when set); a Semantic Scholar "
        "key is used when configured. Records are registered as citable sources: cite their URLs. For one known DOI "
        "use academic_doi; to check a .bib, academic_references 'verify'."
    )
    input_schema = {"type": "object", "properties": {
        "action": {"type": "string", "enum": ["search", "work", "references", "cited_by"], "default": "search",
                   "description": "What to look up"},
        "query": {"type": "string", "description": "search: the search words (up to 300 characters)"},
        "id": {"type": "string", "description": "work / references / cited_by: a DOI, arXiv id, PMID or OpenAlex "
                                                "W-id"},
        "sources": {"type": "array", "items": {"type": "string"},
                    "description": "search: the services to query, of " + ", ".join(scholarly.SOURCES)
                                   + " (unknown names are skipped; academic.sources when absent, openalex when "
                                     "none is left)"},
        "limit": {"type": "integer", "description": "Results per source (search) or works (references / cited_by), "
                                                   "clamped to 1-50; academic.max_results when absent"},
        "year_from": {"type": "integer", "description": "Keep only works published in or after this year"},
        "year_to": {"type": "integer", "description": "Keep only works published in or before this year"},
        "sort": {"type": "string", "default": "relevance",
                 "description": "Order of the records: relevance (the services' order), citations or year (newest "
                                "first); any other value keeps the services' order"},
        "bibtex": {"type": "boolean", "default": False, "description": "Append the BibTeX of the records"}},
        "required": ["action"]}
    operation_key = "action"
    operations = action_specs(input_schema, {
        "search": ("Literature search on one or more services, deduplicated",
                   ("query", "sources", "limit", "year_from", "year_to", "sort", "bibtex"), ("query",)),
        "work": ("One work's record (OpenAlex)", ("id", "bibtex"), ()),
        "references": ("The works a paper cites (OpenAlex)", ("id", "limit", "year_from", "year_to", "sort",
                                                              "bibtex"), ()),
        "cited_by": ("The works citing a paper (OpenAlex)", ("id", "limit", "year_from", "year_to", "sort",
                                                             "bibtex"), ())})
    annotations = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=True)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.integrations.science_databases.client import ScienceDbError

        services: SettingsView = context.services
        settings = academic_settings(services.settings)
        action = str(arguments.get("action") or "search")
        limit = max(1, min(int(arguments.get("limit") or settings.max_results), 50))
        declared = _Declared(context)
        session = _session(context, self.name)
        errors: list[str] = []
        records: list[dict] = []
        head = ""
        try:
            if action == "search":
                query = " ".join(str(arguments.get("query") or "").split())[:300]
                if not query:
                    return ToolResult.failure("give a query")
                sources = [s for s in path_list(arguments.get("sources")) or list(settings.sources)
                           if s in scholarly.SOURCES] or ["openalex"]
                key = _s2_key(context) if "semantic_scholar" in sources else ""
                for source in sources:
                    refusal = await declared(source, f"search: {query}")
                    if refusal:
                        errors.append(f"{source}: {refusal}")
                        continue
                    try:
                        records += await scholarly.search(session, source, query, limit, settings.contact_email, key)
                    except (scholarly.ScholarlyError, ScienceDbError) as exc:
                        errors.append(f"{source}: {exc}")
                records = scholarly.merge(records)
                head = f"Search {query!r} on {', '.join(sources)}: {len(records)} distinct works"
            elif action in ("work", "references", "cited_by"):
                identifier = str(arguments.get("id") or arguments.get("query") or "").strip()
                if not identifier:
                    return ToolResult.failure("give the id (DOI, arXiv id, PMID or OpenAlex W-id)")
                refusal = await declared("openalex", f"{action}: {identifier}")
                if refusal:
                    return ToolResult.failure(refusal)
                if action == "work":
                    records = [scholarly.parse_openalex(await scholarly.work(session, identifier,
                                                                            settings.contact_email))]
                    head = f"Work {identifier}"
                else:
                    seed, records = await scholarly.snowball(session, identifier, action, limit,
                                                             settings.contact_email)
                    head = (f"{'References of' if action == 'references' else 'Works citing'} "
                            f"{seed['title']!r} ({seed['year']}): {len(records)} shown, most cited first (OpenAlex)")
            else:
                return ToolResult.failure("action: search, work, references or cited_by")
        except (scholarly.ScholarlyError, ScienceDbError) as exc:
            return ToolResult.failure(str(exc))
        year_from, year_to = arguments.get("year_from"), arguments.get("year_to")
        if year_from or year_to:
            def inside(record: dict) -> bool:
                year = int(record["year"]) if str(record["year"]).isdigit() else None
                return year is not None and (not year_from or year >= int(year_from)) and \
                    (not year_to or year <= int(year_to))
            records = [r for r in records if inside(r)]
        sort = str(arguments.get("sort") or "relevance")
        if sort == "citations":
            records.sort(key=lambda r: -(r["citations"] or 0))
        elif sort == "year":
            records.sort(key=lambda r: str(r["year"]), reverse=True)
        lines = [head] + [scholarly.format_record(r, n) for n, r in enumerate(records, 1)]
        if not records:
            lines.append("No works found.")
        if errors:
            lines.append("Not answered: " + "; ".join(errors))
        if arguments.get("bibtex") and records:
            entries = [scholarly.to_bibtex_entry(r) for r in records]
            lines += ["", "BibTeX of these records (from the services' own metadata):",
                      bibliography.write_bibtex(entries)]
        text = "\n".join(lines) + _register_sources(context, records)
        return _finish(context, text)
