from datetime import date, datetime, time

import pytest

from climate import Program, SetPoint, TemperatureOutOfRange

# 2026-01-12 is a Monday
WORK = [SetPoint(time(22, 0), 17.0), SetPoint(time(6, 30), 21.0), SetPoint(time(8, 30), 18.5)]
WEEKEND = [SetPoint(time(8, 0), 21.5), SetPoint(time(23, 0), 16.5)]


def make(holidays=None):
    return Program(list(WORK), list(WEEKEND), holidays)


def test_workday_set_points():
    program = make()
    assert program.target_at(datetime(2026, 1, 13, 6, 30)) == 21.0          # exactly at a set point
    assert program.target_at(datetime(2026, 1, 13, 6, 29)) == 17.0          # still the night before
    assert program.target_at(datetime(2026, 1, 13, 12, 0)) == 18.5
    assert program.target_at(datetime(2026, 1, 13, 23, 0)) == 17.0          # unsorted input is sorted


def test_weekend_and_holidays():
    program = make(holidays={date(2026, 1, 14)})
    assert program.target_at(datetime(2026, 1, 17, 12, 0)) == 21.5          # Saturday
    assert program.target_at(datetime(2026, 1, 18, 12, 0)) == 21.5          # Sunday
    assert program.target_at(datetime(2026, 1, 14, 12, 0)) == 21.5          # a holiday Wednesday
    assert program.target_at(datetime(2026, 1, 15, 12, 0)) == 18.5


def test_early_morning_uses_the_previous_day():
    program = make()
    assert program.target_at(datetime(2026, 1, 12, 3, 0)) == 16.5          # Monday night: Sunday's last point
    assert program.target_at(datetime(2026, 1, 17, 3, 0)) == 17.0          # Saturday night: Friday's last point


def test_override():
    program = make()
    program.override(24.0, until=datetime(2026, 1, 13, 14, 0))
    assert program.target_at(datetime(2026, 1, 13, 13, 59)) == 24.0
    assert program.target_at(datetime(2026, 1, 13, 14, 0)) == 18.5
    program.override(25.0, until=datetime(2026, 1, 13, 20, 0))
    program.cancel_override()
    assert program.target_at(datetime(2026, 1, 13, 15, 0)) == 18.5


def test_eco_mode():
    program = make()
    program.eco = True
    assert program.target_at(datetime(2026, 1, 13, 7, 0)) == 19.0
    assert program.target_at(datetime(2026, 1, 13, 23, 0)) == 16.0          # 15.0 would be below the floor
    program.override(22.0, until=datetime(2026, 1, 13, 9, 0))
    assert program.target_at(datetime(2026, 1, 13, 8, 0)) == 22.0           # eco leaves an override alone


def test_temperature_limits():
    assert Program([SetPoint(time(0), 5.0)], [SetPoint(time(0), 30.0)]).target_at(datetime(2026, 1, 13)) == 5.0
    with pytest.raises(TemperatureOutOfRange):
        Program([SetPoint(time(0), 4.5)], [SetPoint(time(0), 20.0)])
    with pytest.raises(TemperatureOutOfRange):
        make().override(31.0, until=datetime(2026, 1, 13, 9, 0))
    with pytest.raises(ValueError):
        Program([], WEEKEND)
