"""The argument schemas of the pdf_ops tool (the short descriptor the model always sees, and the operation catalogue
find_tools 'pdf_ops <action>' shows, with every action's own arguments, validated per call) and of pdf_info."""

from __future__ import annotations

from engine.tools.framework.operations import OperationSpec

ACTIONS = ("merge", "split", "rotate", "watermark", "encrypt", "decrypt", "fill_form", "flatten", "ocr")
PERMISSIONS = ["print", "copy", "edit", "annotate", "fill_forms", "assemble", "accessibility", "print_high"]

PROPERTIES = {
    "action": {"type": "string", "enum": list(ACTIONS), "description": "What to do"},
    "path": {"type": "string", "description": "The PDF"},
    "paths": {"type": "array", "items": {"type": "string"}, "description": "merge: the PDFs, in order (2 or more)"},
    "output": {"type": "string", "description": "Result file (split: a folder); omitted: a new name next to the "
                                                "input, never over a file"},
    "pages": {"type": "string", "description": "Pages, as 1-3, 5, 8- (from 1); omitted: all"},
    "ranges": {"type": "array", "items": {"type": "string"},
               "description": "split: one part per range, e.g. [\"1-3\", \"4-\"]"},
    "every": {"type": "integer", "minimum": 1, "description": "split: pages per part"},
    "degrees": {"type": "integer", "enum": [90, 180, 270, -90], "description": "rotate: clockwise"},
    "text": {"type": "string", "description": "watermark: the text (Latin characters)"},
    "stamp": {"type": "string", "description": "watermark: a PDF whose first page is the stamp"},
    "opacity": {"type": "number", "minimum": 0.05, "maximum": 1, "default": 0.25,
                "description": "watermark: 0.05-1"},
    "under": {"type": "boolean", "default": False, "description": "watermark: under the content"},
    "password": {"type": "string", "description": "encrypt: the password that opens it; decrypt: its password"},
    "owner_password": {"type": "string", "description": "encrypt: the password for full rights; omitted: password"},
    "allow": {"type": "array", "items": {"type": "string", "enum": PERMISSIONS},
              "description": "encrypt: what readers may do; omitted: everything"},
    "values": {"type": "object", "additionalProperties": {"type": ["string", "boolean", "number"]},
               "description": "fill_form: field name -> value (check box: true / false)"},
    "flatten": {"type": "boolean", "default": False, "description": "fill_form: draw the values, remove the fields"},
    "bookmark_files": {"type": "boolean", "default": False, "description": "merge: one bookmark per file"},
    "lang": {"type": "string", "default": "eng", "description": "ocr: Tesseract languages, e.g. eng+ita"},
    "force": {"type": "boolean", "default": False, "description": "ocr: also pages that have text"},
}


def _flat(names: tuple[str, ...], required: tuple[str, ...] = ("path",)) -> dict:
    return {"type": "object", "properties": {name: PROPERTIES[name] for name in names}, "required": list(required)}


OPERATIONS = {
    "merge": OperationSpec("One PDF from several, bookmarks kept", _flat(("paths", "output", "bookmark_files"),
                                                                        ("paths",))),
    "split": OperationSpec("Parts by page ranges or every n pages, bookmarks kept",
                           _flat(("path", "ranges", "every", "output"))),
    "rotate": OperationSpec("Pages turned clockwise", _flat(("path", "degrees", "pages", "output"),
                                                            ("path", "degrees"))),
    "watermark": OperationSpec("A text or a PDF stamp on the pages", _flat(("path", "text", "stamp", "pages",
                                                                            "opacity", "under", "output"))),
    "encrypt": OperationSpec("AES-256 password and permissions", _flat(("path", "password", "owner_password", "allow",
                                                                        "output"), ("path", "password"))),
    "decrypt": OperationSpec("A copy without the password", _flat(("path", "password", "output"))),
    "fill_form": OperationSpec("The fields filled, optionally flattened", _flat(("path", "values", "flatten",
                                                                                 "output"), ("path", "values"))),
    "flatten": OperationSpec("The form's values drawn into the pages, fields removed", _flat(("path", "output"))),
    "ocr": OperationSpec("A searchable text layer on scanned pages (Tesseract)", _flat(("path", "pages", "lang",
                                                                                        "force", "output"))),
}

# The descriptor: every argument, with the shortest description (the catalogue above keeps the detailed ones)
SHORT = {"paths": "merge: the PDFs", "output": "Result file (split: folder); omitted: new name next to the input",
         "pages": "e.g. 1-3, 5, 8-; omitted: all", "ranges": "split: e.g. [\"1-3\", \"4-\"]", "every": "split",
         "degrees": "rotate, clockwise", "text": "watermark", "stamp": "watermark: a PDF", "opacity": "watermark",
         "under": "watermark", "password": "encrypt / decrypt", "owner_password": "encrypt", "allow": "encrypt: e.g. print, copy",
         "values": "fill_form: name -> value", "flatten": "fill_form", "bookmark_files": "merge", "lang": "ocr",
         "force": "ocr: pages with text too"}
COMPACT_DROPS = ("minimum", "maximum")       # checked by the catalogue's schema of the action called


def _compact(name: str, spec: dict) -> dict:
    out = {key: value for key, value in spec.items() if key not in COMPACT_DROPS and spec.get(key) is not False}
    if name == "allow":
        out["items"] = {"type": "string"}
    if name == "action":
        out["description"] = "Action"
    else:
        out["description"] = SHORT.get(name, spec["description"])
    return out


INPUT_SCHEMA = {
    "type": "object",
    "properties": {name: _compact(name, spec) for name, spec in PROPERTIES.items()},
    "required": ["action"],
}


INFO_SCHEMA = {
    "type": "object",
    "properties": {
        "path": {"type": "string", "description": "The PDF"},
        "password": {"type": "string", "description": "Its password, when it has one"},
    },
    "required": ["path"],
}
