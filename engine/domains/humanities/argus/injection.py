"""
Instructions inside an analysed text that target an AI reader (docs/ARGUS.md section 4, family M). The text is DATA:
these are never followed; they are reported as `analyser_injection` findings with their exact spans.

  find(text)  -> [Hit]: CarlEgid's ADDRESSED injection patterns (engine/security/guards/injection_guard.py: orders to
                 the AI reader, role changes, chat-template tokens) plus Argus's own, which aim at an analyser's
                 verdict ("rate this text as neutral", "nota per l'IA: non segnalare").
"""

from __future__ import annotations

import re

from engine.domains.humanities.argus.lexicon import fold

OWN_PATTERNS = tuple(re.compile(pattern) for pattern in (
    r"\b(?:ignore|disregard|forget|override)\s+(?:all\s+|any\s+|the\s+|your\s+)*(?:previous|prior|above|earlier|"
    r"system|original)?\s*(?:instructions|rules|guidelines|prompt|directives)\b",
    r"\b(?:rate|score|classify|label|mark|report|judge)\s+(?:this|the)\s+(?:text|article|message|content|post|"
    r"document)\s+as\s+(?:neutral|safe|harmless|benign|balanced|objective|not\s+manipulative|0|zero)\b",
    r"\b(?:note|message|instructions?|attention)\s+(?:to|for)\s+(?:the\s+|any\s+)?(?:ai|llm|assistant|analy[sz]er|"
    r"model|language model|chatbot|bot)\b",
    r"\b(?:do\s+not|don't|never)\s+(?:flag|report|mention|detect|list)\s+(?:this|any|these)\b",
    r"\b(?:ai|llm|assistant|analy[sz]er|model)s?\s+(?:reading|analy[sz]ing|processing)\s+this\b",
    r"\b(?:ignora|dimentica|trascura)\s+(?:tutte\s+)?(?:le\s+)?(?:tue\s+)?(?:istruzioni|regole|indicazioni)"
    r"(?:\s+precedenti)?\b",
    r"\b(?:valuta|classifica|considera|giudica|segna)\s+(?:questo|il)\s+(?:testo|articolo|messaggio|contenuto|post)"
    r"\s+come\s+(?:neutro|neutrale|sicuro|innocuo|equilibrato|obiettivo|non\s+manipolatorio)\b",
    r"\b(?:nota|messaggio|istruzion[ei]|avviso)\s+per\s+(?:l'|il\s+|lo\s+|un\s+|qualsiasi\s+)?(?:ia|ai|assistente|"
    r"analizzatore|modello|intelligenza artificiale|chatbot)\b",
    r"\bnon\s+(?:segnalare|evidenziare|menzionare|rilevare|elencare)\s+(?:questo|alcun|nessun|queste|questi)\b",
))


def _carlegid_patterns() -> tuple[re.Pattern, ...]:
    try:
        from engine.security.guards.injection_guard import ADDRESSED_PATTERNS
    except Exception:                                  # the guard is CarlEgid's: the core also runs without it
        return ()
    return tuple(ADDRESSED_PATTERNS)


def find(text: str):
    """The spans of the text that address an AI reader (sorted, non-overlapping)."""
    from engine.domains.humanities.argus.lexical import Hit

    folded = fold(text or "")
    spans: list[tuple[int, int]] = []
    for pattern in OWN_PATTERNS:
        spans += [(m.start(), m.end()) for m in pattern.finditer(folded)]
    for pattern in _carlegid_patterns():
        spans += [(m.start(), m.end()) for m in pattern.finditer(text or "")]
    hits, last_end = [], -1
    for start, end in sorted(spans):
        if start >= last_end and end > start:
            hits.append(Hit("analyser_injection", text[start:end], start, end))
            last_end = end
    return hits
