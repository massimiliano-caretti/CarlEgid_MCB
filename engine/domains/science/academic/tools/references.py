"""The AcademicReferencesTool tool."""

from __future__ import annotations


from engine.domains.science.academic import bibliography, scholarly
from engine.tools.framework.base import PATH_SCOPE_READ, ToolContext, ToolResult, path_list
from engine.tools.framework.definition import ToolAnnotations
from engine.domains.framework.domain_tool import DomainTool

from engine.domains.science.academic.tools.common import (
    _Declared,
    _file,
    _finish,
    _output,
    _register_sources,
    _session,
    academic_settings,
    action_specs,
)
from engine.core.service_views import SettingsView


MAX_VERIFY = 60                                   # entries verified online in one call


# --------------------------------------------------------------------------- #
# References
# --------------------------------------------------------------------------- #

class AcademicReferencesTool(DomainTool):
    name = "academic_references"
    group = "documents"
    path_scope = PATH_SCOPE_READ
    reads_external_files = True
    description = (
        "Works on a bibliography file (.bib BibTeX / BibLaTeX, .ris, CSL-JSON .json, EndNote .xml) and never edits "
        "it: results go to NEW files in the outputs folder. action 'clean': a normalised BibTeX copy, with the "
        "missing required fields, malformed DOIs and duplicates (same DOI / arXiv id / title + year) listed; nothing "
        "is invented; merge=true joins the duplicates and lists the old -> new cite keys. 'convert': the entries "
        "written as bibtex, ris or csljson. 'verify': each entry (up to 60 per call; keys selects them) looked up "
        "online on Crossref / OpenAlex / arXiv by DOI, arXiv id or title, and reported VERIFIED, MISMATCH, NOT FOUND "
        "or RETRACTED (sent: the DOI / arXiv id, or the title and first author). For one DOI use academic_doi; "
        "to search for new works academic_search."
    )
    input_schema = {"type": "object", "properties": {
        "action": {"type": "string", "enum": ["clean", "convert", "verify"], "description": "What to do"},
        "path": {"type": "string", "description": "The bibliography file (format detected from the suffix and "
                                                  "content)"},
        "to": {"type": "string", "enum": ["bibtex", "ris", "csljson"], "default": "bibtex",
               "description": "convert: the target format"},
        "merge": {"type": "boolean", "default": False, "description": "clean: merge the duplicates"},
        "keys": {"type": "array", "items": {"type": "string"},
                 "description": "verify: only these cite keys (every entry, up to 60, when absent)"}},
        "required": ["action", "path"]}
    operation_key = "action"
    operations = action_specs(input_schema, {
        "clean": ("Normalised BibTeX copy; missing fields, malformed DOIs, duplicates listed",
                  ("path", "merge"), ("path",)),
        "convert": ("The entries written in another format", ("path", "to"), ("path",)),
        "verify": ("Each entry checked online: VERIFIED / MISMATCH / NOT FOUND / RETRACTED", ("path", "keys"),
                   ("path",))})
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=True)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        try:
            path = _file(arguments.get("path"), context, "bibliography")
            text = path.read_text(encoding="utf-8", errors="replace")
            fmt = bibliography.detect_format(path.name, text)
            entries = bibliography.parse(text, fmt)
        except (OSError, PermissionError, bibliography.BibliographyError) as exc:
            return ToolResult.failure(str(exc))
        action = str(arguments.get("action") or "clean")
        if action == "clean":
            result = bibliography.clean(entries, merge=bool(arguments.get("merge")))
            out = _output(context, f"{path.stem}_clean", path.suffix if fmt == "bibtex" else ".bib",
                          bibliography.write_bibtex(result["entries"]))
            lines = [f"{len(entries)} entries read ({fmt}); cleaned copy: {out} ({len(result['entries'])} entries)."]
            if result["changes"]:
                lines += ["Normalised:"] + [f"- {c}" for c in result["changes"][:60]]
            if result["missing"]:
                lines += ["Missing required fields (nothing was invented):"] + [
                    f"- {key}: {', '.join(need)}" for key, need in list(result["missing"].items())[:60]]
            if result["problems"]:
                lines += ["Problems:"] + [f"- {p}" for p in result["problems"][:60]]
            if result["duplicates"]:
                lines += ["Duplicates (same DOI / arXiv id / title + year):"] + [
                    f"- {', '.join(group)}" for group in result["duplicates"]]
            if result["merged_keys"]:
                lines += ["Merged: update these \\cite keys:"] + [
                    f"- {old} -> {new}" for old, new in result["merged_keys"].items()]
            return _finish(context, "\n".join(lines), [out])
        if action == "convert":
            target = str(arguments.get("to") or "bibtex")
            suffix = {"bibtex": ".bib", "ris": ".ris", "csljson": ".json"}.get(target)
            if suffix is None:
                return ToolResult.failure("to: bibtex, ris or csljson")
            out = _output(context, f"{path.stem}_{target}", suffix, bibliography.write(entries, target))
            return _finish(context, f"{len(entries)} entries converted from {fmt} to {target}: {out}", [out])
        if action == "verify":
            return await self._verify(entries, arguments, context)
        return ToolResult.failure("action: clean, convert or verify")

    async def _verify(self, entries: list[dict], arguments: dict, context: ToolContext) -> ToolResult:
        from engine.integrations.science_databases.client import ScienceDbError

        wanted = set(path_list(arguments.get("keys")))
        chosen = [e for e in entries if not wanted or e["key"] in wanted]
        if not chosen:
            return ToolResult.failure("no entry with those keys")
        skipped = len(chosen) - MAX_VERIFY
        chosen = chosen[:MAX_VERIFY]
        services: SettingsView = context.services
        settings = academic_settings(services.settings)
        session = _session(context, self.name)
        declared = _Declared(context)
        results = []
        for entry in chosen:
            try:
                results.append(await scholarly.verify(session, scholarly.reference_of(entry), settings.contact_email,
                                                      lambda source: declared(source, "verify references")))
            except (scholarly.ScholarlyError, ScienceDbError) as exc:
                results.append({"key": entry["key"], "status": "NOT CHECKED", "detail": str(exc), "record": None})
        counts: dict[str, int] = {}
        for result in results:
            counts[result["status"]] = counts.get(result["status"], 0) + 1
        lines = ["Verification of the references (" + ", ".join(f"{n} {s}" for s, n in sorted(counts.items())) + "):"]
        lines += [scholarly.summary_line(r) for r in results]
        if skipped > 0:
            lines.append(f"{skipped} more entries not checked in this call (at most {MAX_VERIFY}): pass keys.")
        lines.append("NOT FOUND / MISMATCH entries must not be cited as they are: find the real source or remove "
                     "the claim.")
        return _finish(context, "\n".join(lines) + _register_sources(
            context, [r["record"] for r in results if r.get("record")]))
