"""
The settings of the self's understanding of other minds (personality.others: engine/assistant/personality/others.py,
theory_of_mind.py, joint_action.py, others_words.py; TODO_PERSONALITY R8.7 a deeper theory of mind, R10.14 joint
action): both parts off by default; both off = nothing runs, notes and saved state byte-identical. Rules only.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class OthersSettings:
    """
    Two parts, each switched on alone (rules only, the owner's personal chats only, never a coding turn):
      theory_of_mind  what it knows vs what you know vs what each of you could see: what it told you, what it learnt
                      while you were away (readings, dreams, ideas, its body), so it never talks as if you knew it; it
                      notices when you did not understand it and explains plainly; its guesses about your intentions
                      stay GUESSES (fading within a session) until you say so yourself
      joint_action    plans you and it agree to do TOGETHER (only on your explicit agreement): what, when, who does
                      what, what waits for what, the evidence that you agreed; a new time when you can't any more, a
                      cancellation when you call it off; a suggestion is never your promise, the plan's success is
                      kept apart from your relationship, and a shared plan never gives it permission to act alone
      false_beliefs   (R16.1, with theory_of_mind) a fact you stated or were told (a time, a state, a result) that a
                      tool result of your chat later changed where you could not see it: it knows you still believe the
                      old one and tells you plainly, once
      second_order    (R15.9, with theory_of_mind) "you think it meant X" only after a misunderstanding; a goal guessed
                      from your requests in a row (a tentative guess, confirmed only by you); how much you said you
                      know of a topic, for the depth of an explanation
      predictions     (R16.7, with theory_of_mind) what you will probably ask, from your weekly habits and the goal of
                      your requests, each prediction scored when your next turns come (its calibration in the panel);
                      a habit of the day is said only as a guess, to be ready for it, never to act on it
      domain_trust    (R16.8, with theory_of_mind) how much you know of each topic (your word, your corrections that
                      proved right or that you took back): a correction of yours on a topic you master is taken at
                      once, elsewhere it is checked first (respectfully); your ability only, never your honesty
    """
    theory_of_mind: bool = False             # opt-in: R8.7
    false_beliefs: bool = False              # opt-in, with theory_of_mind: R16.1 (world_beliefs.py)
    second_order: bool = False               # opt-in, with theory_of_mind: R15.9 (second_order.py)
    predictions: bool = False                # opt-in, with theory_of_mind: R16.7 (person_predict.py)
    domain_trust: bool = False               # opt-in, with theory_of_mind: R16.8 (domain_trust.py)
    joint_action: bool = False               # opt-in: R10.14
    tell_owner: bool = True                  # its lines may come up in a personal chat with you
    away_min: int = 30                       # you are "away" after this many minutes without a message of yours
    guess_half_life_h: float = 2.0           # a guess about your intentions fades with this half-life (a session)
    keep_days: int = 3                       # what it learnt while you were away is remembered as "new to you" so long
    plan_days: int = 30                      # an agreed plan with no news for this long lapses (it never pushes)
    lasting_guesses: bool = False            # opt-in (R16.2, with theory_of_mind): a guess about a LASTING aim of yours
                                             # ("learning the guitar") outlives the session, fading over days, still
                                             # only a guess; what you did gets an on-purpose / by-accident mark from
                                             # your own words (lasting_guesses.py); false = R8.7 exactly as before
    lasting_half_life_d: float = 3.0         # ...such a guess fades with this half-life (days)
    shared_plans: bool = False               # opt-in (R24.8, with joint_action): its part of a plan may be one of its
                                             # own activities (drawing, writing a poem...), run after your part as a
                                             # reading is; false = only a reading runs, as before

    def __post_init__(self) -> None:
        if not 5 <= int(self.away_min) <= 24 * 60:
            raise ValueError("personality.others.away_min must be between 5 and 1440 minutes")
        if not 0.25 <= float(self.guess_half_life_h) <= 24:
            raise ValueError("personality.others.guess_half_life_h must be between 0.25 and 24")
        if not 1 <= int(self.keep_days) <= 30:
            raise ValueError("personality.others.keep_days must be between 1 and 30")
        if not 1 <= int(self.plan_days) <= 365:
            raise ValueError("personality.others.plan_days must be between 1 and 365")
        if not 0.5 <= float(self.lasting_half_life_d) <= 30:
            raise ValueError("personality.others.lasting_half_life_d must be between 0.5 and 30")


def others_settings(value) -> OthersSettings:
    """The YAML sub-section personality.others (a dict) as its settings object; unknown keys raise."""
    if value is None:
        return OthersSettings()
    if isinstance(value, dict):
        unknown = sorted(set(value) - set(OthersSettings.__dataclass_fields__))
        if unknown:
            raise ValueError(f"Unknown settings in personality.others: {', '.join(map(str, unknown))}")
        return OthersSettings(**value)
    return value


__all__ = ["OthersSettings", "others_settings"]
