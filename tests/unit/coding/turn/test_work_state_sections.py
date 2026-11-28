"""
The working memory's sections (engine/coding/turn/work_state.py): one section written replaces it by name, and a body
that repeats its heading or carries other sections never piles copies up (live 2026-10-25: three copies in a notepad).
"""

from __future__ import annotations

from engine.coding.turn.work_state import replace_section


def test_a_section_is_replaced_or_added():
    assert replace_section("## Goal\nx", "Goal", "new goal") == "## Goal\nnew goal"
    assert replace_section("## Goal\nx", "Plan", "- a") == "## Goal\nx\n\n## Plan\n- a"


def test_2026_10_29_a_section_repeating_its_heading_or_carrying_others_never_piles_up():
    memory = "## Goal\nx\n\n## Plan\nold"
    for step in range(3):
        memory = replace_section(memory, "Plan", f"## Plan\n- step {step}\n\n## Results\n- r{step}")
    assert memory == "## Goal\nx\n\n## Plan\n- step 2\n\n## Results\n- r2"
