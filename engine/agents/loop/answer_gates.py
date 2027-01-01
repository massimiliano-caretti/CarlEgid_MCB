"""
The cheap checks on a chat answer that share ONE rewrite (final_rewrites.py): CarlEgid's own name (own_name.py), a
question asked back (deflection.py), an answer to the message before (stale_topic.py), a rewrite that changes the
user's numbers or voice (rewrite_fidelity.py), a generated picture told as a drawing (art_kind.py), the parts of a
multi-part question (multi_part.py), music asked and not played (music_asked.py), English words left in an Italian
answer (stray_english.py), the formal Lei to a user always called tu (formal_you.py), non-words (non_words.py),
Italian slips a dictionary cannot see (grammar_slips.py). First hit wins; a second answer is saved whatever it holds.
"""

from __future__ import annotations

from typing import Any


def first(loop: Any, text: str) -> tuple[str, str]:
    """(step note, log reason) of the first check hit; ("", "") when none."""
    from engine.agents.loop import (art_kind, deflection, formal_you, grammar_slips, multi_part, music_asked, non_words,
                                    own_name, rewrite_fidelity, stale_topic, stray_english)

    for check, reason in ((own_name.note, "Final answer speaks of CarlEgid's own name as someone else, or leaves it out"),
                          (deflection.note, "Final answer asks the question back instead of answering it"),
                          (stale_topic.note, "Final answer replies to the previous message, not to this one"),
                          (rewrite_fidelity.note, "Final answer's rewrite changes the text's numbers or voice"),
                          (art_kind.note, "Final answer tells a generated picture as a drawing of its own"),
                          (multi_part.note, "Final answer leaves out a part of the question"),
                          (music_asked.note, "Final answer plays none of the music asked to be heard"),
                          (stray_english.note, "Final answer leaves English words in Italian"),
                          (formal_you.note, "Final answer speaks to the person as Lei"),
                          (non_words.note, "Final answer holds non-words"),
                          (grammar_slips.note, "Final answer holds Italian slips the dictionary cannot see")):
        note = check(loop, text)
        if note:
            from engine.assistant.corrections import registry

            loop._gate_check = str(getattr(check, "__module__", "check")).rsplit(".", 1)[-1]   # its cost (turn_cost)
            registry.record(loop._gate_check, "chat", "", text)
            return note, reason
    return "", ""


__all__ = ["first"]
