"""
The settings of the self's free-time reading (personality.reading: engine/assistant/personality/reading.py,
leisure.py, library.py), moved out of everyday.py (its size); re-exported there and by engine.core.settings.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from engine.core.settings.self_retention import RetentionSettings


@dataclass
class ReadingSettings:
    """
    The self's free-time reading (engine/assistant/personality/reading.py, leisure.py, library.py): only while the
    computer is idle, under a measured compute cap, local files only. Off = nothing is read and no prompt changes.
    """
    enabled: bool = False                    # the self reads in its free time (needs the "P" switch on as well)
    library_paths: list = field(default_factory=list)   # folders it may read (Kiwix .zim, .pdf, .epub, .txt, .md);
                                             # nothing outside them is ever opened; [] = nothing to read
    model: str = ""                          # the model it reads with; "" = the fast model (router.fast_model)
    max_compute_share: float = 0.1           # at most this share of each hour spent in its model calls (measured)
    passage_chars: int = 3000                # one passage read at a time (characters); a book is never loaded whole
    quiz_questions: int = 3                  # questions it asks itself on a passage (2-3 recommended, 1..5)
    min_idle_s: float = 600                  # it starts only after the computer was idle this long (no turn, no job)
    tell_owner: bool = True                  # what it read may come up in a personal conversation (never in coding)
    cold_start_want: bool = False            # with no interest yet, a want to explore (SEEKING opened by openness, as
                                             # art's) may start a reading (fixed 2026-10-16); false = curiosity only
    wikipedia: bool = False                  # the History agent's offline Wikipedia (history.zim_path) is in her
                                             # library too, that one file only (2026-10-16); false = library_paths only
    dream_topics: bool = False               # after a dream ONE topic word of it (never its text) may become a
                                             # curiosity question, then a reading (dream_topics.py, 2026-10-16)
    evening_bias: bool = False               # in her evening (the hours before her usual bedtime) reading is wanted a
                                             # little more and preferred, so that it feeds the night's dreams
    variety: bool = False                    # a topic read 3 times in a day tires, and exploring wanders 30 domains of
                                             # human interests (interest_catalogue.py, 2026-10-27); false = as before
    words_per_minute: int = 230              # her reading pace (reading_pace.py, 18/11): a passage takes its words at
                                             # this pace, then pause_after_s, before her next activity; 0 = no pace
    pause_after_s: float = 60.0              # the pause after a reading before her next free-time activity starts
    quiz_key_points: bool = True             # her notes of a passage keep its key points too and the quiz asks about
                                             # its main points (18/11: 2-sentence notes failed detail questions 3/3);
                                             # false = the summary alone and any factual question, as before
    retention: RetentionSettings = field(default_factory=RetentionSettings)   # delayed tests (reading.retention:)

    def __post_init__(self) -> None:
        if int(self.words_per_minute) < 0 or float(self.pause_after_s) < 0:
            raise ValueError("personality.reading.words_per_minute and pause_after_s must be >= 0")
        if isinstance(self.retention, dict):           # the YAML sub-section personality.reading.retention
            unknown = sorted(set(self.retention) - set(RetentionSettings.__dataclass_fields__))
            if unknown:
                raise ValueError(f"Unknown settings in personality.reading.retention: {', '.join(map(str, unknown))}")
            self.retention = RetentionSettings(**self.retention)
        elif self.retention is None:
            self.retention = RetentionSettings()


__all__ = ["ReadingSettings"]
