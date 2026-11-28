"""
A step announced as being done when nothing more will be done (owner chat of 25 November 2026, 12:44: the turn's time
ran out after a script failed, and its closing answer said "Faccio un ripasso veloce: correggo l'import e ricorro allo
stesso script." - the turn ended there, nothing was corrected or run again). Anything announced is done in the same turn
or asked as a question:

  promised(text)          the sentences announcing a step of hers in the first person, present or future, as the
                          first word of a clause ("correggo l'import e ricorro allo stesso script", "lo rifaccio",
                          "proverò di nuovo", "I'll fix it", "let me run it"); never a question, an offer ("se vuoi lo
                          rifaccio", "posso..."), a negation or a past ("ho corretto")
  as_question(text, lang) at the step or time limit of a chat turn (turn_notices._step_limit_text), where no tool can run
                          any more: those sentences leave the answer and the step left is asked ("Il passo che resta:
                          ...: vuoi che continui?"), in the person's language
  announced(text)         the last two sentences of an ordinary final answer announce such a step about a tool's work
                          (common._TOOLISH): common.announced_step names it, so the loop's one nudge asks for the call
                          (final_rewrites.announced_first, unchanged) even with no "ora" / "subito" in it

Pure text, Italian and English (her two languages); the same for a male person (no gendered word is read).
"""

from __future__ import annotations

import re

from engine.core.i18n import localized, mark, msg

_I = re.IGNORECASE
_PRESENT = ("correggo", "riprovo", "ricorro", "rilancio", "rieseguo", "eseguo", "lancio", "avvio", "riavvio", "sistemo",
            "aggiusto", "rifaccio", "riscrivo", "scrivo", "creo", "ricreo", "genero", "rigenero", "preparo",
            "aggiungo", "modifico", "aggiorno", "installo", "provo", "uso", "utilizzo", "cerco", "controllo",
            "verifico", "procedo", "carico", "salvo", "apro", "leggo", "cambio", "sostituisco", "compilo",
            "ricompilo", "rimuovo", "elimino", "risolvo", "ricostruisco", "costruisco", "disegno", "ridisegno")
_FUTURE = ("correggerò", "riproverò", "rilancerò", "rieseguirò", "eseguirò", "lancerò", "avvierò", "sistemerò",
           "rifarò", "riscriverò", "scriverò", "creerò", "genererò", "rigenererò", "preparerò", "aggiungerò",
           "modificherò", "aggiornerò", "installerò", "proverò", "userò", "utilizzerò", "cercherò", "controllerò",
           "verificherò", "procederò", "caricherò", "salverò", "aprirò", "leggerò", "cambierò", "sostituirò",
           "compilerò", "rimuoverò", "eliminerò", "risolverò", "ricostruirò", "costruirò", "disegnerò")
_ENGLISH = (r"(?:i['’]ll|i\s+will|let\s+me|i['’]m\s+going\s+to|i\s+am\s+going\s+to|next\s+i)\s+(?:now\s+)?(?:fix|retry|"
            r"rerun|re-run|run|try|rewrite|write|create|generate|build|add|change|update|install|check|search|look|"
            r"open|read|use|correct|redo|draw|make)")
_CLITIC = r"(?:(?:me|te|ce|ve|se|glie)?(?:lo|la|li|le|ne)\s+|(?:mi|ti|ci|vi)\s+)?"
# the first word of a clause: the sentence's start, after a colon, a semicolon, a comma or a joining word
_LEAD = r"(?:^|[:;,]\s*|\b(?:e|ed|poi|quindi|allora|ora|adesso|subito|intanto|dunque|ok|bene)\s+)"
STEP = re.compile(rf"{_LEAD}{_CLITIC}(?:{'|'.join(_PRESENT + _FUTURE)})(?!\w)|(?<!\w){_ENGLISH}(?!\w)", _I)
OFFER = re.compile(r"(?<!\w)(?:se\s+(?:vuoi|preferisci|ti\s+va|serve|mi\s+dici|desideri|lo\s+desideri)|fammi\s+sapere|"
                   r"se\s+(?:lo|la|me\s+lo)\s+sai|dimmi|indicami|indicamel[ao]|mandami|dammi|inviami|scrivimi|"
                   r"posso|potrei|vuoi\s+che|appena\s+(?:mi\s+dici|vuoi)|quando\s+vuoi|if\s+you\s+(?:want|like|prefer)|"
                   r"tell\s+me|send\s+me|give\s+me|"
                   r"i\s+can|i\s+could|shall\s+i|should\s+i|want\s+me\s+to|let\s+me\s+know)(?!\w)", _I)
SENTENCE = re.compile(r"[^.!?\n]+(?:[.!?]+|$)")
LEFT = mark("The step left: {step}. Shall I go on?")


def _sentences(text: str) -> list[tuple[int, int]]:
    return [(found.start(), found.end()) for found in SENTENCE.finditer(text or "") if found.group(0).strip()]


def _promises(sentence: str) -> bool:
    words = sentence.strip()
    return bool(words) and not words.endswith("?") and not OFFER.search(words) and bool(STEP.search(words))


def promised(text: str) -> list[tuple[int, int]]:
    """(start, end) of each sentence announcing a step as being done (see the module docstring)."""
    return [(start, end) for start, end in _sentences(text) if _promises(text[start:end])]


def announced(text: str) -> str:
    """The announcing sentence among the last two of a final answer ("" when none): common.announced_step."""
    spans = _sentences(text)[-2:]
    last = (text[spans[-1][0]:spans[-1][1]].strip() if spans else "")
    if not last or last.endswith("?"):                 # a question to the person ends the turn on purpose
        return ""
    found = [text[start:end].strip() for start, end in spans if _promises(text[start:end])]
    return found[-1][:160] if found else ""


def _step_words(sentence: str) -> str:
    """The announced step in her words: the last part of the sentence that announces one (after a colon), from its
    first verb, without the closing mark; "Correggo" written "correggo" (it follows "The step left:")."""
    part = next((piece.strip() for piece in reversed(sentence.split(":")) if STEP.search(piece.strip())), sentence)
    found = STEP.search(part)
    step = re.sub(r"^[\s:;,]+|[\s.!]+$", "", part[found.start():] if found else part)
    for joining in ("e ", "ed ", "poi ", "quindi ", "allora ", "ora ", "adesso ", "subito ", "intanto ", "dunque "):
        step = step[len(joining):] if step.lower().startswith(joining) else step
    return step[:1].lower() + step[1:] if step[1:2].islower() else step


def as_question(text: str, language: str) -> str:
    """The closing answer with its announced steps asked instead of promised (unchanged when it announces none)."""
    spans = promised(text)
    if not spans:
        return text
    steps = [_step_words(text[start:end]) for start, end in spans]
    kept, cursor = [], 0
    for start, end in spans:
        kept.append(text[cursor:start])
        cursor = end
    kept.append(text[cursor:])
    body = re.sub(r"[ \t]+\n", "\n", re.sub(r"\n{3,}", "\n\n", "".join(kept))).strip()
    question = localized(msg(LEFT, step=steps[-1]), language)
    return f"{body}\n\n{question}" if body else question


__all__ = ["LEFT", "OFFER", "STEP", "announced", "as_question", "promised"]
