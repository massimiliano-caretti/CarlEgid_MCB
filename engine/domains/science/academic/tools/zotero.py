"""The AcademicZoteroTool tool."""

from __future__ import annotations

import asyncio

from engine.domains.science.academic import bibliography, zotero
from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.domains.framework.domain_tool import DomainTool

from engine.domains.science.academic.tools.common import _finish, _output, _session, academic_settings, action_specs
from engine.core.service_views import SettingsView


# --------------------------------------------------------------------------- #
# Zotero
# --------------------------------------------------------------------------- #

class AcademicZoteroTool(DomainTool):
    name = "academic_zotero"
    group = "documents"
    description = (
        "Reads the user's Zotero library on this computer (never the zotero.org cloud; the library is not changed). "
        "Sources: Zotero's local HTTP API on the loopback interface (Zotero running, with 'allow other applications "
        "to communicate' on), else, with source auto or sqlite, zotero.sqlite opened read-only (Zotero closed; "
        "academic.zotero_data_dir or ~/Zotero). action 'collections': the collections with their keys. 'export': "
        "the items of the library or of one collection as bibtex, biblatex, csljson or ris (the API exports up to "
        "100 top-level items; the database export writes BibTeX for biblatex). 'better_bibtex': the Better BibTeX "
        "plugin's export of a collection path, with the user's citation keys (needs the plugin and Zotero running). "
        "Exports are saved as NEW files in the outputs folder. For a .bib file on disk use academic_references."
    )
    input_schema = {"type": "object", "properties": {
        "action": {"type": "string", "enum": ["collections", "export", "better_bibtex"], "description": "What to do"},
        "collection": {"type": "string", "description": "export: a collection key (local API) or key / name "
                                                       "(database), the whole library when absent; better_bibtex: "
                                                       "the collection path, e.g. 'My Library/Thesis'"},
        "format": {"type": "string", "default": "bibtex",
                   "description": "export / better_bibtex format: " + ", ".join(zotero.EXPORT_FORMATS)
                                  + " (better_bibtex: another value becomes biblatex; the database export writes "
                                    "BibTeX for any value but csljson / ris; source api refuses an unknown one)"},
        "source": {"type": "string", "default": "auto",
                   "description": "collections / export: auto = local API, else the database; api = local API "
                                  "only; sqlite (or any other value) = the database only"},
        "limit": {"type": "integer", "default": 100, "description": "export: maximum items, clamped to 1-2000 "
                                                                  "(the local API returns at most 100)"}},
        "required": ["action"]}
    operation_key = "action"
    operations = action_specs(input_schema, {
        "collections": ("The library's collections with their keys", ("source",), ()),
        "export": ("Items exported as a bibliography file", ("collection", "format", "source", "limit"), ()),
        "better_bibtex": ("Better BibTeX export of a collection, with its citation keys", ("collection", "format"),
                          ())})
    # open world: Zotero's local API is a program outside CarlEgid (loopback only, nothing leaves the computer)
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=True)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        services: SettingsView = context.services
        settings = academic_settings(services.settings)
        action = str(arguments.get("action") or "collections")
        source = str(arguments.get("source") or "auto")
        collection = str(arguments.get("collection") or "").strip()
        fmt = str(arguments.get("format") or "bibtex")
        limit = max(1, min(int(arguments.get("limit") or 100), 2000))
        session = _session(context, self.name)
        database = zotero.default_database(settings.zotero_data_dir)
        try:
            if action == "better_bibtex":
                text = await zotero.better_bibtex(session, settings.zotero_url, collection or "",
                                                  fmt if fmt in ("bibtex", "biblatex", "csljson") else "biblatex")
                out = _output(context, f"zotero_bbt_{collection or 'library'}",
                              ".json" if fmt == "csljson" else ".bib", text)
                return _finish(context, f"Better BibTeX export of {collection!r}: {out}\n{text[:1500]}", [out])
            api_error = ""
            if source in ("auto", "api"):
                try:
                    if action == "collections":
                        rows = await zotero.collections(session, settings.zotero_url)
                        return _finish(context, "Zotero collections (local API):\n" + "\n".join(
                            f"- {r['name']} (key {r['key']}, {r['items']} items)" for r in rows))
                    text = await zotero.export(session, settings.zotero_url, fmt, collection, min(limit, 100))
                    suffix = {"csljson": ".json", "ris": ".ris"}.get(fmt, ".bib")
                    out = _output(context, f"zotero_{collection or 'library'}", suffix, text)
                    return _finish(context, f"Zotero export ({fmt}, local API, up to {min(limit, 100)} top-level "
                                            f"items): {out}", [out])
                except zotero.ZoteroError as exc:
                    if source == "api":
                        raise
                    api_error = str(exc)
            if action == "collections":
                rows = await asyncio.to_thread(zotero.collection_names, database)
                return _finish(context, f"Zotero collections (read-only from {database}):\n" + "\n".join(
                    f"- {r['name']} (key {r['key']})" for r in rows))
            entries = await asyncio.to_thread(zotero.read_database, database, collection, limit)
            target = "csljson" if fmt == "csljson" else "ris" if fmt == "ris" else "bibtex"
            out = _output(context, f"zotero_{collection or 'library'}",
                          {"csljson": ".json", "ris": ".ris"}.get(target, ".bib"), bibliography.write(entries, target))
            note = f" (the local API did not answer: {api_error})" if api_error else ""
            return _finish(context, f"{len(entries)} items read from {database} (read-only){note}: {out}", [out])
        except zotero.ZoteroError as exc:
            return ToolResult.failure(str(exc))
