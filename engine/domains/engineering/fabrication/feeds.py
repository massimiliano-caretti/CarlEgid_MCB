"""
Feeds and speeds of a milling / routing cut, computed from the material table (materials.py), the tool and the
machine.

  spindle speed  n = Vc x 1000 / (pi x D)            (rpm; Vc cutting speed m/min, D tool diameter mm)
                 clamped to the spindle's range; when clamped, the cutting speed actually reached is reported
  chip load      fz = ratio x D (the table's range), times the machine's rigidity factor (light 0.6, medium 0.8,
                 rigid 1.0); HSS tools run at 40% of the carbide cutting speed
  chip thinning  with a radial engagement ae < D / 2 the real chip is thinner than fz: the programmed chip load is
                 fz x D / (2 x sqrt(D x ae - ae^2)) (capped at 3x), so the tool still cuts instead of rubbing
  feed           vf = n x z x fz_programmed (mm/min); plunge = vf x the material's plunge ratio; capped by the
                 machine's maximum feed, and the real chip load is then reported (rubbing below the range)
  engagement     stepdown ap and stepover ae from the material's ratios (slot / adaptive / finishing styles),
                 scaled by the rigidity
  removal rate   Q = ae x ap x vf (mm3/min); spindle power P = Q x kc / 60e6 (kW), checked against the spindle
Values are starting points for a test cut: the result says so.
"""

from __future__ import annotations

import math

from engine.domains.engineering.fabrication import FabricationError
from engine.domains.engineering.fabrication.materials import stock

RIGIDITY = {"light": 0.6, "medium": 0.8, "rigid": 1.0}
HSS_FACTOR = 0.4
MAX_THINNING = 3.0
STYLES = ("slot", "adaptive", "finish", "pocket")


def chip_thinning_factor(diameter: float, radial: float) -> float:
    """Factor on the chip load for a radial engagement below half the diameter (1 at ae >= D / 2)."""
    if radial <= 0 or diameter <= 0:
        raise FabricationError("tool diameter and radial engagement must be positive")
    if radial >= diameter / 2:
        return 1.0
    return min(MAX_THINNING, diameter / (2 * math.sqrt(diameter * radial - radial * radial)))


def compute(material: str, diameter: float, flutes: int, *, tool_material: str = "carbide", rigidity: str = "medium",
            style: str = "pocket", spindle_min: float = 0.0, spindle_max: float = 24000.0,
            max_feed: float | None = None, spindle_power_w: float | None = None, stepdown: float | None = None,
            stepover: float | None = None) -> dict:
    if diameter <= 0 or diameter > 100:
        raise FabricationError("tool diameter must be between 0 and 100 mm")
    if flutes < 1 or flutes > 12:
        raise FabricationError("flutes must be between 1 and 12")
    if rigidity not in RIGIDITY:
        raise FabricationError(f"rigidity must be one of {', '.join(RIGIDITY)}")
    if style not in STYLES:
        raise FabricationError(f"style must be one of {', '.join(STYLES)}")
    if spindle_max <= 0 or spindle_min < 0 or spindle_min > spindle_max:
        raise FabricationError("the spindle range is not valid")
    entry = stock(material)
    factor = RIGIDITY[rigidity]
    tool_factor = HSS_FACTOR if tool_material.lower() in ("hss", "hss-co", "hsse") else 1.0
    vc = (entry.vc_m_min[0] + entry.vc_m_min[1]) / 2 * tool_factor
    ideal_rpm = vc * 1000 / (math.pi * diameter)
    rpm = min(max(ideal_rpm, spindle_min), spindle_max)
    notes = []
    if rpm < ideal_rpm - 1:
        notes.append(f"the spindle tops out at {spindle_max:g} rpm: cutting speed {math.pi * diameter * rpm / 1000:.0f}"
                     f" m/min instead of {vc:.0f} (fine for wood and plastics; keep the chip load up)")
    elif rpm > ideal_rpm + 1:
        notes.append(f"the spindle cannot go below {spindle_min:g} rpm: the cutting speed is higher than advised "
                     "(heat): a larger tool or more flutes help")
    fz_low, fz_high = (r * diameter for r in entry.chip_ratio)
    fz = (fz_low + fz_high) / 2 * factor

    # engagement
    if style == "slot":
        ae = diameter
        ap = entry.stepdown_ratio * diameter * factor
    elif style == "adaptive":
        ae = max(0.05, min(0.15, entry.stepover_ratio)) * diameter
        ap = min(2.0, entry.stepdown_ratio * 4) * diameter * factor
    elif style == "finish":
        ae = 0.05 * diameter
        ap = min(2.0, entry.stepdown_ratio * 4) * diameter
    else:                                              # pocket clearing (offset passes)
        ae = entry.stepover_ratio * diameter
        ap = entry.stepdown_ratio * diameter * factor * 0.75
    if stepover:
        ae = float(stepover)
    if stepdown:
        ap = float(stepdown)
    thinning = chip_thinning_factor(diameter, ae)
    fz_programmed = fz * thinning
    feed = rpm * flutes * fz_programmed
    capped = False
    if max_feed and feed > max_feed:
        feed, capped = float(max_feed), True
    real_fz = feed / (rpm * flutes) / thinning
    if capped:
        notes.append(f"the machine's maximum feed {max_feed:g} mm/min limits the cut: real chip load "
                     f"{real_fz:.4f} mm/tooth")
    if real_fz < fz_low * 0.6:
        notes.append(f"chip load {real_fz:.4f} mm/tooth is below the material's range ({fz_low:.4f}-{fz_high:.4f}): "
                     "the tool rubs and heats; lower the rpm or use fewer flutes")
    plunge = feed * entry.plunge_ratio
    removal = ae * ap * feed                           # mm3/min
    power_kw = removal * entry.kc_n_mm2 / 60e6
    if spindle_power_w and power_kw * 1000 > spindle_power_w * 0.8:
        notes.append(f"the cut needs about {power_kw * 1000:.0f} W, more than 80% of the {spindle_power_w:g} W spindle: "
                     "reduce the stepdown or the stepover")
    if entry.metal and rigidity == "light":
        notes.append("metal on a light machine: shallow passes, adaptive clearing, sharp tools, chips cleared")
    if entry.name == "mild steel" and rigidity != "rigid":
        notes.append("steel is not advised on a hobby router: only on a rigid mill")
    return {
        "material": entry.name, "tool": {"diameter_mm": diameter, "flutes": flutes, "material": tool_material},
        "machine": {"rigidity": rigidity, "rigidity_factor": factor, "spindle_rpm_range": [spindle_min, spindle_max],
                    "max_feed_mm_min": max_feed},
        "style": style,
        "cutting_speed_m_min": round(math.pi * diameter * rpm / 1000, 1),
        "spindle_rpm": round(rpm),
        "chip_load_mm_tooth": round(fz, 4),
        "chip_load_range_mm_tooth": [round(fz_low, 4), round(fz_high, 4)],
        "chip_thinning_factor": round(thinning, 3),
        "programmed_chip_load_mm_tooth": round(fz_programmed, 4),
        "feed_mm_min": round(feed),
        "plunge_mm_min": round(plunge),
        "stepdown_mm": round(ap, 3),
        "stepover_mm": round(ae, 3),
        "stepover_pct": round(ae / diameter * 100, 1),
        "removal_rate_cm3_min": round(removal / 1000, 2),
        "spindle_power_w": round(power_kw * 1000),
        "coolant": entry.coolant, "material_notes": entry.notes,
        "notes": notes,
        "disclaimer": "starting values from machining charts: make a test cut, listen to the cut and look at the "
                      "chips (dust = too slow a feed or too fast a spindle; blue chips / melting = heat)",
    }


def laser(power_w: float, material: str, thickness_mm: float, operation: str = "cut") -> dict:
    """
    Starting speed / power / passes for a diode or CO2 laser: an energy-per-length model (J/mm) fitted on the usual
    charts. Always followed by a test grid on a scrap piece (the result says so).
    """
    # J/mm per mm of thickness for a single cut pass, and for engraving (surface marking) per pass
    energy = {"plywood": 3.0, "softwood": 2.5, "hardwood": 4.0, "MDF": 3.5, "acrylic": 4.5, "cardboard": 0.8,
              "paper": 0.3, "leather": 1.5, "felt": 1.0, "foam": 0.8}
    forbidden = ("pvc", "vinyl", "polycarbonate", "abs", "hdpe", "fibreglass", "carbon fibre")
    key = material.strip().lower()
    if any(word in key for word in forbidden):
        raise FabricationError(f"do NOT laser-cut {material}: it releases toxic / corrosive fumes (PVC / vinyl give "
                               "chlorine gas) or catches fire")
    canonical = {"compensato": "plywood", "multistrato": "plywood", "mdf": "MDF", "legno": "softwood",
                 "wood": "softwood", "acrilico": "acrylic", "pmma": "acrylic", "plexiglass": "acrylic",
                 "cartone": "cardboard", "carta": "paper", "cuoio": "leather", "pelle": "leather", "feltro": "felt"
                 }.get(key, material.strip())
    match = next((name for name in energy if name.lower() == canonical.lower()), None)
    if match is None:
        raise FabricationError(f"no laser data for '{material}': known {', '.join(energy)}")
    if power_w <= 0 or thickness_mm <= 0:
        raise FabricationError("power and thickness must be positive")
    if operation == "engrave":
        speed = power_w / (energy[match] * 0.15) * 60
        passes = 1
    else:
        needed = energy[match] * thickness_mm           # J/mm for the whole thickness
        max_speed = 1500.0                              # mm/min: above it a diode laser chars instead of cutting
        passes = max(1, math.ceil(needed * max_speed / 60 / power_w))
        speed = power_w * passes / needed * 60
        speed = min(speed, max_speed)
    notes = ["acrylic: only CO2 lasers cut clear / transparent acrylic; diode lasers pass through it"] \
        if match == "acrylic" else []
    return {"material": match, "operation": operation, "power_w": power_w, "thickness_mm": thickness_mm,
            "speed_mm_min": round(speed), "passes": passes, "power_pct": 100 if operation == "cut" else 60,
            "air_assist": operation == "cut", "notes": notes,
            "safety": "laser goggles for YOUR laser's wavelength, never leave it running unattended, fire "
                      "extinguisher at hand, fume extraction to outside",
            "disclaimer": "estimate from typical charts: burn a test grid (speed x power) on a scrap of the same "
                          "material first"}
