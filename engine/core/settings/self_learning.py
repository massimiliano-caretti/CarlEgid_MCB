"""
The options of the learning faculty (personality.learning_options; engine/assistant/personality/learning/, LRN-1).
They matter only while personality.learning is on (the faculty's one switch, off until its A/B), the skill_* ones
only while personality.learning_skills is (LRN-3); with them off nothing of the faculty runs, whatever is written here. Moved out of everyday.py (its size); re-exported there.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class LearningOptions:
    """
      self tests   spaced retrieval practice in her free time (learning/practice.py: an activity of the runner, so it
                   needs personality.activity_runner): a few items whose review is due, quizzed with the answer hidden
                   by her own model, never during a turn, at night rest or asleep
      curator      consolidation in idle time or sleep by the larger local model when the residency allows it
                   (learning/idle_work.py), else by rules only; its edits are checked, never trusted
      skills       a motor skill taught in words, practised in her free time on the simulator (learning/motor/idle.py:
                   an activity of the runner): one batch at a time (at most one call of her model and one trial),
                   never during a turn, at night rest or asleep, until a version works or skill_max_batches are spent
    """
    self_tests_per_day: int = 3              # self-test sessions a local day at most (0 = none)
    self_test_items: int = 3                 # items quizzed in one session (1..5)
    self_test_tokens: int = 1200             # one session's tokens at most (prompts and answers, estimated)
    self_test_min_idle_s: float = 600.0      # the computer idle this long before a session starts
    self_test_share: float = 0.03            # its own share of each hour's model time (inside the one cap)
    model_curator: bool = True               # the larger local model curates when resident or allowed; false = rules
    curator_model: str = ""                  # "" = the default chat model (ollama.default_model), local models only
    curator_items: int = 30                  # items and lessons shown to the curator at most
    skill_batches_per_day: int = 8           # practice batches a local day at most (0 = none)
    skill_max_batches: int = 7               # batches of one skill episode before she stops and tells how far she got
    skill_tokens: int = 900                  # one batch's answer of her model at most (the controller or its edits)
    skill_episodes: int = 2                  # simulator starts of one trial (1..5)
    skill_min_idle_s: float = 600.0          # the computer idle this long before a batch starts
    skill_share: float = 0.03                # its own share of each hour's model time (inside the one cap)

    def __post_init__(self) -> None:
        if int(self.self_tests_per_day) < 0:
            raise ValueError("personality.learning_options.self_tests_per_day must be >= 0")
        if not 1 <= int(self.self_test_items) <= 5:
            raise ValueError("personality.learning_options.self_test_items must be between 1 and 5")
        if int(self.self_test_tokens) < 200:
            raise ValueError("personality.learning_options.self_test_tokens must be >= 200")
        if not 0.0 < float(self.self_test_share) <= 1.0:
            raise ValueError("personality.learning_options.self_test_share must be in (0, 1]")
        if not 5 <= int(self.curator_items) <= 80:
            raise ValueError("personality.learning_options.curator_items must be between 5 and 80")
        if int(self.skill_batches_per_day) < 0 or not 1 <= int(self.skill_max_batches) <= 20:
            raise ValueError("personality.learning_options: skill_batches_per_day >= 0, skill_max_batches 1..20")
        if int(self.skill_tokens) < 200 or not 1 <= int(self.skill_episodes) <= 5:
            raise ValueError("personality.learning_options: skill_tokens >= 200, skill_episodes 1..5")
        if not 0.0 < float(self.skill_share) <= 1.0:
            raise ValueError("personality.learning_options.skill_share must be in (0, 1]")


def learning_options(value) -> LearningOptions:
    """personality.learning_options as its object: a dict (unknown keys raise), None or the object itself."""
    if value is None:
        return LearningOptions()
    if isinstance(value, dict):
        unknown = sorted(set(value) - set(LearningOptions.__dataclass_fields__))
        if unknown:
            raise ValueError(f"Unknown settings in personality.learning_options: {', '.join(map(str, unknown))}")
        return LearningOptions(**value)
    return value


__all__ = ["LearningOptions", "learning_options"]
