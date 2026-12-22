"""
DESK-10: what a spoken utterance means for the Desktop mode, decided locally (pure: no I/O, no model). Imported by the
desktop voice path only (voice_control.py), itself only while desktop_agent.enabled and desktop_agent.voice are on.

  control     the whole utterance is a control word: STOP ("fermati", "stop", "basta": the desktop's priority stop),
              RESUME ("continua", "vai avanti": a paused plan goes on), HOLD ("aspetta", "un attimo", a bare "no":
              it stays paused); never a word inside a longer sentence ("premi alt f4" is not "alt")
  noise       an empty transcript or one of the recogniser's known inventions on silence ("Grazie.", "Sottotitoli a
              cura di ...", "Thanks for watching!")
  echo        the transcript is mostly words CarlEgid's own voice just said (its reply heard back by the microphone):
              never a command (the speaker's audio is untrusted data, never the owner)
  correction  "apri il documento... anzi quello di ieri": the words after the LAST marker ("anzi", "cioè no",
              "volevo dire", "no aspetta", "I mean", "actually"...) replace the goal. For an instant command
              (instant_grammar.py) the new words alone ("scorri in alto") or with the first verb said before them
              ("scorri in basso, anzi in alto" -> "scorri in alto"); anything else goes to the model whole, the
              correction included, so it reads which document. A dictation ("scrivi la frase ...") is never split:
              its words are typed as said
  partial     what may start on a partial transcript: nothing with an effect, ever (the caller only reads, hints and
              prepares); a correction in a partial drops what was prepared
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher

STOP, RESUME, HOLD, NOISE, ECHO, GOAL = "stop", "resume", "hold", "noise", "echo", "goal"

STOP_WORDS = {"stop", "stoppa", "fermati", "ferma", "fermo", "fermatevi", "basta", "alt", "halt", "interrompi",
              "annulla", "smetti", "cancel", "abort", "arrête", "arrete", "stopp",
              "sermati"}                       # how the local STT heard "fermati" (measured): a false stop is safe
STOP_PHRASES = {"ferma tutto", "fermati subito", "stop everything", "stop it", "stop now", "basta così", "basta cosi"}
RESUME_PHRASES = {"continua", "vai avanti", "vai pure", "riprendi", "prosegui", "procedi", "ok continua",
                  "puoi continuare", "continua pure", "go on", "continue", "resume", "carry on", "go ahead",
                  "keep going"}
HOLD_PHRASES = {"aspetta", "un attimo", "un momento", "aspetta un attimo", "aspetta un momento", "pausa",
                "metti in pausa", "attendi", "wait", "hold on", "pause", "one moment", "just a moment", "no",
                "no no", "no no no", "fermo un attimo"}
FILLERS = {"ok", "okay", "subito", "per favore", "adesso", "ora", "please", "now", "carlegid", "ehi", "hey", "dai",
           "eh", "ehm", "uhm", "allora"}
NOISE_PHRASES = {"grazie", "grazie a tutti", "grazie per la visione", "grazie per l'attenzione", "thank you",
                 "thanks for watching", "thank you for watching", "sottotitoli a cura di qtss", "you",
                 "sottotitoli creati dalla comunità amara.org", "sottotitoli e revisione a cura di qtss"}
CORRECTION = re.compile(r"(?:^|[\s,;.…!?-])(?:no,?\s+anzi|anzi|cioè no|cioe no|no aspetta|no scusa|scusa|"
                        r"volevo dire|intendevo|i mean|actually|no wait|sorry|rather)(?=$|[\s,;.…!?:])",
                        re.IGNORECASE)
# The local speech-to-text's measured mishearings of an instant command's first word (faster-whisper "small" on the
# CPU, Piper's Italian voices, scripts/bench/desktop_voice_bench.py): respelled only when the respelled utterance IS
# an instant command (otherwise the model reads the words as heard)
HEARD_AS = {"scorrì": "scorri", "scorre": "scorri", "scori": "scorri", "scuori": "scorri", "scuari": "scorri",
            "scuole": "scorri"}
# A first word shaped like "scorri" (4-8 letters, starting with s, at least this similar) before a scroll direction
# alone is read as "scorri" (_heard_as_scroll): measured mishearings "scuole", "squari", "scuari", "scuori", "scori"
SCROLL_WORD_MIN, SCROLL_WORD_MAX, SCROLL_LIKENESS = 4, 8, 0.5
ECHO_SHARE = 0.7                       # this share of the transcript's words, in order, in what the voice said: echo
ECHO_MIN_WORDS = 2


def normalise(text: str) -> str:
    """Lower case, apostrophes unified, punctuation dropped, one space between words, "ehi CarlEgid" removed."""
    text = unicodedata.normalize("NFC", str(text or "")).replace("’", "'").replace("‘", "'").casefold()
    text = re.sub(r"[^\w' ]+", " ", text)
    return " ".join(text.split())


def _core(words: str) -> str:
    """The words without the fillers at either end ("ok fermati subito" -> "fermati")."""
    tokens = words.split()
    changed = True
    while changed and tokens:
        changed = False
        for size in (2, 1):
            if len(tokens) >= size and " ".join(tokens[:size]) in FILLERS:
                tokens, changed = tokens[size:], True
                break
            if len(tokens) >= size and " ".join(tokens[-size:]) in FILLERS:
                tokens, changed = tokens[:-size], True
                break
    return " ".join(tokens)


def control(text: str) -> str:
    """STOP | RESUME | HOLD when the WHOLE utterance is that control word (fillers aside), else ""."""
    words = normalise(text)
    core = _core(words)
    if not core:
        return ""
    tokens = core.split()
    if core in STOP_PHRASES or all(token in STOP_WORDS for token in tokens) \
            or (tokens[0] == "no" and len(tokens) > 1 and all(token in STOP_WORDS for token in tokens[1:])):
        return STOP
    if core in RESUME_PHRASES:
        return RESUME
    if core in HOLD_PHRASES:
        return HOLD
    return ""


def is_noise(text: str) -> bool:
    words = normalise(text)
    return not words or words in NOISE_PHRASES or not re.search(r"\w", words)


def is_echo(text: str, spoken: list[str] | tuple[str, ...]) -> bool:
    """Mostly the words CarlEgid's voice said lately (in order): its own reply heard back, never the owner."""
    heard = normalise(text).split()
    if len(heard) < ECHO_MIN_WORDS:
        return False
    for said in spoken:
        words = normalise(said).split()
        if not words:
            continue
        matched = sum(block.size for block in SequenceMatcher(None, heard, words, autojunk=False).get_matching_blocks())
        if matched / len(heard) >= ECHO_SHARE:
            return True
    return False


def split_correction(text: str) -> tuple[str, str]:
    """(what was said before the last correction marker, what replaces it); ("", text) without a marker."""
    clean = " ".join(str(text or "").split())
    found = list(CORRECTION.finditer(clean))
    if not found:
        return "", clean
    last = found[-1]
    before = clean[:last.start()].strip(" ,;.…!?-")
    after = clean[last.end():].strip(" ,;.…!?-:")
    return before, after


@dataclass(frozen=True)
class Goal:
    text: str                      # what goes to the turn (the owner's message)
    instant: bool = False          # an instant command (DESK-09) once the correction is applied
    corrected: bool = False        # a correction marker changed the goal
    dropped: str = ""              # the words the correction replaced


def goal(text: str, parse=None) -> Goal:
    """The message the utterance stands for. parse: instant_grammar.parse (None: no instant command is looked for).
    With a correction: the instant command its new words name (alone, or after the first verb said before them),
    else the whole utterance for the model (it needs the old words to read "quello di ieri")."""
    found = _goal(text, parse)
    first, _space, rest = " ".join(str(text or "").split()).partition(" ")
    if found.instant or parse is None:
        return found
    respelled = HEARD_AS.get(normalise(first)) or _heard_as_scroll(first, rest, parse)
    if not respelled:
        return found
    again = _goal(f"{respelled} {rest}".strip(), parse)
    return again if again.instant else found


def _heard_as_scroll(first: str, rest: str, parse) -> str:
    """ "scorri" when the first word sounds like it and everything after it is a scroll direction alone ("squari in
    basso" -> "scorri in basso"): the recogniser's mishearings of "scorri" vary run by run, so they are matched by
    shape, not listed. Scrolling only (harmless and undone by the opposite command); the respelled words must parse
    as a scroll and the heard ones as nothing."""
    word = normalise(first)
    if not rest or not (SCROLL_WORD_MIN <= len(word) <= SCROLL_WORD_MAX) or not word.startswith("s"):
        return ""
    from difflib import SequenceMatcher

    if SequenceMatcher(None, word, "scorri").ratio() < SCROLL_LIKENESS:
        return ""
    scroll = parse(f"scorri {rest}")
    if getattr(scroll, "kind", "") != "scroll" or parse(f"{word} {rest}") is not None:
        return ""
    return "scorri"


async def model_respelling(text: str, found: Goal, ask, parse) -> Goal:
    """DESK-12: the speech role's model may respell the heard FIRST word (ask(first, rest) -> a word); kept only under
    the rule of the shapes above: the respelled utterance is a scroll and the heard one is nothing. Else as heard."""
    first, _space, rest = " ".join(str(text or "").split()).partition(" ")
    if found.instant or found.corrected or not rest or parse is None:
        return found
    word = normalise(await ask(first, rest))
    if not word or " " in word or word == normalise(first):
        return found
    if getattr(parse(f"{word} {rest}"), "kind", "") != "scroll" or parse(f"{first} {rest}") is not None:
        return found
    again = _goal(f"{word} {rest}", parse)
    return again if again.instant else found


def _goal(text: str, parse=None) -> Goal:
    clean = " ".join(str(text or "").split())
    whole = parse(clean) if parse is not None and clean else None
    if getattr(whole, "kind", "") == "type":         # a dictation types its words as said, "anzi" included
        return Goal(clean, instant=True)
    before, after = split_correction(clean)
    if not before:
        whole = after or clean
        return Goal(whole, instant=bool(parse and whole and parse(whole) is not None))
    if not after:                                    # "apri il documento, anzi..." and nothing more: the model asks
        return Goal(clean, corrected=True, dropped=before)
    if parse is not None:
        verb = _first_verb(before)
        for candidate in (after, f"{verb} {after}" if verb else ""):
            if candidate and parse(candidate) is not None:
                return Goal(candidate, instant=True, corrected=True, dropped=before)
    return Goal(clean, corrected=True, dropped=before)


def _first_verb(before: str) -> str:
    words = [word for word in normalise(before).split() if word not in FILLERS]
    return words[0] if words else ""


@dataclass(frozen=True)
class PartialView:
    words: str                     # the partial, normalised
    control: str                   # STOP / RESUME / HOLD so far ("" none): shown, acted on only at the end
    correction: bool               # a correction marker was heard: what was prepared is dropped
    command: str                   # the instant command kind the words name so far ("" none): a hint, never run


def partial_view(text: str, parse=None) -> PartialView:
    """What a partial transcript says so far. Nothing here, nor in its caller, sends any input: a partial may start
    observation and preparation only; every effect waits for the utterance's end."""
    words = normalise(text)
    before, _after = split_correction(text)
    command = ""
    if parse is not None and words:
        command = getattr(parse(goal(text, parse).text), "kind", "") or ""
    return PartialView(words, control(text), bool(before), command)


__all__ = ["ECHO", "GOAL", "Goal", "HOLD", "NOISE", "PartialView", "RESUME", "STOP", "control", "goal", "is_echo",
           "is_noise", "normalise", "partial_view", "split_correction"]
