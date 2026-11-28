"""
Input schemas and operation catalogues of the translation tools (engine/domains/humanities/translation/tools.py),
kept apart so the tool module stays small. Every default and limit here is the one tools.py applies.
"""

from __future__ import annotations

from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import OperationSpec

FORMAT_NAMES = ["xliff", "sdlxliff", "mqxliff", "po", "pot", "mo", "qt", "android", "strings", "xcstrings", "json",
                "yaml", "properties", "docx", "pptx", "xlsx", "odt", "odp", "ods", "srt", "vtt"]
STORE_NAME = "letters, digits, '.', '_' or '-', up to 64 characters"
QA_CHECKS = ["placeholders", "numbers", "untranslated", "terminology", "length", "spaces", "punctuation",
             "same_as_source", "capitals", "brackets", "repeated_word", "consistency"]

# Everything runs on this computer (formats, SQLite stores, Argos / OPUS-MT, the LanguageTool command line).
OFFLINE = ToolAnnotations(open_world_hint=False)
OFFLINE_READ = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)

PATH = {"type": "string", "description": "The file: .xlf/.xliff/.sdlxliff/.mqxliff, .po/.pot/.mo, Qt .ts, Android "
                                         "strings.xml, .strings, .xcstrings, .json, .yaml/.yml, .properties, .docx, "
                                         ".odt, .odp, .ods, .pptx, .xlsx, .srt, .vtt; or carlegid:<lang> for "
                                         "CarlEgid's own interface catalogue of that language"}
PATH_PROPERTIES = {
    "path": PATH,
    "target_path": {"type": "string", "description": "Monolingual files (.json, .yaml, .properties, strings.xml...): "
                                                     "the existing translation with the same keys, merged as targets"},
    "target_language": {"type": "string", "description": "Target language code, e.g. it, de-DE (unset: the one the "
                                                         "file declares)"},
    "format": {"type": "string", "enum": FORMAT_NAMES,
               "description": "Only when the extension is ambiguous (.xml: android / qt / xliff); unset = detected"},
}
SOURCE_LANGUAGE = {"type": "string", "description": "Source language code, e.g. en (unset: the one the file declares)"}
TARGET_LANGUAGE = {"type": "string", "description": "Target language code, e.g. it, de-DE"}

FILE_SCHEMA = {"type": "object", "properties": {
    **PATH_PROPERTIES,
    "show": {"type": "string", "enum": ["none", "untranslated", "drafts", "all"], "default": "none",
             "description": "Which units to list with their keys: none (statistics only), untranslated, drafts "
                            "(translated but not reviewed), all"},
    "offset": {"type": "integer", "default": 0, "description": "First listed unit (0-based; negative counts as 0)"},
    "limit": {"type": "integer", "default": 50, "description": "Units listed (clamped to 1-500)"}},
    "required": ["path"]}

APPLY_SCHEMA = {"type": "object", "properties": {
    **PATH_PROPERTIES,
    "translations": {
        "type": "object", "description": "{key: translation}; plurals as {key: {\"one\": ..., \"other\": ...}} (or a "
                                         "list of forms, by index for .po / Qt)",
        "additionalProperties": {"anyOf": [{"type": "string"},
                                           {"type": "object", "additionalProperties": {"type": "string"}},
                                           {"type": "array", "items": {"type": "string"}}]}},
    "reviewed": {"type": "boolean", "default": False,
                 "description": "true ONLY for text the user wrote or explicitly approved; false marks it DRAFT"},
    "from_xliff": {"type": "string", "description": "An XLIFF whose targets (unit ids = keys) are applied too"},
    "source_language": {"type": "string", "description": "export=xliff: the source language written in the XLIFF"},
    "export": {"type": "string", "enum": ["native", "xliff"], "default": "native",
               "description": "native: the file's own format; xliff: an XLIFF 1.2 for another CAT tool"},
    "keep_untranslated": {"type": "boolean", "default": False,
                          "description": "Monolingual files: write the source text for units without a translation"},
    "compile_mo": {"type": "boolean", "default": False,
                   "description": ".po: also write the compiled .mo (reviewed entries only)"}},
    "required": ["path"]}

_MEMORY = {"type": "string", "default": "main", "description": f"Memory name ({STORE_NAME})"}
_THRESHOLD = {"type": "integer", "minimum": 0, "maximum": 100,
              "description": "Lowest match score 0-100 (unset or 0: the translation.fuzzy_threshold setting, 75 out "
                             "of the box)"}
_LANGS = {"source_language": SOURCE_LANGUAGE, "target_language": TARGET_LANGUAGE}
MEMORY_OPERATIONS = {
    "list": OperationSpec("The memories with their statistics", {"type": "object", "properties": {}}),
    "stats": OperationSpec("Statistics of one memory", {"type": "object", "properties": {"memory": _MEMORY}}),
    "import": OperationSpec(
        "Store reviewed pairs from a .tmx, from a bilingual file's translated units, or from path + target_path "
        "(matched by key, or aligned sentence by sentence for documents / plain texts)",
        {"type": "object", "properties": {
            "memory": _MEMORY, "path": PATH, **_LANGS,
            "target_path": {"type": "string", "description": "The translation of path (same keys, or aligned text)"},
            "preview": {"type": "boolean", "default": False, "description": "Show the first pairs, store nothing"}},
         "required": ["path"]}),
    "add": OperationSpec("Store pairs the user reviewed", {"type": "object", "properties": {
        "memory": _MEMORY, **_LANGS,
        "pairs": {"type": "array", "items": {"type": "array", "items": {"type": "string"}},
                  "description": "[[source, target], ...] reviewed by the user"}}, "required": ["pairs"]}),
    "lookup": OperationSpec("Matches of source segments with their scores, best first", {"type": "object", "properties": {
        "memory": _MEMORY, **_LANGS, "threshold": _THRESHOLD,
        "segments": {"type": "array", "items": {"type": "string"},
                     "description": "Source sentences to look up (the first 100 are used)"}}, "required": ["segments"]}),
    "pretranslate": OperationSpec(
        "Fill a file's untranslated units from the memory into a copy in the outputs folder (fuzzy matches = DRAFT)",
        {"type": "object", "properties": {"memory": _MEMORY, **PATH_PROPERTIES, "source_language": SOURCE_LANGUAGE,
                                          "threshold": _THRESHOLD}, "required": ["path"]}),
    "export": OperationSpec("The pairs of one language direction as TMX 1.4 in the outputs folder",
                            {"type": "object", "properties": {"memory": _MEMORY, **_LANGS}}),
}

_TERMBASE = {"type": "string", "default": "main", "description": f"Term base name ({STORE_NAME})"}
TERMS_OPERATIONS = {
    "list": OperationSpec("The term bases with their statistics", {"type": "object", "properties": {}}),
    "import": OperationSpec("Add or update the terms of a TBX or CSV / TSV glossary", {"type": "object", "properties": {
        "termbase": _TERMBASE, **_LANGS,
        "path": {"type": "string", "description": "A .tbx, .csv or .tsv glossary (CSV: a header row naming the "
                                                  "languages)"}}, "required": ["path"]}),
    "add": OperationSpec("Add or update terms", {"type": "object", "properties": {
        "termbase": _TERMBASE, **_LANGS,
        "terms": {"type": "array", "items": {"type": "array", "items": {"type": "string"}},
                  "description": "[[source, target, status?, note?], ...]; status preferred | admitted | forbidden "
                                 "(another value counts as preferred)"}}, "required": ["terms"]}),
    "lookup": OperationSpec("The terms found in a source text with their approved translations (whole words, "
                            "inflected endings approximated)", {"type": "object", "properties": {
                                "termbase": _TERMBASE, **_LANGS,
                                "text": {"type": "string", "description": "The source text"}}, "required": ["text"]}),
    "show": OperationSpec("The entries of one language direction (first 500)",
                          {"type": "object", "properties": {"termbase": _TERMBASE, **_LANGS}}),
    "export": OperationSpec("The entries of one language direction as TBX or CSV in the outputs folder",
                            {"type": "object", "properties": {
                                "termbase": _TERMBASE, **_LANGS,
                                "format": {"type": "string", "enum": ["tbx", "csv"], "default": "tbx",
                                           "description": "Export format"}}}),
}

_QA_FILE = {**PATH_PROPERTIES, "source_language": SOURCE_LANGUAGE}
QA_OPERATIONS = {
    "check": OperationSpec("Per-segment and consistency checks of a translated file", {"type": "object", "properties": {
        **_QA_FILE,
        "termbase": {"type": "string", "description": f"Term base to check terminology against ({STORE_NAME})"},
        "max_length": {"type": "integer", "minimum": 0, "default": 0,
                       "description": "Length limit in characters for every segment (0 = none)"},
        "checks": {"type": "array", "items": {"type": "string", "enum": QA_CHECKS},
                   "description": "Only these checks (unset = all)"},
        "grammar": {"type": "boolean", "default": False,
                    "description": "Also run LanguageTool on the targets when it is installed"}},
        "required": ["path"]}),
    "sample": OperationSpec("Pick segments (translation.spot_check_segments) to back-translate",
                            {"type": "object", "properties": _QA_FILE, "required": ["path"]}),
    "back_check": OperationSpec(
        "Score back-translations against the source (similarity and numbers kept); low scores are flagged",
        {"type": "object", "properties": {
            **_QA_FILE,
            "back_translations": {"type": "object", "additionalProperties": {"type": "string"},
                                  "description": "{key: back-translation} for keys of this file"}},
         "required": ["path", "back_translations"]}),
    "carlegid": OperationSpec("Completeness and placeholder report of CarlEgid's own interface catalogues",
                              {"type": "object", "properties": {
                                  "languages": {"type": "array", "items": {"type": "string"},
                                                "description": "Language codes to report (unset = all)"}}}),
}

MT_OPERATIONS = {
    "status": OperationSpec("The local engines and language pairs installed", {"type": "object", "properties": {}}),
    "translate": OperationSpec(
        "DRAFT translations of texts, or of a file's untranslated units into a copy in the outputs folder",
        {"type": "object", "properties": {
            **PATH_PROPERTIES,
            "texts": {"type": "array", "items": {"type": "string"},
                      "description": "Texts to translate (when no path is given)"},
            "source_language": SOURCE_LANGUAGE,
            "engine": {"type": "string", "enum": ["auto", "argos", "opus_mt"],
                       "description": "Engine (unset: the translation.mt_engine setting; auto = the first installed "
                                      "one with the language pair)"}}}),
}


def flat_schema(operations: dict, default: str = "", required: tuple[str, ...] = ("action",)) -> dict:
    """The flat input schema of an action tool: the action enum and every operation's properties, all optional."""
    properties: dict = {}
    for spec in operations.values():
        properties.update(spec.args.get("properties") or {})
    action = {"type": "string", "enum": list(operations), "description": "What to do (one of the operations)"}
    if default:
        action["default"] = default
    return {"type": "object", "properties": {"action": action, **properties}, "required": list(required)}


MEMORY_SCHEMA = flat_schema(MEMORY_OPERATIONS)
TERMS_SCHEMA = flat_schema(TERMS_OPERATIONS)
QA_SCHEMA = flat_schema(QA_OPERATIONS, "check", ())
MT_SCHEMA = flat_schema(MT_OPERATIONS, "translate", ())
