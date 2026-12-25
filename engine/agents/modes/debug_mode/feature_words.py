"""
Words of trouble that are not a report of trouble: the error a new function has to raise, a class called Bug, an error
page. detection.is_bug_task reads the request without them ("Add divide(a, b) that raises ZeroDivisionError when b is 0"
turned on the debugging protocol, and a failing "reproduction" was asked for code that did not exist yet).

  without_feature_words(text)   the same text; only the sentences that ask for something new, and the names, change

A sentence that asks for something new keeps all its words when it adds a repair ("Add a fix for the crash"), when it says
why ("Add a check because load() raises KeyError") or when it asks to reproduce the failure.

Multilingual user-input data (English and Italian: keep both when editing).
"""

from __future__ import annotations

import re

from engine.agents.modes.requirements import SENTENCE_SPLIT

_LEAD = (r"^\W*(?:\d{1,3}[.)]\s*)?(?:(?:please|also|then|now|and|so|first|per favore|anche|poi|ora|e|quindi|prima|can you|"
         r"could you|i want you to|i need you to|puoi|potresti|vorrei che tu)[ ,]+){0,3}")
_NEW = re.compile(_LEAD + r"(?:add|create|implement|write|build|introduce|support|generate|develop|"
                  r"aggiungi|aggiungere|crea|creare|implementa|implementare|scrivi|scrivere|introduci|supporta|genera|"
                  r"sviluppa|realizza)\b(?P<object>[^\n]{0,80})", re.I)
_REPAIR = re.compile(r"^(?:\s+\S+){0,3}?\s+(?:fix|fixes|patch|workaround|hotfix|correction|regression|repro\w*|"
                     r"correzione|soluzione|rimedio|rattoppo|regressione|riprodu\w*)\b", re.I)
_STATES_WHY = re.compile(r"\b(?:because|since|currently|right now|today|still|at the moment|reproduc\w*|"
                         r"perch[eé]|poich[eé]|siccome|dato che|visto che|attualmente|adesso|oggi|ancora|al momento|"
                         r"riprodu\w*)\b", re.I)
_GOES_ON = re.compile(r"^\W*(?:if|when|otherwise|in case|on|se|quando|altrimenti|in caso)\b", re.I)
_ERROR = r"`?[\w.]*(?:error|exception)s?\b`?"
_SPECIFIED = re.compile(
    rf"\b(?:rais(?:e|es|ing)|throw(?:s|ing)?|solleva(?:re)?|sollevi|lancia(?:re)?|lanci|generi|genera)\b\s+"
    rf"(?:an?\s+|the\s+|un[ao']?\s*|l[ao']\s*)?(?:\w+\s+)?{_ERROR}|\berror[ei]\b|\beccezion[ei]\b|"
    r"\b[A-Z]\w*(?:Error|Exception)\b|"
    r"\b(?:when|if|once|that|which|where|after|upon|quando|se|che|cui|dopo|qualora)\b[^.,;:\n]{0,60}?"
    r"\b(?:fail\w*|fallisc\w*|fallit\w*|crash\w*|broken)\b", re.I)
_REPAIRING = r"(?<!fix )(?<!fix the )(?<!debug )(?<!debug the )(?<!correggi )(?<!correggi la )(?<!sistema )(?<!sistema la )"
_NAMES = re.compile(
    _REPAIRING + r"\b(?:bug[- ](?:track\w*|reports?|reporting|reporter|list|board|database)|crash[- ](?:report\w*|logs?|"
    r"dumps?|test\w*|course)|error[- ](?:pages?|handl\w+|codes?|logs?|types?|class(?:es)?|boundary|banner|budget)|"
    r"pagin[ae] (?:di |d')error[ei]|gestione (?:degli |dell'|di )?error[ei]|gestore (?:degli |di )?errori|"
    r"codic[ei] (?:di |d')errore|segnalazion[ei] (?:di |dei )?bug|fail(?:ing|ed)?-?over|fail(?:ing)?-(?:safe|fast)|"
    r"broken[- ]links?)\b", re.I)
_CALLED = re.compile(r"\b(?i:class(?:e)?|table|model|enum|type|struct|interface|entity|component|tabella|modello|tipo|"
                     r"interfaccia|entit[àa]|componente)\s+[`\"']?(?:Bug|Crash|Error|Regression)\w*[`\"']?")
_RENAME = re.compile(r"\b(?:rename|rinomina)\b[^.;\n]{1,60}?\b(?:to|as|into|in)\s+[`\"']?[\w./-]+[`\"']?", re.I)


def without_feature_words(text: str) -> str:
    pieces, start, new, goes_on = [], 0, False, False
    for match in [*SENTENCE_SPLIT.finditer(text), None]:
        end = match.start() if match else len(text)
        sentence = text[start:end]
        # "...; it raises ConfigError", "If the email is missing, show an error": still about the new thing
        goes_on = new and (goes_on or bool(_GOES_ON.match(sentence))) and not _STATES_WHY.search(sentence)
        new = _asks_for_something_new(sentence) or goes_on
        goes_on = sentence.endswith(";")
        pieces.append(_read(sentence, new) + (match.group(0) if match else ""))
        start = match.end() if match else end
    return "".join(pieces)


def _asks_for_something_new(sentence: str) -> bool:
    found = _NEW.match(sentence)
    return found is not None and not _REPAIR.match(found.group("object")) and not _STATES_WHY.search(sentence)


def _read(sentence: str, new: bool) -> str:
    plain = _RENAME.sub(" ", _CALLED.sub(" ", _NAMES.sub(" ", sentence)))
    return _SPECIFIED.sub(" ", plain) if new else plain


__all__ = ["without_feature_words"]
