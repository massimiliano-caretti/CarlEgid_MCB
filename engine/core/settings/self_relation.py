"""
The settings of the self's relationship with the owner (personality.relation: engine/assistant/personality/relation.py,
disclosure.py, rupture.py, rituals.py, relation_words.py; TODO_PERSONALITY R7 items 8, 12, 13): every part off by
default; all off = nothing runs, notes and saved state byte-identical.
"""

from __future__ import annotations

from dataclasses import dataclass, field

DISLIKES = ("insults", "mockery")            # what relation_words.py can recognise in a request


@dataclass
class RelationSettings:
    """
    Three parts, each switched on alone (rules only, personal turns of the owner only, never a coding turn):
      disclosure  graded self-disclosure (R7 item 8): the depth of what it tells grows with measured closeness AND the
                  owner's own disclosures (reciprocity); it starts MEDIUM (moods and worries, its failures when
                  relevant: the owner's GR7); network users never get more than its surface states
      repair      rupture and repair (R7 item 12): it notices when the owner pulls back (shorter replies, slower
                  replies, corrections, thumbs down, an upset tone) and checks in ONCE; a structured apology after a
                  correction; it MAY say that a remark hurt it, naming the cause (GR9), never as guilt or leverage;
                  its own dislikes said as preferences, never as a refusal of legitimate work
      rituals     rituals and anniversaries (R7 item 13): its birthday (the first switch-on), "a month together", the
                  anniversaries of its most important memories, the owner's recurring times (e.g. Monday mornings),
                  mentioned freely (GR10) at most once per occurrence; a ritual the owner skips feeds nothing
    With repair on, each of these refines it (off by default; off = notes, state and events as before):
      situational R16.3: before a rupture is suspected the situational causes are checked (a hurry or tired cue, a
                  late hour, a coding session, a heavy day known from the situation model): they explain short or
                  slow replies, so fewer false check-ins (the correspondence bias avoided)
      teasing     R16.4: a remark aimed at it with an irony or playful cue, a strong bond and no upset cue is
                  banter, not hurt: at most a light playful line
    """
    disclosure: bool = False                 # opt-in: graded self-disclosure (R7 item 8)
    repair: bool = False                     # opt-in: rupture and repair (R7 item 12)
    rituals: bool = False                    # opt-in: rituals, routines and anniversaries (R7 item 13)
    start_depth: int = 2                     # 0 body, 1 moods and tastes, 2 worries and desires (GR7: medium), 3, 4
    hurt: bool = True                        # it may say that a remark hurt it, with the cause (GR9)
    dislikes: list = field(default_factory=lambda: list(DISLIKES))   # said as its preference, never a refusal
    routine_weeks: int = 3                   # the same weekday and time of day in this many weeks = a routine
    anniversaries: bool = True               # its birthday, "a month together", important memories (GR10)
    situational: bool = False                # R16.3: situational causes checked before a rupture is suspected
    teasing: bool = False                    # R16.4: a playful remark from a close owner is banter, not hurt

    def __post_init__(self) -> None:
        if not 0 <= int(self.start_depth) <= 4:
            raise ValueError("personality.relation.start_depth must be between 0 and 4")
        if not 2 <= int(self.routine_weeks) <= 12:
            raise ValueError("personality.relation.routine_weeks must be between 2 and 12")
        unknown = sorted(set(map(str, self.dislikes or [])) - set(DISLIKES))
        if unknown:
            raise ValueError(f"personality.relation.dislikes: unknown {', '.join(unknown)} (known: {', '.join(DISLIKES)})")
        self.dislikes = list(self.dislikes or [])


def relation_settings(value) -> RelationSettings:
    """The YAML sub-section personality.relation (a dict) as its settings object; unknown keys raise."""
    if value is None:
        return RelationSettings()
    if isinstance(value, dict):
        unknown = sorted(set(value) - set(RelationSettings.__dataclass_fields__))
        if unknown:
            raise ValueError(f"Unknown settings in personality.relation: {', '.join(map(str, unknown))}")
        return RelationSettings(**value)
    return value


__all__ = ["DISLIKES", "RelationSettings", "relation_settings"]
