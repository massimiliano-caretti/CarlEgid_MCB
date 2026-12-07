"""
The cheap checks on a chat answer that share ONE rewrite (final_rewrites.py): the parts of a multi-part question
(multi_part.py), the owner's sentence given back (owner_echo.py), non-words (non_words.py), deeds in the world told
as CarlEgid's own (own_deeds.py), the person's people with the wrong name (kin_names.py), a table to a question about
CarlEgid (personal_table.py), the person set against someone answered as CarlEgid (person_swap.py), English words
left in an Italian answer (stray_english.py), a rewrite that changes the person's numbers or voice
(rewrite_fidelity.py), the formal Lei to a person always called tu (formal_you.py), its grammatical gender denied
(gender_agreement.gender_denied), Italian slips a dictionary cannot see (grammar_slips.py). First hit wins; a second
answer is saved whatever it holds.
"""

from __future__ import annotations

from typing import Any


def first(loop: Any, text: str) -> tuple[str, str]:
    """(step note, log reason) of the first check hit; ("", "") when none."""
    from engine.agents.loop import (art_kind, deflection, formal_you, grammar_slips, kin_names, multi_part, music_asked, non_words, own_deeds, own_name,
                                    owner_echo, person_swap, personal_table, rewrite_fidelity, stale_topic, stray_english)
    from engine.assistant.style.gender_agreement import denial_note

    for check, reason in ((own_name.note, "Final answer speaks of her own name as someone else, or leaves it out"),
                          (deflection.note, "Final answer asks the question back instead of answering it"),
                          (stale_topic.note, "Final answer replies to the previous message, not to this one"),
                          (rewrite_fidelity.note, "Final answer's rewrite changes the text's numbers or voice"),
                          (art_kind.note, "Final answer tells a picture of her as her drawing"),
                          (multi_part.note, "Final answer leaves out a part of the question"),
                          (denial_note, "Final answer denies her gender"),
                          (owner_echo.note, "Final answer repeats the person's sentence"),
                          (own_deeds.note, "Final answer tells deeds in the world as hers"),
                          (kin_names.note, "Final answer gives a person of theirs the wrong name"),
                          (personal_table.note, "Final answer is a table to a question about her"),
                          (music_asked.note, "Final answer plays none of the music asked to be heard"),
                          (person_swap.note, "Final answer swaps the person compared for her"),
                          (stray_english.note, "Final answer leaves English words in Italian"),
                          (formal_you.note, "Final answer speaks to the person as Lei"),
                          (non_words.note, "Final answer holds non-words"),
                          (grammar_slips.note, "Final answer holds Italian slips the dictionary cannot see")):
        note = check(loop, text)
        if note:
            from engine.assistant.corrections import registry

            loop._gate_check = str(getattr(check, "__module__", "check")).rsplit(".", 1)[-1]   # its cost (turn_cost)
            registry.record(loop._gate_check, "chat", "", text)
            from engine.assistant.style.assistant_identity import speaker_gender
            from engine.assistant.style.self_gender import examples   # the notes' examples in the speaker's gender

            return examples(note, speaker_gender(getattr(loop, "_services", None))), reason
    return "", ""


__all__ = ["first"]
