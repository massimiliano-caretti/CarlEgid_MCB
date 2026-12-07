"""
The person's earlier requests for the project, recalled in a short coding request (agent.project_requests).

Live 2026-11-17/18, FACE_TAG (qwen3.5:9b): the app was specified in a first chat (a long request: modules framed by
asterisk comments, no stray scripts, every function reachable over MCP, a web GUI) and corrected while the model worked
("basta non usare flask ma solo html e jscript"); the work went on in a second chat on the same folder with "lancia
l'applicazione voglio vederla nel browser" / "finisci questa app". Each turn saw only its own message: Flask stayed, no
module had its frame, a script was left at the root. CarlEgid already knows the folder of every chat, so a short
request in a coding chat gets the person's earlier requests on that folder (every chat, the last DAYS days) as one
step note, oldest first, the later one winning a conflict.

Kept: a message with an instruction cue ("non usare", "solo", "deve", "voglio", "sempre", "never", "only"...) or of
at least MIN_WORDS words; dropped: short nudges ("continua", "hai finito ?"), the current message, CarlEgid's own
framed texts. Each is quoted up to MAX_ONE characters, the whole note up to MAX_NOTE: over it, the first request (the
specification, as a rule) and the newest ones that fit. A request that says it replaces the earlier ones ("sostituisce
tutte le mie richieste precedenti") is the new start: nothing older is quoted (live 2026-11-20: a 4.8k note still
quoted the old tkinter spec with core/ detector/ gui/ beside the progetto.md that replaced it, and the model built
gui_web/); a specification file it names that exists in the folder (progetto.md) is pointed to, to be read again.
Patterns are multilingual user-input data (Italian and English, keep both when editing). No model call.
"""

from __future__ import annotations

import re
from pathlib import Path
from datetime import datetime, timedelta, timezone
from typing import Any

DAYS = 30
SHORT_REQUEST_WORDS = 40          # a longer request carries its own specification: no note
MIN_WORDS = 25
MAX_ONE = 1200
MAX_NOTE = 4500
INTERJECTION = "[Message sent while you were working]"
CUE = re.compile(
    r"\b(?:non (?:usare|usate|voglio|deve|devono|mettere|fare)|basta|usa(?:re)? (?:solo|soltanto)|solo|soltanto|"
    r"deve|devono|dev'essere|voglio|vorrei|senza|mai|sempre|niente|nessun[oa]?|in (?:inglese|italiano)|"
    r"don'?t|do not|never|only|must|should|without|always|no more|instead)\b", re.IGNORECASE)
SUPERSEDES = re.compile(
    r"\b(?:sostituisc[eo]n?o?|annulla(?:no)?|rimpiazza(?:no)?|ignora|dimentica)\s+(?:tutt[ei]\s+)?(?:le\s+)?(?:mie\s+)?"
    r"(?:richieste|istruzioni|specifiche|indicazioni)\s+(?:precedenti|di prima)"
    r"|\b(?:replaces?|overrides?|supersedes?|ignore|forget)\s+(?:all\s+)?(?:of\s+)?(?:my\s+)?(?:the\s+)?"
    r"(?:previous|earlier|prior|old)\s+(?:requests|instructions|specs?|specifications)", re.IGNORECASE)
SPEC_FILE = re.compile(r"(?<![\w/.-])([\w.-]+(?:/[\w.-]+)*\.(?:md|txt|rst))\b", re.IGNORECASE)
SPEC_LINE = ("The specification is the file {path} of the project: read it again now (read_file) and follow it; it "
             "wins over the quoted messages.")
NOTE = ("[Requests the person made for this project in earlier messages (CarlEgid's record of the chats on this "
        "folder, oldest first, quoted). They still hold unless a later one changes them: the later one wins. Follow "
        "them in this turn's work and check the result against each before calling it done:\n{items}]")


def enabled(settings) -> bool:
    return bool(getattr(getattr(settings, "agent", None), "project_requests", False))


def _clean(text: str) -> str:
    text = str(text or "").strip()
    if text.startswith(INTERJECTION):
        text = text[len(INTERJECTION):].strip()
    return text


def kept(text: str) -> bool:
    """A message that asks something lasting of the project (not a nudge, not CarlEgid's own framed text)."""
    clean = _clean(text)
    if not clean or clean.startswith("["):
        return False
    return len(clean.split()) >= MIN_WORDS or bool(CUE.search(clean))


def _key(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()[:300]       # a request sent again, maybe retouched at its end


def _quote(row: dict[str, str]) -> str:
    text = re.sub(r"\s+", " ", _clean(row["text"]))
    if len(text) > MAX_ONE:
        text = text[:MAX_ONE].rsplit(" ", 1)[0] + " ..."
    day = row.get("created_at", "")[:10]
    return f'- ({day}) "{text}"'


def _fit(lines: list[str]) -> list[str]:
    """Within MAX_NOTE: the first line (the specification, as a rule), then the newest that fit, in order."""
    if sum(len(line) + 1 for line in lines) <= MAX_NOTE:
        return lines
    first, chosen, size = lines[0], [], len(lines[0]) + 1
    for line in reversed(lines[1:]):
        if size + len(line) + 1 > MAX_NOTE:
            break
        chosen.append(line)
        size += len(line) + 1
    return [first, "- ..."] + list(reversed(chosen))


def note(conversations: Any, code_folder: str | None, user_id: str | None, request_text: str,
         now: datetime | None = None) -> str:
    """The step note with the earlier requests ("" when the request is long, the chat has no folder or none is kept)."""
    request = _clean(request_text)
    if not code_folder or len(request.split()) > SHORT_REQUEST_WORDS or not callable(
            getattr(conversations, "folder_requests", None)):
        return ""
    since = ((now or datetime.now(timezone.utc)) - timedelta(days=DAYS)).isoformat()
    try:
        rows = conversations.folder_requests(str(code_folder), user_id, since)
    except Exception:                                    # a help: the turn goes on without it
        return ""
    seen, lines, spec = {_key(request)}, [], ""
    for row in rows:
        clean = _clean(row.get("text", ""))
        if _key(clean) in seen or not kept(clean):
            continue
        seen.add(_key(clean))                            # the same request sent again (another chat): once
        if SUPERSEDES.search(clean):                     # "replaces all my earlier requests": the new start
            lines, spec = [], ""
        spec = _spec_file(clean, code_folder) or spec
        lines.append(_quote(row))
    if not lines:
        return ""
    items = _fit(lines) + ([SPEC_LINE.format(path=spec)] if spec else [])
    return NOTE.format(items="\n".join(items))


def _spec_file(text: str, code_folder: str) -> str:
    """A specification file the request names that exists in the project folder ("" otherwise)."""
    root = Path(code_folder)
    for name in SPEC_FILE.findall(text):
        try:
            if (root / name).is_file():
                return name
        except OSError:
            continue
    return ""


__all__ = ["enabled", "kept", "note"]
