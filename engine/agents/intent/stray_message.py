"""
Ambiguity of a user message: is it possibly a mistake (sent by error, to the wrong place, cut off)? Deterministic, no
model call, precision first: a false positive (a useless question) is worse than a miss.

The real case (2026-11-07): in the middle of a long coding job the owner typed only "CARLEGID_CODING" (he meant to
rename the chat; a folder with that name exists). The right move is ONE question with the plausible readings, one of
them "ignore it and continue", never new work started on a guess.

assess(text, situation, find) -> Ambiguity | None. The kinds:

  PASTED     only a pasted block (code, a log, a traceback) with no request, while work is in progress
  CUT_OFF    a message cut off mid-sentence (ends with a conjunction / preposition / comma, an unclosed bracket or quote)
  COMMAND    a chat "/" command typed without the slash ("rename X", "compact"), or a misspelt / unknown one ("/renmae")
  TOKEN      only an identifier, a path, a file name or a link, while work is in progress or when it names something
             of the context (a folder, the chat title, a project...)
  NAME       a copy of a name of the context (the chat title, a folder, a project, a memory)
  REVERSAL   "no wait", "the other one", "not that" without saying what to do instead
  DANGLING   "do the same", "like before" in the first message of a chat: nothing it can refer to
  LANGUAGE   a message in a language never used in the chat (nor the interface's), off the chat's topic

NEVER a stray message: autonomous / network turns (the caller), an answer to a pending question or card, greetings,
thanks, "ok", yes / no, "continue", numbers or letters (the answer to a numbered list), a question (a question mark
or a question word first), a message with a request to act (except a cut-off one, or a bare chat command).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable

from engine.agents.intent import detectors as D
from engine.agents.intent import stray_words as W
from engine.agents.intent.resolve import DISCUSSED_REF, ERROR_LINE, PAST_REF, TRACEBACK

PASTED, CUT_OFF, COMMAND, TOKEN, NAME, REVERSAL, DANGLING, LANGUAGE = (
    "pasted", "cut_off", "command", "token", "name", "reversal", "dangling", "language")
KINDS = (PASTED, CUT_OFF, COMMAND, TOKEN, NAME, REVERSAL, DANGLING, LANGUAGE)
NAME_MAX_WORDS = 4
CUT_OFF_MAX_WORDS = 120
DANGLING_MAX_WORDS = 8
LANGUAGE_MAX_WORDS = 25
CHAT_LANGUAGE_MESSAGES = 3          # earlier user messages that must all be in the chat's language
PASTE_MIN_LINES = 3
PASTE_MAX_PROSE_WORDS = 3
# Greek: letters in words of 3+ Greek letters only (a lone σ, μ, ΔT of a formula is no Greek message)
GREEK_WORD = re.compile(r"[\u0370-\u03ff\u1f00-\u1fff]{3,}")
GREEK_MIN_LETTERS = 4
# A Ukrainian message without і ї є ґ (nor its own words) reads as ru: the two are one language to foreign_language,
# as they were before uk was told apart (a Ukrainian chat never gets "you wrote in Russian")
SAME_LANGUAGE = {"uk": "ru"}


@dataclass
class Match:
    """Something of the context the message may name: kind folder | file | project | title | command | option | memory."""
    kind: str
    label: str
    detail: str = ""


@dataclass
class Situation:
    """What the chat looks like at this message (filled by stray_context.py)."""
    work: str = ""                         # what is in progress ("" = nothing)
    earlier: bool = False                  # the chat has messages before this one
    pending_question: bool = False         # the previous answer ended with a question / an ask_user card
    coding: bool = False
    chat_languages: list[str] = field(default_factory=list)   # languages of the earlier user messages (None dropped)
    interface_language: str = ""
    recent_text: str = ""                  # the recent chat (is the message on its topic?)


@dataclass
class Ambiguity:
    kind: str
    text: str
    detail: dict = field(default_factory=dict)
    matches: list[Match] = field(default_factory=list)


# --------------------------------------------------------------------------- #
# Shapes of a message
# --------------------------------------------------------------------------- #

_EDGE = " \t\n.!,;:\"'`«»“”‘’()[]{}"
_SPACES = re.compile(r"\s+")
_ONLY_NUMBERS = re.compile(r"^[\d\s,.;:/+\-)(#]+$|^(?:[a-e]|[a-e]\)|\d+[a-e]?)(?:\s*(?:,|e|and|y|et|und|o|or)\s*"
                           r"(?:[a-e]|\d+))*$", re.IGNORECASE)
_EMOJI_ONLY = re.compile(r"^[\W_]+$")
_EMOTICON_END = re.compile(r"(?:[:;=8xX]-?[()\[\]DPp/\\|]|<3|\^\^|xD)\s*$")
URL_TOKEN = re.compile(r"^(?:https?://|www\.)\S+$", re.IGNORECASE)
PATH_TOKEN = re.compile(r"^(?:~[/\\]|\.{1,2}[/\\]|/|[A-Za-z]:\\)\S*[A-Za-z]\S*$|^[\w.-]+(?:[/\\][\w. -]+){2,}$"
                        r"|^[\w.-]+[/\\][\w.-]+\.[A-Za-z]\w{0,5}$")
SPACED_PATH = re.compile(r"^(?:~|\.{1,2})?/[^\n/]+/[^\n]+$")
FILE_TOKEN = re.compile(r"^[\w-]*[A-Za-z][\w-]*(?:\.[\w-]+)*\.[A-Za-z][A-Za-z0-9]{0,5}$")
_NOT_FILES = frozenset({"e.g", "i.e", "etc", "vs", "a.k.a", "ecc", "cioè"})
IDENTIFIER_TOKEN = re.compile(
    r"^(?:[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+|[a-z][a-z0-9]*(?:_[a-z0-9]+)+|_\w+|[a-z]+(?:[A-Z][a-z0-9]+)+|"
    r"(?:[A-Z][a-z0-9]+){2,}|[A-Z][A-Z0-9]*(?:-[A-Z0-9]+)+|[a-z0-9]+(?:-[a-z0-9]+){2,})$")
_CODE_START = re.compile(r"^\s*(?:def|class|import|from \S+ import|return|if|elif|else:|for|while|try:|except|const|"
                         r"let|var|function|async|await|public|private|#include|SELECT|INSERT|UPDATE|\$ |>>> |"
                         r"[\w.]+\s*=\s*\S)", re.IGNORECASE)
_LOG_LINE = re.compile(r"^\s*(?:\[?\d{4}-\d{2}-\d{2}|\[?\d{2}:\d{2}:\d{2}|(?:INFO|DEBUG|WARN|WARNING|ERROR|CRITICAL|"
                       r"TRACE|FATAL)\b|\d+ (?:passed|failed))")
_CODE_CHARS = re.compile(r"[{}();=<>\[\]]")
_CONTENT_WORD = re.compile(r"[^\W\d_]{4,}", re.UNICODE)


def normalized(text: str) -> str:
    """Lower-cased, the edge punctuation and quotes stripped, spaces collapsed."""
    return _SPACES.sub(" ", (text or "").strip().strip(_EDGE).lower())


def name_key(text: str) -> str:
    """A name compared loosely: case, "_", "-" and spaces do not count ("CARLEGID_CODING" = "carlegid coding")."""
    return re.sub(r"[\s_\-]+", " ", normalized(text)).strip()


def has_request(text: str) -> bool:
    """A request to act in the 9 interface languages (the Intent detectors' verbs + REQUEST_VERBS)."""
    return D.action_of(text) != D.ANSWER or bool(W.REQUEST_VERBS.search(text))


def never_stray(text: str, situation: Situation) -> bool:
    """The messages that are never a mistake, whatever the context."""
    key = normalized(text)
    if not key or situation.pending_question:
        return True
    if key in W.ACKNOWLEDGEMENTS or key.rstrip("!. ") in W.ACKNOWLEDGEMENTS:
        return True
    words = key.split()
    if len(words) <= 3 and all(word.strip(",.!") in W.ACKNOWLEDGEMENTS for word in words):
        return True                           # "ok grazie", "sì vai avanti", "perfetto, continua"
    return bool(_ONLY_NUMBERS.match(key) or _EMOJI_ONLY.match(key))


# --------------------------------------------------------------------------- #
# The kinds
# --------------------------------------------------------------------------- #

def _code_like(line: str) -> bool:
    return bool(TRACEBACK.search(line) or ERROR_LINE.match(line) or _LOG_LINE.match(line) or _CODE_START.match(line)
                or line[:1] in (" ", "\t") or len(_CODE_CHARS.findall(line)) >= 2)


def pasted(text: str) -> dict | None:
    """Only a pasted block: {"paste": "error" | "log" | "code"}; None when the message carries a request."""
    in_fence, code, prose = False, [], []
    for line in (text or "").splitlines():
        if line.strip().startswith("```"):
            in_fence = not in_fence
            continue
        if not line.strip():
            continue
        (code if in_fence or _code_like(line) else prose).append(line)
    prose_text = " ".join(prose)
    if len(code) < PASTE_MIN_LINES or len(prose_text.split()) > PASTE_MAX_PROSE_WORDS:
        return None
    if "?" in prose_text or (prose_text and has_request(prose_text)):
        return None
    block = "\n".join(code)
    if TRACEBACK.search(block) or ERROR_LINE.search(block):
        return {"paste": "error"}
    return {"paste": "log" if sum(bool(_LOG_LINE.match(line)) for line in code) >= 2 else "code"}


def cut_off(text: str) -> dict | None:
    """A message cut off mid-sentence: {"ends_with": ...}."""
    raw = (text or "").rstrip()
    words = raw.split()
    if "```" in raw or not 2 <= len(words) <= CUT_OFF_MAX_WORDS or raw.endswith(("...", "…", ".", "?", "!")):
        return None
    if _EMOTICON_END.search(raw) or URL_TOKEN.match(words[-1]):
        return None
    if raw.endswith(W.TRAILING_PUNCTUATION):
        return {"ends_with": raw[-1]}
    last = words[-1].lower()
    if last in W.TRAILING:
        return {"ends_with": words[-1]}
    if raw.count("(") > raw.count(")") or raw.count("[") > raw.count("]") or raw.count('"') % 2 \
            or raw.count("«") > raw.count("»") or raw.count("“") > raw.count("”") or raw.count("`") % 2:
        return {"ends_with": "an unclosed bracket or quote"}
    return None


def _edit_distance(a: str, b: str) -> int:
    """Insertions, deletions and adjacent swaps cost 1, a substitution 2 (a typo, not another word: "trash" / "crash")."""
    previous2, previous = None, list(range(len(b) + 1))
    for i in range(1, len(a) + 1):
        row = [i] + [0] * len(b)
        for j in range(1, len(b) + 1):
            cost = 0 if a[i - 1] == b[j - 1] else 2
            row[j] = min(previous[j] + 1, row[j - 1] + 1, previous[j - 1] + cost)
            if previous2 is not None and i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                row[j] = min(row[j], previous2[j - 2] + 1)
        previous2, previous = previous, row
    return previous[-1]


def near_command(word: str, commands=W.CHAT_COMMANDS) -> str:
    """The command a misspelt word is (distance 1 up to 6 letters, 2 beyond; at least 5 letters: "chat" is a word,
    not a typo of /chats), "" = none."""
    word = word.lower()
    if len(word) < 5 or word in commands:
        return ""
    limit = 1 if len(word) <= 6 else 2
    close = sorted((_edit_distance(word, command), command) for command in commands)
    return close[0][1] if close and close[0][0] <= limit else ""


def command(text: str, coding: bool, known=frozenset()) -> dict | None:
    """A chat command without the slash, or a misspelt / unknown "/" command: {"command", "argument", "typo"}."""
    raw = (text or "").strip()
    if "\n" in raw:
        return None
    if raw.startswith("/"):
        match = re.match(r"^/([a-z][a-z0-9_:-]{1,40})(?:\s+(.*))?$", raw, re.IGNORECASE)
        if not match or match.group(1).lower() in known:
            return None
        name = match.group(1).lower()
        near = near_command(name, known or W.CHAT_COMMANDS)
        return {"command": near or name, "argument": (match.group(2) or "").strip(), "typo": bool(near),
                "unknown": not near}
    words = raw.split()
    head = words[0].lower().strip(".,!:") if words else ""
    if len(words) == 1 and head in W.CHAT_COMMANDS:
        return {"command": head, "argument": "", "typo": False}
    if len(words) == 2 and (head in W.COMMANDS_WITH_ARGUMENT or (head == "rename" and not coding)):
        return {"command": head, "argument": words[1].strip(_EDGE), "typo": False}
    if len(words) == 1 and re.fullmatch(r"[a-z][a-z-]+", head) and not W.REQUEST_VERBS.search(head):
        near = near_command(head)
        if near:
            return {"command": near, "argument": "", "typo": True}
    return None


def token_shape(text: str) -> str:
    """"url" | "path" | "file" | "identifier" for a message that is one such token, else ""."""
    token = (text or "").strip().strip("`'\"«»“”")
    token = token.rstrip(".,;:!") if not token.endswith(("/", "\\")) else token
    if not token:
        return ""
    if any(c.isspace() for c in token):                # a path with spaces ("/home/me/PYTHON CODE/x")
        return "path" if SPACED_PATH.match(token) and len(token.split()) <= NAME_MAX_WORDS else ""
    if URL_TOKEN.match(token):
        return "url"
    if PATH_TOKEN.match(token) and not re.fullmatch(r"[\d/\\.-]+", token):
        return "path"
    if FILE_TOKEN.match(token) and token.lower().rsplit(".", 1)[0] not in _NOT_FILES and "." in token:
        return "file"
    if IDENTIFIER_TOKEN.match(token):
        return "identifier"
    return ""


def language_of(text: str) -> str | None:
    """The language of a message when it is clear (a script, or two more function words than any other), else None."""
    if len(re.findall(r"[Ѐ-ӿ]", text)) >= 3:
        if W.UKRAINIAN_LETTERS.search(text) or W.UKRAINIAN_WORDS.intersection(re.findall(r"\w+", text.lower())):
            return "uk"
        return "ru"
    if sum(map(len, GREEK_WORD.findall(text))) >= GREEK_MIN_LETTERS:
        return "el"
    if re.search(r"[぀-ヿ]", text):
        return "ja"
    if len(re.findall(r"[가-힯]", text)) >= 2:
        return "ko"
    if len(re.findall(r"[一-鿿]", text)) >= 2:
        return "zh"
    words = re.findall(r"[^\W\d_]+", text.lower())
    scores = sorted(((sum(word in stop for word in words), lang) for lang, stop in W.STOPWORDS.items()), reverse=True)
    best, second = scores[0], scores[1]
    return best[1] if best[0] >= 2 and best[0] - second[0] >= 2 else None


def _on_topic(text: str, recent: str) -> bool:
    """The message shares a content word (4+ letters, its first 5) with the recent chat."""
    stems = {w.lower()[:5] for w in _CONTENT_WORD.findall(recent or "")}
    return any(w.lower()[:5] in stems for w in _CONTENT_WORD.findall(text or ""))


def _same(code: str) -> str:
    return SAME_LANGUAGE.get(code, code)


def foreign_language(text: str, situation: Situation) -> dict | None:
    """A message in a language the chat never used (nor the interface's), off the chat's topic."""
    if len(text.split()) > LANGUAGE_MAX_WORDS or len(situation.chat_languages) < CHAT_LANGUAGE_MESSAGES \
            or "\n" in text.strip() or _code_like(text):
        return None                                   # a pasted line is no language of the person
    chat = {_same(language) for language in situation.chat_languages}
    if len(chat) != 1:
        return None
    own = language_of(text)
    if own is None or _same(own) in chat or _same(own) == _same((situation.interface_language or "")[:2]):
        return None
    if _on_topic(text, situation.recent_text):
        return None
    chat_language = max(situation.chat_languages, key=situation.chat_languages.count)
    return {"language": W.LANGUAGE_NAMES.get(own, own), "chat_language": W.LANGUAGE_NAMES.get(chat_language,
                                                                                              chat_language)}


# --------------------------------------------------------------------------- #
# The assessment
# --------------------------------------------------------------------------- #

def assess(text: str, situation: Situation, find: Callable[[str], list[Match]] = lambda text: [],
           known_commands=frozenset()) -> Ambiguity | None:
    """
    The ambiguity of the message, or None (precision first). find(text): the names of the context the text matches
    (folders, files, the chat title, projects, memories; called only when the shape needs it). known_commands: the
    "/" commands the engine and the interfaces handle (a "/name" among them is never stray).
    """
    text = (text or "").strip()
    if never_stray(text, situation):
        return None
    if situation.work:
        detail = pasted(text)
        if detail:
            return Ambiguity(PASTED, text, detail)
    if "?" in text:
        return None
    detail = cut_off(text)
    if detail:
        return Ambiguity(CUT_OFF, text, detail)
    detail = command(text, situation.coding, known_commands)
    if detail:
        return Ambiguity(COMMAND, text, detail, find(detail.get("argument") or "") if detail.get("argument") else [])
    shape = token_shape(text)
    if shape:
        matches = [] if shape == "url" else find(text)
        if situation.work or (matches and shape != "url"):
            return Ambiguity(TOKEN, text, {"shape": shape}, matches)
        return None
    key = normalized(text)
    if key in W.REVERSALS and situation.earlier:
        return Ambiguity(REVERSAL, text, {})
    if not situation.earlier and len(key.split()) <= DANGLING_MAX_WORDS and \
            (W.DANGLING.match(key) or PAST_REF.search(key) or DISCUSSED_REF.search(key)):
        return Ambiguity(DANGLING, text, {})
    if has_request(text) or W.QUESTION_START.match(key):
        return None
    if len(key.split()) <= NAME_MAX_WORDS:
        matches = [m for m in find(text) if name_key(m.label) == name_key(text)]
        if matches:
            return Ambiguity(NAME, text, {}, matches)
    detail = foreign_language(text, situation) if situation.earlier else None
    return Ambiguity(LANGUAGE, text, detail) if detail else None
