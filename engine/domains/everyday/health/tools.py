"""
Tools of the "health" domain agent (engine/domains/everyday/health/agent.py; the logic is in engine/formats/health).

They exist only in the agent's runs, except health_red_flags and health_units, keyword-only main-loop tools (an
emergency answer must never wait for a delegation; a unit conversion is a one-line computation). Every value, flag,
conversion, trend, date and threshold they return is computed by code.

  health_labs        lab reports (PDF, scans with OCR, text, CSV, FHIR, HL7 v2) to a table with the flag computed from
                     the report's own range; save to the record; list what is stored
  health_import      home devices (blood pressure, glucose, scales CSV), Apple Health export, FHIR / HL7 into the record
  health_trends      one analyte or measurement over the years: statistics and a PNG chart with the reference band
  health_units       lab unit conversions (mg/dL <-> mmol/L per analyte, mEq, IU, counts, HbA1c % <-> mmol/mol)
  health_medicines   the user's medicine list, the leaflet's sections, a local medicines list, local interactions
  health_calendar    vaccinations and screenings due by age from the versioned official table
  health_red_flags   red-flag triage: "call 112 / 118" or "see a doctor today", never a diagnosis
  health_visit       a visit page: medicines, out-of-range results, changes, home readings, questions to ask

Health data never go to an online model: the tools that read the user's data refuse a chat model that runs on another
computer (an Ollama cloud model, or a model server outside this computer / its local network). The two main-loop tools
never refuse: they handle no stored data and the emergency advice must always be given. Every tool that reads health
data marks the chat (engine/formats/health/privacy.py), so expert calls and outward tools then ask with the health warning.
Writes: only the encrypted record (<data_dir>/health/<user>) and NEW files in the chat's outputs folder; nothing is
ever deleted (a medicine is stopped, not removed). Owner only.
"""

from __future__ import annotations

import asyncio
import os
from datetime import date
from pathlib import Path

from engine.domains.everyday.health import tool_schemas as ts
from engine.domains.framework import dependencies
from engine.core.i18n import msg
from engine.formats.health.privacy import NOT_A_MEDICAL_DEVICE, mark_health_data  # noqa: F401
from engine.tools.framework.base import PATH_SCOPE_READ, ToolContext, ToolResult
from engine.domains.framework.domain_tool import DomainTool, finish, megabytes, readable_file, to_json  # noqa: F401
from engine.tools.files.files import is_sensitive_path  # noqa: F401
from engine.tools.media.subtitles import unique_output
from engine.domains.everyday.health.main_tools import (  # noqa: F401  (re-exported: every old name stays here)
    READING_KEYS, SAFE_ARGUMENTS, WITHHELD, HealthRedFlagsTool, HealthUnitsTool, _agent, _finish, _HealthTool, _record,
    health_settings, online_model_reason)
from engine.core.service_views import SettingsView

DATA_HOME = "~/.local/share/carlegid/health"
DEFAULT_MEDICINES = f"{DATA_HOME}/medicines.csv"
DEFAULT_INTERACTIONS = f"{DATA_HOME}/interactions.csv"          # the ONC high-priority pairs (authoritative core)
DEFAULT_AIFA = f"{DATA_HOME}/aifa"                              # PA_confezioni.csv, atc.csv (CC BY 4.0)
DEFAULT_DDINTER = f"{DATA_HOME}/ddinter"                        # DDInter 2.0 CSVs (CC BY-NC-SA 4.0, personal use)
INTERACTIONS_UNDECIDED = (
    "no interaction dataset on this computer: CarlEgid ships none. Which OPEN dataset to use (its licence, its "
    "coverage) is the user's decision; once chosen, its CSV goes to health.interactions_file (columns drug_a, "
    "drug_b, severity, description, source). Until then say that interactions could not be checked and that the "
    "pharmacist or the doctor can check them; never list interactions from memory.")


def _path(raw: str, context: ToolContext) -> Path:
    services: SettingsView = context.services
    limit = int(health_settings(services.settings).max_file_mb)
    return readable_file(raw, context, max_bytes=megabytes(limit),
                         too_large=f"{{name}} is larger than {limit} MB (health.max_file_mb)")


def _configured(value: str, default: str) -> Path:
    return Path(os.path.expanduser(str(value or "").strip() or default))


# --------------------------------------------------------------------------- #
# Lab reports
# --------------------------------------------------------------------------- #

async def _read_labs(path: Path, context: ToolContext, ocr: bool):
    """(LabReport, the tool that extracted the text) of a file."""
    from engine.formats.health import documents, labs
    from engine.formats.health.fhir import is_fhir_file
    from engine.formats.health.hl7v2 import is_hl7v2_file

    if is_fhir_file(path) or is_hl7v2_file(path) or path.suffix.lower() in (".csv", ".tsv"):
        return await asyncio.to_thread(labs.read_report, path), "structured reader"
    try:
        extracted = await asyncio.to_thread(documents.extract, path, ocr)
    except documents.DocumentError as exc:
        services: SettingsView = context.services
        missing = dependencies.require(_agent(), ["poppler", "tesseract"], services.settings)
        raise documents.DocumentError(f"{exc}" + (f"\n{missing}" if missing and "OCR" in str(exc) else "")) from exc
    return labs.parse_text(extracted.text, path.name), extracted.tool + (" (OCR: check every value against the "
                                                                         "paper)" if extracted.ocr else "")


class HealthLabsTool(_HealthTool):
    name = "health_labs"
    path_scope = PATH_SCOPE_READ
    path_arguments = ("path",)
    reads_external_files = True
    description = ts.LABS_DESCRIPTION
    input_schema = ts.LABS_SCHEMA
    operations = ts.LABS_OPERATIONS
    operation_key = "action"
    annotations = ts.LABS_ANNOTATIONS

    async def act(self, action, a, context):
        from engine.formats.health import labs

        if action == "list":
            if problem := self._require_record(context):
                return ToolResult.failure(problem)
            rows = (await asyncio.to_thread(_record(context).load))["labs"]
            target = str(a.get("target") or "").strip()
            if target:
                info = labs.analyte_info(target) or labs.recognise(target)
                rows = [r for r in rows if (info and r.get("analyte") == info.key) or
                        str(r.get("name", "")).lower() == target.lower()]
            results = [labs.LabResult(**{k: v for k, v in r.items() if k in labs.LabResult.__dataclass_fields__})
                       for r in sorted(rows, key=lambda r: (r.get("date", ""), r.get("name", "")))]
            return _finish(context, f"{len(results)} stored results\n{labs.table(results)}" if results else
                           "No lab results stored yet.")
        if action == "save" and a.get("results"):
            report = labs.LabReport()
            for row in a["results"]:
                value = labs.number(row.get("value"))
                if value is None:
                    raise ValueError(f"row without a numeric value: {row}")
                low, high = labs.number(row.get("low")), labs.number(row.get("high"))
                info = labs.recognise(str(row.get("name", "")))
                report.results.append(labs.LabResult(
                    info.key if info else "", str(row.get("name", "")), value, str(row.get("unit", "")), low, high,
                    str(row.get("range_text") or (f"{'' if low is None else low} - {'' if high is None else high}"
                                                 if low is not None or high is not None else "")).strip(" -"),
                    labs.compute_flag(value, low, high), "", "", labs.iso_date(str(row.get("date") or a.get("date")
                                                                                   or "")), "entered by the user"))
            tool = "rows given"
        else:
            if action not in ("read", "save"):
                raise ValueError("action is one of read, save, list")
            path = _path(a.get("path", ""), context)
            await context.status(msg("Reading the health file {name} (stays on this computer)", name=path.name))
            report, tool = await _read_labs(path, context, a.get("ocr") is not False)
        if action == "read":
            text = (f"{len(report.results)} results read from the report with {tool}; sample date: "
                    f"{report.date or 'not found'}; lines that looked like results but could not be read: "
                    f"{report.unread_lines}.\nFlag = computed from the report's range (H above, L below, ok inside, "
                    f"? no range on the report).\n{labs.table(report.results)}")
            if report.notes:
                text += "\nNotes: " + "; ".join(report.notes)
            return _finish(context, text)
        if problem := self._require_record(context):
            return ToolResult.failure(problem)
        fallback = labs.iso_date(str(a.get("date") or ""))
        undated = [r for r in report.results if not r.date and not fallback]
        if undated:
            raise ValueError(f"{len(undated)} results have no sample date: ask the user for it and save with date")
        rows = []
        for result in report.results:
            result.date = result.date or fallback
            rows.append(result.as_dict() | {"value": result.value})
        added, skipped = await asyncio.to_thread(_record(context).add_labs, rows)
        return _finish(context, f"Saved {added} results to the encrypted health record ({skipped} already there), "
                                f"read with {tool}.")


# --------------------------------------------------------------------------- #
# Import from devices and apps
# --------------------------------------------------------------------------- #

class HealthImportTool(_HealthTool):
    name = "health_import"
    path_scope = PATH_SCOPE_READ
    path_arguments = ("path",)
    reads_external_files = True
    description = ts.IMPORT_DESCRIPTION
    input_schema = ts.IMPORT_SCHEMA
    annotations = ts.IMPORT_ANNOTATIONS

    async def act(self, action, a, context):
        from engine.formats.health import devices, labs
        from engine.formats.health.fhir import is_fhir_file, read_fhir
        from engine.formats.health.hl7v2 import is_hl7v2_file, read_hl7_file

        path = _path(a.get("path", ""), context)
        await context.status(msg("Reading the health file {name} (stays on this computer)", name=path.name))
        lab_rows: list[dict] = []
        if path.suffix.lower() == ".zip" or path.name.lower() == "export.xml":
            measures, summary = await asyncio.to_thread(devices.read_apple_health, path, str(a.get("start") or ""),
                                                        str(a.get("end") or ""))
            summary["format"] = "Apple Health export"
        elif is_fhir_file(path):
            resources = await asyncio.to_thread(read_fhir, path)
            measures = devices.from_fhir(resources, path.name)
            report = labs.from_fhir(resources, path.name, frozenset(devices.vital_codes()))
            lab_rows = [r.as_dict() | {"value": r.value} for r in report.results if r.date]
            summary = {"format": "FHIR", "measurements": len(measures), "lab_results": len(lab_rows),
                       "lab_results_without_date": len(report.results) - len(lab_rows)}
        elif is_hl7v2_file(path):
            report = labs.from_hl7(await asyncio.to_thread(read_hl7_file, path), path.name)
            measures, lab_rows = [], [r.as_dict() | {"value": r.value} for r in report.results if r.date]
            summary = {"format": "HL7 v2", "lab_results": len(lab_rows)}
        elif path.suffix.lower() in (".csv", ".tsv", ".txt"):
            text = path.read_text(encoding="utf-8-sig", errors="replace")
            measures, summary = devices.read_csv_text(text, path.name)
            summary["format"] = "device CSV"
        else:
            raise ValueError(f"{path.name}: not a device CSV, an Apple Health export, FHIR or HL7 (lab reports in "
                             "PDF go through health_labs)")
        if a.get("dry_run"):
            return _finish(context, "Read only (nothing stored):\n" + to_json(summary))
        if problem := self._require_record(context):
            return ToolResult.failure(problem)
        record = _record(context)
        added, skipped = await asyncio.to_thread(record.add_measures, measures)
        summary["stored_measurements"], summary["already_stored"] = added, skipped
        if lab_rows:
            summary["stored_lab_results"], summary["lab_results_already_stored"] = \
                await asyncio.to_thread(record.add_labs, lab_rows)
        return _finish(context, "Imported into the encrypted health record:\n" + to_json(summary))


# --------------------------------------------------------------------------- #
# Trends
# --------------------------------------------------------------------------- #

class HealthTrendsTool(_HealthTool):
    name = "health_trends"
    description = ts.TRENDS_DESCRIPTION
    input_schema = ts.TRENDS_SCHEMA
    annotations = ts.TRENDS_ANNOTATIONS
    MEASURE_ALIASES = {"blood_pressure": ("systolic", "diastolic"), "pressione": ("systolic", "diastolic"),
                       "glucose_home": ("glucose",)}

    async def act(self, action, a, context):
        from engine.formats.health import trends
        from engine.formats.health.records import MEASURES

        if problem := self._require_record(context):
            return ToolResult.failure(problem)
        record = await asyncio.to_thread(_record(context).load)
        target = str(a.get("target") or "").strip().lower()
        if not target:
            return _finish(context, "What the record holds:\n" + to_json(trends.known_targets(record)))
        kinds = self.MEASURE_ALIASES.get(target) or ((target,) if target in MEASURES and target != "glucose" else ())
        if kinds:
            series = [trends.measure_series(record, kind) for kind in kinds]
        else:
            series = [trends.lab_series(record, target, str(a.get("unit") or ""))]
        since = str(a.get("since") or "")
        for s in series:
            s.points = [p for p in s.points if not since or p[0] >= since]
        if not any(s.points for s in series):
            return _finish(context, f"No stored values for {target!r}. The record holds:\n"
                                    + to_json(trends.known_targets(record)))
        data = {s.label: trends.statistics(s) for s in series}
        for s in series:
            if s.conversions:
                data[s.label]["conversions"] = s.conversions
            if s.excluded:
                data[s.label]["not_convertible"] = s.excluded
        files = []
        if a.get("chart") is not False:
            target_file = unique_output(context.workspace / "outputs", f"health_trend_{target[:30]}", ".png")
            files.append(await asyncio.to_thread(trends.chart, series, target_file, series[0].label if len(series) == 1
                                                 else target.replace("_", " ")))
            data["chart"] = str(files[0])
        return _finish(context, to_json(data), files)


# --------------------------------------------------------------------------- #
# Medicines
# --------------------------------------------------------------------------- #

class HealthMedicinesTool(_HealthTool):
    name = "health_medicines"
    path_scope = PATH_SCOPE_READ
    path_arguments = ("path",)
    reads_external_files = True
    description = ts.MEDICINES_DESCRIPTION
    input_schema = ts.MEDICINES_SCHEMA
    operations = ts.MEDICINES_OPERATIONS
    operation_key = "action"
    annotations = ts.MEDICINES_ANNOTATIONS

    async def act(self, action, a, context):
        from engine.formats.health import drug_data, medicines

        services: SettingsView = context.services
        settings = health_settings(services.settings)
        if action == "leaflet":
            path = _path(a.get("path", ""), context)
            from engine.formats.health import documents

            extracted = await asyncio.to_thread(documents.extract, path, True)
            sections = medicines.leaflet_sections(extracted.text)
            if not sections:
                return _finish(context, f"No standard leaflet sections found in {path.name} (read with "
                                        f"{extracted.tool}).")
            wanted = str(a.get("section") or "")
            if wanted:
                if wanted not in sections:
                    return _finish(context, f"Section {medicines.SECTION_TITLES.get(wanted, wanted)!r} not found; "
                                            f"found: {', '.join(sections)}")
                return _finish(context, f"{medicines.SECTION_TITLES[wanted]} ({path.name}, {extracted.tool}):\n"
                                        f"{sections[wanted]}")
            outline = {key: {"title": medicines.SECTION_TITLES[key], "characters": len(text),
                             "start": text[:300]} for key, text in sections.items()}
            return _finish(context, f"Leaflet {path.name} ({extracted.tool}): ask for one section to read it whole.\n"
                                    + to_json(outline))
        if action == "lookup":
            source = _configured(settings.medicines_file, DEFAULT_MEDICINES)
            if not source.is_file():
                return ToolResult.failure(
                    f"no local medicines list ({source}): the user may download the list of authorised medicines "
                    "from the AIFA open data (CSV) and put it there or set health.medicines_file. Which list to use "
                    "is the user's choice.")
            found = await asyncio.to_thread(medicines.MedicineList(source).search, str(a.get("query") or ""))
            found = await asyncio.to_thread(drug_data.AifaTables(_configured(settings.aifa_dir, DEFAULT_AIFA)).enrich,
                                            found)
            return _finish(context, f"{len(found)} entries in {source.name} for {a.get('query')!r} (each with its "
                                    "source; ATC description and pack strengths from AIFA when present):\n"
                                    + to_json(found))
        if problem := self._require_record(context):
            return ToolResult.failure(problem)
        record = _record(context)
        if action == "add":
            if not str(a.get("name") or a.get("active_ingredient") or "").strip():
                raise ValueError("give the medicine's name or active ingredient")
            item = await asyncio.to_thread(record.add_medicine, {
                k: str(a.get(k)).strip() for k in ("name", "active_ingredient", "dose", "schedule", "start", "notes")
                if a.get(k)})
            return _finish(context, "Added to the medicine list:\n" + to_json(item))
        if action == "list":
            items = (await asyncio.to_thread(record.load))["medicines"]
            return _finish(context, to_json({"current": [m for m in items if not m.get("stop")],
                                           "stopped": [m for m in items if m.get("stop")]}))
        if action == "stop":
            item = await asyncio.to_thread(record.stop_medicine, str(a.get("name") or ""),
                                           str(a.get("stop") or date.today().isoformat()))
            return _finish(context, "Marked as stopped (kept in the history):\n" + to_json(item))
        if action == "interactions":
            ingredients = [str(i) for i in a.get("ingredients") or []] or [
                m.get("active_ingredient") or m.get("name", "") for m in await asyncio.to_thread(
                    record.active_medicines)]
            ingredients = [i for i in ingredients if i.strip()]
            if len(ingredients) < 2:
                raise ValueError("at least two active ingredients are needed (give them, or add the medicines)")
            source = _configured(settings.interactions_file, DEFAULT_INTERACTIONS)
            ddinter = drug_data.DDInter(_configured(settings.ddinter_dir, DEFAULT_DDINTER))
            if not source.is_file() and not ddinter.available():
                return ToolResult.failure(f"{INTERACTIONS_UNDECIDED} (looked for {source} and "
                                          f"{_configured(settings.ddinter_dir, DEFAULT_DDINTER)})")
            text = await asyncio.to_thread(check_interactions, ingredients, source, ddinter,
                                           drug_data.AifaTables(_configured(settings.aifa_dir, DEFAULT_AIFA)),
                                           _configured(settings.medicines_file, DEFAULT_MEDICINES))
            return _finish(context, to_json(text))
        raise ValueError("action is one of add, list, stop, leaflet, lookup, interactions")


INTERACTION_LIMITS = (
    "only the pairs present in the datasets checked are known: no interaction found here does NOT mean the "
    "combination is safe, and a severity is the dataset's label, not advice; the pharmacist or the doctor decides "
    "(never stop or change a medicine because of this list)")


def check_interactions(ingredients: list[str], onc_file: Path, ddinter, aifa, medicines_file: Path) -> dict:
    """
    The interaction check of health_medicines: the ONC pairs (the authoritative core) first, then DDInter 2.0 (the
    breadth) by severity; every row carries its source and licence. A name that is a brand of the AIFA list is
    replaced by its active ingredients; combinations are split into their components; the crosswalk says, per
    ingredient, its AIFA ATC codes and its DDInter names; the coverage gaps of the DDInter download are listed.
    """
    from engine.formats.health import drug_data, medicines

    names = [i.strip() for i in ingredients if i.strip()]
    brands: dict[str, list[str]] = {}
    unknown_names = [n for n in names if not aifa.atc_of(n) and not (ddinter.available() and ddinter.resolve(n)[0])]
    if unknown_names and medicines_file.is_file():
        brands = medicines.MedicineList(medicines_file).brand_ingredients(unknown_names)
    expanded: list[str] = []
    origin: dict[str, str] = {}
    for name in names:
        for ingredient in brands.get(name, [name]):
            for part in drug_data.components(ingredient):
                if part not in origin:
                    origin[part] = name
                    expanded.append(part)
    result: dict = {"checked": expanded, "datasets": [], "interactions": []}
    if brands:
        result["brands_resolved"] = {brand: found for brand, found in brands.items()}
    not_found: dict[str, list[str]] = {}
    if onc_file.is_file():
        rows, unknown = medicines.Interactions(onc_file).check(expanded)
        result["datasets"].append({"file": str(onc_file), "role": "authoritative core (checked first)",
                                   "licence": rows[0]["licence"] if rows else "see the dataset's SOURCE.txt"})
        result["interactions"] += rows
        not_found[onc_file.name] = unknown
    if ddinter.available():
        rows, resolved = ddinter.check(expanded)
        result["datasets"].append({"file": str(ddinter.folder), "name": drug_data.DDINTER_SOURCE,
                                   "role": "breadth (after the core)", "licence": drug_data.DDINTER_LICENCE,
                                   "atc_groups_downloaded": ddinter.groups(),
                                   "atc_groups_missing": ddinter.missing_groups()})
        result["interactions"] += rows
        not_found["DDInter"] = [name for name, item in resolved.items() if not item["ddinter"]]
    if ddinter.available() or any(aifa.available().values()):
        entries = [drug_data.crosswalk(name, aifa, ddinter) for name in expanded]
        result["crosswalk"] = entries
        if ddinter.available():
            gaps = drug_data.coverage_gaps(entries, ddinter, {frozenset(r["pair"]) for r in result["interactions"]})
            if gaps:
                result["coverage_gaps"] = gaps
    result["not_in_dataset"] = not_found
    result["limits"] = INTERACTION_LIMITS
    return result


# --------------------------------------------------------------------------- #
# Vaccination and screening calendar
# --------------------------------------------------------------------------- #

class HealthCalendarTool(_HealthTool):
    name = "health_calendar"
    read_only = True
    personal = False
    marks_chat = False
    description = ts.CALENDAR_DESCRIPTION
    input_schema = ts.CALENDAR_SCHEMA
    annotations = ts.OFFLINE_READ

    async def act(self, action, a, context):
        from engine.formats.health import schedules

        if a.get("birth_date"):
            months = schedules.age_in_months(str(a["birth_date"]))
        elif a.get("age_years") is not None:
            months = int(round(float(a["age_years"]) * 12))
        else:
            raise ValueError("give birth_date or age_years")
        services: SettingsView = context.services
        country = str(a.get("country") or health_settings(services.settings).schedule_country or "IT")
        result = schedules.calendar(months, str(a.get("sex") or ""), country, bool(a.get("pregnant")),
                                    int(a.get("horizon_years") or 5))
        return _finish(context, to_json(result))


# --------------------------------------------------------------------------- #
# Preparing a visit
# --------------------------------------------------------------------------- #

class HealthVisitTool(_HealthTool):
    name = "health_visit"
    description = ts.VISIT_DESCRIPTION
    input_schema = ts.VISIT_SCHEMA
    annotations = ts.VISIT_ANNOTATIONS

    async def act(self, action, a, context):
        from engine.formats.health import visit

        if problem := self._require_record(context):
            return ToolResult.failure(problem)
        record = await asyncio.to_thread(_record(context).load)
        data = visit.summary(record, int(a.get("months") or 12))
        page = visit.markdown(data, str(a.get("reason") or ""), [str(q) for q in a.get("questions") or []],
                              str(a.get("title") or "Visit"))
        target = unique_output(context.workspace / "outputs", "visit_preparation", ".md")
        target.write_text(page, encoding="utf-8")
        return _finish(context, f"Visit page written: {target}\n" + to_json(data), [target])
