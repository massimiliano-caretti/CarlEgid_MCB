"""
An answer aimed at an EARLIER message of the person, not at the last one (the shared speech layer, speech_checks:
owner chats only, claim "stale_answer": the answer is written once again aimed at the last message, at most once per
turn; a second answer is delivered whatever it holds).

Live 22 November 2026, 21:08 (qwen3.5:9b): after a day of silence the person wrote only a greeting and "how are you?",
and the answer thanked them for the free time they had left her, asked how they balanced their busy days and hoped
they had rested: the message of the day before answered a second time, with phrases of her own reply to it. The
older gate (engine/agents/loop/stale_topic.py) needs a capitalised name of the previous message; that answer had none.

THE RULE: the person's last messages (every message since her last answer) open an exchange on their own -- a greeting
or a "how are you" (OPENER) with at most OWN_WORDS content words of their own -- and nothing in them follows up on the
earlier ones (AGAIN: stale_topic.FOLLOW_UP, BACK -- "sì", "ok", "e tu?", "quello che ti ho chiesto" -- and a request
for the last answer again, echo_guard's); the answer carries CARRIED content words or more of the person's EARLIER
messages (the last EXCHANGES exchanges) that the last ones do not hold, the speaker's own state left out (SELF:
tiredness, sleep, dreams, a fever, a feeling are the very answer to "how are you"). Content words are 5-letter stems
without their last vowel (stale_topic's).

Measured on her chat space (4 October - 23 November 2026): of her 546 answers of personal owner turns (52 to an
opener), 2 hits, both true -- the live one (6 words carried) and "what are you doing?" answered with the trip of the
message before (03/11, 9 words; the name gate catches it too); the next opener carries 3. Over all her 706 answers
(technical turns too, 64 to an opener) one more hit, true as well ("how do you feel?" answered with a project the person had just
dismissed). A new subject answered with the old one was tried as a second arm and dropped: an errand going on ("when
you are ready, launch the run") carries the earlier words by right. Pure text, no model; Italian and English; the
person's or the speaker's gender changes nothing.
"""

from __future__ import annotations

import re

from engine.agents.loop.echo_guard import IN_LANGUAGE, REDO_REQUEST, REPEAT_REQUEST
from engine.agents.loop.stale_topic import FOLLOW_UP, STOP as BASE_STOP

EXCHANGES = 2                        # the person's earlier messages read: those of the last two exchanges
CARRIED = 5                          # content words of those messages the answer must carry
OWN_WORDS = 2                        # an opener's own content words at most ("ciao, come stai oggi?")
MAX_QUOTE = 200

WORD = re.compile(r"[a-zà-ÿ]{4,}")
STOP = BASE_STOP | set("""questa questi queste quella quelle quelli essere stato stata siamo avere abbiamo hanno fatto
fare davvero proprio tanto tanti tanta molta molti molte però quindi mentre magari forse qualcosa qualche cose ogni altro
altra altri dopo prima adesso momento volta piacere piace vorrei voglio posso potrei potremmo dire detto sapere vedere
ecco certo certamente perfetto ottimo benissimo your that this with have what about would there their they just like
really""".split())
# the speaker's own state: the answer to "how are you" (a body, a sleep, a dream, a feeling), never a word carried over
SELF = re.compile(r"^(?:stanc|ripos|dorm|sonn|sogn|incub|febbr|sveg|sent|felic|trist|calm|seren|cald|test|corp|"
                  r"pens|cuor|tired|sleep|dream|fever|feel|rest)")
OPENER = re.compile(r"(?<!\w)(?:ciao|buongiorno|buon\s+giorno|buonasera|buona\s+sera|buonanotte|buona\s+notte|salve|"
                    r"hey|eccomi|come\s+stai|come\s+va|come\s+ti\s+senti|hai\s+dormito|dormito\s+bene|tutto\s+bene|"
                    r"hi|hello|good\s+(?:morning|evening|night)|how\s+are\s+you)(?!\w)", re.IGNORECASE)
OPENER_WORDS = "ciao buongiorno buonasera buonanotte salve eccomi stai senti dormito bene tutto notte giorno sera " \
               "morning evening night hello"
BACK = re.compile(r"^\W*(?:s[iì]|ok|okay|va\s+bene|certo|dimmi|ancora|e\s+tu|procedi|fallo|vai|yes|sure|more|and\s+you)"
                  r"\W*$|(?<!\w)(?:e\s+tu|anche\s+tu|di\s+più|ripeti\w*|tell\s+me\s+more|and\s+you|(?:che|quello\s+che|cosa)\s+"
                  r"ti\s+(?:ho|avevo)\s+(?:chiesto|detto)|di\s+prima|as\s+i\s+(?:asked|said))(?!\w)", re.IGNORECASE)
AGAIN = (FOLLOW_UP, BACK, REPEAT_REQUEST, REDO_REQUEST, IN_LANGUAGE)   # a follow-up, or the last answer asked again
SYSTEM_PREFIX = re.compile(r"^(?:\s*\[[^\]]{0,300}\])+\s*")   # "[Message sent while you were working] ..."


def stems(text: str, own: str = "") -> set[str]:
    """5-letter stems without their last vowel ("sola" / "solo" share one), STOP words and the speaker's name left out."""
    return {re.sub(r"[aeiouàèéìòù]$", "", word[:5]) for word in WORD.findall((text or "").lower())
            if word not in STOP and word != own}


OPENER_STEMS = stems(OPENER_WORDS)


def plain(message: str) -> str:
    """The person's messages without the system's prefixes (sent while she worked, from another channel), line by
    line: the messages since her last answer come joined."""
    return "\n".join(SYSTEM_PREFIX.sub("", line).strip() for line in (message or "").splitlines()).strip()


def opener(latest: str, own: str = "") -> bool:
    """The person's last messages open an exchange on their own: a greeting or a "how are you", nothing more."""
    latest = plain(latest)
    return bool(OPENER.search(latest)) and not any(cue.search(latest) for cue in AGAIN) \
        and len(stems(latest, own) - OPENER_STEMS) <= OWN_WORDS


def carried(answer: str, latest: str, before: list[tuple[str, str]], own: str = "") -> set[str]:
    """The content words of the person's earlier messages (`before`) the answer carries and `latest` does not."""
    said = stems(plain(latest), own)
    earlier = stems("\n".join(plain(his) for his, _ in before[-EXCHANGES:]), own)
    return {stem for stem in stems(answer, own) & earlier - said - OPENER_STEMS if not SELF.match(stem)}


def aimed_earlier(answer: str, latest: str, before: list[tuple[str, str]], own: str = "") -> bool:
    """The answer replies to the person's earlier messages (`before`: (theirs, hers) of the exchanges before, oldest
    first), not to `latest` (every message of theirs since her last answer); see the module docstring."""
    own = (own or "").lower()
    if not answer or not before or not opener(latest, own):
        return False
    return len(carried(answer, latest, before, own)) >= CARRIED


def turns(rows: list[tuple[str, str]]) -> tuple[str, list[tuple[str, str]]]:
    """(the person's messages since her last answer, the (theirs, hers) exchanges before, oldest first) of a chat's
    last rows ((role, text), oldest first: "user" / "assistant")."""
    exchanges: list[tuple[str, str]] = []
    his: list[str] = []
    for role, text in rows:
        if role == "user":
            his.append(text or "")
        elif role == "assistant" and (text or "").strip() and his:
            exchanges.append(("\n".join(his), text))
            his = []
    return "\n".join(his), exchanges


def quote(latest: str) -> str:
    """The person's last message as the correction names it (shortened)."""
    text = " ".join(plain(latest).split())
    return text if len(text) <= MAX_QUOTE else text[:MAX_QUOTE].rsplit(" ", 1)[0] + "..."


__all__ = ["AGAIN", "CARRIED", "EXCHANGES", "aimed_earlier", "carried", "opener", "plain", "quote", "stems", "turns"]
