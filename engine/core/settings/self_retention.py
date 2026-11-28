"""
The settings of the delayed tests of what the self read (personality.reading.retention:
engine/assistant/personality/retention.py, retention_checks.py, knowing.py; TODO_PERSONALITY R10.4, R12.6, R13.1),
moved out of everyday.py (its size); re-exported there and by engine.core.settings.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class RetentionSettings:
    """
    Retention and transfer of what the self read (engine/assistant/personality/retention.py, TODO_PERSONALITY R10.4):
    a few testable claims of each reading are tested again after delays, with the passage hidden and NEW questions,
    checked against the source re-read. Off = no claim is kept, no test runs, notes and events as before.
    """
    enabled: bool = False                    # opt-in: delayed tests of what it read (model calls, inside the reading cap)
    delays_days: list = field(default_factory=lambda: [1, 3, 7])   # days after a reading of its delayed tests
    max_claims: int = 3                      # testable claims kept per reading (1..5): one new question each
    feeling_of_knowing: bool = False         # R13.1 (knowing.py): before a test it estimates whether it still knows
    # the reading (rules), scored by meta.py as its own domain; the reading it feels it knows least is tested first
    # (plus one transfer question: a new case, answered with the principle it rests on)
    independent_checks: bool = False         # R12.6 (retention_checks.py): rule-cut items matched as strings vs the 4B
    check_items: int = 3                     # deterministic items per delayed test (1..5)

    def __post_init__(self) -> None:
        delays = sorted({float(item) for item in self.delays_days or [] if float(item) > 0})
        if not delays:
            raise ValueError("personality.reading.retention.delays_days needs at least one positive delay")
        self.delays_days = delays
        if not 1 <= int(self.check_items) <= 5:
            raise ValueError("personality.reading.retention.check_items must be between 1 and 5")
