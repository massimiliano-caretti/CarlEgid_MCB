"""
Biological buffers: recipes by the Henderson-Hasselbalch equation with the temperature dependence of the pKa.

  pKa(T) = pKa(25 °C) + dpKa/dT x (T - 25)
  base / acid = 10^(pH - pKa(T))

The built-in table holds the usual values of Good's buffers and of the classic ones (Good et al. 1966 and later
supplier tables, thermodynamic values near zero ionic strength): they are approximate (ionic strength, activity and
concentration shift the real pH by 0.05-0.2), so the recipe always ends with "adjust with a calibrated pH meter at
the working temperature". A pKa / MW given in the call replaces the table's. Phosphate is made from its two sodium
salts (masses of both); the other buffers from one form titrated with NaOH or HCl (theoretical amount given).
"""

from __future__ import annotations

from engine.domains.science.biology.numeric import BiologyError, Report

# name: (pKa at 25 °C, dpKa/dT per °C, form to weigh, its molar mass g/mol, titrant)
BUFFERS: dict[str, tuple[float, float, str, float, str]] = {
    "mes": (6.15, -0.011, "MES free acid", 195.24, "NaOH"),
    "bis-tris": (6.50, -0.017, "Bis-Tris base", 209.24, "HCl"),
    "pipes": (6.80, -0.0085, "PIPES free acid", 302.37, "NaOH"),
    "mops": (7.20, -0.015, "MOPS free acid", 209.26, "NaOH"),
    "hepes": (7.55, -0.014, "HEPES free acid", 238.30, "NaOH"),
    "tricine": (8.15, -0.021, "Tricine", 179.17, "NaOH"),
    "tris": (8.10, -0.028, "Tris base", 121.14, "HCl"),
    "bicine": (8.35, -0.018, "Bicine", 163.17, "NaOH"),
    "ches": (9.50, -0.018, "CHES", 207.29, "NaOH"),
    "caps": (10.40, -0.032, "CAPS", 221.32, "NaOH"),
    "glycine": (9.78, -0.025, "glycine", 75.07, "NaOH"),
    "acetate": (4.76, 0.0002, "acetic acid (glacial, 1.049 g/mL)", 60.05, "NaOH"),
    "phosphate": (7.20, -0.0028, "NaH2PO4 + Na2HPO4", 0.0, ""),
}
ALIASES = {"tris-hcl": "tris", "tris hcl": "tris", "bistris": "bis-tris", "pbs": "phosphate", "sodium phosphate":
           "phosphate", "acetic": "acetate", "sodium acetate": "acetate"}
NAH2PO4, NA2HPO4 = 119.98, 141.96            # anhydrous molar masses (g/mol)


def recipe(buffer: str, ph: float, concentration_mm: float, volume_ml: float, temperature_c: float = 25.0,
           pka: float | None = None, molar_mass: float | None = None) -> Report:
    key = ALIASES.get(str(buffer or "").strip().lower(), str(buffer or "").strip().lower())
    if key not in BUFFERS and pka is None:
        raise BiologyError(f"unknown buffer {buffer!r}: known ones are {', '.join(sorted(BUFFERS))}; or give its pKa "
                           "and molar mass")
    pka25, slope, form, mass, titrant = BUFFERS.get(key, (float(pka or 0), 0.0, buffer, float(molar_mass or 0),
                                                           "NaOH"))
    source = "CarlEgid's built-in table (approximate, I ≈ 0)"
    if pka is not None:
        pka25, source = float(pka), "the value given"
    if molar_mass:
        mass = float(molar_mass)
    ph, conc, volume, temp = float(ph), float(concentration_mm), float(volume_ml), float(temperature_c)
    if conc <= 0 or volume <= 0:
        raise BiologyError("the concentration and the volume must be positive")
    pka_t = pka25 + slope * (temp - 25.0)
    ratio = 10 ** (ph - pka_t)
    base_fraction = ratio / (1 + ratio)
    moles = conc / 1000.0 * volume / 1000.0
    report = Report()
    report.lines.append(f"{form.split(' (')[0]} buffer {conc:g} mM, pH {ph:g} at {temp:g} °C, {volume:g} mL:")
    report.lines.append(f"pKa(25 °C) = {pka25:g} from {source}; dpKa/dT = {slope:g}/°C -> pKa({temp:g} °C) = "
                        f"{pka_t:.3f}")
    report.lines.append(f"Henderson-Hasselbalch: [base]/[acid] = 10^(pH - pKa) = {ratio:.4g}; base form "
                        f"{100 * base_fraction:.1f} %, acid form {100 * (1 - base_fraction):.1f} %")
    if abs(ph - pka_t) > 1:
        report.lines.append(f"WARNING: pH {ph:g} is more than 1 unit from the pKa ({pka_t:.2f}): this buffer has little "
                            "capacity there; choose a buffer with a pKa closer to the pH.")
    if key == "phosphate":
        acid_mol, base_mol = moles * (1 - base_fraction), moles * base_fraction
        report.lines.append(f"weigh NaH2PO4 (anhydrous, {NAH2PO4} g/mol) {acid_mol * NAH2PO4 * 1000:.4g} mg and "
                            f"Na2HPO4 (anhydrous, {NA2HPO4} g/mol) {base_mol * NA2HPO4 * 1000:.4g} mg (hydrates: use "
                            "their own molar mass)")
    elif mass > 0:
        grams = moles * mass
        if titrant == "HCl":
            needed = moles * (1 - base_fraction)
            what = "HCl to protonate the base"
        else:
            needed = moles * base_fraction
            what = "NaOH to deprotonate the acid"
        report.lines.append(f"weigh {form} ({mass:g} g/mol): {grams * 1000:.4g} mg ({moles * 1000:.4g} mmol)"
                            + (f" = {grams / 1.049:.4g} mL" if key == "acetate" else ""))
        report.lines.append(f"theoretical {what}: {needed * 1000:.4g} mmol (e.g. {needed * 1000:.4g} mL of 1 M "
                            f"{titrant}); dissolve in ~80 % of the volume, titrate, then make up to {volume:g} mL")
    else:
        report.lines.append("no molar mass known: give molar_mass for the masses")
    report.lines.append("Adjust the final pH with a calibrated pH meter at the working temperature: tables and "
                        "activity effects leave an error of about 0.05-0.2 pH units.")
    report.rows = [{"buffer": key, "pH": ph, "temperature_C": temp, "pKa_T": pka_t, "base_fraction": base_fraction,
                    "mmol": moles * 1000}]
    return report
