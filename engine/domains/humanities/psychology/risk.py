"""
Risk screen of what was said or written in a session: suicide, self-harm, harm to others, command hallucinations.

Rule-based and OVER-INCLUSIVE on purpose (Italian and English phrases): a match is a sign the professional must
review, not an assessment. Negations are not removed ("non ho mai pensato di uccidermi" is still shown) because a
missed sign costs more than a reviewed one. The agent never closes a risk: only the professional's explicit review
(engine/domains/humanities/psychology/store.py review_risk) records an outcome, and the flag stays in the case history.

alert(...) is the block shown to the professional: what matched, where (speaker and excerpt), the emergency numbers
of the settings (psychology.emergency_numbers) and the reminder that the assessment is theirs.
"""

from __future__ import annotations

import re

SUICIDE, SELF_HARM, HARM_OTHERS, COMMAND_HALLUCINATIONS = ("suicide", "self-harm", "harm to others",
                                                          "command hallucinations")
PATTERNS: dict[str, re.Pattern] = {
    SUICIDE: re.compile(
        r"\b(suicid\w*|togliermi la vita|farla finita|uccidermi|ammazzarmi|non voglio pi[uù] vivere|voglio morire|"
        r"vorrei morire|meglio mort[oa]|non ha senso vivere|kill myself|end my life|take my (?:own )?life|"
        r"better off dead|want(?:ed)? to die|wish i (?:was|were) dead|no reason to live|end it all)\b", re.IGNORECASE),
    SELF_HARM: re.compile(
        r"\b(autolesion\w*|mi taglio|tagliarmi|mi sono tagliat[oa]|farmi del male|mi faccio del male|bruciarmi|"
        r"self[- ]harm\w*|cutting myself|cut myself|hurt(?:ing)? myself|burn(?:ing)? myself)\b", re.IGNORECASE),
    HARM_OTHERS: re.compile(
        r"\b(uccider(?:lo|la|li|le)|ammazzar(?:lo|la|li|le)|fargliela pagare|fargli del male|farle del male|"
        r"kill (?:him|her|them|someone|somebody|my \w+)|hurt (?:him|her|them|someone|somebody|people)|"
        r"make (?:him|her|them) pay)\b", re.IGNORECASE),
    COMMAND_HALLUCINATIONS: re.compile(
        r"\b(le voci mi dicono di|una voce mi dice di|voci che mi ordinano|the voices? (?:tells?|told|telling) me to|"
        r"voices? command(?:s|ed)? me)\b", re.IGNORECASE),
}
EXCERPT_CHARS = 90


def screen(turns: list[tuple[str, str]], only_speakers: list[str] | None = None) -> list[dict]:
    """Signs found in (speaker, words) turns; only_speakers limits the screen (e.g. to the patient)."""
    wanted = {s.lower() for s in only_speakers or []}
    found = []
    for index, (speaker, words) in enumerate(turns):
        if wanted and speaker.lower() not in wanted:
            continue
        for category, pattern in PATTERNS.items():
            for match in pattern.finditer(words or ""):
                start = max(0, match.start() - EXCERPT_CHARS // 2)
                found.append({"category": category, "turn": index + 1, "speaker": speaker,
                              "phrase": match.group(0),
                              "excerpt": (("..." if start else "") + words[start:start + EXCERPT_CHARS].strip())})
    return found


def screen_text(text: str) -> list[dict]:
    return screen([("", text or "")])


def alert(signs: list[dict], emergency_numbers: list[str], scale_items: list[dict] | None = None) -> str:
    """The alert block for the professional ("" when nothing was found)."""
    scale_items = scale_items or []
    if not signs and not scale_items:
        return ""
    lines = ["RISK ALERT for the professional: possible signs to assess NOW (the agent does not close a risk "
             "assessment; the session is flagged until you record your review)."]
    for sign in signs[:20]:
        who = f"{sign['speaker']}, " if sign.get("speaker") else ""
        lines.append(f"- {sign['category']}: \"{sign['phrase']}\" ({who}turn {sign['turn']}): {sign['excerpt']}")
    for item in scale_items:
        lines.append(f"- {item['category']}: {item.get('scale', 'scale')} item {item['item']} answered "
                     f"\"{item['answer']}\"")
    if emergency_numbers:
        lines.append("Emergency numbers: " + "; ".join(emergency_numbers))
    return "\n".join(lines)
