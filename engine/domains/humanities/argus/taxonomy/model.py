"""
The shape of one entry of Argus's catalogue (docs/ARGUS.md section 2): a technique, fallacy, bias, framing device,
narrative role or indoctrination marker, written in Argus's own words.
"""

from __future__ import annotations

from dataclasses import dataclass, field

# Families (the report's `category`), in the order the report lists them
FAMILIES: dict[str, tuple[str, str]] = {
    "propaganda": ("Propaganda technique", "Tecnica di propaganda"),
    "discourse": ("Discourse strategy (CDA)", "Strategia discorsiva (CDA)"),
    "framing": ("Framing device", "Dispositivo di framing"),
    "language": ("Loaded or slanted language", "Linguaggio carico o sbilanciato"),
    "fallacy": ("Logical fallacy", "Fallacia logica"),
    "scheme": ("Argumentation scheme (Walton)", "Schema argomentativo (Walton)"),
    "bias": ("Cognitive bias exploited", "Bias cognitivo sfruttato"),
    "narrative": ("Narrative device", "Dispositivo narrativo"),
    "indoctrination": ("Indoctrination marker", "Marcatore di indottrinamento"),
    "epistemic": ("Source and evidence problem", "Problema di fonti e prove"),
    "security": ("Instruction aimed at the analyser", "Istruzione rivolta all'analizzatore"),
}


@dataclass(frozen=True)
class Technique:
    id: str                         # snake_case, stable (the eval corpus and saved analyses use it)
    family: str                     # a key of FAMILIES
    en: str                         # English label
    it: str                         # Italian label
    definition: str                 # one line, Argus's own words
    benign: str = ""                # when the same surface is legitimate (the sceptic pass reads it)
    severity: int = 2               # 1 mild, 2 clear, 3 grave (scoring.py)
    subtlety: float = 0.5           # 0 overt (shouting) .. 1 hidden (presupposition, paltering)
    refs: str = ""                  # the sources the entry rests on
    semeval: str = ""               # SemEval-2023 Task 3 family when the technique is aligned with one
    questions: tuple[str, ...] = field(default_factory=tuple)   # critical questions (Walton schemes)

    def label(self, language: str) -> str:
        return self.it if language == "it" else self.en


def entry(id: str, family: str, en: str, it: str, definition: str, benign: str = "", severity: int = 2,
          subtlety: float = 0.5, refs: str = "", semeval: str = "", questions: tuple[str, ...] = ()) -> Technique:
    """One catalogue entry (a short constructor so the data files read as tables)."""
    return Technique(id, family, en, it, definition, benign, severity, subtlety, refs, semeval, tuple(questions))
