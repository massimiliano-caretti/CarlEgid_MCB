"""
XML localisation formats: XLIFF 1.2 (+ SDL Trados .sdlxliff and memoQ .mqxliff, read), XLIFF 2.0 / 2.1, Qt Linguist
.ts and Android strings.xml.

Untrusted XML goes through engine/knowledge/format_safety.check_xml (entity declarations refused) and is parsed with
comments kept; the namespace prefixes of the file are registered again before writing, so a written file keeps
"xliff:" / "sdl:" instead of "ns0:". Inline markup inside a segment (XLIFF <g>, <x/>, <ph>, <pc>, Android <b>,
<xliff:g>) is shown as XML text without namespaces ("<g id=\"1\">bold</g>") so that placeholders.check() compares
it, and parsed back into elements when a target is written; a target that is not well-formed XML is written as plain
text (escaped), never dropped.

Writers change a copy of the parsed tree: only the targets of the units given and their state / draft marking.
"""

from __future__ import annotations

import copy
import io
import re
from xml.etree import ElementTree as ET

from engine.domains.humanities.translation.units import MAX_UNITS, Catalogue, TranslationFormatError, Unit

XLIFF12 = "urn:oasis:names:tc:xliff:document:1.2"
XLIFF20 = "urn:oasis:names:tc:xliff:document:2.0"
SDL = "http://sdl.com/FileTypes/SdlXliff/1.0"
DRAFT_SUBSTATE = "carlegid:draft"


def _local(tag) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _ns(tag: str) -> str:
    return tag[1:].split("}", 1)[0] if tag.startswith("{") else ""


def parse(data: bytes) -> tuple[ET.Element, dict[str, str]]:
    """Root with comments kept, and the namespace prefixes declared in the file."""
    from engine.formats.common.safety import check_xml

    raw = check_xml(data)
    prefixes: dict[str, str] = {}
    try:
        for _event, (prefix, uri) in ET.iterparse(io.BytesIO(raw), events=("start-ns",)):
            prefixes.setdefault(prefix, uri)
        root = ET.fromstring(raw, ET.XMLParser(target=ET.TreeBuilder(insert_comments=True)))
    except (ET.ParseError, LookupError) as exc:              # LookupError: an unknown encoding in the declaration
        raise TranslationFormatError(f"not well-formed XML: {exc}") from exc
    return root, prefixes


DEFAULT_PREFIX = "carlegiddefault"


def to_text(root: ET.Element, prefixes: dict[str, str]) -> str:
    """The element as XML text with the file's own prefixes (and its default namespace without a prefix).

    ElementTree's default_namespace option refuses unprefixed attributes, so the default namespace is written with a
    temporary prefix that is removed afterwards; the global prefix registry is restored, nothing leaks."""
    saved = dict(ET._namespace_map)
    try:
        for prefix, uri in prefixes.items():
            if prefix and not re.match(r"ns\d+$", prefix):
                try:
                    ET.register_namespace(prefix, uri)
                except ValueError:
                    pass
        default = prefixes.get("")
        if default:
            ET.register_namespace(DEFAULT_PREFIX, default)
        text = ET.tostring(root, encoding="unicode")
    finally:
        ET._namespace_map.clear()
        ET._namespace_map.update(saved)
    if default:
        text = re.sub(rf"<(/?){DEFAULT_PREFIX}:", r"<\1", text)
        text = text.replace(f"xmlns:{DEFAULT_PREFIX}=", "xmlns=")
    return text


def serialise(root: ET.Element, prefixes: dict[str, str]) -> bytes:
    return ('<?xml version="1.0" encoding="UTF-8"?>\n' + to_text(root, prefixes) + "\n").encode("utf-8")


def inner(element: ET.Element, prefixes: dict[str, str] | None = None) -> str:
    """The content of an element as text with inline markup: elements of the element's own namespace by local name,
    the others with the file's prefix ("xliff:g" in an Android file)."""
    by_uri = {uri: prefix for prefix, uri in (prefixes or {}).items() if prefix}
    home = _ns(element.tag)
    parts = [_escape(element.text or "")]
    for child in element:
        if child.tag is ET.Comment:
            parts.append(_escape(child.tail or ""))
            continue
        attributes = "".join(f' {_local(k)}="{_escape(v, True)}"' for k, v in child.attrib.items())
        uri = _ns(child.tag)
        name = _local(child.tag) if uri == home or uri not in by_uri else f"{by_uri[uri]}:{_local(child.tag)}"
        body = inner(child, prefixes)
        parts.append(f"<{name}{attributes}>{body}</{name}>" if body or len(child) else f"<{name}{attributes}/>")
        parts.append(_escape(child.tail or ""))
    return "".join(parts)


def plain(element: ET.Element) -> str:
    return "".join(element.itertext())


def _escape(text: str, attribute: bool = False) -> str:
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return text.replace('"', "&quot;") if attribute else text


def set_inner(element: ET.Element, markup: str, namespace: str = "", prefixes: dict[str, str] | None = None) -> None:
    """Replace the content of element with markup (inline elements in namespace, "p:name" in the file's prefixes);
    markup that is not well-formed becomes plain text."""
    for child in list(element):
        element.remove(child)
    element.text = None
    declarations = "".join(f' xmlns:{prefix}="{_escape(uri, True)}"' for prefix, uri in (prefixes or {}).items()
                           if prefix)
    default = f' xmlns="{_escape(namespace, True)}"' if namespace else ""
    try:
        fragment = ET.fromstring(f"<wrap{default}{declarations}>{markup}</wrap>")
    except ET.ParseError:
        element.text = markup
        return
    element.text = fragment.text
    for child in fragment:
        element.append(child)


def _int(value: str | None) -> int:
    try:
        return int(value or 0)
    except ValueError:
        return 0


# --------------------------------------------------------------------------- #
# XLIFF 1.2 (and the .sdlxliff / .mqxliff flavours)
# --------------------------------------------------------------------------- #

def read_xliff(data: bytes, fmt: str = "xliff") -> Catalogue:
    root, prefixes = parse(data)
    if _local(root.tag) != "xliff":
        raise TranslationFormatError("not an XLIFF file (root element is not <xliff>)")
    version = root.get("version", "")
    if version.startswith("2") or _ns(root.tag) == XLIFF20:
        return _read_xliff2(root, prefixes)
    units: list[Unit] = []
    files = [f for f in root.iter() if _local(f.tag) == "file"]
    source_language = files[0].get("source-language", "") if files else ""
    target_language = files[0].get("target-language", "") if files else ""
    for tu in root.iter():
        if _local(tu.tag) != "trans-unit":
            continue
        if len(units) > MAX_UNITS:
            raise TranslationFormatError("too many units")
        key = tu.get("id", str(len(units) + 1))
        children = {_local(c.tag): c for c in tu if c.tag is not ET.Comment}
        note = "\n".join(plain(c) for c in tu if _local(c.tag) == "note")
        translatable = tu.get("translate", "yes") != "no"
        limit = _int(tu.get("maxwidth")) if tu.get("size-unit", "char") == "char" else 0
        seg_source = children.get("seg-source")
        segments = [m for m in seg_source.iter() if _local(m.tag) == "mrk" and m.get("mtype") == "seg"] \
            if seg_source is not None else []
        target = children.get("target")
        if segments:                                       # Trados / memoQ: one unit per <mrk mtype="seg">
            target_marks = {m.get("mid"): m for m in (target.iter() if target is not None else [])
                            if _local(m.tag) == "mrk" and m.get("mtype") == "seg"}
            for mark in segments:
                mid = mark.get("mid", "")
                found = target_marks.get(mid)
                text = inner(found, prefixes) if found is not None else None
                units.append(Unit(f"{key}/{mid}", inner(mark, prefixes), text or None, note=note, max_length=limit,
                                  translatable=translatable))
            continue
        source = children.get("source")
        state = target.get("state", "") if target is not None else ""
        draft = target is not None and (target.get("state-qualifier", "") in ("leveraged-mt", "mt-suggestion")
                                        or state.startswith("needs-review"))
        units.append(Unit(key, inner(source, prefixes) if source is not None else "",
                          (inner(target, prefixes) or None) if target is not None else None, note=note, max_length=limit,
                          state=state, draft=draft, translatable=translatable, context=tu.get("resname", "")))
    return Catalogue(fmt, units, source_language, target_language,
                     extra={"root": root, "prefixes": prefixes, "version": "1.2"})


def write_xliff(catalogue: Catalogue, target_language: str = "") -> bytes:
    root, prefixes = copy.deepcopy(catalogue.extra["root"]), catalogue.extra["prefixes"]
    if catalogue.extra.get("version", "").startswith("2"):
        return _write_xliff2(catalogue, target_language)
    by_key = {unit.key: unit for unit in catalogue.units}
    for element in root.iter():
        if _local(element.tag) == "file" and target_language:
            element.set("target-language", target_language)
        if _local(element.tag) != "trans-unit":
            continue
        seg_source = next((c for c in element if _local(c.tag) == "seg-source"), None)
        if seg_source is not None and _write_segments(element, seg_source, by_key, prefixes):
            continue
        unit = by_key.get(element.get("id", ""))
        if unit is None or unit.target is None:
            continue
        namespace = _ns(element.tag)
        target = next((c for c in element if _local(c.tag) == "target"), None)
        if target is None:
            target = ET.Element(f"{{{namespace}}}target" if namespace else "target")
            source_at = next((i for i, c in enumerate(element) if _local(c.tag) == "source"), -1)
            element.insert(source_at + 1, target)
        set_inner(target, unit.target, namespace, prefixes)
        if unit.draft:
            target.set("state", "needs-review-translation")
            target.set("state-qualifier", "leveraged-mt")
        else:
            target.set("state", "translated")
            target.attrib.pop("state-qualifier", None)
    return serialise(root, prefixes)


def _is_seg(element: ET.Element) -> bool:
    return _local(element.tag) == "mrk" and element.get("mtype") == "seg"


def _write_segments(element: ET.Element, seg_source: ET.Element, by_key: dict, prefixes: dict[str, str]) -> bool:
    """A unit read as "{id}/{mid}" per <mrk mtype="seg">: each translation goes into the target <mrk> of the same
    mid (the target is built from the seg-source when it has no marks yet). Before, write_xliff looked the units up
    by trans-unit@id, wrote nothing and still reported them applied (review 2026-10-29). True when segmented."""
    key = element.get("id", "")
    marks = [m for m in seg_source.iter() if _is_seg(m)]
    if not marks:
        return False
    found = {m.get("mid", ""): by_key.get(f"{key}/{m.get('mid', '')}") for m in marks}
    if not any(u is not None and u.target is not None for u in found.values()):
        return True
    namespace = _ns(element.tag)
    target = next((c for c in element if _local(c.tag) == "target"), None)
    if target is None or not any(_is_seg(m) for m in target.iter()):
        if target is not None:
            element.remove(target)
        target = copy.deepcopy(seg_source)
        target.tag = f"{{{namespace}}}target" if namespace else "target"
        target.attrib.clear()
        after = next(i for i, c in enumerate(element) if c is seg_source)
        element.insert(after + 1, target)
    target_marks = {m.get("mid", ""): m for m in target.iter() if _is_seg(m)}
    complete, draft = True, False
    for mid, unit in found.items():
        mark = target_marks.get(mid)
        if unit is None or unit.target is None or mark is None:
            complete = False
            continue
        set_inner(mark, unit.target, _ns(mark.tag), prefixes)
        draft = draft or unit.draft
    if draft or not complete:
        target.set("state", "needs-review-translation" if draft else "needs-translation")
    else:
        target.set("state", "translated")
    return True


def _read_xliff2(root: ET.Element, prefixes: dict[str, str]) -> Catalogue:
    units: list[Unit] = []
    for unit in root.iter():
        if _local(unit.tag) != "unit":
            continue
        uid = unit.get("id", str(len(units) + 1))
        translatable = unit.get("translate", "yes") != "no"
        notes = [plain(n) for n in unit.iter() if _local(n.tag) == "note"]
        segments = [s for s in unit if _local(s.tag) == "segment"]
        for index, segment in enumerate(segments):
            parts = {_local(c.tag): c for c in segment}
            source, target = parts.get("source"), parts.get("target")
            key = uid if len(segments) == 1 else f"{uid}/{segment.get('id') or index + 1}"
            state = segment.get("state", "")
            draft = segment.get("subState", "") == DRAFT_SUBSTATE or (state == "initial" and target is not None)
            units.append(Unit(key, inner(source, prefixes) if source is not None else "",
                              (inner(target, prefixes) or None) if target is not None else None, note="\n".join(notes),
                              state=state, draft=draft, translatable=translatable, context=unit.get("name", "")))
        if len(units) > MAX_UNITS:
            raise TranslationFormatError("too many units")
    return Catalogue("xliff", units, root.get("srcLang", ""), root.get("trgLang", ""),
                     extra={"root": root, "prefixes": prefixes, "version": root.get("version", "2.0")})


def _write_xliff2(catalogue: Catalogue, target_language: str) -> bytes:
    root, prefixes = copy.deepcopy(catalogue.extra["root"]), catalogue.extra["prefixes"]
    if target_language:
        root.set("trgLang", target_language)
    by_key = {unit.key: unit for unit in catalogue.units}
    for element in root.iter():
        if _local(element.tag) != "unit":
            continue
        uid = element.get("id", "")
        segments = [s for s in element if _local(s.tag) == "segment"]
        for index, segment in enumerate(segments):
            key = uid if len(segments) == 1 else f"{uid}/{segment.get('id') or index + 1}"
            unit = by_key.get(key)
            if unit is None or unit.target is None:
                continue
            namespace = _ns(segment.tag)
            target = next((c for c in segment if _local(c.tag) == "target"), None)
            if target is None:
                target = ET.SubElement(segment, f"{{{namespace}}}target" if namespace else "target")
            set_inner(target, unit.target, namespace, prefixes)
            if unit.draft:
                segment.set("state", "initial")
                segment.set("subState", DRAFT_SUBSTATE)
            else:
                segment.set("state", "translated")
                if segment.get("subState") == DRAFT_SUBSTATE:
                    del segment.attrib["subState"]
    return serialise(root, prefixes)


def xliff_from_units(units: list[Unit], source_language: str, target_language: str, original: str) -> bytes:
    """A new XLIFF 1.2 file of any units (exchange with other CAT tools; ids = the unit keys)."""
    root = ET.Element("xliff", {"version": "1.2", "xmlns": XLIFF12})
    file = ET.SubElement(root, "file", {"original": original, "source-language": source_language or "en",
                                        "target-language": target_language, "datatype": "plaintext"})
    body = ET.SubElement(file, "body")
    for unit in units:
        if not unit.translatable:
            continue
        attributes = {"id": unit.key}
        if unit.max_length:
            attributes.update({"maxwidth": str(unit.max_length), "size-unit": "char"})
        tu = ET.SubElement(body, "trans-unit", attributes)
        set_inner(ET.SubElement(tu, "source"), _xml_safe(unit.source))
        if unit.target is not None:
            target = ET.SubElement(tu, "target", {"state": "needs-review-translation", "state-qualifier":
                                                  "leveraged-mt"} if unit.draft else {"state": "translated"})
            set_inner(target, _xml_safe(unit.target))
        if unit.note:
            ET.SubElement(tu, "note").text = unit.note
    ET.indent(root)
    return ('<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode") + "\n").encode()


def _xml_safe(text: str) -> str:
    """Text that may hold markup: kept as markup when well-formed, escaped otherwise."""
    try:
        ET.fromstring(f"<w>{text}</w>")
        return text
    except ET.ParseError:
        return _escape(text)


# --------------------------------------------------------------------------- #
# Qt Linguist .ts
# --------------------------------------------------------------------------- #

def read_qt(data: bytes) -> Catalogue:
    root, prefixes = parse(data)
    if root.tag != "TS":
        raise TranslationFormatError("not a Qt Linguist file (root element is not <TS>)")
    units = []
    for context in root.iter("context"):
        name = context.findtext("name") or ""
        for message in context.iter("message"):
            source = message.findtext("source") or ""
            translation = message.find("translation")
            kind = translation.get("type", "") if translation is not None else "unfinished"
            if kind in ("vanished", "obsolete"):
                continue
            note = " ".join(t for t in (message.findtext("comment"), message.findtext("extracomment"),
                                        message.findtext("translatorcomment")) if t)
            key = message.get("id") or f"{name}::{source}"
            unit = Unit(key, source, note=note, context=name, state=kind, draft=kind == "unfinished")
            if message.get("numerus") == "yes" and translation is not None:
                unit.plural = {"one": source, "other": source}
                unit.target_plural = {str(i): (f.text or "") for i, f in enumerate(translation.iter("numerusform"))}
            elif translation is not None:
                unit.target = translation.text or None
            unit.draft = unit.draft and unit.translated
            units.append(unit)
    return Catalogue("qt", units, root.get("sourcelanguage", ""), root.get("language", ""),
                     extra={"root": root, "prefixes": prefixes})


def write_qt(catalogue: Catalogue, target_language: str = "") -> bytes:
    root = copy.deepcopy(catalogue.extra["root"])
    if target_language:
        root.set("language", target_language)
    by_key = {unit.key: unit for unit in catalogue.units}
    for context in root.iter("context"):
        name = context.findtext("name") or ""
        for message in context.iter("message"):
            unit = by_key.get(message.get("id") or f"{name}::{message.findtext('source') or ''}")
            if unit is None or not unit.translated:
                continue
            translation = message.find("translation")
            if translation is None:
                translation = ET.SubElement(message, "translation")
            if unit.target_plural and message.get("numerus") == "yes":
                for child in list(translation):
                    translation.remove(child)
                for index in sorted(unit.target_plural, key=lambda k: int(k) if str(k).isdigit() else 0):
                    ET.SubElement(translation, "numerusform").text = unit.target_plural[index]
            else:
                translation.text = unit.target
            if unit.draft:
                translation.set("type", "unfinished")
            else:
                translation.attrib.pop("type", None)
    return b'<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE TS>\n' + ET.tostring(root, encoding="utf-8",
                                                                                   xml_declaration=False) + b"\n"


# --------------------------------------------------------------------------- #
# Android strings.xml
# --------------------------------------------------------------------------- #

def read_android(data: bytes) -> Catalogue:
    root, prefixes = parse(data)
    if root.tag != "resources":
        raise TranslationFormatError("not an Android resource file (root element is not <resources>)")
    units = []
    for element in root:
        if element.tag is ET.Comment:
            continue
        name = element.get("name", "")
        translatable = element.get("translatable", "true") != "false"
        if element.tag == "string":
            units.append(Unit(name, inner(element, prefixes), translatable=translatable))
        elif element.tag == "plurals":
            forms = {item.get("quantity", ""): inner(item, prefixes) for item in element.iter("item")}
            units.append(Unit(name, forms.get("other", next(iter(forms.values()), "")), plural=forms,
                              translatable=translatable))
        elif element.tag == "string-array":
            for index, item in enumerate(element.iter("item")):
                units.append(Unit(f"{name}[{index}]", inner(item, prefixes), translatable=translatable))
    return Catalogue("android", units, bilingual=False, has_states=False, extra={"root": root, "prefixes": prefixes})


def android_escape(text: str) -> str:
    """Apostrophes and double quotes of the text escaped as Android requires (already escaped ones, markup and a
    value wrapped in double quotes kept)."""
    if text.startswith('"') and text.endswith('"'):
        return text
    parts = re.split(r"(<[^<>]+>)", text)
    return "".join(part if part.startswith("<") else re.sub(r"(?<!\\)(['\"])", r"\\\1", part) for part in parts)


def write_android(catalogue: Catalogue, keep_untranslated: bool = False) -> bytes:
    root, prefixes = copy.deepcopy(catalogue.extra["root"]), catalogue.extra["prefixes"]
    by_key = {unit.key: unit for unit in catalogue.units}
    for element in list(root):
        if element.tag is ET.Comment:
            continue
        name = element.get("name", "")
        if element.get("translatable") == "false":
            root.remove(element)                       # not translated: stays in the default values/ only
            continue
        if element.tag == "string":
            unit = by_key.get(name)
            if unit is not None and unit.target is not None and unit.target.strip():
                set_inner(element, android_escape(unit.target), prefixes=prefixes)
            elif not keep_untranslated:
                root.remove(element)
        elif element.tag == "plurals":
            unit = by_key.get(name)
            if unit is not None and unit.target_plural:
                for item in list(element):
                    element.remove(item)
                for quantity, text in unit.target_plural.items():
                    item = ET.SubElement(element, "item", {"quantity": quantity})
                    set_inner(item, android_escape(text), prefixes=prefixes)
            elif not keep_untranslated:
                root.remove(element)
        elif element.tag == "string-array":
            items = list(element.iter("item"))
            found = [by_key.get(f"{name}[{index}]") for index in range(len(items))]
            if not all(u is not None and u.translated for u in found) and not keep_untranslated:
                root.remove(element)
                continue
            for item, unit in zip(items, found):
                if unit is not None and unit.translated:
                    set_inner(item, android_escape(unit.target or ""), prefixes=prefixes)
    ET.indent(root, space="    ")
    return serialise(root, catalogue.extra["prefixes"])
