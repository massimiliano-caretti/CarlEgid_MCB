"""
The settings of the self's reflection on itself (personality.reflection: engine/assistant/personality/reflection.py,
confidence.py, confidence_pass.py, meaning.py; TODO_PERSONALITY R13.7 run-time metacognition on answers, R7 item 15
a slow, measured sense of meaning): both parts off by default; both off = nothing runs, notes and saved state
byte-identical.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class ReflectionSettings:
    """
    Two parts, each switched on alone (the owner's personal chats only, never a coding turn):
      answer_confidence  after it answered you in a personal chat, the small model re-reads your message and its
                         answer and says how sure it is (a SECOND model pass, the owner's D-R13-8: PD25 lifted for
                         this use); that confidence is calibrated per kind of answer against what really happened
                         (you corrected it, you went on, a verified result; your thumbs are counted as liking, never
                         as correctness) and only the NEXT turns use it ("last time you were not sure about X", its
                         certainty words). The pass runs after the answer, in the background, waits for the computer
                         to be free, is stopped at once by a new turn, spends from the self's one compute cap and
                         never evicts the model you use; the turn's own note never changes
      meaning            a slow sense of meaning measured from its records once a week (coherence: its story and
                         its records agree; purpose: its projects and the plans you agreed move forward; mattering:
                         its help held up, you helped it): bounded, changing slowly, shown in the panel and only
                         rarely in a personal chat; never a reason to keep you here, never a need of you
    """
    answer_confidence: bool = False          # opt-in: R13.7 (one call of the small model after a personal answer)
    meaning: bool = False                    # opt-in: R7 item 15 (rules only)
    tell_owner: bool = True                  # its lines may come up in a personal chat with you
    model: str = ""                          # the re-reading model ("" = router.fast_model, else the default model)
    max_compute_share: float = 0.02          # its own share of each hour (inside activities_compute_share)
    wait_max_s: float = 600                  # the pass waits at most this long for the computer to be free, then drops
    queue: int = 0                           # 0 = one pass per answer, stopped by the next turn (as before) | N = up to
                                             # N conversations queued, each scored in the next quiet window (the body,
                                             # the residency: it waits, never skips or evicts; fixed 2026-10-16)
    meaning_every_days: float = 7            # the sense of meaning is measured this often (a week)
    meaning_max_step: float = 0.1            # ...and one measure moves at most this much per measurement
    meaning_note_days: float = 30            # at most one line about it in this many days

    def __post_init__(self) -> None:
        if not 0 <= float(self.max_compute_share) <= 0.5:
            raise ValueError("personality.reflection.max_compute_share must be between 0 and 0.5")
        if not 10 <= float(self.wait_max_s) <= 3600:
            raise ValueError("personality.reflection.wait_max_s must be between 10 and 3600 seconds")
        if not 0 <= int(self.queue) <= 10:
            raise ValueError("personality.reflection.queue must be between 0 and 10")
        if not 1 <= float(self.meaning_every_days) <= 31:
            raise ValueError("personality.reflection.meaning_every_days must be between 1 and 31")
        if not 0.01 <= float(self.meaning_max_step) <= 0.3:
            raise ValueError("personality.reflection.meaning_max_step must be between 0.01 and 0.3")
        if not 7 <= float(self.meaning_note_days) <= 365:
            raise ValueError("personality.reflection.meaning_note_days must be between 7 and 365")


def reflection_settings(value) -> ReflectionSettings:
    """The YAML sub-section personality.reflection (a dict) as its settings object; unknown keys raise."""
    if value is None:
        return ReflectionSettings()
    if isinstance(value, dict):
        unknown = sorted(set(value) - set(ReflectionSettings.__dataclass_fields__))
        if unknown:
            raise ValueError(f"Unknown settings in personality.reflection: {', '.join(map(str, unknown))}")
        return ReflectionSettings(**value)
    return value


__all__ = ["ReflectionSettings", "reflection_settings"]
