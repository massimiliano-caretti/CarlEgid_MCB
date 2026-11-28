"""
Confidential professional data: ONE rule for health, legal and financial files.

API for the readers (medical records, contracts and court documents, accounting and tax files...)
------------------------------------------------------------------------------------------------
    from engine.security.privacy.sensitive import mark_sensitive, mask_identifiers, HEALTH, LEGAL, FINANCIAL

    mark_sensitive(context, LEGAL, "contract.docx")    # once the file was read, BEFORE its content reaches the model
    masked = mask_identifiers(text, show=identifiers_requested(arguments))
    output = masked.text                                # names, fiscal codes, IBAN, birth dates, patient IDs masked
    output += "\n" + notice(LEGAL)                      # "Technical check, not legal advice."

  context    a ToolContext (or anything with a `conversation_id`, optionally `services`), or the chat id itself
  category   "health" | "legal" | "financial" (CATEGORIES); anything else raises ValueError (a typo must not
             silently leave a chat unprotected)
  source     what was read (a file name, a tool), for the log and the chat's record; never sent anywhere

mark_sensitive marks the chat, not only the turn: the categories are kept in the `sensitive_chats` table (deleted
with the chat), in memory for the life of the engine, and on the context object (`sensitive_categories` attribute),
so later turns, specialists and the end-of-turn paths of the same chat all see them. A mark is never removed
automatically. sensitive_categories(context) returns the categories of the chat (() = none); is_sensitive(context).
The health groups use engine/formats/health/privacy.py (mark_health_data / health_data_marked): thin wrappers over this.

Identifiers (mask_identifiers): what the model is shown has the personal identifiers masked unless the user asked to
see them; a reader offers the boolean argument SHOW_IDENTIFIERS_PROPERTY ("show_identifiers") and passes
show=identifiers_requested(arguments). Masked: Italian fiscal codes, IBAN (checksum verified), birth dates and
patient / record IDs after their label, names after a label (Patient:, Nome:, Sig., Mr. ...) and every later
occurrence of a name found, plus the names a reader already knows from the structure (names=...).
kinds=(IBAN, FISCAL_CODE) limits it to those identifiers (the dataset redaction of engine/security/privacy/pii.py).

The gate: what leaves this computer
-----------------------------------
In a chat marked sensitive nothing derived from it leaves this computer without an explicit approval, and the
approval dialog names the category (off_machine_warning):
  covered, ASK (always the dialog, with the warning; never automatic, not even with agent.expert_calls_approval:
  auto, full access, "approve all" or "always allow"; denied or unanswered = nothing sent):
    - expert calls and the remote role models (engine/agents/strategy/expert_call.py; identifiers also masked in the payload);
    - tools that send outward (Tool.remote_destination): remote MCP servers (http(s) beyond this computer),
      send_email, git_push, forge_pr, calendar_add_event with a CalDAV server, Home Assistant notifications
      (ha_control notify.* / a message), camera_notify to a channel, text typed into a web page (browser), a
      message to another chat (send_to_chat: from there it could leave unwarned); a tool that shows its dialog
      itself (PermissionPlan.confirms_itself) carries the same warning (deferred_dialog_caution);
  covered, REFUSED (no dialog is possible there):
    - the same tools in a turn of a user connected from the network (and expert calls never run for them anyway);
    - webhooks: the report / error excerpt is not attached ("report_withheld": "confidential"), only the event;
    - remote chat channels (Telegram, Discord, Matrix, Signal, email): the PC turns of the chat are not mirrored and a
      channel turn in the chat is not run; a generic notice (no category, no data) is sent instead;
    - Web Push: the notification of the chat says only that the answer is ready.
  not covered, on purpose:
    - web search / page fetch: the model sees the identifiers masked, so its queries cannot carry them, and the
      search tools are the way the user asks about the open topic itself;
    - the model server (ollama.base_url, llama.cpp): part of the user's own installation, chosen by the owner;
    - read-only share links: served by CarlEgid itself, created by the owner on purpose.

Standard notices (NOTICES, notice()): "CarlEgid is not a medical device and does not give diagnoses.",
"Technical check, not legal advice.", "Technical check, not tax advice.".
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import threading
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any

from engine.core.i18n import Localizable, msg
from engine.core.ids import utc_now_iso
from engine.core.service_views import ConversationStorage

logger = logging.getLogger(__name__)

HEALTH, LEGAL, FINANCIAL = "health", "legal", "financial"
CATEGORIES = (HEALTH, LEGAL, FINANCIAL)
CONTEXT_ATTRIBUTE = "sensitive_categories"
MAX_REMEMBERED_CHATS = 20000            # in-memory marks (the table keeps them all); oldest dropped beyond this
MAX_SOURCES = 20                        # sources kept per chat (the most recent ones)

NOT_A_MEDICAL_DEVICE = "CarlEgid is not a medical device and does not give diagnoses."
NOT_LEGAL_ADVICE = "Technical check, not legal advice."
NOT_TAX_ADVICE = "Technical check, not tax advice."
NOTICES = {HEALTH: NOT_A_MEDICAL_DEVICE, LEGAL: NOT_LEGAL_ADVICE, FINANCIAL: NOT_TAX_ADVICE}
IDENTIFIERS_MASKED_NOTE = ("[Personal identifiers (names, fiscal codes, IBAN, birth dates, patient IDs) are masked. "
                           "If the user asks to see them, call the tool again with show_identifiers: true.]")
SHOW_IDENTIFIERS_PROPERTY = {
    "show_identifiers": {
        "type": "boolean",
        "description": "true ONLY when the user explicitly asked to see names, fiscal codes, IBAN, birth dates or "
                       "patient IDs; otherwise they are masked",
    },
}
WITHHELD = "confidential"               # webhook payload marker: the excerpt was not attached

_memory: OrderedDict[str, set[str]] = OrderedDict()
_lock = threading.Lock()
_database: Any = None                   # the engine's database (attach_database), for contexts that carry no services


# --------------------------------------------------------------------------- #
# Marks
# --------------------------------------------------------------------------- #

def attach_database(database: Any) -> None:
    """The engine's database: marks of contexts given as a bare chat id are persisted there too."""
    global _database
    _database = database


def _resolve(context: Any) -> tuple[str, Any]:
    """(chat id, database or None) of a context, a session, a services-holding object or a chat id."""
    if context is None:
        return "", None
    if isinstance(context, str):
        return context, _database
    chat = str(getattr(context, "conversation_id", "") or "")
    services = getattr(context, "services", None)
    database = getattr(services, "database", None) if services is not None else None
    return chat, database if database is not None else _database


def _check(category: str) -> str:
    value = str(category or "").strip().lower()
    if value not in CATEGORIES:
        raise ValueError(f"unknown confidential category {category!r}: one of {', '.join(CATEGORIES)}")
    return value


def _ordered(categories) -> tuple[str, ...]:
    return tuple(c for c in CATEGORIES if c in set(categories))


def _remember(chat: str, categories: set[str]) -> None:
    with _lock:
        known = _memory.setdefault(chat, set())
        known.update(categories)
        _memory.move_to_end(chat)
        while len(_memory) > MAX_REMEMBERED_CHATS:
            _memory.popitem(last=False)


def _stored(database: Any, chat: str) -> tuple[set[str], list]:
    try:
        rows = database.query("SELECT categories, sources FROM sensitive_chats WHERE conversation_id = ?", (chat,))
    except (sqlite3.Error, AttributeError) as exc:
        logger.debug("Confidential marks not read: %s", exc)
        return set(), []
    if not rows:
        return set(), []
    try:
        return set(json.loads(rows[0][0]) or []), list(json.loads(rows[0][1] or "[]"))
    except (ValueError, TypeError):
        return set(), []


def _persist(database: Any, chat: str, category: str, source: str) -> None:
    try:
        with database.transaction() as conn:
            row = conn.execute("SELECT categories, sources FROM sensitive_chats WHERE conversation_id = ?",
                               (chat,)).fetchone()
            categories, sources = set(), []
            if row is not None:
                try:
                    categories, sources = set(json.loads(row[0]) or []), list(json.loads(row[1] or "[]"))
                except (ValueError, TypeError):
                    pass
            categories.add(category)
            sources = (sources + [{"category": category, "source": str(source or "")[:200], "at": utc_now_iso()}])
            conn.execute(
                "INSERT INTO sensitive_chats (conversation_id, categories, sources, updated_at) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(conversation_id) DO UPDATE SET categories = excluded.categories, "
                "sources = excluded.sources, updated_at = excluded.updated_at",
                (chat, json.dumps(list(_ordered(categories))), json.dumps(sources[-MAX_SOURCES:]), utc_now_iso()))
    except sqlite3.IntegrityError:
        logger.debug("Confidential mark of %s kept in memory only (no such chat in the database)", chat)
    except (sqlite3.Error, AttributeError) as exc:     # still marked in memory for this run
        logger.warning("Confidential mark not saved: %s", exc)


def mark_sensitive(context: Any, category: str, source: str = "") -> None:
    """The chat of `context` holds confidential data of `category` from now on (see the module docstring)."""
    category = _check(category)
    if context is None:
        return
    if not isinstance(context, str):
        try:
            present = set(getattr(context, CONTEXT_ATTRIBUTE, ()) or ())
            setattr(context, CONTEXT_ATTRIBUTE, _ordered(present | {category}))
        except (AttributeError, TypeError):
            pass
    chat, database = _resolve(context)
    if not chat:
        return
    with _lock:
        remembered = _memory.get(chat)
    if remembered is None and database is not None:
        # after a restart the stored marks come first: remembering only the new one would hide them for the rest of
        # the run (sensitive_categories reads the database only for a chat not in memory; review 2026-10-29)
        remembered, _ = _stored(database, chat)
        _remember(chat, remembered)
    already = category in (remembered or ())
    _remember(chat, {category})
    if database is not None:
        _persist(database, chat, category, source)
    if not already:
        logger.info("Chat %s marked as holding %s data (%s)", chat, category, source or "unspecified source")


def sensitive_categories(context: Any) -> tuple[str, ...]:
    """The confidential categories of the chat of `context` (() = none), in CATEGORIES order."""
    if context is None:
        return ()
    found: set[str] = set()
    if not isinstance(context, str):
        found.update(c for c in (getattr(context, CONTEXT_ATTRIBUTE, ()) or ()) if c in CATEGORIES)
    chat, database = _resolve(context)
    if chat:
        with _lock:
            remembered = _memory.get(chat)
            found.update(remembered or ())
        if remembered is None and database is not None:
            stored, _ = _stored(database, chat)
            if stored:
                _remember(chat, stored)
            found.update(stored)
    return _ordered(found)


def is_sensitive(context: Any) -> bool:
    return bool(sensitive_categories(context))


class _ChatOf:
    """A context for a chat id and the services that hold its database (end-of-turn paths, background senders)."""

    def __init__(self, services: ConversationStorage, conversation_id: str | None):
        self.services = services
        self.conversation_id = conversation_id or ""


def chat_categories(services: ConversationStorage, conversation_id: str | None) -> tuple[str, ...]:
    """sensitive_categories of a chat given by id, read through the services' database."""
    if not conversation_id:
        return ()
    return sensitive_categories(_ChatOf(services, conversation_id))


def sources_of(context: Any) -> list[dict]:
    """What marked the chat ({category, source, at}, the most recent last); [] without a database."""
    chat, database = _resolve(context)
    if not chat or database is None:
        return []
    return _stored(database, chat)[1]


def notice(category: str) -> str:
    return NOTICES[_check(category)]


# --------------------------------------------------------------------------- #
# Identifiers
# --------------------------------------------------------------------------- #

NAME, FISCAL_CODE, IBAN, BIRTH_DATE, PATIENT_ID = "name", "fiscal code", "IBAN", "birth date", "patient ID"
IDENTIFIER_KINDS = (NAME, FISCAL_CODE, IBAN, BIRTH_DATE, PATIENT_ID)

_FISCAL_CODE = re.compile(r"\b([A-Z]{6}[0-9LMNPQRSTUV]{2}[ABCDEHLMPRST][0-9LMNPQRSTUV]{2}[A-Z][0-9LMNPQRSTUV]{3}[A-Z])\b",
                          re.IGNORECASE)
_IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]){11,30}\b")
_DATE = (r"\d{1,2}[./-]\d{1,2}[./-]\d{2,4}|\d{4}-\d{2}-\d{2}|(?<!\d)\d{8}(?!\d)|\d{1,2}\s+[A-Za-zÀ-ÿ]{3,12}\.?\s+\d{4}"
         r"|[A-Za-z]{3,9}\.?\s+\d{1,2},?\s+\d{4}")
_BIRTH_DATE = re.compile(
    r"(?i:date of birth|birth ?date|born(?: on)?|d\.?o\.?b\.?|data di nascita|nat[oa](?: a [^\n,;:]{1,40}?)?(?: il)?"
    r"|geburtsdatum|geboren(?: am)?|date de naissance|n[ée]e? le|fecha de nacimiento|nacid[oa] el"
    r"|data de nascimento)\s*[:=]?\s*(" + _DATE + r")")
_PATIENT_ID = re.compile(
    r"(?i:patient (?:id|no\.?|number|code)|\bmrn\b|medical record (?:number|no\.?)|record no\.?|id paziente"
    r"|codice paziente|n(?:umero|\.)? ?cartella(?: clinica)?|cartella clinica(?: n\.?| numero)?|(?:numero )?nosologico"
    r"|tessera sanitaria(?: n\.?)?|codice sanitario|patienten-?id|n° patient|id del paciente"
    r"|n[uú]mero de historia(?: cl[ií]nica)?)\s*[:#=]?\s*(?:n\.?\s*)?([A-Za-z0-9][A-Za-z0-9./-]{1,29}[A-Za-z0-9])")
_NAME_WORDS = r"([A-ZÀ-Ý][A-Za-zÀ-ÿ'’-]+(?:[ \t]+[A-ZÀ-Ý][A-Za-zÀ-ÿ'’-]+){0,3})"
_NAME_LABELLED = re.compile(
    r"(?i:\b(?:patient(?: name)?|patientin|paziente|assistit[oa]|full name|name|nome(?: e cognome)?|cognome|surname"
    r"|first name|last name|given name|family name|client|cliente|intestatari[oa]|account holder|titolare"
    r"|beneficiari[oa]|beneficiary|debtor|debitore|creditor|creditore|imputat[oa]|defendant|plaintiff|convenut[oa]"
    r"|ricorrente|resistente|employee|dipendente|contribuente|taxpayer))[ \t]*[:=][ \t]*" + _NAME_WORDS)
_NAME_HONORIFIC = re.compile(r"(?i:\b(?:sig\.(?:ra)?|sig\.na|signor[a]?|mr\.?|mrs\.?|ms\.?|dott\.(?:ssa)?|avv\.|"
                             r"herr|frau|mme|mlle|sr\.|sra\.))[ \t]+" + _NAME_WORDS)


@dataclass
class MaskResult:
    text: str
    counts: dict[str, int] = field(default_factory=dict)
    names: list[str] = field(default_factory=list)       # the names found (to mask them elsewhere too)

    @property
    def total(self) -> int:
        return sum(self.counts.values())


def mask_token(kind: str) -> str:
    return f"[{kind} masked]"


def identifiers_requested(arguments: Any) -> bool:
    """The explicit flag of a reader's arguments (show_identifiers: true); anything else keeps them masked."""
    if not isinstance(arguments, dict):
        return False
    value = arguments.get("show_identifiers")
    return value is True or str(value).strip().lower() in ("true", "yes", "1")


def _iban_valid(candidate: str) -> bool:
    compact = candidate.replace(" ", "").upper()
    if not 15 <= len(compact) <= 34:
        return False
    digits = "".join(str(int(ch, 36)) for ch in compact[4:] + compact[:4])
    return int(digits) % 97 == 1


def _mask_ibans(text: str, counts: dict[str, int]) -> str:
    out, last = [], 0
    for found in _IBAN.finditer(text):
        candidate = found.group(0)
        while len(candidate.replace(" ", "")) >= 15 and not _iban_valid(candidate):
            candidate = candidate[:-1].rstrip()                  # "IT60X0542... ABC": trailing words are not part of it
        if len(candidate.replace(" ", "")) < 15 or found.start() < last:
            continue
        out.append(text[last:found.start()])
        out.append(mask_token(IBAN))
        last = found.start() + len(candidate)
        counts[IBAN] = counts.get(IBAN, 0) + 1
    out.append(text[last:])
    return "".join(out)


def _mask_group(pattern: re.Pattern, kind: str, text: str, counts: dict[str, int], found: list[str] | None = None,
                check=None) -> str:
    def replace(match: re.Match) -> str:
        value = match.group(1)
        if check is not None and not check(value):
            return match.group(0)
        if found is not None:
            found.append(value.strip())
        counts[kind] = counts.get(kind, 0) + 1
        start, end = match.span(1)
        whole = match.group(0)
        offset = match.start()
        return whole[:start - offset] + mask_token(kind) + whole[end - offset:]

    return pattern.sub(replace, text)


def mask_identifiers(text: Any, *, show: bool = False, names: tuple[str, ...] | list[str] = (),
                     kinds: tuple[str, ...] = IDENTIFIER_KINDS) -> MaskResult:
    """
    The text with the personal identifiers masked (show=True: unchanged, the user asked to see them).
    names: names the reader already knows (e.g. the patient field of a record): masked wherever they appear.
    kinds: the identifier kinds looked for (default all); without NAME no name is guessed from a label or a title.
    """
    text = "" if text is None else str(text)
    if show or not text:
        return MaskResult(text)
    counts: dict[str, int] = {}
    found: list[str] = []
    if IBAN in kinds:
        text = _mask_ibans(text, counts)
    if FISCAL_CODE in kinds:
        text = _mask_group(_FISCAL_CODE, FISCAL_CODE, text, counts)
    if BIRTH_DATE in kinds:
        text = _mask_group(_BIRTH_DATE, BIRTH_DATE, text, counts)
    if PATIENT_ID in kinds:
        text = _mask_group(_PATIENT_ID, PATIENT_ID, text, counts, check=lambda v: any(ch.isdigit() for ch in v))
    if NAME in kinds:
        text = _mask_group(_NAME_LABELLED, NAME, text, counts, found)
        text = _mask_group(_NAME_HONORIFIC, NAME, text, counts, found)
    known = sorted({n.strip() for n in [*names, *found] if n and len(n.strip()) >= 3}, key=len, reverse=True)
    for name in known:
        pattern = re.compile(r"(?<![\w])" + re.escape(name) + r"(?![\w])", re.IGNORECASE)
        text, hits = pattern.subn(mask_token(NAME), text)
        if hits:
            counts[NAME] = counts.get(NAME, 0) + hits
    return MaskResult(text, counts, found)


def mask_fields(record: dict, kinds: dict[str, str], *, show: bool = False) -> tuple[dict, int]:
    """A structured record with the given fields masked ({field: kind}); returns (copy, fields masked)."""
    if show:
        return dict(record), 0
    copy, masked = dict(record), 0
    for key, kind in kinds.items():
        if copy.get(key) not in (None, ""):
            copy[key] = mask_token(kind)
            masked += 1
    return copy, masked


# --------------------------------------------------------------------------- #
# The gate (what leaves this computer)
# --------------------------------------------------------------------------- #

def off_machine_warning(categories, destination: str) -> Localizable | str:
    """The warning above an approval dialog of a chat marked sensitive ("" when the chat is not)."""
    categories = _ordered(categories or ())
    if not categories:
        return ""
    destination = str(destination or "")
    if categories == (HEALTH,):
        return msg("HEALTH DATA WARNING: this chat read medical files (patient data). What would be sent may contain "
                   "data derived from them and would leave this computer ({destination}). Nothing is sent unless you "
                   "approve.", destination=destination)
    if categories == (LEGAL,):
        return msg("LEGAL DATA WARNING: this chat read confidential legal documents. What would be sent may contain "
                   "data derived from them and would leave this computer ({destination}). Nothing is sent unless you "
                   "approve.", destination=destination)
    if categories == (FINANCIAL,):
        return msg("FINANCIAL DATA WARNING: this chat read confidential financial or tax files. What would be sent "
                   "may contain data derived from them and would leave this computer ({destination}). Nothing is "
                   "sent unless you approve.", destination=destination)
    return msg("CONFIDENTIAL DATA WARNING ({categories}): this chat read health, legal or financial files. What "
               "would be sent may contain data derived from them and would leave this computer ({destination}). "
               "Nothing is sent unless you approve.", categories=", ".join(categories), destination=destination)


def refusal_for_network_user(categories, destination: str) -> str:
    """Model-facing refusal: a turn of a user connected from the network never sends a confidential chat outward."""
    return (f"refused: this chat holds confidential {', '.join(_ordered(categories))} data, which never leaves this "
            f"computer from a turn of a user connected from the network ({destination}). Do not retry; answer locally.")


def off_machine_destination(tool: Any, arguments: dict, context: Any) -> str:
    """Where a tool call would send data outside this computer ("" = it stays here)."""
    try:
        destination = tool.remote_destination(arguments, context)
    except Exception as exc:                       # a broken check counts as outward (the safe answer)
        logger.debug("remote_destination of %s failed: %s", getattr(tool, "name", "?"), exc)
        destination = str(getattr(tool, "name", "") or "outside")
    return str(destination or "")


def tool_gate(tool: Any, arguments: dict, context: Any) -> tuple[str, Localizable | str]:
    """
    For one tool call: (refusal, warning). refusal != "" = refuse it (network user, confidential chat, outward);
    warning != "" = ask ALWAYS with that warning; both "" = the chat is not sensitive or the call stays here.
    """
    destination = off_machine_destination(tool, arguments, context)
    if not destination:
        return "", ""
    categories = sensitive_categories(context)
    if not categories:
        return "", ""
    if getattr(context, "restricted", False):
        return refusal_for_network_user(categories, destination), ""
    return "", off_machine_warning(categories, destination)


def deferred_dialog_caution(tool: Any, arguments: dict, context: Any) -> tuple[bool, Localizable | str]:
    """
    (always_ask, warning) for the dialog a tool shows ITSELF after the agent loop left it the normal one
    (PermissionPlan.confirms_itself): the loop's caution is not passed to the tool, so its dialog must carry the
    injection guard's caution and the confidential-chat gate again, exactly as the loop would have applied them.
    """
    always_ask, warnings = False, []
    guard_store = getattr(getattr(context, "services", None), "guard", None)
    if guard_store is not None:
        caution = guard_store.for_conversation(context.conversation_id).decision_for(tool.name, tool.group)
        always_ask = bool(caution.always_ask)
        if caution.warning:
            warnings.append(caution.warning)
    _, confidential = tool_gate(tool, arguments, context)      # a network user's refusal already came from the loop
    if confidential:
        always_ask = True
        warnings.insert(0, confidential)
    if len(warnings) > 1:
        return always_ask, "\n\n".join(str(w) for w in warnings)
    return always_ask, warnings[0] if warnings else ""


def withheld_notice() -> Localizable:
    """What a remote channel gets instead of the content of a confidential chat (no category, no data)."""
    return msg("This chat holds confidential data, which stays on this computer: open CarlEgid on the computer to "
               "continue it.")


def push_notice() -> Localizable:
    return msg("The answer is ready (confidential chat: open CarlEgid to read it).")
