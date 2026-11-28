"""
Model-facing definitions of the legal agent's tools (engine/domains/professional/legal/tools.py): descriptions, input
schemas, the flat operation catalogues of legal_source (source), legal_letter (kind) and legal_employment (action)
(engine/tools/framework/operations.py) and the MCP behaviour hints. Every statement here is checked against the code
of engine/domains/professional/legal (deadlines.py, sources.py, contracts.py, letters.py, employment.py): change
them together.

The prompt carries these schemas every turn, so the model-facing copies are brief: a catalogue tool shows its
discriminator (and the arguments every operation shares), the description names each operation's arguments, and
the catalogue keeps their full schemas, which operation_schema merges back so a call is validated against them.
"""

from __future__ import annotations

from engine.domains.professional.legal.contracts import TYPES as CONTRACT_TYPES
from engine.domains.professional.legal.deadlines import KINDS as TERM_KINDS, UNITS
from engine.domains.professional.legal.employment import DEFAULT_DIVISOR
from engine.domains.professional.legal.letters import FIELDS as LETTER_FIELDS, KINDS as LETTER_KINDS
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import OperationSpec, typed_brief_properties

OFFLINE_COMPUTE = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)
DATE = {"type": "string", "format": "date"}


def _text(description: str, **extra) -> dict:
    return {"type": "string", "description": description, **extra}


def _flat(properties: dict, names: tuple[str, ...], required: tuple[str, ...] = ()) -> dict:
    return {"type": "object", "properties": {name: properties[name] for name in names},
            **({"required": list(required)} if required else {})}


# --------------------------------------------------------------------------- #
# legal_deadline
# --------------------------------------------------------------------------- #

# amount out of range (deadlines.MAX_AMOUNT per unit) is refused by compute_deadline naming the range
DEADLINE_DESCRIPTION = (
    "Italian legal deadline calculator, computed by CarlEgid's code: the last day of a term after an event (or "
    "back from a date), with the rules applied: dies a quo excluded, holidays and Saturday, the 1-31 August "
    "suspension, free terms. Says what it does not model for the matter given.")
DEADLINE_SCHEMA = {
    "type": "object",
    "properties": {
        "start": _text("Event date (before: reference date), YYYY-MM-DD or DD/MM/YYYY"),
        "amount": {"type": "integer", "description": "Term length (max 30 years)"},
        "unit": {"type": "string", "enum": list(UNITS), "default": "days", "description": "Unit"},
        "kind": {"type": "string", "enum": list(TERM_KINDS), "default": "procedural",
                 "description": "procedural (court) or substantive (prescription, contracts)"},
        "direction": {"type": "string", "enum": ["after", "before"], "default": "after",
                      "description": "After the event or back from a date"},
        "august_suspension": {"type": "boolean", "description": "Force on / off (omitted: on if procedural)"},
        "free": {"type": "boolean", "default": False, "description": "Termine libero"},
        "matter": _text("labour, tax, urgent...: special rules reported"),
        "extra_holidays": {"type": "array", "items": {"type": "string"}, "description": "Local, YYYY-MM-DD"},
    },
    "required": ["start", "amount"],
}

# --------------------------------------------------------------------------- #
# legal_source
# --------------------------------------------------------------------------- #

SOURCE_PROPERTIES = {
    "source": {"type": "string", "enum": ["normattiva", "eurlex", "local"], "description": "Where the text comes from"},
    "act": _text("name of a known act: codice civile (c.c.), c.p.c., codice penale, c.p.p., costituzione, codice "
                 "del consumo, codice privacy, L. 431/1998, L. 392/1978, statuto dei lavoratori, L. 742/1969, D.Lgs. "
                 "81/2015, gdpr; otherwise kind + act_date + number"),
    "kind": _text("normattiva, act not known by name: legge, decreto legislativo, decreto legge, dpr, regio decreto, "
                  "dm, costituzione"),
    "act_date": {**DATE, "description": "normattiva: date of the act, YYYY-MM-DD"},
    "number": _text("number of the act"),
    "eu_kind": {"type": "string", "enum": ["regulation", "directive", "decision", "regolamento", "direttiva",
                                           "decisione", "r", "l", "d"],
                "description": "eurlex, act not known by name: its kind (the Italian names and the CELEX letters "
                               "R / L / D are accepted too)"},
    "year": {"type": "integer", "minimum": 1950, "maximum": 2100, "description": "eurlex: year of the EU act"},
    "article": _text("article, e.g. 1453, 2-bis (omitted: the whole act)"),
    "date": {**DATE, "description": "the version in force on this date, YYYY-MM-DD (omitted: the current one; "
                                    "local: the first file)"},
    "language": {"type": "string", "default": "IT", "description": "EUR-Lex language code (IT, EN, FR...)"},
    "paths": {"type": "array", "items": {"type": "string"},
              "description": "local: Akoma Ntoso / NIR files, versions of the same act"},
}
SOURCE_OPERATIONS = {
    "normattiva": OperationSpec("Italian act from Normattiva (act by name, or kind + act_date + number)",
                                _flat(SOURCE_PROPERTIES, ("act", "kind", "act_date", "number", "article", "date"))),
    "eurlex": OperationSpec("EU act from EUR-Lex (act by name, or eu_kind + year + number); date = a consolidated "
                            "version", _flat(SOURCE_PROPERTIES, ("act", "eu_kind", "year", "number", "article", "date",
                                                                "language"))),
    "local": OperationSpec("The version in force at a date among local Akoma Ntoso / NIR files",
                           _flat(SOURCE_PROPERTIES, ("paths", "article", "date"), ("paths",))),
}
# The prompt's copy: the source and the arguments' names, types and short descriptions (the owner, 2026-10-15); the
# catalogue above has the detail (find_tools 'legal_source <source>'), merged back for validation
SOURCE_SCHEMA = {"type": "object", "required": ["source"], "properties": {
    "source": SOURCE_PROPERTIES["source"],
    **typed_brief_properties(SOURCE_PROPERTIES, {
        "act": "Act by name", "kind": "normattiva: kind of act", "act_date": "normattiva: YYYY-MM-DD",
        "number": "Act number", "eu_kind": "eurlex: regulation|directive|decision", "year": "eurlex: year",
        "article": "Article", "date": "In force on, YYYY-MM-DD", "language": "eurlex: IT, EN...",
        "paths": "local: files"})}}
SOURCE_DESCRIPTION = (
    "The text of a law / article in force at a date, with its citation line: source=normattiva (online): an "
    "Italian act by name (codice civile, c.p.c., codice penale, costituzione, codice del consumo, statuto dei "
    "lavoratori, L. 431/1998...) or kind (legge, decreto legislativo...) + act_date + number; source=eurlex "
    "(online): gdpr or eu_kind regulation | directive | decision + year + number, language; source=local: paths of "
    "Akoma Ntoso / NIR versions. Also article, date (YYYY-MM-DD, the version in force). Cite only what this "
    "returns.")
SOURCE_ANNOTATIONS = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=True)

# --------------------------------------------------------------------------- #
# legal_contract_review, legal_letter
# --------------------------------------------------------------------------- #

CONTRACT_DESCRIPTION = (
    "Checks a contract (.docx, .pdf, .odt, .txt, .p7m) against its type's checklist by text patterns: missing "
    "elements, clauses presumed unfair (art. 33 Codice del consumo) or needing specific approval (art. 1341 c.c.), "
    "lease bounds. Identifiers masked; scans need OCR.")
CONTRACT_SCHEMA = {
    "type": "object",
    "properties": {
        "path": _text("The contract file"),
        "contract_type": {"type": "string", "enum": list(CONTRACT_TYPES),
                          "description": "Checklist (rent_*: L. 431/1998 leases)"},
        "show_identifiers": {"type": "boolean", "default": False,
                             "description": "true ONLY when the user asked to see names, fiscal codes, IBAN"},
    },
    "required": ["path", "contract_type"],
}
_LETTER_FIELDS = {"type": "object", "additionalProperties": False,
                  "description": "the template's values (any not given stays a placeholder)",
                  "properties": {name: _text(text) for name, text in zip(LETTER_FIELDS, (
                      "sender's name", "sender's address", "recipient", "recipient's address", "place",
                      "date of the letter (omitted: today)", "how it is sent (omitted: PEC / registered mail)",
                      "the contract or relationship", "diffida: the unperformed obligation",
                      "days given (omitted: 15 for diffida, messa_in_mora, reclamo)", "messa_in_mora: amount due",
                      "messa_in_mora: due date", "how to pay / refund", "recesso: date of the contract",
                      "recesso: goods or services", "recesso: delivery date (checks the 14 days)",
                      "recesso: order number", "reclamo: what happened", "reclamo: what is asked",
                      "GDPR: details to identify the data", "gdpr_cancellazione: the ground"))}}
LETTER_OPERATIONS = {kind: OperationSpec(summary, {"type": "object", "properties": {"fields": _LETTER_FIELDS}})
                     for kind, summary in zip(LETTER_KINDS, (
                         "Diffida ad adempiere (art. 1454 c.c.; at least 15 days)",
                         "Messa in mora (arts. 1219, 1224, 2943 c.c.)",
                         "Consumer withdrawal (art. 52 Codice del consumo; the 14 days are checked)",
                         "Complaint (reclamo)",
                         "GDPR access request (art. 15)",
                         "GDPR erasure request (art. 17)"))}
LETTER_DESCRIPTION = (
    "Drafts an Italian legal letter from a template, with the provisions cited (diffida art. 1454 c.c., recesso "
    "art. 52 Codice del consumo, GDPR arts. 15 / 17...); fields not given stay as visible placeholders. Writes a NEW "
    ".docx (or .txt) in the outputs folder; never sends it.")
LETTER_SCHEMA = {
    "type": "object",
    "properties": {
        "kind": {"type": "string", "enum": list(LETTER_KINDS), "description": "Template"},
        "fields": {"type": "object", "description": ", ".join(LETTER_FIELDS),
                   "additionalProperties": {"type": "string"}},
        "language": {"type": "string", "default": "it", "description": "en only for the GDPR letters"},
        "format": {"type": "string", "enum": ["docx", "txt"], "default": "docx", "description": "File format"},
    },
    "required": ["kind"],
}
LETTER_ANNOTATIONS = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False,
                                     open_world_hint=False)

# --------------------------------------------------------------------------- #
# legal_employment
# --------------------------------------------------------------------------- #

EMPLOYMENT_PROPERTIES = {
    "action": {"type": "string", "enum": ["tfr", "notice"], "description": "tfr or notice"},
    "years": {"type": "array", "description": "tfr: consecutive years", "minItems": 1, "items": {
        "type": "object", "required": ["year"], "properties": {
            "year": {"type": "integer", "minimum": 1982, "maximum": 2100, "description": "calendar year"},
            "pay": {"type": "number", "minimum": 0, "description": "gross pay of the year that counts for TFR"},
            "months": {"type": "integer", "minimum": 0, "maximum": 12, "default": 12,
                       "description": "months worked in the year (0: 12)"},
            "istat_increase": {"type": "number", "description": "ISTAT FOI increase of the year, percent (needed "
                                                                "when there is a fund to revalue)"}}}},
    "opening_fund": {"type": "number", "minimum": 0, "description": "tfr: fund at the start of the first year"},
    "received": {**DATE, "description": "notice: date the notice was received, YYYY-MM-DD"},
    "days": {"type": "integer", "description": "notice: length in calendar days (or months); 0 or less: not given"},
    "months": {"type": "integer", "description": "notice: length in months (or days); 0 or less: not given"},
    "table": {"type": "array", "description": "notice: the collective agreement's table (instead of days / months)",
              "items": {"type": "object", "properties": {
                  "level": {"type": "string", "description": "employee level"},
                  "min_years": {"type": "number", "description": "seniority from (years)"},
                  "max_years": {"type": "number", "description": "seniority up to, excluded (omitted: no limit)"},
                  "days": {"type": "integer", "description": "notice in days"},
                  "months": {"type": "integer", "description": "notice in months"}}}},
    "level": {"type": "string", "description": "notice with table: the employee's level"},
    "seniority_years": {"type": "number", "minimum": 0, "description": "notice with table: years of seniority"},
    "monthly_pay": {"type": "number", "minimum": 0, "description": "notice: monthly pay (gives the indemnity in "
                                                                   "lieu of notice)"},
    "divisor": {"type": "integer", "minimum": 0, "default": DEFAULT_DIVISOR,
                "description": f"notice: days of pay per month of the agreement (0: {DEFAULT_DIVISOR})"},
}
EMPLOYMENT_OPERATIONS = {
    "tfr": OperationSpec("Severance pay (TFR) year by year", _flat(EMPLOYMENT_PROPERTIES, ("years", "opening_fund"),
                                                                    ("years",))),
    "notice": OperationSpec("Notice period: last day and indemnity in lieu", _flat(
        EMPLOYMENT_PROPERTIES, ("received", "days", "months", "table", "level", "seniority_years", "monthly_pay",
                                "divisor"), ("received",))),
}
# The prompt's copy: the action and the arguments' names, types and short descriptions (the owner, 2026-10-15)
EMPLOYMENT_SCHEMA = {"type": "object", "required": ["action"], "properties": {
    "action": EMPLOYMENT_PROPERTIES["action"],
    **typed_brief_properties(EMPLOYMENT_PROPERTIES, {
        "years": ("tfr", {"year": "Year", "pay": "Gross pay", "months": "Months worked", "istat_increase": "ISTAT %"}),
        "opening_fund": "tfr", "received": "notice: YYYY-MM-DD", "days": "notice", "months": "notice",
        "table": ("notice: agreement table", {"level": "Level", "min_years": "From", "max_years": "Up to",
                                              "days": "Days", "months": "Months"}),
        "level": "notice", "seniority_years": "notice", "monthly_pay": "notice", "divisor": "notice"})}}
EMPLOYMENT_DESCRIPTION = (
    "Italian employment calculations, computed by CarlEgid's code. action=tfr: severance pay year by year (pay / "
    "13.5, 0.5% contribution, revaluation 1.5% + 75% ISTAT, 17% tax; not the tax at the end). action=notice: "
    "days | months, or the agreement's table with level and seniority_years; monthly_pay, divisor "
    f"({DEFAULT_DIVISOR}): last day and indemnity in lieu.")
