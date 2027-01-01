"""
PDF forms (AcroForm): the fields, filling, flattening, each result verified by reading it back.

  fields(data)                    [{name, type, value, options, page, required, read_only}] (read-only)
  fill(data, values, flatten)     the values written (text, check box: true / false or its state, radio: one of its
                                  states, choice: one of its options unless the field allows a typed one); a name not
                                  in the form, a value not among the options, a signature or a push button are
                                  reported, never guessed; flatten=True draws the values into the pages and removes the
                                  fields (nothing left to edit)
  flatten(data)                   the current values drawn into the pages, the fields removed
XFA forms (an XML form some PDFs carry instead) are not filled: the result says so.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from difflib import get_close_matches

from engine.formats.pdf_ops import PdfOpsError, open_pdf, to_bytes

_RADIO, _PUSH, _COMBO, _EDIT = 1 << 15, 1 << 16, 1 << 17, 1 << 18
_READ_ONLY, _REQUIRED = 1, 2
TRUE_WORDS = {"true", "yes", "on", "1", "x", "checked", "si", "sì", "oui", "ja"}
FALSE_WORDS = {"false", "no", "off", "0", "", "unchecked", "non", "nein"}


@dataclass
class FillReport:
    data: bytes | None = None
    filled: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)       # names or values not applied, and why
    checks: list[str] = field(default_factory=list)         # what reading the result back showed
    verified: bool = False


# --------------------------------------------------------------------------- #
# Reading the fields
# --------------------------------------------------------------------------- #

def _kind(entry) -> str:
    kind, flags = entry.get("/FT"), int(entry.get("/Ff", 0) or 0)
    if kind == "/Tx":
        return "text"
    if kind == "/Ch":
        return "choice"
    if kind == "/Sig":
        return "signature"
    if kind == "/Btn":
        return "button" if flags & _PUSH else "radio" if flags & _RADIO else "checkbox"
    return "unknown"


def _text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, list):
        return ", ".join(_text(item) for item in value)
    text = str(value)
    return text[1:] if text.startswith("/") else text


def _options(entry, kind: str) -> list[str]:
    if kind in ("checkbox", "radio"):
        return [_text(state) for state in entry.get("/_States_", []) or [] if str(state) != "/Off"]
    if kind == "choice":
        found = []
        for option in entry.get("/Opt", []) or []:
            found.append(_text(option[1] if isinstance(option, list) and len(option) > 1 else option))
        return found
    return []


def _qualified(annotation) -> str:
    parts, node = [], annotation
    while node is not None:
        if "/T" in node:
            parts.append(str(node["/T"]))
        parent = node.get("/Parent")
        node = parent.get_object() if parent is not None else None
    return ".".join(reversed(parts))


def _pages_of(reader) -> dict[str, int]:
    """field name -> its first page (from 1)."""
    found: dict[str, int] = {}
    for number, page in enumerate(reader.pages, 1):
        for ref in page.get("/Annots", []) or []:
            annotation = ref.get_object()
            if annotation.get("/Subtype") == "/Widget":
                found.setdefault(_qualified(annotation), number)
    return found


def _fields(reader) -> list[dict]:
    raw = reader.get_fields() or {}
    pages = _pages_of(reader)
    out = []
    for name, entry in raw.items():
        kind = _kind(entry)
        flags = int(entry.get("/Ff", 0) or 0)
        out.append({"name": name, "type": kind, "value": _text(entry.get("/V")), "options": _options(entry, kind),
                    "page": pages.get(name), "required": bool(flags & _REQUIRED),
                    "read_only": bool(flags & _READ_ONLY), "typed_choice": kind == "choice" and bool(flags & _EDIT)})
    return out


def fields(data: bytes) -> tuple[list[dict], bool]:
    """(the form's fields, whether the PDF also carries an XFA form)."""
    reader = open_pdf(data)
    return _fields(reader), _has_xfa(reader)


def _has_xfa(reader) -> bool:
    form = reader.trailer["/Root"].get("/AcroForm")
    return bool(form is not None and "/XFA" in form.get_object())


# --------------------------------------------------------------------------- #
# Filling and flattening
# --------------------------------------------------------------------------- #

def _value_for(info: dict, value) -> str:
    """The value as pypdf writes it into this field; PdfOpsError says why it does not fit."""
    kind, options = info["type"], info["options"]
    if info["read_only"]:
        raise PdfOpsError("the field is read-only")
    if kind in ("signature", "button", "unknown"):
        raise PdfOpsError(f"a {kind} field is not filled here")
    text = "" if value is None else str(value).strip()
    if kind in ("checkbox", "radio"):
        text = text.removeprefix("/")                       # "/Yes" as pypdf writes it, or "Yes"
    if kind == "checkbox":
        on = options[0] if options else "Yes"
        if isinstance(value, bool):
            return f"/{on}" if value else "/Off"
        if text.lower() in TRUE_WORDS or text == on:
            return f"/{on}"
        if text.lower() in FALSE_WORDS:
            return "/Off"
        raise PdfOpsError(f"a check box takes true or false (its 'on' state is {on!r})")
    if kind == "radio":
        if text in options:
            return f"/{text}"
        raise PdfOpsError(f"choose one of {', '.join(options) or 'its states'}")
    if kind == "choice" and options and text not in options and not info["typed_choice"]:
        raise PdfOpsError(f"choose one of {', '.join(options[:20])}")
    return text


def _write(reader, values: dict[str, str], flatten: bool) -> bytes:
    from pypdf import PdfWriter
    from pypdf.generic import NameObject

    writer = PdfWriter(clone_from=reader)
    for page in writer.pages:
        if page.get("/Annots"):
            # the values and their appearances (/V, a check box's /AS, a text's /AP); never pypdf's own flattening:
            # it draws every kid of a radio group with the first kid's appearance (one XObject name per field)
            writer.update_page_form_field_values(page, values, auto_regenerate=not flatten)
    if flatten:
        for page in writer.pages:
            _draw_widgets(writer, page)
        writer.remove_annotations(subtypes="/Widget")
        if NameObject("/AcroForm") in writer._root_object:
            del writer._root_object[NameObject("/AcroForm")]
    return to_bytes(writer)


def _appearance(annotation):
    """The normal appearance the widget shows now (a check box / radio kid: the one of its /AS state), or None."""
    appearances = annotation.get("/AP")
    normal = appearances.get_object().get("/N") if appearances is not None else None
    normal = normal.get_object() if normal is not None else None
    if normal is None or hasattr(normal, "get_data"):
        return normal
    state = annotation.get("/AS")
    return normal.get(state).get_object() if state is not None and normal.get(state) is not None else None


def _placement(annotation, stream) -> tuple[float, ...] | None:
    """The cm that maps the appearance's (transformed) bounding box onto the widget's rectangle (PDF 32000 12.5.5)."""
    rect = [float(value) for value in annotation.get("/Rect", [])]
    box = [float(value) for value in stream.get("/BBox", [])]
    if len(rect) != 4 or len(box) != 4:
        return None
    a, b, c, d, e, f = [float(value) for value in stream.get("/Matrix", [1, 0, 0, 1, 0, 0])]
    corners = [(a * x + c * y + e, b * x + d * y + f) for x in (box[0], box[2]) for y in (box[1], box[3])]
    xs, ys = [x for x, _ in corners], [y for _, y in corners]
    width, height = max(xs) - min(xs), max(ys) - min(ys)
    if width <= 0 or height <= 0:
        return None
    sx, sy = (max(rect[0], rect[2]) - min(rect[0], rect[2])) / width, (max(rect[1], rect[3]) - min(rect[1], rect[3])) / height
    return sx, 0.0, 0.0, sy, min(rect[0], rect[2]) - sx * min(xs), min(rect[1], rect[3]) - sy * min(ys)


def _draw_widgets(writer, page) -> None:
    """Every visible widget's current appearance drawn into the page content, each under its own XObject name."""
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    hidden = 2 | 32                                          # Hidden, NoView
    drawn = []
    for ref in page.get("/Annots", []) or []:
        annotation = ref.get_object()
        if annotation.get("/Subtype") != "/Widget" or int(annotation.get("/F", 0) or 0) & hidden:
            continue
        stream = _appearance(annotation)
        placement = _placement(annotation, stream) if stream is not None else None
        if placement is not None:
            drawn.append((stream, placement))
    if not drawn:
        return
    resources = page.get("/Resources")
    resources = resources.get_object() if resources is not None else DictionaryObject()
    page[NameObject("/Resources")] = resources
    xobjects = resources.get("/XObject")
    xobjects = xobjects.get_object() if xobjects is not None else DictionaryObject()
    resources[NameObject("/XObject")] = xobjects
    operations = []
    for stream, placement in drawn:
        name = next(f"/FlatField{number}" for number in range(len(xobjects) + len(drawn) + 1)
                    if f"/FlatField{number}" not in xobjects)
        stream = stream.indirect_reference or writer._add_object(stream)
        xobjects[NameObject(name)] = stream
        operations.append("q {} cm {} Do Q".format(" ".join(f"{value:.4f}" for value in placement), name))
    existing = page.get_contents()
    content = DecodedStreamObject()       # the page's own content kept in q/Q: whatever state it leaves does not move them
    content.set_data(b"q\n" + (existing.get_data() if existing is not None else b"") + b"\nQ\n"
                     + "\n".join(operations).encode() + b"\n")
    page[NameObject("/Contents")] = writer._add_object(content)


def fill(data: bytes, values: dict, flatten: bool = False) -> FillReport:
    if not isinstance(values, dict) or not values:
        raise PdfOpsError("values: an object of field name -> value, e.g. {\"name\": \"Sample\", \"agree\": true}")
    reader = open_pdf(data)
    known = {info["name"]: info for info in _fields(reader)}
    if not known:
        raise PdfOpsError("the PDF has no fillable fields" + (" (it carries an XFA form, which is not filled here)"
                                                              if _has_xfa(reader) else ""))
    report, ready = FillReport(), {}
    for name, value in values.items():
        info = known.get(str(name))
        if info is None:
            close = list(dict.fromkeys([other for other in known if str(name).lower() in other.lower()]
                                       + get_close_matches(str(name), list(known), n=3, cutoff=0.6)))[:5]
            report.problems.append(f"{name}: no such field" + (f" (did you mean {', '.join(close)}?)" if close else ""))
            continue
        try:
            ready[info["name"]] = _value_for(info, value)
        except PdfOpsError as error:
            report.problems.append(f"{name}: {error}")
    if not ready:
        return report
    report.filled = list(ready)
    if flatten:                         # the fields not given keep their values, drawn too (fresh text appearances)
        ready = {**_current(known), **ready}
    report.data = _write(reader, ready, flatten)
    _verify(report, ready, known, flatten)
    return report


def _current(known: dict[str, dict]) -> dict[str, str]:
    """The form's values as pypdf writes them (a check box / radio: its /state)."""
    return {name: (f"/{info['value']}" if info["type"] in ("checkbox", "radio") and info["value"] else info["value"])
            for name, info in known.items() if info["type"] not in ("signature", "button", "unknown")}


def flatten(data: bytes) -> FillReport:
    reader = open_pdf(data)
    known = {info["name"]: info for info in _fields(reader)}
    if not known:
        raise PdfOpsError("the PDF has no form fields: nothing to flatten")
    current = _current(known)
    report = FillReport(filled=list(current))
    report.data = _write(reader, current, True)
    _verify(report, current, known, True)
    return report


def _verify(report: FillReport, written: dict[str, str], known: dict[str, dict], flattened: bool) -> None:
    """Reads the result back: the fields hold the values, or (flattened) no field is left and the texts are on
    the pages."""
    reader = open_pdf(report.data, "the result")
    if flattened:
        left = _fields(reader)
        text = " ".join(" ".join(page.extract_text() or "" for page in reader.pages).split())
        missing = [name for name, value in written.items()
                   if known[name]["type"] in ("text", "choice") and value and " ".join(value.split()) not in text]
        report.checks.append("no form field left" if not left else f"{len(left)} fields still there")
        report.checks.append("every text value is on its page" if not missing else
                             f"not found in the page text: {', '.join(missing)}")
        report.verified = not left and not missing
        return
    now = {info["name"]: info["value"] for info in _fields(reader)}
    wrong = [name for name, value in written.items() if now.get(name) != _text(value)]
    report.checks.append("every value read back" if not wrong else f"values not read back: {', '.join(wrong)}")
    report.verified = not wrong
