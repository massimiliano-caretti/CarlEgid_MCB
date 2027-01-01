from datetime import datetime, time

from climate import Program, SetPoint


def test_a_program_answers():
    program = Program([SetPoint(time(7), 20.0)], [SetPoint(time(9), 21.0)])
    assert program.target_at(datetime(2026, 1, 14, 12, 0)) == 20.0
