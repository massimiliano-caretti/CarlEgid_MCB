"""
GNU gettext catalogues: PO / POT (text, read and write) and MO (binary, read and compiled).

PO parsing keeps every entry with its comments ("# " translator, "#." extracted, "#:" references, "#," flags,
"#|" previous msgid), msgctxt, msgid, msgid_plural and msgstr / msgstr[n]; obsolete entries ("#~") are kept as raw
lines and written back unchanged, never offered as units. The header entry (msgid "") gives the Language and
Plural-Forms. Unit keys: the msgid, or "[msgctxt] msgid" when the entry has a context.

Writing regenerates the file from the parsed entries: a draft gets the "fuzzy" flag (the gettext way of saying
"to review": msgfmt leaves fuzzy entries out of the MO), a reviewed translation loses it. A POT written as a PO gets
the target Language in its header. compile_mo() writes the MO of the translated, NON-fuzzy entries only (like
msgfmt), so a draft never reaches a running program.
"""

from __future__ import annotations

import re
import struct
from dataclasses import dataclass, field

from engine.domains.humanities.translation.units import MAX_UNITS, Catalogue, TranslationFormatError, Unit

MAX_PO_BYTES = 64 * 1024 * 1024
KEYWORD = re.compile(r'^(msgctxt|msgid_plural|msgid|msgstr(?:\[(\d+)\])?)\s+"(.*)"\s*$')
CONTINUATION = re.compile(r'^"(.*)"\s*$')
ESCAPES = {"n": "\n", "t": "\t", "r": "\r", '"': '"', "\\": "\\", "a": "\a", "b": "\b", "f": "\f", "v": "\v"}


def unescape(text: str) -> str:
    return re.sub(r'\\(.)', lambda m: ESCAPES.get(m.group(1), "\\" + m.group(1)), text)


def escape(text: str) -> str:
    return (text.replace("\\", "\\\\").replace('"', '\\"').replace("\t", "\\t").replace("\r", "\\r")
            .replace("\n", "\\n"))


@dataclass
class Entry:
    comments: list[str] = field(default_factory=list)       # every "#" line except flags, in order
    flags: list[str] = field(default_factory=list)
    msgctxt: str | None = None
    msgid: str = ""
    msgid_plural: str | None = None
    msgstr: dict[int, str] = field(default_factory=dict)
    obsolete: list[str] = field(default_factory=list)       # raw "#~" lines (an obsolete entry)
    keyed: bool = False                                      # False: comment lines only (kept, never a unit)

    @property
    def is_header(self) -> bool:
        return self.keyed and not self.obsolete and self.msgid == "" and self.msgctxt is None

    @property
    def key(self) -> str:
        return f"[{self.msgctxt}] {self.msgid}" if self.msgctxt is not None else self.msgid


def parse_po(text: str) -> list[Entry]:
    if len(text) > MAX_PO_BYTES:
        raise TranslationFormatError("PO file too large")
    entries: list[Entry] = []
    entry = Entry()
    current: tuple[str, int] | None = None
    started = False

    def flush():
        nonlocal entry, current, started
        if started:
            entries.append(entry)
        entry, current, started = Entry(), None, False

    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line:
            flush()
            continue
        if line.startswith("#~"):
            if started and (entry.msgstr or current):
                flush()
            entry.obsolete.append(raw)
            started = True
            continue
        if line.startswith("#"):
            if started and (entry.msgstr or current):           # comments of the next entry without a blank line
                flush()
            if line.startswith("#,"):
                entry.flags += [flag.strip() for flag in line[2:].split(",") if flag.strip()]
            else:
                entry.comments.append(raw.rstrip())
            started = True
            continue
        match = KEYWORD.match(line)
        if match:
            keyword, index, value = match.group(1), match.group(2), unescape(match.group(3))
            if keyword in ("msgctxt", "msgid") and (entry.msgstr or (keyword == "msgctxt" and entry.msgid)):
                flush()
            started = entry.keyed = True
            if keyword == "msgctxt":
                entry.msgctxt, current = value, ("msgctxt", 0)
            elif keyword == "msgid":
                entry.msgid, current = value, ("msgid", 0)
            elif keyword == "msgid_plural":
                entry.msgid_plural, current = value, ("msgid_plural", 0)
            else:
                slot = int(index) if index is not None else 0
                entry.msgstr[slot] = value
                current = ("msgstr", slot)
            continue
        match = CONTINUATION.match(line)
        if match and current:
            value = unescape(match.group(1))
            name, slot = current
            if name == "msgstr":
                entry.msgstr[slot] += value
            else:
                setattr(entry, name, (getattr(entry, name) or "") + value)
            continue
        raise TranslationFormatError(f"PO line {number} not understood: {raw[:80]!r}")
    flush()
    if len(entries) > MAX_UNITS:
        raise TranslationFormatError("too many entries")
    return entries


def header_fields(entries: list[Entry]) -> dict[str, str]:
    for entry in entries:
        if entry.is_header:
            fields = {}
            for line in entry.msgstr.get(0, "").splitlines():
                name, _, value = line.partition(":")
                if name.strip():
                    fields[name.strip()] = value.strip()
            return fields
    return {}


def catalogue_from_po(text: str, fmt: str = "po") -> Catalogue:
    entries = parse_po(text)
    header = header_fields(entries)
    units = []
    for entry in entries:
        if entry.obsolete or not entry.keyed or entry.is_header:
            continue
        notes = [c[2:].strip() for c in entry.comments if c.startswith(("#.", "# ")) or c == "#"]
        refs = [c[2:].strip() for c in entry.comments if c.startswith("#:")]
        unit = Unit(entry.key, entry.msgid, note="\n".join(n for n in notes if n), context=" ".join(refs),
                    draft="fuzzy" in entry.flags, state="fuzzy" if "fuzzy" in entry.flags else "")
        if entry.msgid_plural is not None:
            unit.plural = {"one": entry.msgid, "other": entry.msgid_plural}
            unit.target_plural = {str(i): v for i, v in sorted(entry.msgstr.items())}
            unit.target = None
        else:
            unit.target = entry.msgstr.get(0) or None
        units.append(unit)
    language = header.get("Language", "")
    return Catalogue(fmt, units, "", language, extra={"entries": entries, "header": header})


def _po_string(keyword: str, value: str) -> list[str]:
    if "\n" in value[:-1]:
        parts = [escape(part) for part in re.findall(r"[^\n]*\n|[^\n]+$", value)]
        return [f'{keyword} ""'] + [f'"{part}"' for part in parts]
    return [f'{keyword} "{escape(value)}"']


def write_po(catalogue: Catalogue, target_language: str = "") -> str:
    entries: list[Entry] = catalogue.extra["entries"]
    by_key = {unit.key: unit for unit in catalogue.units}
    lines: list[str] = []
    for entry in entries:
        if entry.obsolete or not entry.keyed:
            lines += entry.comments + entry.obsolete + [""]
            continue
        flags = list(entry.flags)
        msgstr = dict(entry.msgstr)
        if entry.is_header:
            msgstr[0] = _header_with_language(msgstr.get(0, ""), target_language)
        else:
            unit = by_key.get(entry.key)
            if unit is not None:
                if entry.msgid_plural is not None:
                    if unit.target_plural:
                        msgstr = {int(k): v for k, v in unit.target_plural.items() if str(k).isdigit()}
                elif unit.target is not None:
                    msgstr = {0: unit.target}
                flags = [f for f in flags if f != "fuzzy"]
                if unit.draft and unit.translated:
                    flags.insert(0, "fuzzy")
        lines += entry.comments
        if flags:
            lines.append("#, " + ", ".join(flags))
        if entry.msgctxt is not None:
            lines += _po_string("msgctxt", entry.msgctxt)
        lines += _po_string("msgid", entry.msgid)
        if entry.msgid_plural is not None:
            lines += _po_string("msgid_plural", entry.msgid_plural)
            for index in sorted(msgstr) or [0, 1]:
                lines += _po_string(f"msgstr[{index}]", msgstr.get(index, ""))
        else:
            lines += _po_string("msgstr", msgstr.get(0, ""))
        lines.append("")
    return "\n".join(lines).rstrip("\n") + "\n"


# Plural-Forms of the target languages (the gettext manual's table); a language not here gets no Plural-Forms line
# rather than the POT placeholder, so the catalogue still loads (gettext then uses n != 1)
PLURAL_FORMS = {
    **dict.fromkeys(("en", "it", "de", "nl", "sv", "da", "no", "nb", "nn", "fi", "es", "pt", "el", "hu", "bg",
                     "et", "eu", "ca", "gl", "he", "eo", "af", "sq"), "nplurals=2; plural=(n != 1);"),
    **dict.fromkeys(("fr", "pt_BR", "tr", "hy"), "nplurals=2; plural=(n > 1);"),
    **dict.fromkeys(("ja", "zh", "ko", "vi", "th", "id", "ms"), "nplurals=1; plural=0;"),
    **dict.fromkeys(("ru", "uk", "be", "sr", "hr", "bs"),
                    "nplurals=3; plural=(n%10==1 && n%100!=11 ? 0 : n%10>=2 && n%10<=4 && (n%100<10 || n%100>=20) "
                    "? 1 : 2);"),
    **dict.fromkeys(("cs", "sk"), "nplurals=3; plural=(n==1) ? 0 : (n>=2 && n<=4) ? 1 : 2;"),
    "pl": "nplurals=3; plural=(n==1 ? 0 : n%10>=2 && n%10<=4 && (n%100<10 || n%100>=20) ? 1 : 2);",
    "ro": "nplurals=3; plural=(n==1 ? 0 : (n==0 || (n%100 > 0 && n%100 < 20)) ? 1 : 2);",
    "lt": "nplurals=3; plural=(n%10==1 && n%100!=11 ? 0 : n%10>=2 && (n%100<10 || n%100>=20) ? 1 : 2);",
    "lv": "nplurals=3; plural=(n%10==1 && n%100!=11 ? 0 : n != 0 ? 1 : 2);",
    "sl": "nplurals=4; plural=(n%100==1 ? 0 : n%100==2 ? 1 : n%100==3 || n%100==4 ? 2 : 3);",
    "ga": "nplurals=5; plural=(n==1 ? 0 : n==2 ? 1 : n<7 ? 2 : n<11 ? 3 : 4);",
    "ar": "nplurals=6; plural=(n==0 ? 0 : n==1 ? 1 : n==2 ? 2 : n%100>=3 && n%100<=10 ? 3 : n%100>=11 ? 4 : 5);",
}


def plural_forms(language: str) -> str:
    code = language.replace("-", "_")
    return PLURAL_FORMS.get(code) or PLURAL_FORMS.get(code.split("_")[0], "")


def _header_with_language(header: str, language: str) -> str:
    """The header of the written PO / compiled MO: the target Language, and the placeholders a POT keeps
    ("charset=CHARSET", "Plural-Forms: nplurals=INTEGER; plural=EXPRESSION;") replaced by UTF-8 (the PO is written
    in UTF-8) and the target language's plural forms, or the Plural-Forms line dropped when the language is not
    known: with them the MO could not be loaded (review 2026-10-29)."""
    header = re.sub(r"charset=CHARSET\b", "charset=UTF-8", header)
    if re.search(r"^Plural-Forms:.*(INTEGER|EXPRESSION)", header, re.MULTILINE):
        forms = plural_forms(language)
        header = re.sub(r"^Plural-Forms:.*(?:\n|$)", f"Plural-Forms: {forms}\n" if forms else "", header, count=1,
                        flags=re.MULTILINE)
    if not language:
        return header
    if re.search(r"^Language:.*$", header, re.MULTILINE):
        return re.sub(r"^Language:.*$", f"Language: {language}", header, count=1, flags=re.MULTILINE)
    return header + ("" if header.endswith("\n") or not header else "\n") + f"Language: {language}\n"


# --------------------------------------------------------------------------- #
# MO
# --------------------------------------------------------------------------- #

def read_mo(data: bytes) -> Catalogue:
    if len(data) < 28:
        raise TranslationFormatError("not an MO file (too short)")
    magic = struct.unpack("<I", data[:4])[0]
    order = "<" if magic == 0x950412DE else ">" if struct.unpack(">I", data[:4])[0] == 0x950412DE else ""
    if not order:
        raise TranslationFormatError("not an MO file (bad magic number)")
    _revision, count, originals, translations = struct.unpack(order + "4I", data[4:20])
    if count > MAX_UNITS or originals + 8 * count > len(data) or translations + 8 * count > len(data):
        raise TranslationFormatError("MO file damaged (table outside the file)")
    units, header = [], {}
    for index in range(count):
        length, offset = struct.unpack(order + "2I", data[originals + 8 * index:originals + 8 * index + 8])
        tlength, toffset = struct.unpack(order + "2I", data[translations + 8 * index:translations + 8 * index + 8])
        if offset + length > len(data) or toffset + tlength > len(data):
            raise TranslationFormatError("MO file damaged (string outside the file)")
        original = data[offset:offset + length].decode("utf-8", errors="replace")
        translated = data[toffset:toffset + tlength].decode("utf-8", errors="replace")
        context = None
        if "\x04" in original:
            context, original = original.split("\x04", 1)
        if original == "" and context is None:
            header = {k.strip(): v.strip() for k, _, v in (line.partition(":") for line in translated.splitlines())}
            continue
        key = f"[{context}] {original.split(chr(0))[0]}" if context is not None else original.split("\x00")[0]
        if "\x00" in original:
            one, other = original.split("\x00", 1)
            forms = translated.split("\x00")
            units.append(Unit(key, one, plural={"one": one, "other": other},
                              target_plural={str(i): form for i, form in enumerate(forms)}))
        else:
            units.append(Unit(key, original, translated))
    return Catalogue("mo", units, "", header.get("Language", ""), extra={"header": header})


def compile_mo(catalogue: Catalogue, target_language: str = "") -> bytes:
    """The MO of the translated, reviewed entries (drafts left out, like msgfmt with fuzzy entries)."""
    pairs: dict[bytes, bytes] = {}
    entries: list[Entry] = catalogue.extra.get("entries") or []
    language = target_language or catalogue.target_language
    header = next((_header_with_language(e.msgstr.get(0, ""), language) for e in entries if e.is_header),
                  f"Content-Type: text/plain; charset=UTF-8\nLanguage: {language}\n")
    pairs[b""] = header.encode("utf-8")
    contexts = {e.key: e.msgctxt for e in entries}
    for unit in catalogue.units:
        if not unit.translated or unit.draft:
            continue
        context = contexts.get(unit.key)
        prefix = (context + "\x04") if context is not None else ""
        if unit.plural:
            original = prefix + unit.plural.get("one", unit.source) + "\x00" + unit.plural.get("other", "")
            forms = [unit.target_plural[k] for k in sorted(unit.target_plural, key=lambda k: int(k))
                     if str(k).isdigit()]
            translated = "\x00".join(forms)
        else:
            original, translated = prefix + unit.source, unit.target or ""
        pairs[original.encode("utf-8")] = translated.encode("utf-8")
    keys = sorted(pairs)
    count = len(keys)
    originals_at = 28
    translations_at = originals_at + 8 * count
    data_at = translations_at + 8 * count
    blob, table_o, table_t = bytearray(), [], []
    for key in keys:
        table_o.append((len(key), data_at + len(blob)))
        blob += key + b"\x00"
    for key in keys:
        value = pairs[key]
        table_t.append((len(value), data_at + len(blob)))
        blob += value + b"\x00"
    out = bytearray(struct.pack("<7I", 0x950412DE, 0, count, originals_at, translations_at, 0, 0))
    for length, offset in table_o + table_t:
        out += struct.pack("<2I", length, offset)
    return bytes(out + blob)
