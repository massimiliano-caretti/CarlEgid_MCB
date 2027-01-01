"""
Health data stays on this computer: the health side of the confidentiality rule (engine/security/privacy/sensitive.py).

A reader of medical files (biosignals, HL7 / FHIR records, DICOM, medical images...) calls mark_health_data once it
read one: the chat is marked with the "health" category (persisted with the chat, so later turns stay marked) and
every path that would send something derived from it to another computer asks first with an explicit health-data
warning, or refuses where no dialog is possible (the list is in engine/security/privacy/sensitive.py).

Both call forms are accepted:
    mark_health_data(context)                                  # a ToolContext, an expert session, or the chat id
    mark_health_data(settings, conversation_id, source="...")  # a settings / services holder and the chat id
    health_data_marked(context) / health_data_marked(settings, conversation_id)

Dates of a clinical record (FHIR, HL7 v2, DICOM) are shown with their year only unless the user asks for the
identifiers (year_only_dates / dicom_year): the day of a visit or of a test identifies a person as much as a name.
"""

from __future__ import annotations

import re
from typing import Any

from engine.security.privacy.sensitive import HEALTH, NOT_A_MEDICAL_DEVICE, mark_sensitive, sensitive_categories

HEALTH_FLAG = "sensitive_health_data"          # also set on the context object (older readers look at it)
MASKED = "present (masked)"                    # how a structured reader shows a masked identifier field

DATES_MASKED = "day and month of the dates (year only)"   # the label listed among the masked fields

__all__ = ["DATES_MASKED", "HEALTH_FLAG", "MASKED", "NOT_A_MEDICAL_DEVICE", "dicom_year", "health_data_marked",
           "mark_health_data", "year_only_dates"]

# ISO 8601 dates and date-times (FHIR, the readable HL7 view): 2024-03-15, 2024-03, 2024-03-15T08:30:00+01:00
_ISO_DATE = re.compile(r"(?<![\d-])(\d{4})-(?:0[1-9]|1[0-2])(?:-(?:0[1-9]|[12]\d|3[01]))?"
                       r"(?:[T ](?:[01]\d|2[0-3]):[0-5]\d(?::[0-5]\d(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?(?![\d-])")
# Compact HL7 / DICOM timestamps: YYYYMMDD[HHMM[SS[.ffff]]][+ZZZZ] (a year from 1800 to 2199)
_COMPACT_DATE = re.compile(r"(?<![\d.])(1[89]\d{2}|2[01]\d{2})(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])"
                           r"(?:\d{2,6}(?:\.\d+)?)?(?:[+-]\d{4})?(?![\d.])")


def year_only_dates(text: str, compact: bool = False) -> tuple[str, bool]:
    """(text with every date reduced to its year, whether any was reduced); compact: also YYYYMMDD timestamps."""
    changed = False

    def year(match: re.Match) -> str:
        nonlocal changed
        changed = True
        return match.group(1)

    text = _ISO_DATE.sub(year, text)
    if compact:
        text = _COMPACT_DATE.sub(year, text)
    return text, changed


def dicom_year(value: str) -> str:
    """The year of a DICOM DA value (YYYYMMDD), '' when it has none."""
    found = re.match(r"\s*(\d{4})", value or "")
    return found.group(1) if found else ""


def _target(context: Any, conversation_id: str | None) -> Any:
    """The chat id when given explicitly (settings form), otherwise the context itself."""
    return conversation_id if conversation_id is not None else context


def mark_health_data(context: Any, conversation_id: str | None = None, source: str = "") -> None:
    """The chat holds health data from now on."""
    target = _target(context, conversation_id)
    if not target:
        return
    if conversation_id is None and not isinstance(context, str):
        try:
            setattr(context, HEALTH_FLAG, True)
        except (AttributeError, TypeError):
            pass
    mark_sensitive(target, HEALTH, source or "health file")


def health_data_marked(context: Any, conversation_id: str | None = None) -> bool:
    """True when the chat read health data."""
    target = _target(context, conversation_id)
    if not target:
        return False
    if conversation_id is None and not isinstance(context, str) and getattr(context, HEALTH_FLAG, False) is True:
        return True
    return HEALTH in sensitive_categories(target)
