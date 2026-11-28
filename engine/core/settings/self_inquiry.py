"""
The settings of the self's questions (personality.inquiry: engine/assistant/personality/inquiry.py, R10.5, and
person_questions.py, R15.13; TODO_PERSONALITY sections 7 and 11): every part off by default; all off = nothing runs,
notes and saved state byte-identical. Moved out of everyday.py (its size); re-exported there.

`personality.inquiry: true` (the bare switch of R10.5, before R15.13 existed) is still read as `enabled: true`: the
object is truthy exactly when R10.5 is on (inquiry.on reads it so), and an old local settings file loads unchanged.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class InquirySettings:
    """
    Two parts, each switched on alone (rules only, no model call):
      enabled  R10.5: when it holds competing hypotheses it chooses the reading, the one light question to the owner or
               the reversible postponement that best separates them (needs personality.activity_runner)
      person   R15.13: the same information-gain choice applied to what it knows of the PERSON: something they
               mention that may matter to them and of which it knows little (a person close to them, an event of
               their life), ONE optional specific question in their personal chat, spaced in time, deeper only as
               they disclose and as it discloses (social penetration); never on an upset cue, never two personal
               questions in a turn, never a ritual closing question, never insisted on
    """
    enabled: bool = False                    # R10.5 (inquiry.py): what best separates its hypotheses; needs the runner
    person: bool = False                     # R15.13 (person_questions.py): questions about the person, spaced

    def __bool__(self) -> bool:
        return bool(self.enabled)


def inquiry_settings(value) -> InquirySettings:
    """personality.inquiry as its settings object: a bool (R10.5's old switch), a dict (unknown keys raise) or None."""
    if value is None or isinstance(value, bool):
        return InquirySettings(enabled=bool(value))
    if isinstance(value, dict):
        unknown = sorted(set(value) - set(InquirySettings.__dataclass_fields__))
        if unknown:
            raise ValueError(f"Unknown settings in personality.inquiry: {', '.join(map(str, unknown))}")
        return InquirySettings(**value)
    return value


__all__ = ["InquirySettings", "inquiry_settings"]
