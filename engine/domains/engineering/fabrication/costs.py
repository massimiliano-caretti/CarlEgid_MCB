"""
Cost of a print or of a CNC job, every term shown:

  filament  mass = pi x (d / 2)^2 x length x density (g; mm -> cm3 / 1000), cost = mass x price per kg / 1000
  resin     mass = volume (ml) x density, cost = volume x price per litre / 1000 (+ the wash / waste share)
  energy    kWh = average power (W) x hours / 1000, cost = kWh x price per kWh
  machine   wear = hours x cost per hour (nozzle, belts, FEP, spindle, depreciation), when the user gives it
  failures  the total divided by (1 - failure rate) (the material of the failed prints counts too)
A missing price is not invented: the term is left out and the result says which value to give.
"""

from __future__ import annotations

import math

from engine.domains.engineering.fabrication import FabricationError
from engine.domains.engineering.fabrication.materials import density as material_density


def filament_mass_g(length_mm: float, diameter_mm: float = 1.75, density_g_cm3: float = 1.24) -> float:
    if length_mm < 0 or diameter_mm <= 0 or density_g_cm3 <= 0:
        raise FabricationError("length, diameter and density must be positive")
    return math.pi * (diameter_mm / 2) ** 2 * length_mm * density_g_cm3 / 1000.0


def filament_length_mm(mass_g: float, diameter_mm: float = 1.75, density_g_cm3: float = 1.24) -> float:
    return mass_g * 1000.0 / (math.pi * (diameter_mm / 2) ** 2 * density_g_cm3)


def job_cost(*, hours: float, material_cost: float | None = None, power_w: float | None = None,
             price_kwh: float | None = None, machine_per_hour: float | None = None, failure_rate: float = 0.0,
             currency: str = "EUR") -> dict:
    if hours < 0:
        raise FabricationError("hours must not be negative")
    if not 0 <= failure_rate < 0.9:
        raise FabricationError("failure_rate is a fraction between 0 and 0.9")
    lines, missing, total = {}, [], 0.0
    if material_cost is not None:
        lines["material"] = round(material_cost, 4)
        total += material_cost
    else:
        missing.append("material price")
    if power_w and price_kwh is not None and price_kwh > 0:
        kwh = power_w * hours / 1000.0
        lines["energy_kwh"] = round(kwh, 4)
        lines["energy"] = round(kwh * price_kwh, 4)
        total += kwh * price_kwh
    else:
        missing.append("machine power (W) and electricity price per kWh" if not power_w else "electricity price per kWh")
    if machine_per_hour:
        lines["machine_wear"] = round(hours * machine_per_hour, 4)
        total += hours * machine_per_hour
    if failure_rate:
        lines["failure_allowance"] = round(total / (1 - failure_rate) - total, 4)
        total = total / (1 - failure_rate)
    return {"hours": round(hours, 3), "lines": lines, "total": round(total, 2), "currency": currency,
            "missing_values": missing}


def print_cost(*, kind: str = "fdm", hours: float, length_mm: float | None = None, mass_g: float | None = None,
               volume_ml: float | None = None, material: str = "PLA", diameter_mm: float = 1.75,
               price_per_kg: float | None = None, price_per_l: float | None = None, power_w: float | None = None,
               price_kwh: float | None = None, machine_per_hour: float | None = None, failure_rate: float = 0.0,
               waste_pct: float = 0.0, currency: str = "EUR") -> dict:
    """FDM (from the filament length or mass) or resin (from the volume) cost."""
    density = material_density(material)
    detail: dict = {"material": material, "density": density}
    material_cost = None
    if kind == "resin":
        if volume_ml is None:
            raise FabricationError("give the resin volume in ml (from the slicer or the mesh volume)")
        used = volume_ml * (1 + waste_pct / 100.0)
        detail.update(volume_ml=round(volume_ml, 2), with_waste_ml=round(used, 2), mass_g=round(used * density, 2))
        if price_per_l is not None:
            material_cost = used * price_per_l / 1000.0
    else:
        if mass_g is None:
            if length_mm is None:
                raise FabricationError("give the filament length (mm, from the G-code) or its mass (g)")
            mass_g = filament_mass_g(length_mm, diameter_mm, density)
        used = mass_g * (1 + waste_pct / 100.0)
        detail.update(mass_g=round(mass_g, 2), with_waste_g=round(used, 2),
                      length_m=round(filament_length_mm(mass_g, diameter_mm, density) / 1000, 3))
        if price_per_kg is not None:
            material_cost = used * price_per_kg / 1000.0
    result = job_cost(hours=hours, material_cost=material_cost, power_w=power_w, price_kwh=price_kwh,
                      machine_per_hour=machine_per_hour, failure_rate=failure_rate, currency=currency)
    result["detail"] = detail
    return result


def mesh_print_estimate(volume_mm3: float, area_mm2: float, *, wall_mm: float = 1.2, infill: float = 0.15) -> dict:
    """
    Plastic of an FDM print from the mesh alone, before slicing: the shell (surface x wall thickness, at most the
    whole volume) plus the infill share of the rest. A rough estimate: slicing gives the real value.
    """
    if volume_mm3 <= 0 or area_mm2 <= 0:
        raise FabricationError("the mesh needs a positive volume (closed, watertight) and area")
    if not 0 <= infill <= 1:
        raise FabricationError("infill is a fraction between 0 and 1")
    shell = min(volume_mm3, area_mm2 * wall_mm)
    plastic = shell + (volume_mm3 - shell) * infill
    return {"solid_volume_cm3": round(volume_mm3 / 1000, 3), "shell_cm3": round(shell / 1000, 3),
            "plastic_cm3": round(plastic / 1000, 3), "wall_mm": wall_mm, "infill": infill,
            "note": "estimate before slicing (shell + infill share); the slicer's G-code gives the real filament"}
