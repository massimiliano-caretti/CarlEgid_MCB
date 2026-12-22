"""Weekly heating program.

Two lists of set points: one for working days, one for weekends and holidays. The target temperature at a moment is
the one of the last set point at or before that time of day; before the day's first set point the previous day's
last set point still holds (the previous day may use the other list). A manual override holds a temperature until
a given moment (excluded). Eco mode lowers the program's temperature by ECO_OFFSET, never below ECO_FLOOR; it does not
change an override.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

MIN_TEMP, MAX_TEMP = 5.0, 30.0
ECO_OFFSET = 2.0
ECO_FLOOR = 16.0


class TemperatureOutOfRange(ValueError):
    pass


def checked(temperature: float) -> float:
    if not MIN_TEMP <= temperature <= MAX_TEMP:
        raise TemperatureOutOfRange(f"{temperature} is outside {MIN_TEMP}..{MAX_TEMP}")
    return float(temperature)


@dataclass(frozen=True)
class SetPoint:
    at: time
    temperature: float


class Program:
    def __init__(self, workdays: list[SetPoint], weekend: list[SetPoint], holidays: set[date] | None = None):
        if not workdays or not weekend:
            raise ValueError("both lists need at least one set point")
        for point in (*workdays, *weekend):
            checked(point.temperature)
        self.workdays = sorted(workdays, key=lambda p: p.at)
        self.weekend = sorted(weekend, key=lambda p: p.at)
        self.holidays = set(holidays or ())
        self.eco = False
        self._override: tuple[float, datetime] | None = None

    def points_for(self, day: date) -> list[SetPoint]:
        if day.weekday() >= 5 or day in self.holidays:
            return self.weekend
        return self.workdays

    def program_at(self, moment: datetime) -> float:
        points = self.points_for(moment.date())
        current = None
        for point in points:
            if point.at <= moment.time():
                current = point
        if current is None:
            current = self.points_for(moment.date() - timedelta(days=1))[-1]
        return current.temperature

    def override(self, temperature: float, until: datetime) -> None:
        self._override = (checked(temperature), until)

    def cancel_override(self) -> None:
        self._override = None

    def target_at(self, moment: datetime) -> float:
        if self._override is not None:
            temperature, until = self._override
            if moment < until:
                return temperature
            self._override = None
        temperature = self.program_at(moment)
        if self.eco:
            temperature = max(ECO_FLOOR, temperature - ECO_OFFSET)
        return temperature
