"""
The settings of the self's bounded workspace cycles between turns (personality.cycles: engine/assistant/personality/
cycles.py, wandering.py, attention_schema.py; TODO_PERSONALITY R13.3 = R8.13, R7 item 14, R13.4, the owner's D-R13-4
and D-R13-5): an opt-in EXPERIMENT, off by default; off = notes and state byte-identical. Rules only (no model call).
Kept only if the R6 gate A/B shows a gain (continuity / coherence: eval/personality/plans/cycles_ab.yaml), otherwise
switched off. The learned habituation of the note (D-R13-5) is its own setting, personality.habituation.
"""

from __future__ import annotations

from dataclasses import dataclass

MAX_PER_HEARTBEAT = 1                        # the owner's D-R13-4: one cycle per heartbeat...
MAX_PER_HOUR = 12                            # ...and at most twelve per hour


@dataclass
class CyclesSettings:
    """
    Between turns, awake and idle, a few contents of its inner life compete (the workspace's selection, with the
    attention biases of R13.1 when on) and the winners DRIVE its own processing: a memory recalled (and so
    strengthened), a project re-weighted, the next free-time activity proposed. At most one cycle per heartbeat and
    twelve per hour; it stops when nothing new wins, on a turn, on the body, in sleep; every cycle is recorded. With
    mind_wandering, some idle cycles follow chains of associated memories (labelled in the panel, never a dream as a
    lived event, no rumination). In your personal chats it may say what its thoughts kept coming back to (only what
    the cycles recorded). With attention_schema, a simple model of its own attention predicts what will win, is
    compared with what did, breaks a fixation and lets it say honestly where its attention went. Never in a coding
    turn.
    """
    enabled: bool = False                    # opt-in: the cycles (the experiment of D-R13-4)
    per_heartbeat: int = MAX_PER_HEARTBEAT   # cycles per heartbeat (exactly 1: the owner's cap)
    per_hour: int = MAX_PER_HOUR             # cycles per hour at most (1-12: the owner's cap is 12)
    slots: int = 3                           # winners of one cycle (1-4: Cowan's limit)
    mind_wandering: bool = False             # R7 item 14: idle cycles may follow chains of associated memories
    max_chain: int = 3                       # memories of one chain at most (1-4)
    tell_recurring: bool = True              # D-R13-5: "your thoughts kept coming back to ..." in personal chats
    attention_schema: bool = False           # R13.4: a model of its own attention (prediction, fixation, self-report)

    def __post_init__(self) -> None:
        if int(self.per_heartbeat) != MAX_PER_HEARTBEAT:
            raise ValueError("personality.cycles.per_heartbeat must be 1 (the owner's cap)")
        if not 1 <= int(self.per_hour) <= MAX_PER_HOUR:
            raise ValueError(f"personality.cycles.per_hour must be between 1 and {MAX_PER_HOUR}")
        if not 1 <= int(self.slots) <= 4:
            raise ValueError("personality.cycles.slots must be between 1 and 4")
        if not 1 <= int(self.max_chain) <= 4:
            raise ValueError("personality.cycles.max_chain must be between 1 and 4")


def cycles_settings(value) -> CyclesSettings:
    """The YAML sub-section personality.cycles (a dict) as its settings object; unknown keys raise."""
    if value is None:
        return CyclesSettings()
    if isinstance(value, dict):
        unknown = sorted(set(value) - set(CyclesSettings.__dataclass_fields__))
        if unknown:
            raise ValueError(f"Unknown settings in personality.cycles: {', '.join(map(str, unknown))}")
        return CyclesSettings(**value)
    return value


__all__ = ["CyclesSettings", "cycles_settings", "MAX_PER_HEARTBEAT", "MAX_PER_HOUR"]
