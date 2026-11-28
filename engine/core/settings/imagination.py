"""
The settings of the self's imagination (engine/assistant/personality/creativity*.py, dream*.py, imagination.py;
TODO_PERSONALITY R3 creativity and R9.6 dreams): both off by default; off = no call, notes and state byte-identical.
"""

from __future__ import annotations

from dataclasses import dataclass


def _shares(section: str, item, names: tuple) -> None:
    for name in names:
        if not 0.0 <= float(getattr(item, name)) <= 1.0:
            raise ValueError(f"personality.{section}.{name} must be between 0 and 1")


def _positive(section: str, item, names: tuple) -> None:
    for name in names:
        if float(getattr(item, name)) < 0:
            raise ValueError(f"personality.{section}.{name} must be >= 0")


@dataclass
class CreativitySettings:
    """
    The self's creativity (R3): Geneplore generate / explore sessions with the small model while the computer is idle
    (an activity KIND of the runner: it needs personality.activity_runner, the same gate and ONE compute cap), novelty
    as semantic distance with the local embedding model, usefulness judged by the small model; ideas go to an IDEAS
    NOTEBOOK (panel) and the best one may come up in a personal chat (never coding). Incubation in REM sleep needs
    personality.sleep_architecture.enabled.
    """
    enabled: bool = False                    # opt-in: creative sessions in its free time, an ideas notebook
    model: str = ""                          # the model it thinks with; "" = the fast model (router.fast_model)
    max_compute_share: float = 0.05          # its own share of each hour (inside activities_compute_share)
    min_idle_s: float = 600                  # it starts only after the computer was idle this long (no turn, no job)
    want_min: float = 0.3                    # the creative want (openness, positive mood, an open problem) to start
    rest_hours: float = 2                    # after a session the want comes back with this time constant
    ideas: int = 3                           # ideas generated per session (divergent phase, Guilford's fluency)
    embeddings: bool = True                  # novelty with the local embedding model (memory.embedding_model) when it
                                             # fits beside the loaded model; false or no room = word-overlap distance
    novelty_min: float = 0.3                 # an idea is verified only with this semantic distance from its sources...
    useful_min: int = 3                      # ...and this usefulness (1-5) judged by the small model
    notebook_max: int = 20                   # ideas kept in the notebook (the weakest and oldest go first)
    idea_days: float = 30                    # an idea is kept this long
    incubation: bool = True                  # in REM sleep 2-3 memories / readings tied to an open problem are recombined
    tell_owner: bool = True                  # its best idea may come up in a personal conversation (never in coding)
    outlier: bool = False                    # R20.1: the creative engine may use OUTLIER_MCB (the owner's library, PD44;
                                             # creativity_outlier.py); not installed = unavailable, never a crash.
                                             # R20.2: every idea vetted (judge, offline novelty audit, claim ladder),
                                             # only survivors reach the notebook (creativity_vetting.py)
    agent: bool = False                      # R20.14 / I212: the "creative" domain agent, the engine's level 3 on
                                             # demand (engine/domains/arts/creative); off = not even imported
    profiles: bool = False                   # R20.3 / R20.4 in its own sessions: GENERATE with the divergent profile
                                             # (temperature 1.1, min-p 0.07, a seed per session) as a verbalized
                                             # distribution with the obvious idea excluded, EXPLORE convergent; same
                                             # token room (creativity_profiles.py, creativity_words.VERBALIZED)
    shared_memory: bool = False              # R20.8 / R20.9: ONE persistent memory of failures (ideas a rule
                                             # discarded, never proposed again) and ONE learnt taste (needs outlier),
                                             # shared by its sessions and the creative agent (creativity_shared.py)
    agent_notebook: bool = False             # the creative agent writes its best survivor into its ideas notebook
                                             # (origin "agent", never verified, never told as its own free-time idea)

    def __post_init__(self) -> None:
        _shares("creativity", self, ("max_compute_share", "want_min", "novelty_min"))
        _positive("creativity", self, ("min_idle_s", "idea_days"))
        if float(self.rest_hours) <= 0:
            raise ValueError("personality.creativity.rest_hours must be > 0")
        if not 1 <= int(self.ideas) <= 6:
            raise ValueError("personality.creativity.ideas must be between 1 and 6")
        if not 1 <= int(self.useful_min) <= 5:
            raise ValueError("personality.creativity.useful_min must be between 1 and 5")
        if int(self.notebook_max) < 1:
            raise ValueError("personality.creativity.notebook_max must be >= 1")


@dataclass
class DreamsSettings:
    """
    The self's dreams (R9.6; the owner lifted PD25 for dreams): with the small model, only while the computer is idle
    AND the self is asleep, in REM (needs personality.sleep_architecture.enabled and personality.activity_runner),
    inside the ONE compute cap, on the night's replayed episodes and readings. Dreams are labelled, never facts; a
    violent or existential dream (being switched off) is kept as a nightmare (the owner, 2026-11-16 / 17), never
    dropped; no dream is ever discarded (2026-11-21). A dream may be told in a personal chat only.
    """
    enabled: bool = False                    # opt-in: it dreams in REM sleep
    model: str = ""                          # the model it dreams with; "" = the fast model (router.fast_model)
    max_compute_share: float = 0.05          # its own share of each hour (inside activities_compute_share)
    min_idle_s: float = 300                  # the computer idle this long (no turn, no job) before a dream starts
    max_per_night: int = 5                   # dreams per night at most (one per REM bout; the owner, 2026-11-17:
                                             # a full night of 4-6 cycles gives 4-5 dreams, a short one fewer)
    rehearsal: bool = True                   # a dream may rehearse a REAL worry (a fever, the disk...), asked to end in
                                             # coping; one that does not is kept as an unresolved nightmare
    dream_days: float = 3                    # a dream is kept (labelled) this long
    tell_owner: bool = True                  # it may tell a dream in a personal conversation (never in coding)
    reflect: bool = False                    # awake and idle, one small-model call looks back at a dream through a
                                             # fixed lens (+ a related ZIM article): an association, never a fact
    through_heat: bool = True                # a dream is part of sleep, not free-time work: a body at discomfort,
                                             # worry or fear (the heat of night jobs) and its forecasts (defence
                                             # modes, allostasis) never hold it; an emergency still does (20/11: half
                                             # the REM bouts lost to the heat). False = held as her other activities

    def __post_init__(self) -> None:
        _shares("dreams", self, ("max_compute_share",))
        _positive("dreams", self, ("min_idle_s", "dream_days"))
        if not 1 <= int(self.max_per_night) <= 10:
            raise ValueError("personality.dreams.max_per_night must be between 1 and 10")


SECTIONS = {"creativity": CreativitySettings, "dreams": DreamsSettings}


def section(name: str, value):
    """A YAML sub-section (a dict) as its settings object; unknown keys raise."""
    kind = SECTIONS[name]
    if value is None:
        return kind()
    if isinstance(value, dict):
        unknown = sorted(set(value) - set(kind.__dataclass_fields__))
        if unknown:
            raise ValueError(f"Unknown settings in personality.{name}: {', '.join(map(str, unknown))}")
        return kind(**value)
    return value


__all__ = ["CreativitySettings", "DreamsSettings", "SECTIONS", "section"]
