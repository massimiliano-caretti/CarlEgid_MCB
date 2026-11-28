"""
Tools of the "translation" domain agent (engine/domains/humanities/translation/agent.py); every count, score and check
is computed by engine/domains/humanities/translation, never written by the model.

  translation_file    a translation / localisation file or document read as segments: progress, words left, the
                      units (untranslated / drafts / all) with their keys (also a keyword-only main-loop tool:
                      "how many strings are untranslated in it.po?" needs no delegation)
  translation_apply   translations written into a copy of the file in the outputs folder, in its own format and
                      layout (placeholders checked); not reviewed by the user = DRAFT, marked in the file or its name;
                      also XLIFF 1.2 export for other CAT tools and the targets of an XLIFF merged back
  translation_memory  translation memories: import TMX / bilingual files / aligned parallel texts, look up segments
                      with match scores, pre-translate a file (fuzzy matches = drafts), export TMX
  translation_terms   term bases: import TBX / CSV, add terms, find the terms of a text, export TBX / CSV
  translation_qa      QA of a bilingual file (placeholders, numbers, terminology, length, punctuation per language,
                      consistency, LanguageTool when installed), back-translation spot check, CarlEgid's own catalogues
  translation_mt      local machine-translation drafts (Argos Translate / OPUS-MT when installed), always DRAFT

A file is never changed in place: outputs go to the chat's outputs folder with a name that replaces nothing.
"carlegid:<lang>" as a path stands for CarlEgid's own interface catalogue of that language (interface/i18n).
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from engine.tools.framework.base import CheckFailed, ToolContext, ToolResult
from engine.domains.framework.domain_tool import DomainTool, to_json  # noqa: F401
from engine.domains.humanities.translation.tool_schemas import (  # noqa: F401
    APPLY_SCHEMA, FILE_SCHEMA, MEMORY_OPERATIONS, MEMORY_SCHEMA, MT_OPERATIONS, MT_SCHEMA, OFFLINE, OFFLINE_READ,
    QA_OPERATIONS, QA_SCHEMA, TERMS_OPERATIONS, TERMS_SCHEMA)
from engine.tools.framework.definition import ToolAnnotations
from engine.domains.humanities.translation.main_tools import (  # noqa: F401  (re-exported: every old name stays here)
    DRAFT_NOTICE, MAX_RESULT_CHARS, TranslationFileTool, _agent, _catalogues_folder, _errors, _json, _outputs, _path,
    _require, _stem, _TranslationTool, data_folder, load, translation_settings)


class TranslationApplyTool(_TranslationTool):
    name = "translation_apply"
    read_only = False
    path_arguments = ("path", "target_path", "from_xliff")
    description = ("Writes translations {key: text} into a NEW copy of the file in the chat's outputs folder (same "
                   "format and layout; the original is never changed, an existing output is never replaced). "
                   "Placeholders are checked; text not reviewed by the user is marked DRAFT. from_xliff also applies "
                   "an XLIFF's targets; export=xliff writes XLIFF 1.2 for another CAT tool. .sdlxliff, .mqxliff and "
                   ".mo are read-only: export XLIFF instead. Returns the written paths and a report (applied, unknown "
                   "keys, placeholder problems).")
    input_schema = APPLY_SCHEMA
    annotations = OFFLINE

    async def execute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.humanities.translation import formats
        from engine.domains.humanities.translation.units import draft_summary

        catalogue = await asyncio.to_thread(load, arguments, context)
        translations = arguments.get("translations") or {}
        if not isinstance(translations, dict):
            return ToolResult.failure("translations must be an object {key: translation}")
        reviewed = bool(arguments.get("reviewed"))
        report = formats.apply(catalogue, translations, draft=not reviewed)
        xliff = _path(arguments.get("from_xliff"), context)
        if xliff is not None:
            merged = await asyncio.to_thread(formats.read, xliff, "xliff")
            targets = {u.key: (u.target_plural or u.target) for u in merged.units if u.translated}
            drafts = {u.key for u in merged.units if u.draft}
            extra = formats.apply(catalogue, targets, draft=not reviewed)
            for unit in catalogue.units:
                if unit.key in drafts:
                    unit.draft = True
            report = {"applied": report["applied"] + extra["applied"],
                      "unknown_keys": report["unknown_keys"] + extra["unknown_keys"],
                      "placeholder_problems": {**report["placeholder_problems"], **extra["placeholder_problems"]}}
        if not report["applied"] and not translations and xliff is None and arguments.get("export") != "xliff":
            return ToolResult.failure("nothing to write: give translations, from_xliff or export=xliff")
        language = str(arguments.get("target_language") or catalogue.target_language or "")
        if arguments.get("export") == "xliff":
            written = [await asyncio.to_thread(formats.export_xliff, catalogue, _outputs(context),
                                               _stem(catalogue, arguments),
                                               str(arguments.get("source_language") or ""), language)]
        else:
            written = await asyncio.to_thread(formats.write, catalogue, _outputs(context),
                                              _stem(catalogue, arguments), language,
                                              bool(arguments.get("keep_untranslated")),
                                              bool(arguments.get("compile_mo")))
        lines = [f"Written {', '.join(str(p) for p in written)}",
                 json.dumps({**report, **{k: v for k, v in catalogue.stats().items()
                                          if k in ("units", "translated", "untranslated", "drafts_to_review")}},
                            ensure_ascii=False)]
        drafts = draft_summary(catalogue.units)
        if drafts:
            lines.insert(0, drafts)
            lines.append(DRAFT_NOTICE)
        if catalogue.format in ("docx", "pptx", "odt", "odp", "ods", "xlsx"):
            lines.append("Layout kept (styles, tables, images); formatting inside a paragraph follows its main run.")
        if report["placeholder_problems"]:
            lines.append("Fix the placeholder problems listed above before delivering.")
        return ToolResult("\n".join(lines), files=written)


class TranslationMemoryTool(_TranslationTool):
    name = "translation_memory"
    read_only = False
    path_arguments = ("path", "target_path")
    description = ("Translation memories (local SQLite stores of the user's reviewed pairs): list, stats, import, "
                   "add pairs, lookup segments with fuzzy match scores 0-100, pretranslate a file into a copy in the "
                   "outputs folder (100% matches count as reviewed per translation.exact_match_final, fuzzy ones are "
                   "DRAFT), export TMX 1.4. Pairs are added, never removed. Each action's arguments: find_tools "
                   "'translation_memory <action>'.")
    input_schema = MEMORY_SCHEMA
    operations = MEMORY_OPERATIONS
    operation_key = "action"
    annotations = ToolAnnotations(destructive_hint=False, open_world_hint=False)

    async def execute(self, arguments: dict, context: ToolContext) -> ToolResult:
        return await asyncio.to_thread(self._sync, arguments, context)

    def _sync(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.humanities.translation import formats, memory

        folder = data_folder(context) / "memories"
        action = str(arguments.get("action") or "")
        if action == "list":
            names = sorted(p.stem for p in folder.glob("*.sqlite")) if folder.is_dir() else []
            return ToolResult(_json({"memories": [memory.TranslationMemory(folder / f"{n}.sqlite").stats()
                                                  for n in names]}))
        tm = memory.TranslationMemory.named(folder, str(arguments.get("memory") or "main"))
        src, tgt = str(arguments.get("source_language") or ""), str(arguments.get("target_language") or "")
        threshold = int(arguments.get("threshold") or translation_settings(context).fuzzy_threshold)
        if action == "stats":
            return ToolResult(_json(tm.stats()))
        if action == "add":
            pairs = [(str(p[0]), str(p[1])) for p in arguments.get("pairs") or [] if isinstance(p, list) and len(p) > 1]
            if not pairs:
                return ToolResult.failure("pairs: [[source, target], ...]")
            return ToolResult(f"{tm.add(pairs, src, tgt, 'added by the user')} new pair(s) in '{tm.path.stem}'")
        if action == "lookup":
            segments = [str(s) for s in arguments.get("segments") or []][:100]
            if not segments:
                return ToolResult.failure("segments: the source sentences to look up")
            found = {segment: [m.to_dict() for m in tm.lookup(segment, src, tgt, threshold)] for segment in segments}
            return ToolResult(_json({"memory": tm.path.stem, "threshold": threshold, "matches": found}))
        if action == "export":
            from engine.tools.media.subtitles import unique_output

            pairs = tm.all_pairs(src, tgt)
            if not pairs:
                return ToolResult.failure(f"no {src}->{tgt} pairs in '{tm.path.stem}'")
            output = unique_output(_outputs(context), f"{tm.path.stem}_{src}-{tgt}", ".tmx")
            output.write_bytes(memory.write_tmx(pairs, src, tgt))
            return ToolResult(f"Written {output} ({len(pairs)} units, TMX 1.4)", files=[output])
        path = _path(arguments.get("path"), context)
        if path is None:
            return ToolResult.failure("path is required")
        if action == "import":
            return self._import(tm, path, _path(arguments.get("target_path"), context), src, tgt,
                                bool(arguments.get("preview")))
        if action == "pretranslate":
            catalogue = load(arguments, context)
            report = memory.pretranslate(catalogue, tm, src or catalogue.source_language,
                                         tgt or catalogue.target_language, threshold,
                                         translation_settings(context).exact_match_final)
            if not report["filled"]:
                return ToolResult(_json({"filled": 0, "bands": report["bands"]}))
            written = formats.write(catalogue, _outputs(context), path.stem, tgt or catalogue.target_language)
            drafts = sum(1 for u in report["units"] if u["draft"])
            text = f"Written {written[0]}\n" + _json(report)
            if drafts:
                text = f"DRAFT: {drafts} fuzzy match(es) written as drafts to review.\n" + text
            return ToolResult(text, files=written)
        return ToolResult.failure(f"unknown action {action!r}")

    def _import(self, tm, path: Path, target: Path | None, src: str, tgt: str, preview: bool) -> ToolResult:
        from engine.domains.humanities.translation import formats, memory

        origin = path.name
        if path.suffix.lower() == ".tmx":
            if preview:
                pairs, srclang = memory.read_tmx(path.read_bytes())
                return ToolResult(_json({"srclang": srclang, "pairs": len(pairs), "first": pairs[:20]}))
            return ToolResult(_json({"memory": tm.path.stem, **memory.import_tmx(tm, path.read_bytes(), origin)}))
        if target is None:
            catalogue = formats.read(path)
            if preview:
                return ToolResult(_json({"translated": catalogue.stats()["translated"],
                                         "first": [u.to_dict() for u in catalogue.units if u.translated][:20]}))
            return ToolResult(_json({"memory": tm.path.stem, **tm.add_catalogue(catalogue, src, tgt, origin)}))
        try:
            source_catalogue, target_catalogue = formats.read(path), formats.read(target)
            keyed = source_catalogue.format not in ("docx", "odt", "pptx", "xlsx", "odp", "ods", "srt", "vtt")
        except formats.TranslationFormatError:
            source_catalogue = target_catalogue = None
            keyed = False
        if keyed:
            pairs = memory.unit_pairs(source_catalogue, target_catalogue)
            method = "matched by key"
        else:
            pairs = memory.align_texts(_text_of(path, source_catalogue), _text_of(target, target_catalogue))
            method = "aligned sentence by sentence (Gale-Church): check a sample before relying on it"
        if preview:
            return ToolResult(_json({"method": method, "pairs": len(pairs), "first": pairs[:30]}))
        added = tm.add(pairs, src, tgt, f"{origin} + {target.name}")
        return ToolResult(_json({"memory": tm.path.stem, "method": method, "pairs": len(pairs), "added": added}))


def _text_of(path: Path, catalogue) -> str:
    if catalogue is not None:
        return "\n\n".join(u.source for u in catalogue.units)
    from engine.domains.arts.writing.manuscripts import manuscript_from

    return manuscript_from("", path).text


class TranslationTermsTool(_TranslationTool):
    name = "translation_terms"
    read_only = False
    path_arguments = ("path",)
    description = ("Term bases (local SQLite stores): list, import a TBX or CSV / TSV glossary, add terms (status "
                   "preferred / admitted / forbidden; an existing term's status and note are updated), lookup = the "
                   "terms found in a source text with their approved translations, show, export TBX / CSV to the "
                   "outputs folder. Each action's arguments: find_tools 'translation_terms <action>'.")
    input_schema = TERMS_SCHEMA
    operations = TERMS_OPERATIONS
    operation_key = "action"
    annotations = OFFLINE

    async def execute(self, arguments: dict, context: ToolContext) -> ToolResult:
        return await asyncio.to_thread(self._sync, arguments, context)

    def _sync(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.humanities.translation import terms

        folder = data_folder(context) / "termbases"
        action = str(arguments.get("action") or "")
        if action == "list":
            names = sorted(p.stem for p in folder.glob("*.sqlite")) if folder.is_dir() else []
            return ToolResult(_json({"termbases": [terms.TermBase(folder / f"{n}.sqlite").stats() for n in names]}))
        base = terms.TermBase.named(folder, str(arguments.get("termbase") or "main"))
        src, tgt = str(arguments.get("source_language") or ""), str(arguments.get("target_language") or "")
        if action == "import":
            path = _path(arguments.get("path"), context)
            if path is None or not path.is_file():
                return ToolResult.failure(f"file not found: {path}")
            data = path.read_bytes()
            rows = terms.read_tbx(data, src, tgt) if path.suffix.lower() == ".tbx" else \
                terms.read_csv_glossary(data.decode("utf-8-sig", errors="replace"), src, tgt)
            return ToolResult(_json({"termbase": base.path.stem, "rows": len(rows),
                                     "added_or_updated": base.add(rows, src, tgt, path.name)}))
        if action == "add":
            rows = []
            for item in arguments.get("terms") or []:
                if isinstance(item, list) and len(item) >= 2:
                    rows.append((str(item[0]), str(item[1]), str(item[2]) if len(item) > 2 else "preferred",
                                 str(item[3]) if len(item) > 3 else ""))
            if not rows:
                return ToolResult.failure("terms: [[source, target, status?, note?], ...]")
            return ToolResult(f"{base.add(rows, src, tgt, 'added by the user')} term(s) added or updated")
        if action == "lookup":
            found = base.find_terms(str(arguments.get("text") or ""), src, tgt)
            return ToolResult(_json({"termbase": base.path.stem, "terms": found,
                                     "matching": "whole words, inflected endings approximated"}))
        if action == "show":
            return ToolResult(_json({"termbase": base.path.stem, "entries": base.entries(src, tgt)[:500]}))
        if action == "export":
            from engine.tools.media.subtitles import unique_output

            entries = base.entries(src, tgt)
            if not entries:
                return ToolResult.failure(f"no {src}->{tgt} terms in '{base.path.stem}'")
            fmt = str(arguments.get("format") or "tbx")
            output = unique_output(_outputs(context), f"{base.path.stem}_{src}-{tgt}", f".{fmt}")
            output.write_bytes(terms.write_tbx(entries, src, tgt) if fmt == "tbx" else terms.write_csv(entries, src, tgt))
            return ToolResult(f"Written {output} ({len(entries)} terms)", files=[output])
        return ToolResult.failure(f"unknown action {action!r}")


class TranslationQATool(_TranslationTool):
    name = "translation_qa"
    read_only = True
    reads_external_files = True
    description = ("Quality checks of a translated file, computed by CarlEgid's rule-based checks: placeholders / "
                   "tags, numbers, untranslated, terminology against a term base, length limit, spaces, punctuation "
                   "per language, capitals, brackets, repeated words, consistency; grammar=true adds LanguageTool "
                   "when installed (availability: see doctor). sample picks segments to back-translate, back_check "
                   "scores the back-translations (a spot check, not a verdict), carlegid reports CarlEgid's own "
                   "interface catalogues. Changes nothing. Arguments per action: find_tools 'translation_qa <action>'.")
    input_schema = QA_SCHEMA
    operations = QA_OPERATIONS
    operation_key = "action"
    annotations = OFFLINE_READ

    async def execute(self, arguments: dict, context: ToolContext) -> ToolResult:
        return await asyncio.to_thread(self._sync, arguments, context)

    def _sync(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.humanities.translation import qa

        action = str(arguments.get("action") or "check")
        settings = translation_settings(context)
        if action == "carlegid":
            languages = [str(x) for x in arguments.get("languages") or []]
            return ToolResult(_json(qa.carlegid_report(_catalogues_folder(), languages)))
        catalogue = load(arguments, context)
        src = str(arguments.get("source_language") or catalogue.source_language or "")
        tgt = str(arguments.get("target_language") or catalogue.target_language or "")
        if action == "sample":
            units = qa.sample(catalogue.translatable(), settings.spot_check_segments)
            return ToolResult(_json({"purpose": "back-translate these targets into the source language (without "
                                                "looking at the source), then call back_check",
                                     "segments": [{"key": u.key, "target": u.target} for u in units]}))
        if action == "back_check":
            backs = arguments.get("back_translations") or {}
            by_key = {u.key: u for u in catalogue.units}
            pairs = [(str(k), by_key[str(k)].source, str(v)) for k, v in backs.items() if str(k) in by_key]
            if not pairs:
                return ToolResult.failure("back_translations: {key: back-translation} of keys of this file")
            return ToolResult(_json(qa.back_check(pairs, src, settings.back_check_threshold)))
        termbase = None
        if arguments.get("termbase"):
            from engine.domains.humanities.translation.terms import TermBase

            termbase = TermBase.named(data_folder(context) / "termbases", str(arguments["termbase"]))
        checks = {str(c) for c in arguments.get("checks") or []} or None
        report = qa.check_catalogue(catalogue, src, tgt, termbase, int(arguments.get("max_length") or 0), checks)
        failed: dict[str, str] = {}
        if arguments.get("grammar"):
            try:
                report["grammar"] = self._grammar(catalogue, tgt, context)
            except CheckFailed as exc:            # the other checks stand: the result says PARTIAL (AR-21)
                report["grammar"], failed[exc.check] = exc.entry(), exc.reason
        if not src or not tgt:
            report["note"] = ("source / target language unknown: number formats were read the English way; give "
                              "source_language and target_language")
        return ToolResult(_json(report)).partial(failed)

    def _grammar(self, catalogue, language: str, context: ToolContext) -> dict:
        from engine.domains.arts.writing.tools import writing_settings
        from engine.domains.arts.writing import proofing

        command = proofing.find_languagetool(writing_settings(context).languagetool_jar)
        if not command:
            raise CheckFailed("grammar", _require(context, [d.key for d in _agent().dependencies
                                                            if d.key.startswith("languagetool")])
                              or "LanguageTool not available")
        units = [u for u in catalogue.translatable() if u.translated and not u.plural]
        text = "\n".join(" ".join((u.target or "").split()) for u in units)
        try:
            findings = proofing.languagetool_check(text, (language or "").split("-")[0], command)
        except ValueError as exc:
            raise CheckFailed("grammar", f"LanguageTool failed: {exc}") from exc
        return {"tool": "LanguageTool", "findings": [{"key": units[f.line - 1].key, **f.to_dict()}
                                                     for f in findings if 0 < f.line <= len(units)][:200]}


class TranslationMTTool(_TranslationTool):
    name = "translation_mt"
    read_only = False
    description = ("Local machine-translation DRAFTS with Argos Translate or OPUS-MT (CTranslate2) when installed "
                   "with the language pair (availability: action=status or doctor): of texts, or of a file's "
                   "untranslated singular units, written to a new copy in the outputs folder marked DRAFT. Runs "
                   "offline; refused when translation.mt_engine is none. Without an engine, translate yourself and "
                   "write with translation_apply.")
    input_schema = MT_SCHEMA
    operations = MT_OPERATIONS
    operation_key = "action"
    annotations = OFFLINE

    async def execute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.humanities.translation import formats, mt

        settings = translation_settings(context)
        if str(arguments.get("action") or "translate") == "status":
            return ToolResult(_json(mt.engines_status(settings.opus_mt_dir)))
        if settings.mt_engine == "none":
            return ToolResult.failure("machine translation is turned off (translation.mt_engine: none)")
        src = str(arguments.get("source_language") or "")
        tgt = str(arguments.get("target_language") or "")
        catalogue = None
        if arguments.get("path"):
            catalogue = await asyncio.to_thread(load, arguments, context)
            src, tgt = src or catalogue.source_language, tgt or catalogue.target_language
        if not src or not tgt:
            return ToolResult.failure("source_language and target_language are needed")
        wanted = str(arguments.get("engine") or settings.mt_engine or "auto")
        try:
            engine = mt.choose(src, tgt, wanted, settings.opus_mt_dir)
        except mt.MachineTranslationUnavailable as exc:
            keys = ["argostranslate"] if wanted == "argos" else ["ctranslate2", "sentencepiece", "opus_mt_models"] \
                if wanted == "opus_mt" else ["argostranslate", "ctranslate2", "sentencepiece", "opus_mt_models"]
            install = _require(context, keys)
            return ToolResult.failure(f"No local machine translation for {src}->{tgt}: {exc}.\n{install}\n"
                                      "Without it, translate yourself and write the result with translation_apply "
                                      "(it is marked DRAFT).".strip())
        label = {"argos": "Argos Translate", "opus_mt": "OPUS-MT (CTranslate2)"}[engine]
        if catalogue is None:
            texts = [str(t) for t in arguments.get("texts") or []]
            if not texts:
                return ToolResult.failure("texts or path is required")
            await context.status(f"{label}: {len(texts)} segment(s) {src}->{tgt}")
            drafts = await asyncio.to_thread(mt.translate, texts, src, tgt, engine, settings.opus_mt_dir)
            return ToolResult(DRAFT_NOTICE + f"\nEngine: {label} ({src}->{tgt})\n" + _json(
                [{"source": t, "draft": d.text, **({"placeholders_lost": d.lost} if d.lost else {})}
                 for t, d in zip(texts, drafts)]))
        units = [u for u in catalogue.translatable() if not u.translated and not u.plural]
        if not units:
            return ToolResult("Nothing to translate: every unit already has a translation.")
        await context.status(f"{label}: {len(units)} segment(s) {src}->{tgt}")
        drafts = await asyncio.to_thread(mt.translate, [u.source for u in units], src, tgt, engine,
                                         settings.opus_mt_dir)
        report = formats.apply(catalogue, {u.key: d.text for u, d in zip(units, drafts)}, draft=True)
        lost = {u.key: d.lost for u, d in zip(units, drafts) if d.lost}
        written = await asyncio.to_thread(formats.write, catalogue, _outputs(context), _stem(catalogue, arguments),
                                          tgt)
        return ToolResult(f"DRAFT: {report['applied']} segment(s) machine-translated with {label}, marked as drafts "
                          f"to review.\nWritten {written[0]}\n" + _json({"placeholder_problems":
                                                                        report["placeholder_problems"],
                                                                        "placeholders_lost": lost}),
                          files=written)


AGENT_TOOLS = (TranslationFileTool, TranslationApplyTool, TranslationMemoryTool, TranslationTermsTool,
               TranslationQATool, TranslationMTTool)
