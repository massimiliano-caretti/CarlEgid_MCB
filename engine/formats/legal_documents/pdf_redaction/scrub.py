"""What the glyph removal of clean.py does not reach (review 2026-10-29): the terms in every string of the file
(outline titles, annotation /Contents, form values, structure /ActualText / /Alt, marked-content properties), the
form fields drawn inside a redaction area, the image XObjects no longer drawn, and the verification of all of it on
every decoded string and stream of the written copy."""

from __future__ import annotations

import hashlib
import re

from engine.formats.legal_documents.pdf_content import _resolve

REPLACEMENT = "***"
MAX_OBJECTS = 200_000
FIELD_VALUES = ("/V", "/DV", "/RV")
FONT_PROGRAM_KEYS = ("/Length1", "/Length2", "/Length3")
FONT_PROGRAM_SUBTYPES = ("/Type1C", "/CIDFontType0C", "/OpenType")


def _pattern(terms: list[str]):
    cleaned = [t.strip() for t in terms if t and t.strip()]
    if not cleaned:
        return None
    return re.compile("|".join(re.escape(t) for t in sorted(cleaned, key=len, reverse=True)), re.IGNORECASE)


def _text_of(value) -> str | None:
    from pypdf.generic import ByteStringObject, TextStringObject

    if isinstance(value, TextStringObject):
        return str(value)
    if isinstance(value, ByteStringObject):
        return bytes(value).decode("latin-1")
    return None


def _scrub(value, pattern, seen: set) -> tuple[object, int]:
    """(the value with the terms replaced in its strings, replacements); containers are changed in place."""
    from pypdf.generic import ArrayObject, DictionaryObject, TextStringObject

    text = _text_of(value)
    if text is not None:
        new, count = pattern.subn(REPLACEMENT, text)
        return (TextStringObject(new), count) if count else (value, 0)
    if id(value) in seen:
        return value, 0
    total = 0
    if isinstance(value, DictionaryObject):
        seen.add(id(value))
        for key in list(value.keys()):
            new, count = _scrub(value[key], pattern, seen)        # indirect references are visited as objects
            if count:
                value[key] = new
                total += count
    elif isinstance(value, ArrayObject):
        seen.add(id(value))
        for index, item in enumerate(list(value)):
            new, count = _scrub(item, pattern, seen)
            if count:
                value[index] = new
                total += count
    return value, total


def scrub_strings(writer, terms: list[str]) -> int:
    """The terms replaced in every string of every object of the file (not in stream data: content streams lose the
    glyphs, the rest is checked by residues())."""
    pattern = _pattern(terms)
    if pattern is None:
        return 0
    seen: set = set()
    total = 0
    for item in list(writer._objects)[:MAX_OBJECTS]:
        if item is not None:
            total += _scrub(item, pattern, seen)[1]
    return total


def scrub_marked_content(units, terms: list[str]) -> set[int]:
    """The terms replaced in the inline property lists of BDC / DP (/ActualText, /Alt, /E): ids of the units changed."""
    from pypdf.generic import DictionaryObject

    pattern = _pattern(terms)
    changed: set[int] = set()
    if pattern is None:
        return changed
    for unit in units:
        operations = unit.stream.operations
        count = 0
        for operands, operator in operations:
            if operator in (b"BDC", b"DP"):
                count += sum(_scrub(o, pattern, set())[1] for o in operands if isinstance(o, DictionaryObject))
        if count:
            unit.stream.operations = list(operations)          # the setter drops the cached bytes
            changed.add(id(unit))
    return changed


def clear_widget(annotation) -> None:
    """A form widget inside a redaction area: its value (also on the parent fields) and appearance removed."""
    from pypdf.generic import NameObject

    node, depth = annotation, 0
    while node is not None and hasattr(node, "get") and depth < 16:
        for key in FIELD_VALUES + (("/AP",) if depth == 0 else ()):
            if key in node:
                del node[NameObject(key)]
        node, depth = _resolve(node.get("/Parent")), depth + 1


def unit_resources(unit, page):
    """The /Resources a stream unit resolves its names in (a form without its own: the page's)."""
    owner = unit.owner
    own = _resolve(owner.get("/Resources")) if hasattr(owner, "get") else None
    return own if own is not None or unit.is_page else _resolve(page.get("/Resources"))


def image_digest(xobject) -> str:
    try:
        return hashlib.sha256(xobject._data if xobject._data is not None else xobject.get_data()).hexdigest()
    except Exception:                                # noqa: BLE001 - unreadable stream: no fingerprint
        return ""


def drop_unused_images(unit, page, names: set[str]) -> list[str]:
    """The image names no operator of the unit draws any more, removed from its resources: the dropped pixels must
    not stay in the copy (unreferenced objects are not written). Returns the digests of the images removed."""
    from pypdf.generic import NameObject

    still = {str(operands[0]) for operands, operator in unit.stream.operations if operator == b"Do" and operands}
    resources = unit_resources(unit, page)
    xobjects = _resolve(resources.get("/XObject")) if resources is not None else None
    digests = []
    for name in names - still:
        if xobjects is not None and name in xobjects:
            digests.append(image_digest(_resolve(xobjects[name])))
            del xobjects[NameObject(name)]
    return [d for d in digests if d]


def residues(reader, terms: list[str], image_digests: set[str]) -> tuple[list[str], int]:
    """(terms found in any decoded string or stream of the file, removed images still present)."""
    from pypdf.generic import ArrayObject, DictionaryObject, StreamObject

    pattern = _pattern(terms)
    found: set[str] = set()
    images = 0
    stack, seen = [reader.trailer], set()
    visited = 0
    while stack and visited < MAX_OBJECTS:
        value = stack.pop()
        reference = getattr(value, "idnum", None)
        if reference is not None:
            if (reference, value.generation) in seen:
                continue
            seen.add((reference, value.generation))
            try:
                value = value.get_object()
            except Exception:                        # noqa: BLE001 - a dangling reference
                continue
        visited += 1
        text = _text_of(value)
        if text is not None:
            if pattern is not None:
                found.update(m.group(0).lower() for m in pattern.finditer(text))
            continue
        if isinstance(value, DictionaryObject):
            stack += list(value.values())
            if isinstance(value, StreamObject):
                subtype = str(value.get("/Subtype", ""))
                if subtype == "/Image":
                    images += bool(image_digests) and image_digest(value) in image_digests
                elif pattern is not None and not (any(k in value for k in FONT_PROGRAM_KEYS)
                                                  or subtype in FONT_PROGRAM_SUBTYPES):
                    try:
                        data = value.get_data().decode("latin-1")
                    except Exception:                # noqa: BLE001 - a filter pypdf cannot decode
                        data = ""
                    found.update(m.group(0).lower() for m in pattern.finditer(data))
        elif isinstance(value, ArrayObject):
            stack += list(value)
    return [t for t in terms if t.strip() and t.strip().lower() in found], images
