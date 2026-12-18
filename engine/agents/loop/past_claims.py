"""
What the assistant's earlier answers of this chat told as done (SG-6, self_correction.py): small structured claims,
read from its own words, rules only (claim_words.py).

  extract(text, turn_id)   the claims of one answer: a sentence with a word of a kind (claim_words.DONE: restarted,
                           created, pushed, sent...) and a target of a type that kind can be about (TARGETS: a service,
                           a path, a url, a commit, a branch, an address, an id); a sentence that denies, asks, offers
                           or estimates claims nothing. A sentence that denies something of a target, or a line that
                           corrects an earlier answer (claim_words.CORRECTED), RETRACTS the target's earlier claims
  of_chat(services, id)    the claims still standing in the chat, before the person's last message: the answers read
                           oldest first, the latest answer about a target replaces the earlier ones, a retraction drops
                           them; at most MAX_ANSWERS answers and MAX_CLAIMS claims; each answer's extraction is cached
                           by its id and text (CACHE_ANSWERS answers), so a turn reads only the new ones
  of_loop(loop)            of_chat once per turn, at the first tool result that asks (an empty tuple: nothing to do)

Targets are kept normalised (same_target compares them): a service without ".service", a url without its scheme, a
path as written (a bare name matches the same name at the end of a full path), a commit as a prefix of 7 or more.
"""

from __future__ import annotations

import logging
import re
from collections import OrderedDict
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from engine.agents.loop.claim_words import (ANY_CLAIM, ANY_CORRECTION, APPROX, COUNT, DONE, HEDGED, NEGATED,
                                            TARGETS)

if TYPE_CHECKING:
    from engine.core.service_views import ConversationStorage

logger = logging.getLogger(__name__)

MAX_ANSWERS = 30                  # the chat's last answers read for claims
MAX_CLAIMS = 64                   # claims kept for a turn (the newest)
CACHE_ANSWERS = 2048              # answers whose claims are remembered between turns (all chats)
MAX_TEXT = 12000                  # characters of one answer read
SENTENCE_CHARS = 240              # a claim's sentence kept for the note and the closing line

# --------------------------------------------------------------------------- #
# Targets: what a sentence is about
# --------------------------------------------------------------------------- #

CODE_BLOCK = re.compile(r"```.*?(?:```|$)", re.DOTALL)
URL = re.compile(r"https?://[^\s<>()\[\]\"'`]+", re.IGNORECASE)
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
NAME = r"(?<![\w@:.-])[`\"'«]?([A-Za-z][\w@:.-]{1,60}?)[`\"'»]?"
SERVICE_UNIT = re.compile(r"\b([A-Za-z][\w@:.-]{0,60})\.service\b")
SERVICE_NAMED = re.compile(r"\b(?:servizio|service|dienst|servicio|servi[çc]o|demone|daemon|unit[àa]?)\s+" + NAME +
                           r"(?=[\s.,;:!)]|$)", re.IGNORECASE)
SERVICE_BEFORE = re.compile(NAME + r"\s+(?:service|daemon)\b", re.IGNORECASE)
VERB_OBJECT = re.compile(r"(?:riavviat\w*|avviat\w*|fermat\w*|arrestat\w*|restarted|started|stopped|"
                         r"red[ée]marr[ée]\w*|d[ée]marr[ée]\w*|arr[êe]t[ée]\w*|neu gestartet|gestartet|gestoppt|"
                         r"reiniciad\w*|iniciad\w*|detenid\w*)\s+"
                         r"(?:(?:il|lo|la|l'|the|le|les|den|die|das|el|los|o|os|a)\s*)?"
                         + NAME + r"(?=[\s.,;:!)]|$)", re.IGNORECASE)
SUBJECT_STATE = re.compile(NAME + r"\s+(?:non\s+|n'|ne\s+)?(?:è|is|est|ist|está|esta|risulta)\s+(?:not\s+|nicht\s+|"
                           r"pas\s+|di nuovo\s+|now\s+|ora\s+|again\s+|wieder\s+)?(?:attiv\w*|running|active|up\b|"
                           r"actif|aktiv|activ\w*|ativ\w*|in esecuzione|inattiv\w*|inactive|fermo|stopped|down\b)",
                           re.IGNORECASE)
NOT_NAMES = frozenset({
    "il", "lo", "la", "the", "it", "this", "that", "service", "servizio", "server", "servizi", "services", "computer",
    "pc", "sistema", "system", "tutto", "all", "everything", "ora", "now", "di", "nuovo", "again", "file", "programma",
    "program", "processo", "process", "tutti", "both", "entrambi", "anche", "also", "già", "already", "correttamente",
    "successfully", "con", "with", "su", "on", "un", "una", "uno", "a", "an", "e", "and", "ed", "è", "is", "web",
    "non", "not",
})
PATH = re.compile(r"(?<![\w/:.@-])((?:~|\.{1,2})?/[\w.@%+~-]+(?:/[\w.@%+~-]+)*/?|[A-Za-z]:\\[^\s`\"'<>|]+|"
                  r"[\w.-]+(?:/[\w.@+-]+)+|[\w-]*[A-Za-z][\w-]*(?:\.[\w-]+)*\.[A-Za-z][A-Za-z0-9]{0,4})(?![\w@-])")
NOT_PATHS = frozenset({"e.g", "i.e", "ecc", "etc", "p.es", "z.b", "node.js"})
SHA = re.compile(r"\b(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{7,40}\b")
BRANCH = re.compile(r"\b(?:origin|upstream)/([\w./-]+[\w-])|\b(?:branch|ramo|rama|zweig|branche)\s+[`\"'«]?"
                    r"([\w./-]+[\w-])", re.IGNORECASE)
ID = re.compile(r"\bid[:\s]+[`\"'«]?([\w-]{3,80})|`([\w:.-]{3,80})`", re.IGNORECASE)
SENTENCE = re.compile(r"(?<=[.!?;])\s+")


@dataclass(frozen=True, slots=True)
class Claim:
    """One thing an earlier answer told: `kind` (claim_words.DONE / "count") of a `target` of a `type`."""
    kind: str
    type: str
    target: str                   # normalised (same_target)
    shown: str                    # as the answer wrote it
    sentence: str
    turn_id: str
    value: str = ""               # a count's number

    @property
    def key(self) -> tuple[str, str]:
        return self.type, self.target


@dataclass(frozen=True, slots=True)
class Extracted:
    claims: tuple[Claim, ...]
    retracted: frozenset[tuple[str, str]]


def normalised(kind: str, raw: str) -> str:
    """A target in the form same_target compares ("" = not a target)."""
    text = str(raw or "").strip().strip("`\"'«»()[]<>").rstrip(".,;:!")
    if kind == "service":
        text = text.lower()
        return "" if text in NOT_NAMES else text.removesuffix(".service")
    if kind == "url":
        text = re.sub(r"^[a-z]+://", "", text.lower()).removeprefix("www.").rstrip("/")
        return text.replace("127.0.0.1", "localhost").replace("0.0.0.0", "localhost")
    if kind == "path":
        return "" if text.lower() in NOT_PATHS or len(text) < 3 else text.lower().rstrip("/")
    if kind == "branch":
        return text.lower().split("/", 1)[1] if text.lower().startswith(("origin/", "upstream/")) else text.lower()
    return text.lower()


def same_target(kind: str, claimed: str, found: str) -> bool:
    if not claimed or not found:
        return False
    if claimed == found:
        return True
    short, long = sorted((claimed, found), key=len)
    if kind == "path":                                   # a bare name or a relative path: the end of the full one
        return long.endswith("/" + short.lstrip("./"))
    if kind == "sha":
        return len(short) >= 7 and long.startswith(short)
    if kind == "url":                                   # the server and the page under it
        return long.startswith(short + "/")
    return False


def needle(kind: str, target: str) -> str:
    """The lowercase text a result must hold to be about the target (the cheap gate of self_correction)."""
    if kind == "path":
        return target.rsplit("/", 1)[-1]
    if kind == "url":
        return target.split("/", 1)[0].split(":", 1)[0]
    if kind == "sha":
        return target[:7]
    return target


def targets(sentence: str) -> dict[str, list[tuple[str, str]]]:
    """type -> [(normalised, shown)] of one sentence."""
    found: dict[str, list[tuple[str, str]]] = {}

    def add(kind: str, raw: str) -> None:
        target = normalised(kind, raw)
        if target and all(target != known for known, _ in found.get(kind, ())):
            found.setdefault(kind, []).append((target, raw.strip("`\"'«»")))

    rest = sentence
    for match in URL.finditer(sentence):
        add("url", match.group(0))
    for match in EMAIL.finditer(sentence):
        add("address", match.group(0))
    rest = EMAIL.sub(" ", URL.sub(" ", rest))
    for pattern in (SERVICE_UNIT, SERVICE_NAMED, SERVICE_BEFORE, VERB_OBJECT, SUBJECT_STATE):
        for match in pattern.finditer(rest):
            add("service", match.group(1))
    for match in BRANCH.finditer(rest):
        add("branch", match.group(1) or match.group(2))
    for match in SHA.finditer(rest):
        add("sha", match.group(0))
    for match in ID.finditer(rest):
        add("id", match.group(1) or match.group(2))
    for match in PATH.finditer(SERVICE_UNIT.sub(" ", rest)):
        add("path", match.group(1))
    return found


# --------------------------------------------------------------------------- #
# Claims of one answer
# --------------------------------------------------------------------------- #

def _kinds(sentence: str) -> dict[str, int]:
    """kind -> where its last word is in the sentence."""
    kinds = {}
    for kind, pattern in DONE.items():
        last = -1
        for match in pattern.finditer(sentence):
            last = match.start()
        if last >= 0:
            kinds[kind] = last
    if "running" in kinds and "stopped" in kinds:     # "fermato e riavviato": the last verb is the state
        kinds.pop("stopped" if kinds["running"] > kinds["stopped"] else "running")
    return kinds


def _sentence_claims(sentence: str, turn_id: str, found: dict[str, list[tuple[str, str]]]) -> list[Claim]:
    shown = " ".join(sentence.split())[:SENTENCE_CHARS]
    claims = [Claim(kind, kind_type, target, raw, shown, turn_id)
              for kind in _kinds(sentence) for kind_type in TARGETS[kind] for target, raw in found.get(kind_type, ())]
    if found.get("path") and not APPROX.search(sentence):
        for match in COUNT.finditer(sentence):
            number = re.sub(r"[.,']", "", match.group(1))
            claims.extend(Claim("count", "path", target, raw, shown, turn_id, number) for target, raw in found["path"])
    return claims


def extract(text: str, turn_id: str = "") -> Extracted:
    """The claims of one answer and the targets it retracts (module docstring)."""
    claims: list[Claim] = []
    retracted: set[tuple[str, str]] = set()
    for line in CODE_BLOCK.sub(" ", str(text or "")[:MAX_TEXT]).splitlines():
        if not line.strip():
            continue
        lowered = line.lower()
        if ANY_CORRECTION.search(lowered):              # a correction of an earlier answer: never a claim
            retracted.update((kind, target) for kind, items in targets(line).items() for target, _ in items)
            continue
        for sentence in SENTENCE.split(line):
            if not (ANY_CLAIM.search(sentence.lower()) or COUNT.search(sentence)):
                continue                                 # no word of a claim or of a state: nothing to read
            found = targets(sentence)
            if not found or HEDGED.search(sentence):
                continue
            if NEGATED.search(sentence):                 # "nginx non è attivo": what was said of it no longer holds
                retracted.update((kind, target) for kind, items in found.items() for target, _ in items)
                continue
            claims.extend(_sentence_claims(sentence, turn_id, found))
    return Extracted(tuple(claims), frozenset(retracted))


# --------------------------------------------------------------------------- #
# Claims of the chat, cached by answer
# --------------------------------------------------------------------------- #

_CACHE: OrderedDict[tuple[str, int], Extracted] = OrderedDict()


def _extracted(message: Any) -> Extracted:
    text = str(message.get("content") or "")
    key = (str(message.get("id") or ""), hash(text))
    cached = _CACHE.get(key)
    if cached is None:
        cached = _CACHE[key] = extract(text, key[0])
        while len(_CACHE) > CACHE_ANSWERS:
            _CACHE.popitem(last=False)
    else:
        _CACHE.move_to_end(key)
    return cached


def of_messages(messages: list) -> tuple[Claim, ...]:
    """The claims standing before the person's last message (module docstring)."""
    last_user = max((index for index, message in enumerate(messages) if message.get("role") == "user"), default=-1)
    answers = [message for message in messages[:max(last_user, 0)]
               if message.get("role") == "assistant" and str(message.get("content") or "").strip()][-MAX_ANSWERS:]
    standing: dict[tuple[str, str], list[Claim]] = {}
    for message in answers:
        extracted = _extracted(message)
        for key in extracted.retracted:
            standing.pop(key, None)
        fresh: dict[tuple[str, str], list[Claim]] = {}
        for claim in extracted.claims:
            fresh.setdefault(claim.key, []).append(claim)
        standing.update(fresh)                           # the latest answer about a target is the one that counts
    return tuple(claim for claims in standing.values() for claim in claims)[-MAX_CLAIMS:]


def of_chat(services: ConversationStorage, conversation_id: str) -> tuple[Claim, ...]:
    from engine.storage.conversation_store.turn_snapshot import chat_messages

    return of_messages(chat_messages(services, conversation_id))


def of_loop(loop: Any) -> tuple[Claim, ...]:
    """The standing claims of the loop's chat, read once a turn (() on any problem: a help, never a failure)."""
    cached = loop.__dict__.get("_past_claims")
    if cached is None:
        cid = getattr(getattr(loop, "_ctx", None), "conversation_id", None)
        try:
            services: ConversationStorage = loop._services
            cached = of_chat(services, cid) if cid else ()
        except Exception as exc:
            logger.debug("Past claims not read: %s", exc)
            cached = ()
        loop._past_claims = cached
    return cached


__all__ = ["Claim", "Extracted", "extract", "needle", "normalised", "of_chat", "of_loop", "of_messages",
           "same_target", "targets"]
