"""The BioTaxonomyTool tool."""

from __future__ import annotations

import asyncio

from engine.domains.framework import dependencies, online
from engine.domains.science.biology import BiologyError, biology_settings, data_folder
from engine.domains.science.biology import tool_specs as specs
from engine.core.i18n import msg
from engine.tools.framework.base import ToolContext, ToolResult, truncate
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.science.biology.tools.common import _BioTool, _agent, _limit
from engine.core.service_views import SettingsView


# --------------------------------------------------------------------------- #
# Taxonomy (offline NCBI, online GBIF / COL / OBIS)
# --------------------------------------------------------------------------- #

class BioTaxonomyTool(_BioTool):
    name = "bio_taxonomy"
    group = "web"
    description = specs.TAXONOMY_DESCRIPTION
    input_schema = specs.TAXONOMY_SCHEMA
    operation_key = "source"
    operations = specs.TAXONOMY_SPECS
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=True)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.science.biology import agent as declaration
        from engine.domains.science.biology import taxonomy
        from engine.core.settings import ScienceDbSettings
        from engine.integrations.science_databases.client import ScienceDbError, Session

        source = str(arguments.get("source") or "ncbi")
        query = " ".join(str(arguments.get("query") or "").split())[:200]
        if not query:
            return ToolResult.failure("give a name (or a taxid for ncbi)")
        services: SettingsView = context.services
        settings = services.settings
        limit = int(arguments.get("limit") or 5)
        if source == "ncbi":
            folder = data_folder(settings, biology_settings(settings).taxonomy_dir, "taxdump")
            index = data_folder(settings, "", "taxonomy") / taxonomy.INDEX_NAME
            if not (folder / "names.dmp").is_file():
                return ToolResult.failure(dependencies.require(_agent(), ["taxdump"], settings) or
                                          f"names.dmp / nodes.dmp not found in {folder}")
            if not index.exists():
                await context.status(msg("Building the NCBI Taxonomy index (one time, a few minutes)..."))
            try:
                found = await asyncio.to_thread(taxonomy.lookup, folder, index, query, limit)
            except BiologyError as exc:
                return self.failure(exc)
            if not found:
                return ToolResult(f"NCBI Taxonomy (offline): nothing found for {query!r}.")
            lines = [f"NCBI Taxonomy (offline, {folder}):"]
            for item in found:
                lines.append(f"- {item['name']} (taxid {item['taxid']}, {item['rank']})"
                             + (f", common names: {', '.join(item['common_names'][:5])}" if item["common_names"] else "")
                             + f"; {item['children']} direct children; {item['url']}")
                lines.append(f"  lineage: {taxonomy.lineage_text(item)}")
            return ToolResult(truncate("\n".join(lines), _limit(context)))
        service = {"gbif": declaration.GBIF, "col": declaration.CATALOGUE_OF_LIFE, "obis": declaration.OBIS}.get(source)
        if service is None:
            return ToolResult.failure("source must be ncbi, gbif, col or obis")
        refusal = await online.ensure_online(context, service, f"{source}: {query}")
        if refusal:
            return ToolResult.failure(refusal)
        session = Session(context, self.name, getattr(settings, "science_db", None) or ScienceDbSettings())
        try:
            if source == "gbif":
                text, links = await taxonomy.gbif(session, query, int(arguments.get("occurrences") or 0),
                                                  str(arguments.get("country") or ""))
            elif source == "col":
                text, links = await taxonomy.catalogue_of_life(session, query, limit)
            else:
                text, links = await taxonomy.obis(session, query, limit)
        except (BiologyError, ScienceDbError) as exc:
            return self.failure(exc)
        registry = getattr(context.services, "sources", None)
        if registry is not None and links:
            turn = registry.for_conversation(context.conversation_id)
            numbers = {url: turn.register(url, title) for url, title in links if url}
            text += "\nCitation numbers: " + ", ".join(f"[{n}] {url}" for url, n in numbers.items())
        return ToolResult(truncate(text, _limit(context)))
