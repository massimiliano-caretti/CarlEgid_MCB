"""
The safety signals and their sources (HS4). A Signal is one observation of one source: a kind, a score, labels; no
frame, no sound, no identity. SOURCES says, per source, the setting that switches it, whether it is built, and
what it means alone: "suspicion" (one signal is never an alarm) or "alarm" (it alarms by itself: a long lie, the
distress phrase). CORROBORATING says which two sources together make an alarm.

Built: "sound" (HS1), "pose" (HS2, a fall from the skeleton), "long_lie" (HS3, the time on the floor, its alarm
level rising), "voice_check" (HS5, no answer or a call for help after a fall), "distress_phrase" /
"distress_gesture" (HS6), "intrusion" (HS7), "interaction" (HS8), "vision_check" (HS9). The gesture and the
interaction read the same skeleton streams as the falls (pose_watch.py -> skeletons.py).
"""

from __future__ import annotations

from dataclasses import dataclass, field

SUSPICION, ALARM = "suspicion", "alarm"


@dataclass(frozen=True)
class Source:
    name: str
    setting: str                     # the home_safety.<setting> switch ("" = no switch yet)
    alone: str                       # SUSPICION | ALARM: what one signal of it means
    built: bool                      # False = declared for a later item, never observed today
    item: str                        # the TODO item that builds it


# ---------------------------------------------------------------------------
# The sources (keep the built ones first)
# ---------------------------------------------------------------------------

SOURCES: dict[str, Source] = {
    "sound": Source("sound", "sense_sounds", SUSPICION, True, "HS1"),
    "pose": Source("pose", "sense_pose", SUSPICION, True, "HS2"),
    "long_lie": Source("long_lie", "sense_long_lie", ALARM, True, "HS3"),
    "voice_check": Source("voice_check", "voice_check", ALARM, True, "HS5"),
    "distress_phrase": Source("distress_phrase", "sense_phrase", ALARM, True, "HS6"),
    "distress_gesture": Source("distress_gesture", "sense_gesture", ALARM, True, "HS6"),
    "intrusion": Source("intrusion", "sense_intrusion", ALARM, True, "HS7"),
    "interaction": Source("interaction", "sense_interaction", SUSPICION, True, "HS8"),
    "vision_check": Source("vision_check", "second_look", SUSPICION, True, "HS9"),
}

# The aggression path (HS6, HS8): an alarm from these sources is SILENT -- she never speaks aloud (no voice check, no
# question in the room), only the silent alert to the trusted contacts
SILENT_SOURCES = frozenset({"distress_phrase", "distress_gesture", "interaction"})

# The sounds an interaction may confirm (HS8 confirms HS1's aggression suspicion only, never a glass or a gunshot)
AGGRESSION_SOUNDS = frozenset({"incident.scream", "incident.shout", "incident.slap", "incident.crying",
                               "incident.groan", "incident.thud", "incident.crash"})

# Two signals of these sources within home_safety.corroboration_s make an alarm (HS4; HS8 confirms HS1 only)
CORROBORATING: tuple[frozenset[str], ...] = (
    frozenset({"sound", "pose"}),
    frozenset({"sound", "interaction"}),
    frozenset({"pose", "vision_check"}),
)


def pair_allowed(first: tuple[str, str], second: tuple[str, str]) -> bool:
    """Two (source, kind) signals corroborate each other: a CORROBORATING pair, and an interaction only with an
    aggression sound (AGGRESSION_SOUNDS)."""
    if first[0] == second[0] or frozenset({first[0], second[0]}) not in CORROBORATING:
        return False
    kinds = dict((first, second))
    return "interaction" not in kinds or kinds.get("sound", "") in AGGRESSION_SOUNDS


@dataclass(frozen=True)
class Signal:
    source: str                      # a key of SOURCES
    kind: str                        # e.g. "incident.thud"
    score: float                     # the score after any weighting, 0..1
    at: float                        # epoch s
    raw_score: float | None = None   # before the weighting (None = not weighed)
    labels: dict = field(default_factory=dict)    # extra labels only (the best label, "media": true...)

    def row(self) -> dict:
        """The signal as JSON labels and numbers."""
        found = {"source": self.source, "kind": self.kind, "score": round(float(self.score), 3), "at": self.at}
        if self.raw_score is not None:
            found["raw_score"] = round(float(self.raw_score), 3)
        return {**found, **self.labels}


def switched_on(settings: object, source: str) -> bool:
    """A built source whose home_safety.<setting> is true (home_safety.enabled checked by the caller)."""
    spec = SOURCES.get(source)
    return bool(spec and spec.built and spec.setting and getattr(settings, spec.setting, False) is True)


__all__ = ["AGGRESSION_SOUNDS", "ALARM", "CORROBORATING", "SILENT_SOURCES", "SOURCES", "SUSPICION", "Signal", "Source",
           "pair_allowed", "switched_on"]
