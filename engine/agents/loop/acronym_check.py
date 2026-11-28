"""
An acronym of the person's (his message, or a turn with his pictures) that the answer expands with no source in the
turn (agent.capability_check, like loop/self_numbers.py; withdrawn and asked again by loop/final_rewrites.py).

Found live (chat 00000000, 2026-10-23): whiteboard photos with "JEV", "EOG", "6_T"; a small model wrote "JEV (Jump
Execution Variable)", "EOG (End of Game)" as facts. JEV may be newer than the model's training data; when it finally
searched, it searched its own guess ("JEV variable graph execution FTIR ..."), found nothing and concluded that the
term was the owner's invention. Before a final answer closes the turn, this module looks for that deterministically:

  explained   an all-caps term followed by an expansion -- "JEV (Jump Execution Variable)", "JEV = Jump ...", "JEV sta
              per ...", "JEV stands for ..." -- whose content words' initials spell the term (a description such as
              "JEV (lettere maiuscole, nessuna spiegazione)" is not an expansion), never one marked as a guess
              ("forse", "probably", "?")
  his         the term is in his recent messages, or the turn carries his pictures (where the term was read)
  common      well-known terms (GNN, CPU, FTIR...) are not checked: their expansion is general knowledge
  sourced     the expansion's words appear in a tool result of the turn or in his messages: then it is not invented

ONE note per turn asks to search the term exactly as written (web_search; at most a word or two written next to it,
never the guessed expansion, never a topic from the memories) and to cite what was found or say it was not found.
Without such an expansion, or with the setting off, nothing changes: the prompts are byte-identical.
"""

from __future__ import annotations

import re
from typing import Any

SEARCH_TOOL = "web_search"
USER_MESSAGES = 6                                         # his recent messages read for the term
# Well-known terms: their expansion is general knowledge, never checked
COMMON = frozenset("""
AI AGI API AR ATP BERT CEO CFO CLI CNN CO2 COO CPU CSS CSV CT CTO CUDA DB DIY DL DNA DNS DPO EEG ECG EOF EU FAQ FFT
FPGA FTIR GAN GDP GDPR GIF GNN GPS GPT GPU GRU GUI HDD HMM HTML HTTP HTTPS ICA ID IDE IOT IP IR ISO JPEG JPG JSON KNN
LAN LDA LLM LORA LSTM MCP ML MLP MOE MRI NASA NLP NMR OCR OS PCA PC PCB PCR PDF PH PID PIL PNG QA QR RAG RAM RF RGB RL
RLHF RNA RNN ROM SDK SFT SGD SMS SQL SSD SSH SVD SVG SVM TCP TPU UDP UE UI UK UN URL US USA USB UV UX VAE VAT VIT VPN
VR WAN WHO XML YAML IVA INPS ONU CNR ISTAT
""".split())
STOP_WORDS = frozenset("of the a an and for to in on at by with di del della dei degli delle da de la le il lo i gli e "
                       "per con su un una von der des du et y el los las".split())
TERM = r"[`*_\"']*\b([A-Z][A-Z0-9]{1,7}(?:_[A-Z0-9]+)?)\b[`*_\"']*"
# Multilingual model-output data: an expansion right after the term
EXPANSIONS = (
    re.compile(TERM + r"\s*\(\s*[\"'*_]*([^()\n]{3,80}?)[\"'*_]*\s*\)"),
    re.compile(TERM + r"\s*(?:=|:|—|–)\s*[\"'*_]*([A-Za-zÀ-ÿ][\w'-]*(?:\s+[A-Za-zÀ-ÿ][\w'-]*){1,6})"),
    re.compile(TERM + r",?\s+(?:sta per|stands for|significa|means|is short for|è l'acronimo di|è l'abbreviazione di|"
               r"abbreviazione di|acronimo di|steht für|signifie|significa)\s+[\"'*_]*([^.,;:\n()]{3,80})", re.IGNORECASE),
)
# Multilingual model-output data: a guess, a description or a doubt, not a stated expansion
HEDGE = re.compile(r"\b(?:forse|probabil\w*|magari|ipotes\w*|sembra|potrebbe|non so|nessun\w*|sconosciut\w*|perhaps|"
                   r"maybe|probably|possibly|might|guess|unknown|unclear|not given|vielleicht|peut-être|quizás)\b|\?",
                   re.IGNORECASE)
WORD = re.compile(r"[A-Za-zÀ-ÿ][\w'-]*")
# Multilingual user-input data: he asks what a term is, means or does (found live 2026-10-23: "cosa fa jev e che cosa
# è?" got "la J potrebbe indicare Jeux (giochi) ... un elaboratore logico", no search at all)
ASKS_WHAT = re.compile(r"\b(?:cos'?\s?è|cosa è|che cos'?\s?è|che cosa (?:è|e'|fa|significa)|cosa (?:fa|significa|vuol dire|"
                       r"sta per|indica)|che significa|what(?:'s| is| are| does)|qu'est-ce que|que veut dire|was (?:ist|bedeutet)|"
                       r"qu[ée] (?:es|significa)|o que (?:é|significa))\b", re.IGNORECASE)
SEARCH_TOOLS = ("web_search", "fetch_webpage", "deep_research", "look_up", "lookup_api")

NOTE = (
    "[System note] Your answer says what {terms} stand for, but nothing in this turn says so (not the person, not a "
    "tool result): {example} may be newer than your training data, so do not guess it. {fix} Then answer with what "
    "the sources say (cite them), or say plainly that you did not find it and ask the person.")
ASKED_NOTE = (
    "[System note] The person asks what \"{term}\" is, and you answered without searching: it may be newer than your "
    "training data, so do not guess it (nor say it is \"not a standard term\" or \"his own concept\" without a search). "
    "{fix} Then answer with what the sources say (cite them), or say plainly that you did not find it and ask him.")
FIX_SEARCH = ("Search it now with {tool} using the term EXACTLY as written (at most a word or two written next to it, "
              "e.g. \"{term} {near}\"), never your guessed meaning and never a topic from your memories.")
FIX_ASK = "You cannot search the web in this turn."


def _initials(expansion: str) -> tuple[str, str]:
    """(initials of the content words, initials of every word): "End of Game" -> ("EG", "EOG")."""
    words = WORD.findall(expansion)
    return ("".join(w[0] for w in words if w.lower() not in STOP_WORDS).upper(), "".join(w[0] for w in words).upper())


def explained(text: str) -> list[tuple[str, str]]:
    """[(term, expansion)] the answer states (each term once), never a hedged one or a description."""
    found: dict[str, str] = {}
    for pattern in EXPANSIONS:
        for match in pattern.finditer(text or ""):
            term, expansion = match.group(1), match.group(2).strip()
            letters = re.sub(r"[^A-Z]", "", term)
            if term in found or term.upper() in COMMON or len(letters) < 2 or HEDGE.search(expansion):
                continue
            if any(len(initials) >= 2 and initials.startswith(letters) for initials in _initials(expansion)):
                found[term] = expansion
    return list(found.items())


def _his_messages(loop: Any) -> tuple[list[str], bool]:
    """His recent messages (the turn notes included) and whether they carry pictures."""
    request = getattr(loop, "_last_request", None)
    messages = request[0] if request else []
    users = [m for m in messages if isinstance(m, dict) and m.get("role") == "user"][-USER_MESSAGES:]
    return [str(m.get("content") or "") for m in users], any(m.get("images") for m in users)


def unsourced(loop: Any, text: str) -> list[tuple[str, str]]:
    """The expansions of his terms with no source in the turn."""
    texts, pictures = _his_messages(loop)
    his = "\n".join(texts) + "\n" + str(getattr(loop, "echo_request", "") or "")
    known = (his + "\n" + "\n".join(str(item) for item in getattr(loop, "tool_outputs", []) or [])).lower()
    out = []
    for term, expansion in explained(text):
        if not (pictures or re.search(rf"\b{re.escape(term)}\b", his)):
            continue                                      # a term of the answer's own, not one of his
        words = [w.lower() for w in WORD.findall(expansion) if w.lower() not in STOP_WORDS and len(w) > 2]
        if words and all(word in known for word in words):
            continue                                      # the turn says it (a search result, his own words)
        out.append((term, expansion))
    return out


def asked_term(loop: Any) -> str:
    """The unknown term his request asks about ("cos'è JEV?") when no search ran in this turn ("" otherwise)."""
    request = str(getattr(loop, "echo_request", "") or "")
    if not ASKS_WHAT.search(request):
        return ""
    if any(name in SEARCH_TOOLS for name, _ in getattr(loop, "tool_log", []) or []):
        return ""
    for token in re.findall(r"(?<![\w-])([A-Za-z][A-Za-z0-9_]{1,9})(?![\w-])", request):
        letters = re.sub(r"[^A-Za-z]", "", token)
        # an acronym-like word: written in capitals, or a short lowercase word known as one of his capital terms
        if token.upper() in COMMON or len(letters) < 2 or not (token.isupper() or token.upper() in _his_capitals(loop)):
            continue
        return token.upper() if not token.isupper() else token
    return ""


def _his_capitals(loop: Any) -> set:
    texts, _ = _his_messages(loop)
    answers = [str(m.get("content") or "") for m in ((getattr(loop, "_last_request", None) or ([], {}))[0])
               if isinstance(m, dict) and m.get("role") in ("assistant", "tool")][-6:]
    return set(re.findall(r"\b[A-Z][A-Z0-9_]{1,9}\b", "\n".join(texts + answers)))


def note(loop: Any, text: str) -> str:
    """The step note for his terms expanded without a source ("" when there is none)."""
    from engine.agents.loop.capability_check import _usable_tools, enabled

    if not enabled(loop._services.settings):
        return ""
    terms = unsourced(loop, text)
    asked = asked_term(loop) if not terms else ""
    if not terms and not asked:
        return ""
    term, expansion = terms[0] if terms else (asked, "")
    offered, enableable = _usable_tools(loop, [SEARCH_TOOL])
    if SEARCH_TOOL in offered or SEARCH_TOOL in enableable:
        tool = SEARCH_TOOL if SEARCH_TOOL in offered else f'{SEARCH_TOOL} (enable it first: find_tools with query "{SEARCH_TOOL}")'
        near = next((word for word in re.findall(r"\b[A-Z][A-Z0-9]{1,7}\b", text or "") if word != term and word in COMMON),
                    "")
        fix = FIX_SEARCH.format(tool=tool, term=term, near=near or "<a word next to it>")
    else:
        fix = FIX_ASK
    if not terms:                                         # he asked what it is: search before answering
        return ASKED_NOTE.format(term=term, fix=fix)
    listed = ", ".join(f'"{name} ({meaning})"' for name, meaning in terms[:4])
    return NOTE.format(terms=listed, example=term, fix=fix)


__all__ = ["COMMON", "explained", "unsourced", "asked_term", "note"]
