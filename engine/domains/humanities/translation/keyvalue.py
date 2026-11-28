"""
Key / value localisation files: iOS / macOS .strings and .xcstrings (String Catalogs), JSON and YAML i18n files,
Java .properties.

Monolingual files (.strings, JSON, YAML, .properties) hold one language: the units' source is the value of the file
read; a target-language file is written with the same keys in the same order and the same structure (nested JSON /
YAML objects kept; a Rails-style root language key such as "en:" becomes the target language). Untranslated keys are
left out by default (the app falls back to its source language), or kept with the source text when asked.

  .strings      "key" = "value"; with /* */ and // comments (the comment above a key is its note); UTF-8 or UTF-16
                with BOM; escapes \\" \\\\ \\n \\t \\r \\Uxxxx
  .xcstrings    JSON String Catalog: strings.<key>.localizations.<lang>.stringUnit {state, value}, plural variations
                (variations.plural.<category>.stringUnit); the source is the source language's value, else the key;
                written targets get state "translated", drafts "needs_review"
  JSON / YAML   nested objects flattened to dotted keys (arrays: key[0]); only string values are units
  .properties   key=value / key: value / key value, "\\" line continuations, # and ! comments, \\uXXXX escapes;
                written in UTF-8, or with \\uXXXX escapes when the source file used them (Java 8 and older)
"""

from __future__ import annotations

import copy
import json
import re

from engine.domains.humanities.translation.units import MAX_UNITS, Catalogue, TranslationFormatError, Unit

MAX_BYTES = 64 * 1024 * 1024
LANGUAGE_CODE = re.compile(r"^[a-z]{2,3}(?:[-_][A-Za-z0-9]{2,8})*$")


def decode(data: bytes) -> str:
    if len(data) > MAX_BYTES:
        raise TranslationFormatError("file too large")
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    return data.decode("utf-8-sig", errors="replace")


# --------------------------------------------------------------------------- #
# .strings
# --------------------------------------------------------------------------- #

STRINGS_ENTRY = re.compile(r'"((?:[^"\\]|\\.)*)"\s*=\s*"((?:[^"\\]|\\.)*)"\s*;')
STRINGS_TOKEN = re.compile(r'/\*.*?\*/|//[^\n]*|"(?:[^"\\]|\\.)*"\s*=\s*"(?:[^"\\]|\\.)*"\s*;|\S', re.DOTALL)


def _strings_unescape(text: str) -> str:
    def one(match: re.Match) -> str:
        code = match.group(1)
        if code[0] in "Uu":
            return chr(int(code[1:], 16))
        return {"n": "\n", "t": "\t", "r": "\r"}.get(code, code)

    return re.sub(r"\\([Uu][0-9A-Fa-f]{4}|.)", one, text)


def _strings_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\t", "\\t")


def read_strings(data: bytes) -> Catalogue:
    text = decode(data)
    units, note = [], ""
    for match in STRINGS_TOKEN.finditer(text):
        token = match.group(0)
        if token.startswith("/*"):
            note = token[2:-2].strip()
        elif token.startswith("//"):
            note = token[2:].strip()
        elif token.startswith('"'):
            entry = STRINGS_ENTRY.match(token)
            units.append(Unit(_strings_unescape(entry.group(1)), _strings_unescape(entry.group(2)), note=note))
            note = ""
        else:
            raise TranslationFormatError(f".strings file not understood near {text[match.start():][:60]!r}")
        if len(units) > MAX_UNITS:
            raise TranslationFormatError("too many entries")
    return Catalogue("strings", units, bilingual=False, has_states=False)


def write_strings(catalogue: Catalogue, keep_untranslated: bool = False) -> bytes:
    lines = []
    for unit in catalogue.units:
        value = unit.target if unit.translated else (unit.source if keep_untranslated else None)
        if value is None:
            continue
        if unit.note:
            lines.append(f"/* {unit.note.replace('*/', '* /')} */")
        lines.append(f'"{_strings_escape(unit.key)}" = "{_strings_escape(value)}";')
        lines.append("")
    return "\n".join(lines).encode("utf-8")


# --------------------------------------------------------------------------- #
# .xcstrings
# --------------------------------------------------------------------------- #

def read_xcstrings(data: bytes, target_language: str = "") -> Catalogue:
    try:
        document = json.loads(decode(data))
    except json.JSONDecodeError as exc:
        raise TranslationFormatError(f"not a String Catalog (JSON error: {exc})") from exc
    if not isinstance(document, dict) or not isinstance(document.get("strings"), dict):
        raise TranslationFormatError("not a String Catalog (no \"strings\" object)")
    source_language = str(document.get("sourceLanguage") or "en")
    languages = sorted({lang for entry in document["strings"].values() if isinstance(entry, dict)
                        for lang in (entry.get("localizations") or {})} - {source_language})
    target = target_language or (languages[0] if len(languages) == 1 else "")
    units = []
    for key, entry in document["strings"].items():
        entry = entry if isinstance(entry, dict) else {}
        localizations = entry.get("localizations") or {}
        source_loc = localizations.get(source_language) or {}
        source = ((source_loc.get("stringUnit") or {}).get("value")) or key
        source_plural = _xc_plural(source_loc)
        unit = Unit(key, source, note=str(entry.get("comment") or ""),
                    translatable=entry.get("shouldTranslate", True) is not False)
        if source_plural:
            unit.plural = source_plural
        target_loc = localizations.get(target) or {}
        string_unit = target_loc.get("stringUnit") or {}
        unit.state = str(string_unit.get("state") or "")
        unit.target = string_unit.get("value") or None
        unit.target_plural = _xc_plural(target_loc)
        unit.draft = unit.state == "needs_review" and unit.translated
        units.append(unit)
    return Catalogue("xcstrings", units, source_language, target,
                     extra={"document": document, "languages": languages})


def _xc_plural(localization: dict) -> dict[str, str]:
    plural = ((localization.get("variations") or {}).get("plural")) or {}
    return {category: str((form.get("stringUnit") or {}).get("value") or "")
            for category, form in plural.items() if isinstance(form, dict)}


def write_xcstrings(catalogue: Catalogue, target_language: str = "") -> bytes:
    language = target_language or catalogue.target_language
    if not language:
        raise TranslationFormatError("a String Catalog holds several languages: say which target_language to write")
    document = copy.deepcopy(catalogue.extra["document"])
    by_key = {unit.key: unit for unit in catalogue.units}
    for key, entry in document["strings"].items():
        unit = by_key.get(key)
        if unit is None or not unit.translated or not isinstance(entry, dict):
            continue
        state = "needs_review" if unit.draft else "translated"
        localization = entry.setdefault("localizations", {}).setdefault(language, {})
        if unit.target_plural:
            localization.pop("stringUnit", None)
            localization["variations"] = {"plural": {category: {"stringUnit": {"state": state, "value": value}}
                                                     for category, value in unit.target_plural.items()}}
        else:
            localization["stringUnit"] = {"state": state, "value": unit.target}
    return (json.dumps(document, ensure_ascii=False, indent=2, separators=(",", " : ")) + "\n").encode("utf-8")


# --------------------------------------------------------------------------- #
# JSON / YAML
# --------------------------------------------------------------------------- #

def _flatten(value, path: tuple, out: list) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            _flatten(item, path + (str(key),), out)
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _flatten(item, path + (index,), out)
    elif isinstance(value, str):
        out.append((path, value))
    if len(out) > MAX_UNITS:
        raise TranslationFormatError("too many strings")


def _key(path: tuple) -> str:
    text = ""
    for part in path:
        text += f"[{part}]" if isinstance(part, int) else (f".{part}" if text else str(part))
    return text


def _tree_catalogue(document, fmt: str) -> Catalogue:
    root_language = ""
    if isinstance(document, dict) and len(document) == 1:
        (only, inside), = document.items()
        if isinstance(only, str) and LANGUAGE_CODE.match(only) and isinstance(inside, dict):
            root_language, document = only, inside
    pairs: list = []
    _flatten(document, (), pairs)
    units = [Unit(_key(path), value) for path, value in pairs]
    return Catalogue(fmt, units, root_language, bilingual=False, has_states=False,
                     extra={"document": document, "paths": {_key(p): p for p, _ in pairs},
                            "root_language": root_language})


def read_json(data: bytes) -> Catalogue:
    try:
        return _tree_catalogue(json.loads(decode(data)), "json")
    except json.JSONDecodeError as exc:
        raise TranslationFormatError(f"JSON error: {exc}") from exc


def read_yaml(data: bytes) -> Catalogue:
    import yaml

    try:
        return _tree_catalogue(yaml.safe_load(decode(data)), "yaml")
    except yaml.YAMLError as exc:
        raise TranslationFormatError(f"YAML error: {exc}") from exc


def _rebuild(catalogue: Catalogue, keep_untranslated: bool):
    by_key = {unit.key: unit for unit in catalogue.units}

    def walk(value, path: tuple):
        if isinstance(value, dict):
            out = {}
            for key, item in value.items():
                rebuilt = walk(item, path + (str(key),))
                if rebuilt is not None:
                    out[key] = rebuilt
            return out if out or not value else None
        if isinstance(value, list):
            items = [walk(item, path + (index,)) for index, item in enumerate(value)]
            return items if all(i is not None for i in items) else None
        if isinstance(value, str):
            unit = by_key.get(_key(path))
            if unit is not None and unit.translated:
                return unit.target
            return value if keep_untranslated else None
        return copy.deepcopy(value)

    return walk(catalogue.extra["document"], ()) or {}


def write_tree(catalogue: Catalogue, target_language: str = "", keep_untranslated: bool = False) -> bytes:
    document = _rebuild(catalogue, keep_untranslated)
    if catalogue.extra.get("root_language"):
        document = {target_language or catalogue.extra["root_language"]: document}
    if catalogue.format == "yaml":
        import yaml

        return yaml.safe_dump(document, allow_unicode=True, sort_keys=False, width=1000).encode("utf-8")
    if catalogue.extra.get("minified"):                     # CarlEgid's interface catalogues: one line
        return json.dumps(document, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return (json.dumps(document, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


# --------------------------------------------------------------------------- #
# .properties
# --------------------------------------------------------------------------- #

def _properties_unescape(text: str) -> str:
    def one(match: re.Match) -> str:
        code = match.group(1)
        if code[0] == "u":
            return chr(int(code[1:], 16))
        return {"n": "\n", "t": "\t", "r": "\r", "f": "\f"}.get(code, code)

    return re.sub(r"\\(u[0-9A-Fa-f]{4}|.)", one, text)


def _properties_escape(text: str, key: bool = False, ascii_only: bool = False) -> str:
    out = text.replace("\\", "\\\\").replace("\n", "\\n").replace("\t", "\\t").replace("\r", "\\r")
    if key:
        out = re.sub(r"([=: #!])", r"\\\1", out)
    elif out.startswith(" "):
        out = "\\" + out
    if ascii_only:
        out = "".join(c if ord(c) < 128 else f"\\u{ord(c):04x}" for c in out)
    return out


def read_properties(data: bytes) -> Catalogue:
    text = decode(data) if not data.startswith(b"\xef\xbb\xbf") else data[3:].decode("utf-8", errors="replace")
    try:
        text.encode("ascii")
        ascii_escaped = "\\u" in text
    except UnicodeEncodeError:
        ascii_escaped = False
    units, note, logical = [], [], ""
    for raw in text.splitlines():
        line = raw.lstrip()
        if not logical and (not line or line[0] in "#!"):
            if line and line[0] in "#!":
                note.append(line[1:].strip())
            else:
                note = []
            continue
        if re.search(r"(?<!\\)(?:\\\\)*\\$", line):
            logical += line[:-1]
            continue
        logical += line
        match = re.match(r"((?:[^\\=: \t]|\\.)*)\s*[=:]?\s*(.*)$", logical, re.DOTALL)
        key, value = match.group(1), match.group(2)
        units.append(Unit(_properties_unescape(key), _properties_unescape(value), note=" ".join(note)))
        note, logical = [], ""
        if len(units) > MAX_UNITS:
            raise TranslationFormatError("too many entries")
    return Catalogue("properties", units, bilingual=False, has_states=False, extra={"ascii": ascii_escaped})


def write_properties(catalogue: Catalogue, keep_untranslated: bool = False) -> bytes:
    ascii_only = bool(catalogue.extra.get("ascii"))
    lines = []
    for unit in catalogue.units:
        value = unit.target if unit.translated else (unit.source if keep_untranslated else None)
        if value is None:
            continue
        if unit.note:
            lines.append("# " + unit.note)
        lines.append(f"{_properties_escape(unit.key, True, ascii_only)}={_properties_escape(value, False, ascii_only)}")
    return ("\n".join(lines) + "\n").encode("utf-8")
