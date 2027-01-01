"""A limit line that names VCC but carries only a current is read as a current, not dropped (ATmega328P, 2026-11-14)."""

from __future__ import annotations

from engine.domains.engineering.electronics.datasheet import limits

ATMEGA328P = ["DC Current VCC and GND Pins 200.0 mA", "Supply voltage VCC -0.5 to 6.0 V",
              "Voltage on any pin except RESET -0.5V to VCC+0.5V", "DC Current per I/O Pin 40.0 mA"]


def test_every_absolute_maximum_line_of_the_atmega328p_is_read():
    found = {item["kind"]: item for item in limits(ATMEGA328P)}
    assert found["total_current"]["max"] == 0.2                       # 200 mA, once named VCC so dropped
    assert found["supply_voltage"]["max"] == 6.0
    assert found["pin_voltage"]["above_supply"] == 0.5
    assert found["pin_current"]["max"] == 0.04
    assert len(limits(ATMEGA328P)) == 4                               # one kind per line, never two


def test_a_line_without_any_unit_of_its_kinds_gives_nothing():
    assert limits(["Supply voltage VCC 7"]) == []
