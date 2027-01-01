"""
HL7 version 2 messages (pipe-delimited: ADT, ORU, ORM, OML, SIU, MDM, VXU, RDE, DFT, ACK...), pure Python.

Structure: segments separated by carriage returns (\\r; \\n and \\r\\n accepted), each "SEG|field|field...". MSH
defines the separators: MSH-1 is the field separator itself, MSH-2 the encoding characters (component ^, repetition
~, escape \\, subcomponent &; a fifth character, truncation #, in v2.7+). Fields hold repetitions, repetitions
components, components subcomponents. Escape sequences: \\F\\ \\S\\ \\T\\ \\R\\ \\E\\ (the separators), \\Xhh..\\ (hex
bytes), \\.br\\ (line break), \\H\\ \\N\\ (highlighting, dropped), \\Cxxyy\\ \\Mxxyyzz\\ (character sets, dropped),
\\.sp\\ \\.in\\ \\.ti\\ \\.ce\\ \\.fi\\ \\.nf\\ (formatting, a space). MLLP framing (0x0B ... 0x1C 0x0D) and batch envelopes
(FHS / BHS / BTS / FTS) are accepted; every MSH starts a message.

Described readably: the message type in words (ADT^A01 = admit / visit notification...), sender, receiver, time,
the patient (identifiers masked unless asked), the visit, orders (ORC / OBR), results (OBX: code, value, units,
reference range, abnormal flag and status as recorded), diagnoses, allergies, notes; `segments` view: every segment
with its numbered fields named. Fields that identify a person (PID names / ids / birth date / address / phones /
SSN, NK1 contacts, guarantor, insured, merge ids, visit / account numbers) are masked; Z-segments (site-defined)
are masked whole; the dates keep only their year. Sizes are bounded (messages, segments, fields).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from engine.formats.health.privacy import DATES_MASKED, MASKED, NOT_A_MEDICAL_DEVICE, year_only_dates
from engine.formats.common.budget import check_size

HL7_SUFFIXES = (".hl7", ".hl7v2", ".er7")
MAX_BYTES = 64 * 1024 * 1024
MAX_MESSAGES = 10_000
MAX_SEGMENTS = 200_000
MAX_LISTED_RESULTS = 200

MESSAGE_TYPES = {
    "ADT": "patient administration", "ORU": "observation results", "ORM": "order", "OML": "laboratory order",
    "ORL": "laboratory order response", "ORR": "order response", "SIU": "scheduling information",
    "MDM": "medical document management", "DFT": "detailed financial transaction", "BAR": "billing account record",
    "ACK": "acknowledgement", "QRY": "query", "QBP": "query by parameter", "RSP": "query response",
    "RDE": "pharmacy encoded order", "RDS": "pharmacy dispense", "RAS": "pharmacy administration",
    "VXU": "vaccination record update", "MFN": "master file notification", "OMG": "general clinical order",
    "OMI": "imaging order", "ORG": "general order response", "PPR": "problem", "REF": "referral",
    "RGV": "pharmacy give", "SRM": "schedule request", "OUL": "unsolicited laboratory observation",
    "OPL": "population / location order", "ADR": "patient administration response", "MFK": "master file acknowledgement",
}
EVENTS = {
    ("ADT", "A01"): "admit / visit notification", ("ADT", "A02"): "transfer of a patient",
    ("ADT", "A03"): "discharge / end visit", ("ADT", "A04"): "register a patient",
    ("ADT", "A05"): "pre-admit a patient", ("ADT", "A06"): "change an outpatient to an inpatient",
    ("ADT", "A07"): "change an inpatient to an outpatient", ("ADT", "A08"): "update patient information",
    ("ADT", "A09"): "patient departing (tracking)", ("ADT", "A10"): "patient arriving (tracking)",
    ("ADT", "A11"): "cancel admit / visit", ("ADT", "A12"): "cancel transfer", ("ADT", "A13"): "cancel discharge",
    ("ADT", "A17"): "swap patients", ("ADT", "A18"): "merge patient information",
    ("ADT", "A23"): "delete a patient record", ("ADT", "A28"): "add person information",
    ("ADT", "A29"): "delete person information", ("ADT", "A31"): "update person information",
    ("ADT", "A34"): "merge patient id only", ("ADT", "A39"): "merge person", ("ADT", "A40"): "merge patient",
    ("ADT", "A60"): "update allergy information", ("ORU", "R01"): "unsolicited observation result",
    ("ORU", "R30"): "point-of-care observation", ("ORM", "O01"): "general order", ("OML", "O21"): "laboratory order",
    ("ORL", "O22"): "laboratory order acknowledgement", ("SIU", "S12"): "new appointment booking",
    ("SIU", "S13"): "appointment rescheduling", ("SIU", "S14"): "appointment modification",
    ("SIU", "S15"): "appointment cancellation", ("SIU", "S26"): "patient did not show up",
    ("MDM", "T01"): "original document notification", ("MDM", "T02"): "original document with content",
    ("MDM", "T04"): "document status change with content", ("MDM", "T08"): "document edit with content",
    ("MDM", "T11"): "document cancel", ("VXU", "V04"): "unsolicited vaccination record update",
    ("RDE", "O11"): "pharmacy / treatment encoded order", ("RAS", "O17"): "pharmacy / treatment administration",
    ("DFT", "P03"): "post detail financial transaction", ("BAR", "P01"): "add patient account",
}
SEGMENTS = {
    "MSH": "message header", "EVN": "event type", "PID": "patient identification", "PD1": "patient additional demographic",
    "PV1": "patient visit", "PV2": "patient visit, additional", "NK1": "next of kin / associated parties",
    "ORC": "common order", "OBR": "observation request", "OBX": "observation / result", "NTE": "notes and comments",
    "AL1": "allergy", "DG1": "diagnosis", "PR1": "procedure", "IN1": "insurance", "IN2": "insurance, additional",
    "GT1": "guarantor", "MSA": "message acknowledgement", "ERR": "error", "RXA": "pharmacy administration",
    "RXE": "pharmacy encoded order", "RXO": "pharmacy order", "RXR": "pharmacy route", "RXC": "pharmacy component",
    "SPM": "specimen", "TXA": "transcription document header", "SCH": "scheduling activity", "AIS": "appointment service",
    "AIG": "appointment general resource", "AIL": "appointment location", "AIP": "appointment personnel",
    "RGS": "resource group", "MRG": "merge patient information", "ROL": "role", "TQ1": "timing / quantity",
    "FT1": "financial transaction", "QRD": "query definition", "QPD": "query parameter", "QAK": "query acknowledgement",
    "SFT": "software", "UAC": "user authentication", "PRT": "participation", "IAM": "adverse reaction",
    "BHS": "batch header", "BTS": "batch trailer", "FHS": "file header", "FTS": "file trailer", "CTI": "clinical trial",
}
FIELD_NAMES = {
    "MSH": {3: "sending application", 4: "sending facility", 5: "receiving application", 6: "receiving facility",
            7: "date/time of message", 9: "message type", 10: "control id", 11: "processing id", 12: "version"},
    "EVN": {1: "event type", 2: "recorded", 4: "reason", 5: "operator", 6: "event occurred"},
    "PID": {1: "set id", 2: "patient id (external)", 3: "patient identifier list", 4: "alternate patient id",
            5: "patient name", 6: "mother's maiden name", 7: "date/time of birth", 8: "administrative sex",
            9: "patient alias", 10: "race", 11: "patient address", 12: "county", 13: "phone (home)",
            14: "phone (business)", 15: "primary language", 16: "marital status", 17: "religion",
            18: "patient account number", 19: "SSN", 20: "driver's licence", 21: "mother's identifier",
            22: "ethnic group", 23: "birth place", 24: "multiple birth", 25: "birth order", 26: "citizenship",
            29: "death date/time", 30: "death indicator"},
    "PV1": {1: "set id", 2: "patient class", 3: "assigned location", 4: "admission type", 6: "prior location",
            7: "attending doctor", 8: "referring doctor", 9: "consulting doctor", 10: "hospital service",
            14: "admit source", 17: "admitting doctor", 18: "patient type", 19: "visit number",
            36: "discharge disposition", 44: "admit date/time", 45: "discharge date/time", 50: "alternate visit id"},
    "NK1": {1: "set id", 2: "name", 3: "relationship", 4: "address", 5: "phone", 6: "business phone",
            7: "contact role"},
    "ORC": {1: "order control", 2: "placer order number", 3: "filler order number", 5: "order status",
            9: "date/time of transaction", 10: "entered by", 12: "ordering provider", 16: "control reason"},
    "OBR": {1: "set id", 2: "placer order number", 3: "filler order number", 4: "universal service id",
            6: "requested date/time", 7: "observation date/time", 13: "relevant clinical information",
            14: "specimen received", 15: "specimen source", 16: "ordering provider", 22: "results reported",
            24: "diagnostic service section", 25: "result status", 27: "quantity / timing", 32: "principal interpreter"},
    "OBX": {1: "set id", 2: "value type", 3: "observation identifier", 4: "sub-id", 5: "observation value",
            6: "units", 7: "reference range", 8: "abnormal flags", 11: "result status", 14: "observation date/time",
            15: "producer", 16: "responsible observer", 17: "method", 18: "equipment", 19: "analysis date/time"},
    "NTE": {1: "set id", 2: "source", 3: "comment", 4: "comment type"},
    "AL1": {1: "set id", 2: "allergen type", 3: "allergen", 4: "severity", 5: "reaction", 6: "identification date"},
    "DG1": {1: "set id", 3: "diagnosis code", 4: "description", 5: "date/time", 6: "type", 15: "priority"},
    "PR1": {3: "procedure code", 4: "description", 5: "date/time", 6: "functional type"},
    "MSA": {1: "acknowledgement code", 2: "control id", 3: "text message"},
    "ERR": {1: "error code and location", 3: "HL7 error code", 4: "severity", 8: "user message"},
    "IN1": {2: "insurance plan", 3: "company id", 4: "company name", 16: "insured's name", 17: "relationship",
            18: "insured's birth date", 19: "insured's address", 36: "policy number", 49: "insured's id"},
    "GT1": {2: "guarantor number", 3: "guarantor name", 5: "guarantor address", 6: "phone (home)",
            7: "phone (business)", 8: "birth date", 12: "SSN"},
    "MRG": {1: "prior patient identifier list", 2: "prior alternate patient id", 3: "prior account number",
            4: "prior patient id", 5: "prior visit number", 6: "prior alternate visit id", 7: "prior patient name"},
    "RXA": {3: "start of administration", 4: "end of administration", 5: "administered code", 6: "amount",
            7: "units", 9: "notes", 15: "lot number", 17: "manufacturer", 20: "completion status"},
    "RXE": {2: "give code", 3: "give amount min", 5: "give units", 6: "dosage form", 21: "pharmacist instructions"},
    "SPM": {2: "specimen id", 4: "specimen type", 8: "source site", 17: "collection date/time"},
    "TXA": {2: "document type", 4: "activity date/time", 12: "unique document number", 17: "completion status"},
    "SCH": {7: "appointment reason", 11: "timing", 25: "filler status"},
}
# Fields that identify a person: shown as "present (masked)" unless the user asks
SENSITIVE_FIELDS = {
    "PID": {2, 3, 4, 5, 6, 7, 9, 11, 12, 13, 14, 18, 19, 20, 21, 23, 29},
    "PD1": {3, 4}, "PV1": {19, 50}, "NK1": set(range(2, 40)) - {3, 7, 15},
    "IN1": {16, 18, 19, 36, 49}, "IN2": {1, 2, 6, 8}, "GT1": {2, 3, 4, 5, 6, 7, 8, 12, 19},
    "MRG": {1, 2, 3, 4, 5, 6, 7}, "QRD": {8}, "QPD": {3, 4, 5, 6, 7, 8}, "ACC": {7}, "UAC": {2},
}
# Coded elements (CE / CWE: identifier ^ text ^ coding system), person names (XPN: family ^ given ^ middle ^ suffix
# ^ prefix) and providers (XCN: id ^ family ^ given ^ middle ^ suffix ^ prefix): shown as words
CODED_FIELDS = {("OBX", 3), ("OBR", 4), ("AL1", 3), ("AL1", 2), ("DG1", 3), ("PR1", 3), ("RXA", 5), ("RXE", 2),
                ("SPM", 4), ("TXA", 2), ("SCH", 7), ("PV1", 10), ("PID", 15), ("PID", 16), ("PID", 10), ("PID", 22),
                ("NK1", 3), ("RXA", 7), ("OBX", 6), ("RXE", 5), ("OBR", 15), ("EVN", 4), ("MSH", 9)}
NAME_FIELDS = {("PID", 5), ("PID", 6), ("PID", 9), ("NK1", 2), ("IN1", 16), ("GT1", 3), ("MRG", 7)}
PROVIDER_FIELDS = {("PV1", 7), ("PV1", 8), ("PV1", 9), ("PV1", 17), ("ORC", 10), ("ORC", 12), ("OBR", 16),
                   ("OBR", 32), ("OBX", 16), ("EVN", 5)}
ABNORMAL_FLAGS = {"H": "high", "L": "low", "HH": "critically high", "LL": "critically low", "A": "abnormal",
                  "AA": "critically abnormal", "N": "normal", ">": "above the absolute high", "<": "below the absolute low",
                  "POS": "positive", "NEG": "negative", "I": "intermediate", "R": "resistant", "S": "susceptible"}
RESULT_STATUS = {"F": "final", "P": "preliminary", "C": "corrected", "X": "cannot be obtained", "R": "not verified",
                 "I": "pending", "D": "deleted", "W": "wrong (withdrawn)", "S": "partial", "A": "some results available"}
PATIENT_CLASS = {"I": "inpatient", "O": "outpatient", "E": "emergency", "P": "pre-admit", "R": "recurring",
                 "B": "obstetrics", "C": "commercial account", "N": "not applicable", "U": "unknown"}
ORDER_CONTROL = {"NW": "new order", "OK": "order accepted", "CA": "cancel request", "CR": "cancelled as requested",
                 "DC": "discontinue", "XO": "change order", "SC": "status changed", "RE": "observations to follow",
                 "SN": "send order number", "HD": "hold", "RL": "release hold"}
ALLERGY_SEVERITY = {"SV": "severe", "MO": "moderate", "MI": "mild", "U": "unknown"}
ACK_CODES = {"AA": "accepted", "AE": "error", "AR": "rejected", "CA": "commit accepted", "CE": "commit error",
             "CR": "commit rejected"}


DEFAULT_ENCODING = "^~\\&"                     # component, repetition, escape, subcomponent


class HL7Error(ValueError):
    """Not an HL7 v2 message (or damaged)."""


@dataclass
class Segment:
    name: str
    fields: list[str]                         # fields[n] = field n (fields[0] = the segment name)


@dataclass
class Message:
    segments: list[Segment] = field(default_factory=list)
    separators: str = "|^~\\&"

    def first(self, name: str) -> Segment | None:
        return next((s for s in self.segments if s.name == name), None)

    def all(self, name: str) -> list[Segment]:
        return [s for s in self.segments if s.name == name]


def is_hl7v2_file(path: Path) -> bool:
    path = Path(path)
    try:
        with open(path, "rb") as handle:
            head = handle.read(1024)
    except OSError:
        return False
    head = head.lstrip(b"\x0b\xef\xbb\xbf \r\n\t")
    if head.startswith((b"FHS", b"BHS")):
        return b"MSH" in head or path.suffix.lower() in HL7_SUFFIXES
    # MSH, the field separator, 3-5 encoding characters, the field separator again ("MSH|^~\\&|")
    return re.match(rb"MSH([^A-Za-z0-9\s])[^A-Za-z0-9\s]{3,5}\1", head) is not None


def unescape(text: str, separators: str = "|^~\\&") -> str:
    """The HL7 escape sequences of one value replaced by what they stand for."""
    escape = separators[3] if len(separators) > 3 else "\\"
    if escape not in text:
        return text
    out = []
    position = 0
    while position < len(text):
        char = text[position]
        end = text.find(escape, position + 1) if char == escape else -1
        if char != escape or end < 0:
            out.append(char)
            position += 1
            continue
        code = text[position + 1:end]
        position = end + 1
        simple = {"F": separators[0], "S": separators[1], "R": separators[2], "E": escape,
                  "T": separators[4] if len(separators) > 4 else "&"}
        if code in simple:
            out.append(simple[code])
        elif code.startswith("X") and re.fullmatch(r"X([0-9A-Fa-f]{2})+", code):
            out.append(bytes.fromhex(code[1:]).decode("utf-8", errors="replace"))
        elif code == ".br":
            out.append("\n")
        elif code in ("H", "N") or code.startswith(("C", "M", "Z")):
            continue
        elif code.startswith("."):
            out.append(" ")
        else:
            out.append(escape + code + escape)
    return "".join(out)


def parse_messages(text: str) -> list[Message]:
    text = text.replace("\x0b", "").replace("\x1c", "\r").lstrip("﻿")
    lines = [line for line in re.split(r"\r\n|\r|\n", text) if line.strip()]
    if len(lines) > MAX_SEGMENTS:
        raise HL7Error(f"more than {MAX_SEGMENTS} segments")
    messages: list[Message] = []
    current: Message | None = None
    for line in lines:
        name = line[:3]
        if name == "MSH":
            if len(line) < 8:
                raise HL7Error("MSH segment too short")
            field_sep = line[3]
            encoding = line[4:line.index(field_sep, 4)] if field_sep in line[4:] else line[4:8]
            # a short MSH-2 keeps the standard characters for the positions it leaves out (never an IndexError)
            separators = field_sep + encoding + DEFAULT_ENCODING[len(encoding):]
            if len(messages) >= MAX_MESSAGES:
                break
            current = Message(separators=separators)
            messages.append(current)
            parts = line.split(field_sep)
            # MSH-1 is the separator itself and MSH-2 the encoding characters
            current.segments.append(Segment("MSH", ["MSH", field_sep, encoding] + parts[2:]))
            continue
        if name in ("FHS", "BHS", "BTS", "FTS"):
            continue
        if current is None:
            raise HL7Error("the file does not start with an MSH segment")
        if not re.fullmatch(r"[A-Z][A-Z0-9]{2}", name):
            # a line break inside a value (some exports wrap long values): appended to the previous segment
            last = current.segments[-1]
            last.fields[-1] += "\n" + line
            continue
        current.segments.append(Segment(name, line.split(current.separators[0])))
    if not messages:
        raise HL7Error("no MSH segment found")
    return messages


def read_hl7_file(path: Path) -> list[Message]:
    path = Path(path)
    check_size(path, MAX_BYTES, HL7Error, "HL7 file too large")
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("latin-1")
    return parse_messages(text)


class _View:
    """Values of a message, unescaped, with the identifying fields masked unless shown."""

    def __init__(self, message: Message, show: bool):
        self.message = message
        self.show = show
        self.masked: set[str] = set()

    def sensitive(self, segment: Segment, number: int) -> bool:
        return segment.name.startswith("Z") or number in SENSITIVE_FIELDS.get(segment.name, set())

    def raw(self, segment: Segment | None, number: int) -> str:
        if segment is None or number >= len(segment.fields):
            return ""
        return segment.fields[number]

    def value(self, segment: Segment | None, number: int, readable: bool = True) -> str:
        """The field readably: repetitions joined by "; ", components by " " (coded values as text (code))."""
        raw = self.raw(segment, number)
        if not raw:
            return ""
        if not self.show and self.sensitive(segment, number):
            label = FIELD_NAMES.get(segment.name, {}).get(number, f"{segment.name}-{number}")
            self.masked.add(label)
            return MASKED
        if segment.name == "MSH" and number in (1, 2):
            return raw
        kind = (segment.name, number)
        if segment.name == "OBX" and number == 5 and self.raw(segment, 2) in ("CE", "CWE", "CF", "CNE"):
            kind = ("OBX", 3)                                  # a coded result value
        return "; ".join(self._repetition(rep, readable, kind) for rep in raw.split(self.message.separators[2]) if rep)

    def _repetition(self, raw: str, readable: bool, kind: tuple[str, int]) -> str:
        seps = self.message.separators
        components = [unescape(c.replace(seps[4] if len(seps) > 4 else "&", " "), seps) for c in raw.split(seps[1])]
        if not readable:
            return seps[1].join(components)
        part = (components + [""] * 7)
        if kind in CODED_FIELDS and len(components) >= 2 and part[1]:
            system = f", {part[2]}" if part[2] else ""
            return f"{part[1]} ({part[0]}{system})" if part[0] else part[1]
        if kind in NAME_FIELDS:
            return " ".join(p for p in (part[4], part[1], part[2], part[0], part[3]) if p).strip()
        if kind in PROVIDER_FIELDS:
            name = " ".join(p for p in (part[5], part[2], part[3], part[1], part[4]) if p).strip()
            return f"{name} ({part[0]})" if name and part[0] else (name or part[0])
        return " ".join(c for c in components if c).strip()

    def component(self, segment: Segment | None, number: int, index: int) -> str:
        raw = self.raw(segment, number).split(self.message.separators[2])[0]
        parts = raw.split(self.message.separators[1])
        return unescape(parts[index], self.message.separators) if index < len(parts) else ""


def _date(value: str) -> str:
    found = re.match(r"(\d{4})(\d{2})?(\d{2})?(\d{2})?(\d{2})?", value or "")
    if not found:
        return value
    year, month, day, hour, minute = found.groups()
    text = year + (f"-{month}" if month else "") + (f"-{day}" if day else "")
    return text + (f" {hour}:{minute or '00'}" if hour else "")


def message_type(view: _View) -> tuple[str, str]:
    msh = view.message.first("MSH")
    code, event = view.component(msh, 9, 0), view.component(msh, 9, 1)
    words = EVENTS.get((code, event)) or MESSAGE_TYPES.get(code, "message")
    return f"{code}^{event}" if event else code, words


def describe_message(message: Message, number: int, show_identifiers: bool = False,
                     max_results: int = MAX_LISTED_RESULTS) -> tuple[str, set[str]]:
    """One message readably; returns the text and the names of the masked fields."""
    view = _View(message, show_identifiers)
    msh = message.first("MSH")
    kind, words = message_type(view)
    lines = [f"Message {number}: {kind} ({words}), HL7 version {view.value(msh, 12) or '?'}"]
    sender = " / ".join(v for v in (view.value(msh, 3), view.value(msh, 4)) if v)
    receiver = " / ".join(v for v in (view.value(msh, 5), view.value(msh, 6)) if v)
    if sender or receiver:
        lines.append(f"  From {sender or '?'} to {receiver or '?'}, sent {_date(view.raw(msh, 7))}, "
                     f"control id {view.value(msh, 10) or '?'}")
    evn = message.first("EVN")
    if evn is not None and view.raw(evn, 2):
        lines.append(f"  Event recorded {_date(view.raw(evn, 2))}")
    pid = message.first("PID")
    if pid is not None:
        parts = []
        for number_, label in ((3, "identifiers"), (5, "name"), (7, "birth date"), (8, "sex"), (11, "address"),
                               (13, "phone"), (19, "SSN"), (16, "marital status"), (15, "language")):
            value = view.value(pid, number_)
            if value:
                if number_ == 7 and value != MASKED:
                    value = _date(view.raw(pid, 7))
                if number_ == 8:
                    value = {"M": "male", "F": "female", "O": "other", "U": "unknown", "A": "ambiguous",
                             "N": "not applicable"}.get(value, value)
                parts.append(f"{label} {value}")
        if view.raw(pid, 30) == "Y" or view.raw(pid, 29):
            parts.append("deceased")
        lines.append("  Patient: " + ("; ".join(parts) if parts else "(no details)"))
    for nk1 in message.all("NK1"):
        relation = view.value(nk1, 3)
        lines.append(f"  Contact person: {relation or 'relationship not given'}; name {view.value(nk1, 2) or '-'}")
    pv1 = message.first("PV1")
    if pv1 is not None:
        visit = []
        patient_class = view.raw(pv1, 2)
        if patient_class:
            visit.append(PATIENT_CLASS.get(patient_class, patient_class))
        for number_, label in ((3, "location"), (10, "service"), (7, "attending"), (19, "visit number")):
            value = view.value(pv1, number_)
            if value:
                visit.append(f"{label} {value}")
        for number_, label in ((44, "admitted"), (45, "discharged")):
            if view.raw(pv1, number_):
                visit.append(f"{label} {_date(view.raw(pv1, number_))}")
        lines.append("  Visit: " + ", ".join(visit))
    for al1 in message.all("AL1"):
        lines.append(f"  Allergy: {view.value(al1, 3)}" + (f", reaction {view.value(al1, 5)}" if view.value(al1, 5) else "")
                     + (f", severity {ALLERGY_SEVERITY.get(view.raw(al1, 4), view.value(al1, 4))}" if view.raw(al1, 4) else "")
                     + " (as recorded)")
    for dg1 in message.all("DG1"):
        lines.append(f"  Diagnosis recorded in the message: {view.value(dg1, 3) or view.value(dg1, 4)}"
                     + (f" ({view.value(dg1, 6)})" if view.value(dg1, 6) else ""))
    for orc in message.all("ORC"):
        control = view.raw(orc, 1)
        lines.append(f"  Order control {control} ({ORDER_CONTROL.get(control, 'see HL7 table 0119')})"
                     + (f", placer {view.value(orc, 2)}" if view.value(orc, 2) else "")
                     + (f", ordered by {view.value(orc, 12)}" if view.value(orc, 12) else ""))
    results = 0
    for segment in message.segments:
        if segment.name == "OBR":
            status = view.raw(segment, 25)
            lines.append(f"  Order / request: {view.value(segment, 4) or '?'}"
                         + (f", observed {_date(view.raw(segment, 7))}" if view.raw(segment, 7) else "")
                         + (f", status {RESULT_STATUS.get(status, status)}" if status else "")
                         + (f", ordered by {view.value(segment, 16)}" if view.value(segment, 16) else ""))
        elif segment.name == "OBX":
            results += 1
            if results > max_results:
                continue
            lines.append("    " + describe_obx(view, segment))
        elif segment.name == "NTE":
            comment = view.value(segment, 3)
            if comment:
                lines.append(f"    Note: {comment[:500]}")
        elif segment.name == "RXA":
            lines.append(f"  Administered: {view.value(segment, 5)} {view.value(segment, 6)} {view.value(segment, 7)}"
                         f" on {_date(view.raw(segment, 3))}".rstrip())
        elif segment.name == "RXE":
            lines.append(f"  Pharmacy order: {view.value(segment, 2)} {view.value(segment, 3)} {view.value(segment, 5)}")
        elif segment.name == "TXA":
            lines.append(f"  Document: {view.value(segment, 2)}, status {view.value(segment, 17) or '?'}")
        elif segment.name == "SCH":
            lines.append(f"  Appointment: {view.value(segment, 7) or '?'}, status {view.value(segment, 25) or '?'}")
        elif segment.name == "MSA":
            code = view.raw(segment, 1)
            lines.append(f"  Acknowledgement: {ACK_CODES.get(code, code)} of message {view.value(segment, 2)}"
                         + (f": {view.value(segment, 3)}" if view.value(segment, 3) else ""))
        elif segment.name == "ERR":
            lines.append(f"  Error: {view.value(segment, 8) or view.value(segment, 3) or view.value(segment, 1)}")
        elif segment.name == "MRG":
            lines.append(f"  Merge: prior identifiers {view.value(segment, 1) or '-'}")
        elif segment.name.startswith("Z"):
            if view.show:
                lines.append(f"  {segment.name} (site-defined): " + " | ".join(view.value(segment, i)
                                                                             for i in range(1, len(segment.fields))))
            else:
                view.masked.add(f"{segment.name} segment")
                lines.append(f"  {segment.name} (site-defined segment): {MASKED}")
    if results > max_results:
        lines.append(f"    ... {results - max_results} more results")
    counts: dict[str, int] = {}
    for segment in message.segments:
        counts[segment.name] = counts.get(segment.name, 0) + 1
    lines.append("  Segments: " + ", ".join(f"{name} x{n}" if n > 1 else name for name, n in counts.items()))
    return "\n".join(lines), view.masked


def describe_obx(view: _View, segment: Segment) -> str:
    kind = view.raw(segment, 2)
    code = view.value(segment, 3)
    sub = view.raw(segment, 4)
    if kind == "ED":
        raw = view.raw(segment, 5)
        value = f"encapsulated data ({view.component(segment, 5, 2) or 'document'}, {len(raw)} characters, not shown)"
    else:
        value = view.value(segment, 5)
    units = view.value(segment, 6)
    text = f"Result: {code}" + (f" [{sub}]" if sub else "") + f" = {value}" + (f" {units}" if units else "")
    if view.raw(segment, 7):
        text += f" (reference {view.value(segment, 7)})"
    flag = view.raw(segment, 8)
    if flag:
        text += f", flag {flag} ({'; '.join(ABNORMAL_FLAGS.get(f, f) for f in flag.split(view.message.separators[2]))}, as recorded)"
    status = view.raw(segment, 11)
    if status:
        text += f", {RESULT_STATUS.get(status, status)}"
    if view.raw(segment, 14):
        text += f", {_date(view.raw(segment, 14))}"
    return text


def describe_segments(message: Message, show_identifiers: bool = False) -> tuple[str, set[str]]:
    """Every segment with its numbered fields named (the `segments` view)."""
    view = _View(message, show_identifiers)
    lines = []
    for segment in message.segments:
        lines.append(f"{segment.name} ({SEGMENTS.get(segment.name, 'site-defined' if segment.name.startswith('Z') else 'segment')})")
        names = FIELD_NAMES.get(segment.name, {})
        for number in range(1, len(segment.fields)):
            if not segment.fields[number]:
                continue
            value = view.value(segment, number, readable=False)
            label = names.get(number, "")
            lines.append(f"  {segment.name}-{number}" + (f" {label}" if label else "") + f": {value[:400]}")
    return "\n".join(lines), view.masked


def describe_hl7(messages: list[Message], name: str, show_identifiers: bool = False, view: str = "summary",
                 max_listed: int = MAX_LISTED_RESULTS) -> str:
    lines = [NOT_A_MEDICAL_DEVICE,
             f"HL7 v2 file {name}: {len(messages)} message{'s' if len(messages) != 1 else ''}"]
    if len(messages) >= MAX_MESSAGES:
        lines.append(f"(only the first {MAX_MESSAGES} messages are read)")
    masked: set[str] = set()
    for number, message in enumerate(messages[:max_listed], 1):
        if view == "segments":
            kind, words = message_type(_View(message, show_identifiers))
            lines.append(f"Message {number}: {kind} ({words})")
            text, hidden = describe_segments(message, show_identifiers)
        else:
            text, hidden = describe_message(message, number, show_identifiers, max_listed)
        if not show_identifiers:
            text, reduced = year_only_dates(text, compact=view == "segments")
            if reduced:
                hidden = hidden | {DATES_MASKED}
        lines.append(text)
        masked |= hidden
    if len(messages) > max_listed:
        lines.append(f"... {len(messages) - max_listed} more messages")
    if masked:
        lines.append("Masked (identifiers; shown only if the user asks: show_identifiers): " + ", ".join(sorted(masked)))
    elif show_identifiers:
        lines.append("Identifiers shown on request.")
    lines.append("Flags and statuses are as recorded in the message, not an interpretation.")
    return "\n".join(lines)


def short_description(messages: list[Message]) -> str:
    kinds: dict[str, int] = {}
    results = 0
    for message in messages:
        kind, words = message_type(_View(message, False))
        kinds[f"{kind} ({words})"] = kinds.get(f"{kind} ({words})", 0) + 1
        results += len(message.all("OBX"))
    text = f"HL7 v2: {len(messages)} message{'s' if len(messages) != 1 else ''}: " + ", ".join(
        f"{k}" + (f" x{n}" if n > 1 else "") for k, n in kinds.items())
    if results:
        text += f"; {results} results"
    return text + ". Health data: identifiers masked. " + NOT_A_MEDICAL_DEVICE
