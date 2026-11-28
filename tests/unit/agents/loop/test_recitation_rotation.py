"""
Recitation of ALL the open requirements (engine/agents/loop/recitation.py; coding review 2026-10-12 item 7): up to
four spelled out as before; more than four rotate (at least half per recitation, so each one is spelled at least every
other time) and the rest are named by number; an unmet one is always spelled out; the items shrink so the line fits
half the note and the note is never cut below it. The mixin advances the window at every recitation.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from engine.agents.loop.recitation import MAX_ITEMS, build_recitation, requirements_line, rotation

ITEMS = [f"{n}. Requirement number {n} about the invoices and their rounding rules" for n in range(1, 8)]


def spelled(line: str) -> list[int]:
    main = line.split("; also open:")[0]
    return [int(part.strip().split(".")[0]) for part in main.removeprefix("Open requirements: ").split("; ") if part.strip()]


def also_open(line: str) -> list[int]:
    if "; also open:" not in line:
        return []
    return [int(n) for n in line.split("; also open:")[1].split(",")]


def test_rotation_sizes():
    assert rotation(0) == 0 and rotation(3) == 3 and rotation(4) == 4
    assert rotation(5) == 4 and rotation(7) == 4 and rotation(9) == 5 and rotation(12) == 6


def test_few_items_are_all_spelled_as_before():
    line = requirements_line(ITEMS[:3], [], 0, 900)
    assert line.startswith("Open requirements: 1. Requirement number 1") and spelled(line) == [1, 2, 3]
    assert "also open" not in line
    text = build_recitation(16, "Make parse_date accept ISO week dates.", ["2. Keep Python 3.8 support"], [], [], [])
    assert "Open requirements: 2. Keep Python 3.8 support" in text


def test_more_than_four_rotate_and_every_item_is_recited_at_least_every_other_time():
    first = requirements_line(ITEMS, [], 0, 900)
    assert spelled(first) == [1, 2, 3, 4] and also_open(first) == [5, 6, 7]
    second = requirements_line(ITEMS, [], rotation(7), 900)
    assert spelled(second) == [5, 6, 7, 1] and also_open(second) == [2, 3, 4]
    seen = set(spelled(first)) | set(spelled(second))
    assert seen == set(range(1, 8))                                  # all seven within two recitations
    third = requirements_line(ITEMS, [], 2 * rotation(7), 900)
    assert spelled(third) == [2, 3, 4, 5]


def test_unmet_items_are_always_spelled_out():
    unmet = [ITEMS[6]]
    for offset in (0, 4, 8, 12):
        line = requirements_line(ITEMS, unmet, offset, 900)
        assert spelled(line)[0] == 7 and 7 not in also_open(line)
        assert len(spelled(line)) == 1 + rotation(6)


def test_items_shrink_to_fit_half_the_note_and_the_line_survives_the_cap():
    long_items = [f"{n}. " + "word " * 60 for n in range(1, 7)]
    line = requirements_line(long_items, [], 0, 650)
    assert len(line) <= 325 and spelled(line) == [1, 2, 3, 4] and also_open(line) == [5, 6]   # never under MAX_ITEMS
    assert all(len(part) <= 75 for part in line.removeprefix("Open requirements: ").split("; ")[:4])   # shortened
    note = build_recitation(8, "Fix the invoice rounding so every amount stays a Decimal.", long_items, [],
                            ["- run_tests -> FAILED"] * 4, ["invoice.py"], max_chars=650)
    assert len(note) <= 650 and "Open requirements:" in note and "also open: 5, 6" in note


class _Model:
    name = "tiny:1b"
    parameter_size = "1B"
    has_tools = True


def test_mixin_rotates_the_window_between_recitations():
    from engine.agents.loop.agent_loop import AgentLoop

    loop = AgentLoop.__new__(AgentLoop)
    notes: list[str] = []
    loop.add_note = notes.append
    loop._services = SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(recitation_every_steps=8)))
    loop._config = SimpleNamespace(model=_Model())
    loop._ctx = SimpleNamespace(conversation_id="rotation-chat")
    loop._request_text = "Fix the rounding of invoice totals and keep every amount a Decimal."
    loop._recitation_interval = None
    loop._recitation_last_step = 0
    loop._recitation_offset = 0
    loop._recaps_seen = 0
    loop.recitations = 0
    loop.assist = None
    loop.attempts = None
    loop.tool_log = [("read_file", True)]
    loop.modified_files = [Path("invoice.py")]
    loop._trace = SimpleNamespace(event=lambda *args, **kwargs: None)
    items = [SimpleNamespace(id=n, text=f"Requirement {n} of the invoices", status="pending") for n in range(1, 8)]
    items[2].status = "met"
    items[5].status = "unmet"
    loop.requirements = SimpleNamespace(items=items)
    for step in range(16):                                           # small model: K = 4 -> recitations at 4, 8, 12, 16
        loop._maybe_recite(step)
    lines = [next(line for line in note.splitlines() if line.startswith("Open requirements:")) for note in notes]
    assert len(lines) == 4
    assert all(spelled(line)[0] == 6 for line in lines)              # the unmet one leads every recitation
    assert all(3 not in spelled(line) and 3 not in also_open(line) for line in lines)   # the met one is gone
    assert spelled(lines[0]) == [6, 1, 2, 4, 5] and also_open(lines[0]) == [7]
    assert spelled(lines[1]) == [6, 7, 1, 2, 4] and also_open(lines[1]) == [5]
    assert len(set(MAX_ITEMS for _ in lines)) == 1
