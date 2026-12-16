"""
The answers of a form that collects responses (form_collect.py), checked by the engine as the page checks them, and
the responses written as CSV for a spreadsheet.

  check(data, answers, files)   {field id: answer} of what a respondent sent, every field checked against form.md
                                (required, the type, bounds, length, the options, the files' type and size), else
                                Refused with the first problem. Unknown ids are left out. A text pattern is checked by
                                the page only: a pattern written by the form's author could take the engine minutes on
                                a crafted answer (Python's re has no time limit)
  file_type(name, data, field)  the media type of a file answer from its extension (FILE_TYPES), its first bytes
                                agreeing, within the field's extensions and MB; else Refused
  csv_bytes(data, responses)    the responses as CSV: UTF-8 with a BOM (Excel reads the accents), every cell quoted
                                when needed, a cell starting with = + - @ given a leading ' (a spreadsheet would run it)

An answer as kept: text (text, long, email, date, a choice of select or radio: the option's value), a number
(number, slider, rating), true / false (check), a list of option values (multi), {"asset", "name", "size", "type"}
(file, kept in the AppliCE's asset store), None when left empty.
"""

from __future__ import annotations

import csv
import io
import re
from typing import Any

from engine.assistant.artifacts.kinds import lenient
from engine.assistant.artifacts.kinds.form_text import CHOICES, LENGTHS, MAX_FILE_MB
from engine.core.i18n import msg

MAX_SHORT = 500                    # characters of a short text answer (text, email) when form.md sets no max
MAX_LONG = 5000                    # characters of a long text answer
EMAIL = re.compile(r"^[^\s@<>()\[\],;:\"]+@[^\s@<>()\[\],;:\"]+\.[^\s@<>()\[\],;:\"]{2,}$")
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
# the files a respondent may send: what the asset store keeps (pictures, PDF, sound, video), never a page or a script
FILE_TYPES = {"pdf": "application/pdf", "png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg",
              "gif": "image/gif", "webp": "image/webp", "avif": "image/avif", "mp3": "audio/mpeg", "ogg": "audio/ogg",
              "wav": "audio/wav", "mp4": "video/mp4", "webm": "video/webm"}
SIGNATURES = {"application/pdf": (b"%PDF-",), "image/png": (b"\x89PNG\r\n\x1a\n",), "image/jpeg": (b"\xff\xd8\xff",),
              "image/gif": (b"GIF87a", b"GIF89a")}
UNSAFE_START = ("=", "+", "-", "@", "\t", "\r")


class Refused(Exception):
    """An answer the form does not take: the HTTP status and the message for the respondent (a msg())."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def _empty(value: Any) -> bool:
    return value is None or value == "" or value == [] or value is False


def _number(value: Any) -> float | int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return value if value == value and abs(value) < 1e15 else None
    found = lenient.number(str(value)) if isinstance(value, str) else None
    return found[0] if found else None


def _choice(field: dict, value: Any) -> Any:
    for option in field["options"]:
        if str(option["value"]) == str(value) or option["label"] == str(value):
            return option["value"]
    raise Refused(422, msg("{field}: choose one of the options", field=field["label"]))


def _text(field: dict, value: Any) -> str:
    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        raise Refused(422, msg("{field}: the answer is not text", field=field["label"]))
    text = str(value).replace("\r\n", "\n").strip()
    if field["type"] != "long":
        text = " ".join(text.split())
    limit = min(field.get("max") or MAX_LONG, MAX_LONG) if field["type"] == "long" else \
        min(field.get("max") or MAX_SHORT, MAX_SHORT)
    if len(text) > limit:
        raise Refused(422, msg("{field}: at most {count} characters", field=field["label"], count=limit))
    if field.get("min") and len(text) < field["min"]:
        raise Refused(422, msg("{field}: at least {count} characters", field=field["label"], count=field["min"]))
    if field["type"] == "email" and not EMAIL.match(text):
        raise Refused(422, msg("{field}: not a valid e-mail address", field=field["label"]))
    return text


def _bounded(field: dict, value: Any) -> float | int:
    number = _number(value)
    if number is None:
        raise Refused(422, msg("{field}: not a number", field=field["label"]))
    if field.get("min") is not None and number < field["min"]:
        raise Refused(422, msg("{field}: at least {value}", field=field["label"], value=field["min"]))
    if field.get("max") is not None and number > field["max"]:
        raise Refused(422, msg("{field}: at most {value}", field=field["label"], value=field["max"]))
    if field["type"] == "rating" and int(number) != number:
        raise Refused(422, msg("{field}: not a number", field=field["label"]))
    return int(number) if float(number).is_integer() else number


def file_type(name: str, data: bytes, field: dict) -> str:
    """The media type of a file answer (its extension, its first bytes), within the field's limits; else Refused."""
    extension = str(name or "").rsplit(".", 1)[-1].lower() if "." in str(name or "") else ""
    kind = FILE_TYPES.get(extension)
    accepted = field.get("accept") or []
    if kind is None or (accepted and extension not in accepted and not (
            extension in ("jpg", "jpeg") and {"jpg", "jpeg"} & set(accepted))):
        listed = ", ".join(accepted or sorted(FILE_TYPES))
        raise Refused(415, msg("{field}: this kind of file is not accepted ({types})", field=field["label"],
                               types=listed))
    limit = min(field.get("max") or MAX_FILE_MB, MAX_FILE_MB)
    if len(data) > limit * 1024 * 1024:
        raise Refused(413, msg("{field}: the file is larger than {size} MB", field=field["label"], size=limit))
    if not data:
        raise Refused(400, msg("The file is empty"))
    if kind in SIGNATURES and not data.startswith(SIGNATURES[kind]):
        raise Refused(415, msg("The file's content is not what its type says"))
    return kind


def _answer(field: dict, value: Any) -> Any:
    kind = field["type"]
    if kind in LENGTHS:
        return _text(field, value)
    if kind in ("number", "slider", "rating"):
        return _bounded(field, value)
    if kind == "check":
        return value is True
    if kind == "date":
        if not isinstance(value, str) or not DATE.match(value):
            raise Refused(422, msg("{field}: not a date", field=field["label"]))
        return value
    if kind == "multi":
        if not isinstance(value, list) or len(value) > len(field["options"]):
            raise Refused(422, msg("{field}: choose one of the options", field=field["label"]))
        chosen = [_choice(field, one) for one in value]
        return [option["value"] for option in field["options"] if option["value"] in chosen]
    if kind in CHOICES:
        return _choice(field, value)
    return None


def check(data: dict, answers: Any, files: dict[str, tuple[str, bytes]] | None = None) -> dict[str, Any]:
    """{field id: answer} for every field of the form (None when left empty); `files` {field id: (name, bytes)} are
    checked here and kept by the caller. Refused with the first problem found."""
    if not isinstance(answers, dict):
        raise Refused(400, msg("The answers are not readable"))
    files = files or {}
    kept: dict[str, Any] = {}
    for field in data["fields"]:
        name = field["id"]
        if field["type"] == "file":
            sent = files.get(name)
            if sent is not None:
                file_type(sent[0], sent[1], field)
            kept[name] = None
            if sent is None and field.get("required"):
                raise Refused(422, msg("{field}: this answer is required", field=field["label"]))
            continue
        value = answers.get(name)
        if isinstance(value, str) and not value.strip():
            value = None
        if _empty(value):
            if field.get("required"):
                raise Refused(422, msg("{field}: this answer is required", field=field["label"]))
            kept[name] = False if field["type"] == "check" else [] if field["type"] == "multi" else None
            continue
        kept[name] = _answer(field, value)
    return kept


# ----- CSV ---------------------------------------------------------------------------------------------------------

def _labels(field: dict) -> dict[str, str]:
    return {str(option["value"]): option["label"] for option in field.get("options") or []}


def cell(field: dict, value: Any) -> str:
    """An answer as a spreadsheet cell: the options' labels, yes / no, a file's name."""
    if value is None:
        return ""
    if field["type"] == "multi" and isinstance(value, list):
        labels = _labels(field)
        return "; ".join(labels.get(str(one), str(one)) for one in value)
    if field["type"] in CHOICES:
        return _labels(field).get(str(value), str(value))
    if field["type"] == "check":
        return "yes" if value is True else "no"
    if field["type"] == "file" and isinstance(value, dict):
        return str(value.get("name") or "")
    return str(value)


def _safe(text: str) -> str:
    return "'" + text if text.startswith(UNSAFE_START) else text


def csv_bytes(data: dict, responses: list[dict]) -> bytes:
    """The responses (each {"submitted_at", "name", "answers"}) as CSV, oldest first, with a BOM for Excel."""
    out = io.StringIO()
    writer = csv.writer(out, quoting=csv.QUOTE_MINIMAL, lineterminator="\r\n")
    fields = data["fields"]
    writer.writerow(["Submitted", "Account"] + [_safe(field["label"]) for field in fields])
    for response in responses:
        answers = response.get("answers") or {}
        writer.writerow([str(response.get("submitted_at") or ""), _safe(str(response.get("name") or ""))]
                        + [_safe(cell(field, answers.get(field["id"]))) for field in fields])
    return ("﻿" + out.getvalue()).encode("utf-8")
