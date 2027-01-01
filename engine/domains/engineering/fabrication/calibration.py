"""
Calibration computations of printers (and of CNC axes): the new value from the measurement, with the formula.

  esteps             new steps/mm = old x requested / actually extruded (100 mm marked, the rest measured)
  rotation_distance  Klipper: new = old x actual / requested (the inverse of steps/mm)
  axis_steps         any axis (printer or CNC): new steps/mm = old x commanded / measured distance
  flow               new flow = old x expected / measured wall (single-wall cube, calipers)
  pressure_advance   tower: value = start + measured height x factor (Klipper TUNING_TOWER / Marlin K bands)
  tower              the bands of a temperature / retraction / pressure-advance tower: height -> value
  shrinkage          the scale to set in the slicer from nominal vs measured dimensions (mean ratio, per axis)
  resin_exposure     from an exposure test (e.g. a time ladder / Cones of Calibration): the passing times and the
                     middle of the passing range
Values outside the plausible range are flagged (a measurement mistake is more likely than a broken machine).
"""

from __future__ import annotations

from engine.domains.engineering.fabrication import FabricationError


def _positive(**values: float) -> None:
    for name, value in values.items():
        if value is None or value <= 0:
            raise FabricationError(f"{name} must be a positive number")


def esteps(current: float, requested_mm: float, extruded_mm: float) -> dict:
    _positive(current=current, requested_mm=requested_mm, extruded_mm=extruded_mm)
    new = current * requested_mm / extruded_mm
    change = (new / current - 1) * 100
    return {"new_steps_per_mm": round(new, 2), "change_pct": round(change, 2),
            "formula": "new = old x requested / extruded",
            "apply": f"Marlin: M92 E{new:.2f} then M500 (save); Klipper: change rotation_distance instead",
            "warning": "more than 10% off: re-measure, and check the hotend temperature / feed rate of the test"
            if abs(change) > 10 else ""}


def rotation_distance(current: float, requested_mm: float, actual_mm: float) -> dict:
    _positive(current=current, requested_mm=requested_mm, actual_mm=actual_mm)
    new = current * actual_mm / requested_mm
    return {"new_rotation_distance": round(new, 4), "change_pct": round((new / current - 1) * 100, 2),
            "formula": "new = old x actual / requested", "apply": "printer.cfg [extruder] rotation_distance, then "
            "RESTART"}


def axis_steps(current: float, commanded_mm: float, measured_mm: float) -> dict:
    _positive(current=current, commanded_mm=commanded_mm, measured_mm=measured_mm)
    new = current * commanded_mm / measured_mm
    return {"new_steps_per_mm": round(new, 4), "change_pct": round((new / current - 1) * 100, 3),
            "formula": "new = old x commanded / measured",
            "apply": "GRBL: $100/$101/$102=<value>; Marlin: M92 X/Y/Z<value> + M500; LinuxCNC: SCALE in the .ini",
            "warning": "measure over the longest distance you can (calipers over 100+ mm, a ruler over 300+ mm)"}


def flow(current_pct: float, expected_wall_mm: float, measured_wall_mm: float) -> dict:
    _positive(current_pct=current_pct, expected_wall_mm=expected_wall_mm, measured_wall_mm=measured_wall_mm)
    new = current_pct * expected_wall_mm / measured_wall_mm
    return {"new_flow_pct": round(new, 2), "formula": "new = old x expected / measured",
            "warning": "outside 85-115%: check the e-steps and the filament diameter first" if not 85 <= new <= 115
            else ""}


def pressure_advance(start: float, factor_per_mm: float, best_height_mm: float) -> dict:
    if factor_per_mm <= 0 or best_height_mm < 0 or start < 0:
        raise FabricationError("start, factor and height must be non-negative (factor positive)")
    value = start + best_height_mm * factor_per_mm
    return {"pressure_advance": round(value, 4), "formula": "value = start + height x factor",
            "apply": f"Klipper: [extruder] pressure_advance: {value:.4f}; Marlin: M900 K{value:.4f} + M500",
            "warning": "unusually high (direct drive is usually below 0.1, Bowden below 1.0)" if value > 1.0 else ""}


def tower(start: float, step: float, count: int, band_height_mm: float, first_z_mm: float = 0.0) -> dict:
    if count < 1 or count > 100 or band_height_mm <= 0:
        raise FabricationError("count 1-100 and a positive band height")
    bands = [{"band": i + 1, "from_z_mm": round(first_z_mm + i * band_height_mm, 3),
              "to_z_mm": round(first_z_mm + (i + 1) * band_height_mm, 3), "value": round(start + i * step, 6)}
             for i in range(count)]
    return {"bands": bands, "total_height_mm": round(first_z_mm + count * band_height_mm, 3)}


def value_at_height(start: float, step: float, band_height_mm: float, height_mm: float, first_z_mm: float = 0.0
                    ) -> dict:
    if band_height_mm <= 0:
        raise FabricationError("band height must be positive")
    band = int(max(0.0, height_mm - first_z_mm) // band_height_mm)
    return {"band": band + 1, "value": round(start + band * step, 6)}


def shrinkage(nominal: list[float], measured: list[float], current_scale_pct: float = 100.0) -> dict:
    if not nominal or len(nominal) != len(measured):
        raise FabricationError("give as many measured dimensions as nominal ones")
    _positive(**{f"nominal_{i}": v for i, v in enumerate(nominal)}, **{f"measured_{i}": v for i, v in enumerate(measured)})
    ratios = [n / m for n, m in zip(nominal, measured)]
    mean = sum(ratios) / len(ratios)
    spread = max(ratios) - min(ratios)
    return {"ratios": [round(r, 5) for r in ratios], "scale_pct": round(current_scale_pct * mean, 3),
            "shrinkage_pct": round((1 - 1 / mean) * 100, 3),
            "formula": "scale = current x mean(nominal / measured)",
            "warning": "the axes differ by more than 0.5%: correct the steps / belts per axis instead of one scale"
            if spread > 0.005 else ""}


def resin_exposure(times_s: list[float], passed: list[bool]) -> dict:
    if not times_s or len(times_s) != len(passed):
        raise FabricationError("give one pass / fail result per exposure time")
    good = sorted(t for t, ok in zip(times_s, passed) if ok)
    if not good:
        return {"passing": [], "advice": "no exposure passed: if everything was under-cured, test longer times; "
                                          "if over-cured (details filled in), shorter ones"}
    middle = (good[0] + good[-1]) / 2
    return {"passing": good, "suggested_s": round(middle, 2),
            "advice": "the middle of the passing range is the safest normal exposure; repeat if the resin "
                      "temperature changes (under 20 C resins cure slower)"}
