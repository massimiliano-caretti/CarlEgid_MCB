"""The ChemComputeTool tool."""

from __future__ import annotations

import asyncio
from typing import Callable


from engine.core.i18n import msg
from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.compute_catalogue import CATALOGUE
from engine.domains.framework.domain_tool import DomainTool
from engine.domains.framework.operation_specs import catalogue_answer, function_catalogue
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.science.chemistry.tools.common import ERRORS, _call, _result


# --------------------------------------------------------------------------- #
# chem_compute
# --------------------------------------------------------------------------- #

def _operations() -> dict[str, Callable]:
    from engine.domains.science.chemistry import equilibria as eq
    from engine.domains.science.chemistry import formula as fm
    from engine.domains.science.chemistry import physical as ph
    from engine.domains.science.chemistry import stats as st
    from engine.domains.science.chemistry.elements import WEIGHTS_SOURCE, element

    def element_info(symbol: str) -> dict:
        return {**element(symbol).to_dict(), "source": WEIGHTS_SOURCE}

    def pka_table() -> dict:
        return {"source": eq.PKA_SOURCE, "systems": {name: {"pka": list(pkas), "z0": z0, "species": list(species)}
                                                    for name, (pkas, z0, species) in eq.LIBRARY.items()}}

    def potentials_table() -> dict:
        return {"source": ph.POTENTIALS_SOURCE, "couples": {k: {"E0_V": e, "n": n}
                                                            for k, (e, n) in ph.STANDARD_POTENTIALS.items()}}

    def round_value(value: float, uncertainty: float | None = None, figures: int = 2) -> dict:
        if uncertainty is None:
            return {"value": st.round_sig(float(value), figures)}
        return st.round_to_uncertainty(float(value), float(uncertainty), figures)

    return {
        # general / inorganic
        "molar_mass": fm.molar_mass, "element": element_info, "balance": fm.balance,
        "oxidation_states": fm.oxidation_states, "limiting_reagent": fm.limiting_reagent,
        # mass spectrometry
        "exact_mass": fm.exact_mass, "isotope_pattern": fm.isotope_pattern, "formula_from_mass": fm.formulas_from_mass,
        # solution equilibria and titrations
        "ph": eq.solve_ph, "speciation": eq.speciation, "solubility": eq.solubility, "buffer": eq.buffer_recipe,
        "titration_acid_base": eq.titration_acid_base, "titration_redox": eq.titration_redox,
        "titration_precipitation": eq.titration_precipitation,
        "titration_complexometric": eq.titration_complexometric, "end_point": eq.end_point, "titre": eq.titre,
        "pka_table": pka_table,
        # statistics, calibration, validation, uncertainty
        "describe": st.describe, "linear_fit": st.linear_fit, "calibration": st.calibration,
        "standard_addition": st.standard_addition, "mandel": st.mandel_test, "grubbs": st.grubbs, "dixon": st.dixon,
        "cochran": st.cochran, "t_test": st.t_test, "f_test": st.f_test, "anova": st.anova, "recovery": st.recovery,
        "control_chart": st.control_chart, "bland_altman": st.bland_altman, "uncertainty": st.uncertainty_budget,
        "round": round_value,
        # physical chemistry
        "ideal_gas": ph.ideal_gas, "van_der_waals": ph.van_der_waals, "combined_gas": ph.combined_gas,
        "gibbs": ph.gibbs, "hess": ph.hess, "reaction_from_formation": ph.reaction_from_formation,
        "vant_hoff": ph.vant_hoff, "clausius_clapeyron": ph.clausius_clapeyron, "rate_law": ph.rate_law,
        "arrhenius": ph.arrhenius, "cell": ph.cell, "nernst": ph.nernst, "potentials_table": potentials_table,
        "colligative": ph.colligative, "molar_mass_from_freezing": ph.molar_mass_from_freezing,
        "beer_lambert": ph.beer_lambert, "multicomponent": ph.multicomponent,
        # laboratory helpers, environmental / water
        "prepare_solution": ph.prepare_solution, "dilution": ph.dilution, "dilution_series": ph.dilution_series,
        "convert_concentration": ph.convert_concentration, "water_hardness": ph.water_hardness,
        "drinking_water_limits": ph.drinking_water_limits,
    }


COMPUTE_OPERATIONS = (
    "molar_mass", "element", "balance", "oxidation_states", "limiting_reagent", "exact_mass", "isotope_pattern",
    "formula_from_mass", "ph", "speciation", "solubility", "buffer", "titration_acid_base", "titration_redox",
    "titration_precipitation", "titration_complexometric", "end_point", "titre", "pka_table", "describe",
    "linear_fit", "calibration", "standard_addition", "mandel", "grubbs", "dixon", "cochran", "t_test", "f_test",
    "anova", "recovery", "control_chart", "bland_altman", "uncertainty", "round", "ideal_gas", "van_der_waals",
    "combined_gas", "gibbs", "hess", "reaction_from_formation", "vant_hoff", "clausius_clapeyron", "rate_law",
    "arrhenius", "cell", "nernst", "potentials_table", "colligative", "molar_mass_from_freezing", "beer_lambert",
    "multicomponent", "prepare_solution", "dilution", "dilution_series", "convert_concentration", "water_hardness",
    "drinking_water_limits",
)


class ChemComputeTool(DomainTool):
    name = "chem_compute"
    group = "science"
    read_only = True                    # computes only, in CarlEgid's process: no file written, nothing sent
    description = (
        "Chemistry computed by CarlEgid's code (deterministic, offline; never estimate these yourself): formulas, "
        "molar masses, balancing, oxidation states, limiting reagent, exact masses, isotope patterns, formulas from "
        "an accurate mass; pH and speciation, solubility, buffers, simulated titration curves, end points; lab "
        "statistics (calibration with LOD / LOQ, outlier tests, t / F tests, ANOVA, control charts, GUM uncertainty "
        "budgets checked by Monte Carlo); gas laws, thermochemistry, kinetics, electrochemistry, colligative "
        "properties, Beer-Lambert, solution preparation, concentration units, water hardness, EU drinking-water "
        "limits. operation + args (that operation's keyword arguments, no others). Common: molar_mass {text}; "
        "balance {equation: 'Fe + O2 -> Fe2O3'}; ph {systems: [{system: 'acetic', conc}], cations, anions}; "
        "calibration {x, y, unknowns}; ideal_gas {pressure, volume, amount, temperature: one missing, units as "
        "'1 atm', '25 °C'}. Every operation's arguments: operation='catalogue' with args {operation: '<name>'}. "
        "Results carry their assumptions and, where a second method exists, a check. Writes nothing. The user's "
        "data files: chem_analyze; charts: chem_plot."
    )
    input_schema = {"type": "object", "properties": {
        "operation": {"type": "string", "enum": [CATALOGUE, *COMPUTE_OPERATIONS],
                      "description": "The computation ('catalogue': the arguments of one operation)"},
        "args": {"type": "object", "description": "The operation's keyword arguments (operation='catalogue')"}},
        "required": ["operation"]}
    operations = function_catalogue(_operations)
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        return msg("Chemistry computation: {operation}", operation=str(arguments.get("operation") or ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        operation = str(arguments.get("operation") or "").strip().lower()
        if operation == CATALOGUE:
            return ToolResult(catalogue_answer(self, arguments.get("args")))
        functions = _operations()
        if operation not in functions:
            return ToolResult.failure(f"unknown operation {operation!r}: one of {', '.join(COMPUTE_OPERATIONS)}")
        args = arguments.get("args") if isinstance(arguments.get("args"), dict) else {}
        await context.status(msg("Chemistry: computing {operation}", operation=operation.replace("_", " ")))
        try:
            data = await asyncio.to_thread(_call, functions[operation], args)
        except ERRORS as exc:
            return ToolResult.failure(f"not computed: {exc}")
        return _result(f"chem {operation}", data)
