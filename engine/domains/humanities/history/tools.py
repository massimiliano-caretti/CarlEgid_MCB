"""
Tools of the History domain agent (engine/domains/humanities/history/agent.py). Each one computes its result with
engine/domains/humanities/history (never made up by the model), writes NEW files only into the chat's outputs folder (never overwriting,
never touching the user's files) and, when a library / program / data set is missing, returns the "not installed:
ask the user" text with the command for this operating system (engine/domains/framework/dependencies.py).

  history_calendar   Julian / Gregorian / JDN (+ other calendars with convertdate)    read-only, also in the main loop
  history_value      lire <-> euro, ISTAT revaluation, price-index ratio                read-only, also in the main loop
  history_timeline   timeline from events / TimelineJS JSON / CSV -> PNG, HTML, JSON, CSV
  history_map        historical borders (historical-basemaps) at a year / at a place + map preview      read-only
  genealogy          GEDCOM / Gramps read, validate, family-tree chart, GEDCOM write
  history_document_text  OCR (Tesseract) / HTR (Kraken) of old documents, ALTO / PAGE XML text          read-only
  history_sources    Wikipedia, Wikidata, Internet Archive, Europeana (declared online services)       read-only
  history_offline_wiki   offline Wikipedia (Kiwix ZIM) when configured                                   read-only
"""

from __future__ import annotations

import asyncio
import json
import re  # noqa: F401
from pathlib import Path

from engine.domains.framework import dependencies, online
from engine.core.i18n import msg
from engine.storage.output_names import clean_stem, free_file
from engine.tools.framework.base import PATH_SCOPE_READ, ToolContext, ToolResult, resolve_target, truncate
from engine.domains.framework.domain_tool import DomainTool
from engine.domains.humanities.history.tool_schemas import (  # noqa: F401
    CALENDAR_SCHEMA, DOCUMENT_TEXT_SCHEMA, GENEALOGY_OPERATIONS, GENEALOGY_SCHEMA, MAP_OPERATIONS, MAP_SCHEMA,
    OFFLINE_READ, OFFLINE_WIKI_SCHEMA, OFFLINE_WRITE, SOURCES_SCHEMA, TIMELINE_SCHEMA, VALUE_SCHEMA)
from engine.tools.framework.definition import ToolAnnotations
from engine.domains.humanities.history.main_tools import (  # noqa: F401  (re-exported: every old name stays here)
    HistoryCalendarTool, HistoryValueTool, _agent, _limit, data_folder, history_settings)
from engine.core.service_views import SettingsView


def _stem(text: str, default: str) -> str:
    return clean_stem(text or "", default, limit=60, dots=False)


def _free(folder: Path, stem: str, suffix: str) -> Path:
    """A new file name in the outputs folder (never an existing one)."""
    return free_file(folder, stem, suffix)


def _write_new(path: Path, data: bytes | str) -> None:
    mode = "xb" if isinstance(data, bytes) else "x"
    with path.open(mode, **({} if isinstance(data, bytes) else {"encoding": "utf-8"})) as handle:
        handle.write(data)


class _PathTool(DomainTool):
    """Reads a user file named in `path` (permission rules as inspect_file)."""
    path_scope = PATH_SCOPE_READ
    reads_external_files = True             # its result holds the file's text: fenced when the file came from outside
    paths_from_process_cwd = True

    def _path(self, arguments: dict, context: ToolContext) -> Path | None:
        raw = str(arguments.get("path") or "").strip()
        return resolve_target(raw, self.path_base(context)) if raw else None


# --------------------------------------------------------------------------- #
# Timelines
# --------------------------------------------------------------------------- #

class HistoryTimelineTool(_PathTool):
    name = "history_timeline"
    group = "documents"
    read_only = False
    description = ("Builds a timeline from events or from a TimelineJS JSON / CSV file in path, and writes NEW files "
                   "in the outputs folder (never overwrites): png, html, json (TimelineJS), csv. Dates as '1492-10-12', "
                   "'44 BC', '10000 BP', '66 Ma', 'c. 1450'; group = a lane, e.g. a country to compare. Give a source "
                   "for every event: events without one are marked unverified.")
    input_schema = TIMELINE_SCHEMA
    annotations = OFFLINE_WRITE

    def target_paths(self, arguments: dict, context: ToolContext) -> list[Path]:
        return super().target_paths(arguments, context) if arguments.get("path") else []

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.humanities.history import timeline as tl

        try:
            path = self._path(arguments, context)
            if path is not None:
                data = await asyncio.to_thread(tl.read_file, path)
                if arguments.get("title"):
                    data.title = str(arguments["title"])
            else:
                data = tl.from_spec({"title": arguments.get("title") or "", "events": arguments.get("events") or []})
        except (tl.TimelineError, OSError) as exc:
            return ToolResult.failure(f"timeline not built: {exc}")
        if not data.events:
            return ToolResult.failure("no event with a readable date:\n" + "\n".join(data.errors[:20]))
        formats = arguments.get("formats") or ["png", "html", "json"]
        outputs = context.workspace / "outputs"
        stem = _stem(data.title, "timeline")
        await context.status(msg("Drawing the timeline {name}", name=stem))
        files: list[Path] = []
        errors = []
        for fmt in dict.fromkeys(str(f).lower() for f in formats):
            try:
                if fmt == "png":
                    target = _free(outputs, stem, ".png")
                    await asyncio.to_thread(self._png, data, target)
                elif fmt == "html":
                    target = _free(outputs, stem, ".html")
                    _write_new(target, tl.render_html(data))
                elif fmt == "json":
                    target = _free(outputs, f"{stem}_timelinejs", ".json")
                    _write_new(target, json.dumps(tl.to_timelinejs(data), ensure_ascii=False, indent=1))
                elif fmt == "csv":
                    target = _free(outputs, f"{stem}_timelinejs", ".csv")
                    _write_new(target, tl.to_csv(data))
                else:
                    errors.append(f"unknown format {fmt}")
                    continue
                files.append(target)
            except (tl.TimelineError, OSError) as exc:
                errors.append(f"{fmt}: {exc}")
        lines = [tl.summary(data), "Created:"] + [f"- {f}" for f in files] + [f"Not written: {e}" for e in errors]
        return ToolResult(truncate("\n".join(lines), _limit(context)), ok=bool(files), files=files)

    @staticmethod
    def _png(data, target: Path) -> None:
        from engine.domains.humanities.history import timeline as tl
        from engine.security.guards.user_files import render_preview

        render_preview(target, lambda out: tl.render_png(data, out))


# --------------------------------------------------------------------------- #
# Historical maps
# --------------------------------------------------------------------------- #

class HistoryMapTool(DomainTool):
    name = "history_map"
    group = "science"
    read_only = True
    description = ("Historical borders from the historical-basemaps data set kept on this computer (history.basemaps_dir; "
                   "the tool says how to get it when missing): action snapshots (years available), polities (states "
                   "/ empires of a year, optional bbox or names), at (which polity held lat / lon in a year), map (a "
                   "PNG preview in the outputs folder). year: negative = BC; the nearest snapshot is used and named. "
                   "Borders are approximate: check a scholarly source.")
    input_schema = MAP_SCHEMA
    operations = MAP_OPERATIONS
    operation_key = "action"
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.humanities.history import basemaps
        from engine.formats.geodata.model import GeoError

        services: SettingsView = context.services
        settings = services.settings
        folder = data_folder(settings, history_settings(settings).basemaps_dir, "historical-basemaps")
        action = str(arguments.get("action") or "")
        available = basemaps.snapshots(folder)
        if not available:
            problem = dependencies.require(_agent(), ["basemaps"], settings)
            return ToolResult.failure(basemaps.DOWNLOAD_HINT.format(folder=folder) + ("\n" + problem if problem else ""))
        if action == "snapshots":
            return ToolResult(f"{len(available)} snapshots in {folder}: " + ", ".join(s.label for s in available))
        if arguments.get("year") is None:
            return ToolResult.failure("give the year (negative = BC)")
        snapshot = basemaps.choose(folder, int(arguments["year"]))
        try:
            data = await asyncio.to_thread(basemaps.load, snapshot)
        except (GeoError, OSError) as exc:
            return ToolResult.failure(f"snapshot {snapshot.path.name} not read: {exc}")
        head = (f"Snapshot used: {snapshot.label} ({snapshot.path.name}) for the year {arguments['year']}. "
                "Borders as drawn by historical-basemaps (GPL-3.0): check BORDERPRECISION and a scholarly source.")
        if action == "at":
            try:
                lat, lon = float(arguments["lat"]), float(arguments["lon"])
            except (KeyError, TypeError, ValueError):
                return ToolResult.failure("give lat and lon")
            found = basemaps.at_place(data, lon, lat)
            body = "\n".join(f"- {basemaps.describe_feature(f)}" for f in found) or \
                "- no polity of the data set covers this place in that snapshot"
            return ToolResult(f"{head}\nAt lat {lat}, lon {lon}:\n{body}")
        box = arguments.get("bbox")
        box = tuple(float(v) for v in box) if isinstance(box, list) and len(box) == 4 else None
        features = basemaps.polities(data, box, arguments.get("names") or None)
        if action == "polities":
            listed = sorted({basemaps.describe_feature(f) for f in features})
            return ToolResult(truncate(f"{head}\n{len(listed)} polities:\n" + "\n".join(f"- {x}" for x in listed),
                                       _limit(context)))
        if action != "map":
            return ToolResult.failure("action must be snapshots, polities, at or map")
        if not features:
            return ToolResult.failure(f"{head}\nNothing to draw (no polity matches).")
        from engine.formats.geodata.render import map_preview
        from engine.security.guards.user_files import render_preview

        title = f"{snapshot.label}" + (f" - {', '.join(arguments.get('names') or [])}" if arguments.get("names") else "")
        geo = basemaps.map_data(features, title)
        target = _free(context.workspace / "outputs", _stem(f"historical_map_{snapshot.label}", "historical_map"),
                       ".png")
        width = int(getattr(getattr(settings, "geo", None), "preview_px", 1000) or 1000)
        try:
            target = await asyncio.to_thread(render_preview, target, lambda out: map_preview(geo, out, width, title))
        except (OSError, ValueError, MemoryError) as exc:
            return ToolResult.failure(f"{head}\nMap not drawn: {exc}")
        files, layer = [target], await asyncio.to_thread(_polities_geojson, features, title, target)
        files += [layer] if isinstance(layer, Path) else []
        layer_line = (f"GeoJSON of the polities (QGIS, geo_web_map; KML / Shapefile with convert_geo_file): {layer}"
                      if isinstance(layer, Path) else f"(No GeoJSON: {layer})")
        names = sorted({basemaps.describe_feature(f) for f in features})
        return ToolResult(truncate(f"{head}\nMap: {target}\n{layer_line}\n{len(names)} polities drawn:\n"
                                   + "\n".join(f"- {n}" for n in names[:60]), _limit(context)), files=files)


def _polities_geojson(features, title: str, picture: Path) -> Path | str:
    """The drawn polities as a NEW GeoJSON next to the map picture (its path), or why it was not written."""
    from engine.formats.geodata.files import free_stem, write_geo
    from engine.formats.geodata.model import GeoData, GeoError

    folder = picture.parent
    stem = free_stem(folder, picture.stem, (".geojson",))
    try:
        written, _ = write_geo(GeoData(source_format="GeoJSON", name=title, features=list(features)), "geojson",
                               folder / stem)
    except (GeoError, OSError) as exc:
        return str(exc)
    return written[0]


# --------------------------------------------------------------------------- #
# Genealogy
# --------------------------------------------------------------------------- #

class GenealogyTool(_PathTool):
    name = "genealogy"
    group = "documents"
    read_only = False
    description = ("Family trees, offline: action read (summary of a GEDCOM .ged or Gramps .gramps file), validate "
                   "(structural errors + implausible dates), chart (a PNG ancestors / descendants chart of a person), "
                   "write (a NEW GEDCOM 5.5.1 file from tree, validated). Files go to the outputs folder; the source "
                   "file is not changed. Never add people or dates that are not in the sources. Arguments per action: "
                   "find_tools 'genealogy <action>'.")
    input_schema = GENEALOGY_SCHEMA
    operations = GENEALOGY_OPERATIONS
    operation_key = "action"
    annotations = OFFLINE_WRITE

    def target_paths(self, arguments: dict, context: ToolContext) -> list[Path]:
        return super().target_paths(arguments, context) if arguments.get("path") else []

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.humanities.history import family_chart, gedcom

        action = str(arguments.get("action") or "")
        outputs = context.workspace / "outputs"
        if action == "write":
            try:
                text = gedcom.write_gedcom(arguments.get("tree") or {})
                tree = gedcom.read_gedcom(text.encode("utf-8"))
            except gedcom.GedcomError as exc:
                return ToolResult.failure(f"GEDCOM not written: {exc}")
            errors, warnings = gedcom.validate(tree)
            target = _free(outputs, _stem(arguments.get("filename"), "family_tree"), ".ged")
            _write_new(target, text)
            lines = [f"Written: {target}", gedcom.summary(tree)]
            lines += [f"ERROR: {e}" for e in errors] + [f"Check: {w}" for w in warnings[:30]]
            return ToolResult(truncate("\n".join(lines), _limit(context)), files=[target])
        path = self._path(arguments, context)
        if path is None:
            return ToolResult.failure("give the path of a .ged or .gramps file")
        try:
            tree = await asyncio.to_thread(gedcom.read_file, path)
        except (gedcom.GedcomError, OSError) as exc:
            return ToolResult.failure(f"{path.name} not read: {exc}")
        if action == "read":
            return ToolResult(truncate(gedcom.summary(tree, 60), _limit(context)))
        if action == "validate":
            errors, warnings = gedcom.validate(tree)
            lines = [gedcom.summary(tree, 0), f"{len(errors)} errors, {len(warnings)} warnings (computed checks)."]
            lines += [f"ERROR: {e}" for e in errors[:60]] + [f"Check: {w}" for w in warnings[:60]]
            return ToolResult(truncate("\n".join(lines), _limit(context)))
        if action != "chart":
            return ToolResult.failure("action must be read, validate, chart or write")
        person = tree.find(str(arguments.get("person") or ""))
        if person is None:
            return ToolResult.failure("person not found: give the id (e.g. I1) or a part of the name")
        kind = str(arguments.get("chart") or "ancestors")
        generations = int(arguments.get("generations") or (4 if kind == "ancestors" else 3))
        target = _free(outputs, _stem(f"{kind}_{person.display}", "family_tree"), ".png")
        draw = family_chart.ancestors_chart if kind == "ancestors" else family_chart.descendants_chart
        from engine.security.guards.user_files import render_preview

        try:
            target = await asyncio.to_thread(render_preview, target, lambda out: draw(tree, person.id, out, generations))
        except (OSError, ValueError, MemoryError) as exc:
            return ToolResult.failure(f"chart not drawn: {exc}")
        return ToolResult(f"{kind.capitalize()} chart of {person.display} ({person.id}), {generations} generations: "
                          f"{target}", files=[target])


# --------------------------------------------------------------------------- #
# Old documents
# --------------------------------------------------------------------------- #

class HistoryDocumentTextTool(_PathTool):
    name = "history_document_text"
    group = "files"
    read_only = True
    description = ("Text of an old document in path: ALTO / PAGE XML (digital libraries' OCR) read directly; an image "
                   "or scanned PDF read by Tesseract (printed text; language packs as installed) or Kraken "
                   "(handwriting, needs the recognition model the user chose in history.kraken_model), when "
                   "installed (availability: see doctor). Runs offline. The transcription is machine output: say it "
                   "must be checked against the original.")
    input_schema = DOCUMENT_TEXT_SCHEMA
    annotations = OFFLINE_READ

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        import tempfile

        from engine.domains.humanities.history import documents

        path = self._path(arguments, context)
        if path is None or not path.is_file():
            return ToolResult.failure("give the path of an existing file")
        if path.suffix.lower() == ".xml":
            try:
                kind, text = documents.ocr_xml_text(path.read_bytes()[:64 * 1024 * 1024])
            except (documents.DocumentError, OSError) as exc:
                return ToolResult.failure(str(exc))
            return ToolResult(truncate(f"{kind} XML text of {path.name}:\n{text}", _limit(context)))
        services: SettingsView = context.services
        settings = services.settings
        engine = str(arguments.get("engine") or "auto")
        model = Path(str(history_settings(settings).kraken_model or "")).expanduser()
        if engine == "auto":
            usable = (not dependencies.require(_agent(), ["kraken"], settings) and model.is_file())
            engine = "kraken" if usable else "tesseract"
        if engine == "kraken":
            problem = dependencies.require(_agent(), ["kraken"], settings)
            if problem:
                return ToolResult.failure(problem)
            if not model.is_file():
                return ToolResult.failure("Kraken needs a recognition model: the user chooses one (e.g. from the "
                                          "HTR-United / Zenodo catalogue, `kraken list`) and sets history.kraken_model "
                                          "to the .mlmodel file. Never download a model without the user's OK.")
        else:
            problem = dependencies.require(_agent(), ["tesseract"], settings)
            if problem:
                return ToolResult.failure(problem)
        from engine.core.platform.program_paths import which

        program = str(which("kraken" if engine == "kraken" else "tesseract"))
        pages = [int(p) for p in arguments.get("pages") or [] if str(p).isdigit()][:20]
        notes = []
        with tempfile.TemporaryDirectory(prefix="carlegid-history-ocr-") as folder:
            try:
                images = await documents.page_images(path, pages, Path(folder))
            except documents.DocumentError as exc:
                return ToolResult.failure(str(exc))
            languages: list[str] = []
            if engine == "tesseract":
                installed = await documents.installed_languages(program)
                wanted = [str(code) for code in arguments.get("languages") or []]
                missing = [code for code in wanted if installed and code not in installed]
                languages = [code for code in wanted if code in installed] or \
                    [c for c in ("ita", "eng", "lat") if c in installed][:3]
                if missing:
                    notes.append("Tesseract language packs NOT installed: " + ", ".join(
                        f"{code} ({documents.LANGUAGE_PACKAGES.get(code, code)})" for code in missing)
                        + " - ask the user to install them (Linux: `sudo apt install "
                        + " ".join(f"tesseract-ocr-{code.replace('_', '-')}" for code in missing)
                        + "`; Windows / macOS: the tessdata files from https://github.com/tesseract-ocr/tessdata_best).")
            texts = []
            for page, image in images:
                await context.status(msg("Reading page {page} with {engine}", page=page, engine=engine))
                try:
                    if engine == "kraken":
                        text = await documents.kraken_read(program, image, model)
                    else:
                        text = await documents.tesseract_read(program, image, languages)
                except (documents.DocumentError, RuntimeError) as exc:
                    text = f"(page not read: {exc})"
                texts.append(f"--- page {page} ---\n{text}")
        used = f"Kraken HTR ({model.name})" if engine == "kraken" else f"Tesseract ({'+'.join(languages) or 'default'})"
        body = "\n".join(texts)
        return ToolResult(truncate(f"Read by {used}; machine transcription, to be checked against the original.\n"
                                   + "\n".join(notes) + ("\n" if notes else "") + body, _limit(context)))


# --------------------------------------------------------------------------- #
# Sources
# --------------------------------------------------------------------------- #

class HistorySourcesTool(DomainTool):
    name = "history_sources"
    group = "web"
    read_only = True
    description = ("Searches historical sources ONLINE (declared services): source wikipedia (summaries; lang), "
                   "wikidata (dated statements with precision and calendar; a Q-id or a name), archive (Internet "
                   "Archive books, documents, maps), europeana (European archives, libraries, museums; needs the "
                   "user's free API key). Cite the URLs given. Offline Wikipedia: history_offline_wiki.")
    input_schema = SOURCES_SCHEMA
    annotations = ToolAnnotations(read_only_hint=True, open_world_hint=True)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.humanities.history import agent as declaration
        from engine.core.settings import ScienceDbSettings
        from engine.domains.humanities.history import sources
        from engine.integrations.channels.base import SecretStore
        from engine.integrations.science_databases.client import ScienceDbError, Session

        source = str(arguments.get("source") or "")
        query = " ".join(str(arguments.get("query") or "").split())[:300]
        if not query:
            return ToolResult.failure("give a query")
        service = {"wikipedia": declaration.WIKIPEDIA, "wikidata": declaration.WIKIDATA,
                   "archive": declaration.INTERNET_ARCHIVE, "europeana": declaration.EUROPEANA}.get(source)
        if service is None:
            return ToolResult.failure("source must be wikipedia, wikidata, archive or europeana")
        services: SettingsView = context.services
        settings = services.settings
        key = ""
        if source == "europeana":
            store = SecretStore(settings.paths.data_dir / "secrets", sources.EUROPEANA_KEY_FILE,
                                sources.EUROPEANA_KEY_ENV)
            key = store.token()
            if not key:
                return ToolResult.failure(str(sources.SourceError(
                    f"Europeana needs a free API key (https://pro.europeana.eu/page/get-api): the user puts it in the "
                    f"environment variable {sources.EUROPEANA_KEY_ENV} or in data/secrets/{sources.EUROPEANA_KEY_FILE}.")))
        refusal = await online.ensure_online(context, service, f"{source}: {query}")
        if refusal:
            return ToolResult.failure(refusal)
        session = Session(context, self.name, getattr(settings, "science_db", None) or ScienceDbSettings())
        limit = int(arguments.get("limit") or 5)
        lang = str(arguments.get("lang") or "en")
        try:
            if source == "wikipedia":
                text, links = await sources.wikipedia(session, query, lang, limit)
            elif source == "wikidata":
                text, links = await sources.wikidata(session, query, lang)
            elif source == "archive":
                text, links = await sources.internet_archive(session, query, limit)
            else:
                text, links = await sources.europeana(session, query, key, limit)
        except (sources.SourceError, ScienceDbError) as exc:
            return ToolResult.failure(str(exc))
        registry = getattr(context.services, "sources", None)
        if registry is not None and links:
            turn = registry.for_conversation(context.conversation_id)
            numbers = {url: turn.register(url, title) for url, title in links if url}
            text += "\nCitation numbers: " + ", ".join(f"[{n}] {url}" for url, n in numbers.items())
        return ToolResult(truncate(text, _limit(context)))


class HistoryOfflineWikiTool(DomainTool):
    name = "history_offline_wiki"
    group = "web"
    read_only = True
    description = ("Offline Wikipedia (the Kiwix ZIM file in history.zim_path): action search (titles) or article "
                   "(text of a title). When it is not set up it says so: then use history_sources.")
    input_schema = OFFLINE_WIKI_SCHEMA
    annotations = OFFLINE_READ

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.humanities.history import kiwix

        services: SettingsView = context.services
        settings = history_settings(services.settings)
        query = str(arguments.get("query") or "").strip()
        try:
            archive = await asyncio.to_thread(kiwix.open_archive, settings.zim_path)
            if arguments.get("action") == "article":
                title, text = await asyncio.to_thread(kiwix.article, archive, query)
                return ToolResult(truncate(f"{title} (offline Wikipedia, {Path(settings.zim_path).name}):\n{text}",
                                           _limit(context)))
            found = await asyncio.to_thread(kiwix.search, archive, query)
        except kiwix.KiwixError as exc:
            return ToolResult.failure(str(exc))
        if not found:
            return ToolResult(f"Offline Wikipedia: nothing found for {query!r}.")
        return ToolResult("Offline Wikipedia results:\n" + "\n".join(f"- {title} (path {path})" for path, title in found))
