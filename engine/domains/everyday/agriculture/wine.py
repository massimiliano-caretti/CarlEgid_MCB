"""
Must, wine and olive-oil maths (the chemistry is exact stoichiometry; conversions name their source). Shared with
the Chemistry agent for anything beyond these cellar calculations (analyses, titrations, spectra).

  must density     SG from °Brix (SG = 1 + Brix / (258.6 - 227.1 Brix / 258.2), the usual sucrose-solution fit,
                   about ±0.0005), Oechsle = (SG - 1) x 1000, Baumé = 145 (1 - 1 / SG); soluble solids g/L =
                   Brix x 10 x SG (definition of °Brix: g per 100 g)
  potential alcohol  % vol = sugar (g/L) / 16.83 (EEC Reg. 2676/90 tables kept by OIV-OENO 466-2012). The sugar is
                   the lab value when given; from °Brix it is estimated as (Brix - non-sugar solids) x 10 x SG with
                   2.5 °Brix of non-sugar solids by default (acids, minerals, phenolics: a typical value, the
                   lab analysis wins); the real yield depends on the yeast (16.5-17.2 g/L per % vol, AWRI)
  SO2              molecular SO2 = free SO2 / (1 + 10^(pH - 1.81)) (pKa1 of H2SO3 at 20 °C); free SO2 for a
                   molecular target; potassium metabisulphite K2S2O5 gives 57.6 % of its mass as SO2
                   (2 x 64.07 / 222.33); a solution of SO2 at c % (w/v) gives c g per 100 mL
  acidity          TA as tartaric = TA as sulphuric x 1.530 (75.04 / 49.04); tartaric acid addition raises TA
                   1:1; potassium bicarbonate lowers it by 0.75 g/L per g/L (75.04 / 100.12), calcium carbonate by
                   1.50 g/L per g/L (2 x 75.04 / 100.09); the legal limits of the EU oenological practices
                   (Reg. (EU) 2019/934) and of the appellation apply
  olive oil        yield % = oil kg / olives kg x 100; litres = kg / density (0.910-0.916 kg/L at 20 °C, Codex
                   STAN 33-1981; 0.915 used)
  maturity         olive maturity index (Jaén method, Uceda & Frías 1975): classes 0-7 of skin and flesh colour,
                   MI = sum(class x olives) / olives; grapes: °Brix / TA ratio
"""

from __future__ import annotations

from engine.domains.everyday.agriculture import AgricultureError

SUGAR_PER_PERCENT_VOL = 16.83
PKA1_SO2 = 1.81
KMBS_SO2_FRACTION = 2 * 64.066 / 222.32
TARTARIC_PER_SULPHURIC = 75.04 / 49.04
KHCO3_TA_PER_G = 75.04 / 100.115
CACO3_TA_PER_G = 2 * 75.04 / 100.087
OIL_DENSITY = 0.915
JAEN_CLASSES = ("0 intense green skin", "1 yellowish green skin", "2 green skin with reddish spots on less than "
                "half the fruit", "3 reddish or purple skin on more than half the fruit", "4 black skin, white flesh",
                "5 black skin, less than half the flesh purple", "6 black skin, more than half the flesh purple",
                "7 black skin, all the flesh purple")


def brix_to_sg(brix: float) -> float:
    if not 0 <= brix <= 45:
        raise AgricultureError("°Brix between 0 and 45")
    return 1 + brix / (258.6 - (brix / 258.2) * 227.1)


def sg_to_brix(sg: float) -> float:
    if not 0.99 <= sg <= 1.2:
        raise AgricultureError("specific gravity between 0.99 and 1.20")
    lo, hi = 0.0, 45.0
    for _ in range(60):                                   # monotonic: bisection
        mid = (lo + hi) / 2
        if brix_to_sg(mid) < sg:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def must(brix: float | None = None, sg: float | None = None, oechsle: float | None = None,
         baume: float | None = None, sugar_g_l: float | None = None, non_sugar_brix: float = 2.5) -> dict:
    """Every scale of a must from one reading, its sugar and potential alcohol."""
    notes = []
    if brix is None:
        if sg is None and oechsle is not None:
            sg = 1 + float(oechsle) / 1000
        if sg is None and baume is not None:
            sg = 145 / (145 - float(baume))
        if sg is None:
            if sugar_g_l is None:
                raise AgricultureError("give °Brix, SG, Oechsle, Baumé or the sugar in g/L")
        else:
            brix = sg_to_brix(float(sg))
    if brix is not None:
        sg = brix_to_sg(float(brix))
    result = {}
    if brix is not None:
        result.update({"brix": round(brix, 2), "sg": round(sg, 4), "oechsle": round((sg - 1) * 1000, 1),
                       "baume": round(145 * (1 - 1 / sg), 2), "soluble_solids_g_l": round(brix * 10 * sg, 1)})
    if sugar_g_l is None:
        sugar = max(brix - non_sugar_brix, 0) * 10 * sg
        notes.append(f"sugar estimated from °Brix minus {non_sugar_brix} °Brix of non-sugar solids (the lab sugar "
                     "value is more precise)")
    else:
        sugar = float(sugar_g_l)
        notes.append("sugar from the laboratory value given")
    result["sugar_g_l"] = round(sugar, 1)
    result["potential_alcohol_vol"] = round(sugar / SUGAR_PER_PERCENT_VOL, 2)
    notes.append("potential alcohol = sugar / 16.83 g/L per % vol (EEC 2676/90 tables, OIV-OENO 466-2012); the "
                 "yeast yields 16.5-17.2 g/L per % vol (AWRI)")
    result["notes"] = notes
    return result


def molecular_so2(free_mg_l: float, ph: float) -> float:
    return float(free_mg_l) / (1 + 10 ** (float(ph) - PKA1_SO2))


def so2(volume_l: float, ph: float, free_now_mg_l: float = 0.0, target_free_mg_l: float | None = None,
        target_molecular_mg_l: float | None = None, solution_percent: float | None = None) -> dict:
    """SO2 addition: free SO2 for a molecular target at the wine's pH, grams of K2S2O5 or mL of a solution."""
    if target_free_mg_l is None:
        if target_molecular_mg_l is None:
            raise AgricultureError("give the target free SO2 (mg/L) or the molecular SO2 target (mg/L, the user's "
                                   "choice: commonly 0.5-0.8)")
        target_free_mg_l = float(target_molecular_mg_l) * (1 + 10 ** (float(ph) - PKA1_SO2))
    add_mg_l = max(float(target_free_mg_l) - float(free_now_mg_l), 0.0)
    grams_so2 = add_mg_l * float(volume_l) / 1000
    result = {"ph": float(ph), "target_free_mg_l": round(target_free_mg_l, 1),
              "molecular_at_target_mg_l": round(molecular_so2(target_free_mg_l, ph), 3),
              "molecular_now_mg_l": round(molecular_so2(free_now_mg_l, ph), 3),
              "add_free_so2_mg_l": round(add_mg_l, 1), "so2_grams": round(grams_so2, 2),
              "potassium_metabisulphite_g": round(grams_so2 / KMBS_SO2_FRACTION, 2)}
    if solution_percent:
        result["solution_ml"] = round(grams_so2 / float(solution_percent) * 100, 1)
    result["notes"] = ["molecular SO2 = free / (1 + 10^(pH - 1.81)) (pKa 1.81 at 20 °C)",
                       "K2S2O5 yields 57.6 % SO2 by mass (stoichiometric); part of the addition binds: measure the "
                       "free SO2 again after a day",
                       "total SO2 must stay within the EU limits for the wine category (Reg. (EU) 2019/934, Annex "
                       "I B) and the appellation's rules"]
    return result


def acidity(volume_l: float, ta_now_g_l: float, ta_target_g_l: float, expressed_as: str = "tartaric",
            deacidifier: str = "potassium_bicarbonate") -> dict:
    """Tartaric acid to add, or potassium bicarbonate / calcium carbonate to remove acidity (stoichiometric)."""
    factor = TARTARIC_PER_SULPHURIC if expressed_as.startswith("sulph") or expressed_as.startswith("sulf") else 1.0
    now, target = float(ta_now_g_l) * factor, float(ta_target_g_l) * factor
    delta = target - now
    result = {"ta_now_tartaric_g_l": round(now, 2), "ta_target_tartaric_g_l": round(target, 2)}
    if factor != 1.0:
        result["conversion"] = "TA as tartaric = TA as sulphuric x 1.530"
    if delta >= 0:
        result.update({"action": "acidify", "tartaric_acid_g_l": round(delta, 2),
                       "tartaric_acid_kg": round(delta * float(volume_l) / 1000, 3)})
    else:
        per_g = KHCO3_TA_PER_G if deacidifier.startswith("potassium") else CACO3_TA_PER_G
        grams_l = -delta / per_g
        result.update({"action": "deacidify", "deacidifier": deacidifier, "g_l": round(grams_l, 2),
                       "kg": round(grams_l * float(volume_l) / 1000, 3),
                       "stoichiometry": f"1 g/L lowers TA by {per_g:.3f} g/L as tartaric"})
    result["notes"] = ["stoichiometric values: tartrate precipitation and buffering change the measured result; "
                       "make a bench trial first",
                       "acidification / deacidification limits: EU oenological practices (Reg. (EU) 2019/934) and "
                       "the appellation's rules"]
    return result


def oil_yield(olives_kg: float, oil_kg: float | None = None, oil_l: float | None = None,
              yield_percent: float | None = None, density: float = OIL_DENSITY) -> dict:
    """Oil yield (resa) from two of: olives, oil (kg or L), yield %."""
    if oil_kg is None and oil_l is not None:
        oil_kg = float(oil_l) * density
    if oil_kg is None and yield_percent is not None:
        oil_kg = float(olives_kg) * float(yield_percent) / 100
    if oil_kg is None or not olives_kg:
        raise AgricultureError("give the olives (kg) and the oil (kg or L) or the expected yield (%)")
    return {"olives_kg": float(olives_kg), "oil_kg": round(oil_kg, 2), "oil_l": round(oil_kg / density, 2),
            "yield_percent": round(oil_kg / float(olives_kg) * 100, 2),
            "olives_per_litre_kg": round(float(olives_kg) / (oil_kg / density), 2),
            "note": f"density {density} kg/L (Codex STAN 33-1981: 0.910-0.916 at 20 °C)"}


def olive_maturity(counts: list[int]) -> dict:
    """Jaén maturity index from the number of olives in classes 0..7 (a sample of 100 is the method's)."""
    if len(counts) != 8 or any(int(c) < 0 for c in counts):
        raise AgricultureError("eight counts: olives in classes 0-7 (Jaén method)")
    total = sum(int(c) for c in counts)
    if total == 0:
        raise AgricultureError("no olives counted")
    index = sum(i * int(c) for i, c in enumerate(counts)) / total
    return {"maturity_index": round(index, 2), "olives": total, "classes": list(JAEN_CLASSES),
            "method": "Jaén index (Uceda & Frías 1975): sum(class x olives) / olives; sample 100 olives at random "
                      "around the canopy",
            "note": "the harvest window for the cultivar and the oil style is the producer's choice (many oils are "
                    "picked with the index between 2 and 4)" if index else ""}


def grape_ripeness(brix: float, ta_g_l: float, ph: float | None = None) -> dict:
    if ta_g_l <= 0:
        raise AgricultureError("titratable acidity must be positive (g/L as tartaric)")
    result = {"brix": float(brix), "ta_g_l": float(ta_g_l), "brix_ta_ratio": round(float(brix) / float(ta_g_l), 2)}
    if ph is not None:
        result["ph"] = float(ph)
    result["potential_alcohol_vol"] = must(brix=float(brix))["potential_alcohol_vol"]
    return result


def chaptalisation_need(volume_l: float, delta_vol: float, concentrate_sugar_g_l: float,
                        must_sugar_g_l: float = 0.0) -> dict:
    """Litres of rectified concentrated must (RCM) to raise the potential alcohol by delta % vol."""
    sugar = float(delta_vol) * SUGAR_PER_PERCENT_VOL
    room = float(concentrate_sugar_g_l) - float(must_sugar_g_l) - sugar
    if room <= 0:
        raise AgricultureError("the concentrate must be sweeter than the must after the increase")
    litres = float(volume_l) * sugar / room
    return {"sugar_increase_g_l": round(sugar, 1), "rcm_litres": round(litres, 1),
            "final_volume_l": round(float(volume_l) + litres, 1),
            "rule": "sugar mass balance: V_rcm = V x s / (S_rcm - s0 - s), s = delta % vol x 16.83 g/L, s0 = the "
                    "must's sugar",
            "note": "enrichment is regulated (EU zones, maximum increase, allowed products: in Italy sucrose is not "
                    "allowed, only concentrated / rectified concentrated must)"}
