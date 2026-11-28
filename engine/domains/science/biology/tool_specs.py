"""
Descriptions, input schemas and operation catalogues of the Biology tools (engine/domains/science/biology/tools/),
read by the strict argument check and by find_tools (engine/tools/framework/operations.py). The tools are FLAT: the
discriminator (mode / action / model / source) sits next to the other first-level arguments, and each operation's
spec names the arguments it requires (and, for bio_population_model, the shape of its params).

Lists of numbers read with tools._numbers() accept a JSON array or a text such as "1, 2; 3" (NUMBER_LIST).
"""

from __future__ import annotations

from engine.domains.framework.operation_specs import obj
from engine.tools.framework.operations import OperationSpec

OUTPUT_FILES = "a chart SVG and a CSV table as new files in the chat's outputs folder"


def num(description: str, **extra) -> dict:
    return {"type": "number", "description": description, **extra}


def integer(description: str, **extra) -> dict:
    return {"type": "integer", "description": description, **extra}


def text(description: str, **extra) -> dict:
    return {"type": "string", "description": description, **extra}


def flag(description: str, **extra) -> dict:
    return {"type": "boolean", "description": description, **extra}


def numbers(description: str) -> dict:
    """A list of numbers: a JSON array or a text like '1, 2, 3' (tools._numbers)."""
    return {"type": ["array", "string"], "items": {"type": "number"},
            "description": description + " (a JSON array or a text like '1, 2, 3')"}


def number_map(description: str) -> dict:
    """{name: number}; values are read with float(), so numeric texts are accepted too."""
    return {"type": "object", "description": description,
            "additionalProperties": {"type": ["number", "string"], "description": "A number"}}


def flat(required: tuple[str, ...] = (), summary: str = "", properties: dict | None = None) -> OperationSpec:
    return OperationSpec(summary, obj(properties or {}, required))


PATH_READ = text("The input file (absolute, or relative to the project / working folder); it is only read")

# --------------------------------------------------------------------------- #
# bio_enzyme_kinetics
# --------------------------------------------------------------------------- #

KINETICS_DESCRIPTION = (
    "Fits enzyme kinetics to measured initial rates with CarlEgid's code (non-linear least squares, "
    "Levenberg-Marquardt). mode 'michaelis_menten': Vmax and Km with SE and 95% CI, an optional Hill fit compared by "
    "AICc (hill), kcat and kcat/Km when enzyme_conc is given, and the Lineweaver-Burk estimate for comparison only. "
    "mode 'inhibition': rates at two or more inhibitor concentrations (including 0); competitive, uncompetitive, "
    "noncompetitive and mixed models fitted and ranked by AICc (the best model is a hypothesis about the mechanism). "
    "substrate, rate and inhibitor are parallel lists, one value per measurement. Returns the report and writes "
    f"{OUTPUT_FILES} (data and fitted values). Offline.")
KINETICS_SCHEMA = {"type": "object", "properties": {
    "mode": text("What to fit", enum=["michaelis_menten", "inhibition"], default="michaelis_menten"),
    "substrate": numbers("Substrate concentration of each measurement ([S], >= 0, unit of substrate_unit)"),
    "rate": numbers("Initial rate of each measurement (unit of rate_unit)"),
    "inhibitor": numbers("Inhibitor concentration of each measurement (mode inhibition; 0 for the uninhibited ones)"),
    "enzyme_conc": num("Enzyme concentration [E] for kcat = Vmax / [E] (mode michaelis_menten; same concentration "
                       "basis as the rate)"),
    "hill": flag("Also fit the Hill equation and compare it with Michaelis-Menten by AICc (mode michaelis_menten)",
                 default=False),
    "substrate_unit": text("Unit of the substrate values, e.g. mM (chart label; mode michaelis_menten)"),
    "rate_unit": text("Unit of the rates, e.g. µM/min (chart label; mode michaelis_menten)")},
    "required": ["substrate", "rate"]}
KINETICS_SPECS = {
    "michaelis_menten": flat(("substrate", "rate"), "Michaelis-Menten (and optional Hill) fit: Vmax, Km, kcat"),
    "inhibition": flat(("substrate", "inhibitor", "rate"), "Inhibition models ranked by AICc"),
}

# --------------------------------------------------------------------------- #
# bio_buffer
# --------------------------------------------------------------------------- #

BUFFER_DESCRIPTION = (
    "Recipe for a biological buffer by the Henderson-Hasselbalch equation, with the pKa corrected to temperature_c "
    "by a linear dpKa/dT, computed by CarlEgid's code. Built-in approximate table (values near zero ionic strength): "
    "MES, Bis-Tris, PIPES, MOPS, HEPES, Tricine, Tris, Bicine, CHES, CAPS, glycine, acetate, phosphate (aliases such "
    "as Tris-HCl, PBS); another buffer needs pka (and molar_mass for the masses). Returns the base / acid ratio, the "
    "mass to weigh (phosphate: both sodium salts) and the theoretical NaOH or HCl amount, with a warning when the pH "
    "is more than 1 unit from the pKa. Tables and activity effects leave about 0.05-0.2 pH units of error: the final "
    "pH is adjusted with a calibrated pH meter. Writes no files; offline.")
BUFFER_SCHEMA = {"type": "object", "properties": {
    "buffer": text("Buffer name (e.g. HEPES, Tris, phosphate; case-insensitive), or any name when pka is given"),
    "ph": num("Target pH"),
    "concentration_mm": num("Total buffer concentration, mM (> 0)"),
    "volume_ml": num("Final volume, mL (> 0)"),
    "temperature_c": num("Working temperature, °C (the pKa is corrected to it)", default=25.0),
    "pka": num("pKa at 25 °C; replaces the table's value (needed for a buffer not in the table)"),
    "molar_mass": num("Molar mass of the form weighed, g/mol; replaces the table's value")},
    "required": ["buffer", "ph", "concentration_mm", "volume_ml"]}

# --------------------------------------------------------------------------- #
# bio_assay
# --------------------------------------------------------------------------- #

ASSAY_DESCRIPTION = (
    "Laboratory assay calculations by CarlEgid's code. mode 'standard_curve': standards (concentrations, signals) "
    "fitted with a line (e.g. Bradford / BCA in their linear range) or a four-parameter logistic ('4pl', ELISA; at "
    "least 5 standards above 0), the blank subtracted, unknown signals read back on the curve and multiplied by the "
    "dilution factor; values outside the standards are flagged as extrapolated. mode 'densitometry': Western blot "
    "lanes, target / loading-control ratio and fold change relative to the control lane (valid only for unsaturated "
    f"bands). A standard curve writes {OUTPUT_FILES} (the CSV lists the unknowns). Offline.")
LANE = {"type": "object", "properties": {
    "lane": {"type": ["string", "integer"], "description": "Lane name (its position when absent)"},
    "target": num("Band intensity of the target protein"),
    "loading": num("Band intensity of the loading control (> 0)")}, "required": ["loading"]}
ASSAY_SCHEMA = {"type": "object", "properties": {
    "mode": text("What to compute", enum=["standard_curve", "densitometry"], default="standard_curve"),
    "concentrations": numbers("Concentrations of the standards (mode standard_curve)"),
    "signals": numbers("Signal of each standard (absorbance, fluorescence...; same order as concentrations)"),
    "unknowns": numbers("Signals of the unknown samples to read on the curve"),
    "model": text("Curve model: linear, or 4pl (four-parameter logistic); any other value fits a line",
                  default="linear"),
    "dilution": num("Dilution factor the unknowns' results are multiplied by", default=1),
    "blank": num("Blank signal subtracted from every signal", default=0),
    "unit": text("Concentration unit (labels only), e.g. µg/mL"),
    "lanes": {"type": "array", "items": LANE, "description": "Western blot lanes (mode densitometry)"},
    "control": text("Name of the reference lane for the fold change (the first lane when absent)")}}
ASSAY_SPECS = {
    "standard_curve": flat(("concentrations", "signals"), "Linear or 4PL standard curve with unknowns read back"),
    "densitometry": flat(("lanes",), "Western blot densitometry: normalised ratios and fold changes"),
}

# --------------------------------------------------------------------------- #
# bio_growth
# --------------------------------------------------------------------------- #

GROWTH_DESCRIPTION = (
    "Microbial growth by CarlEgid's code. mode 'curve': OD or counts over time -> mu_max (steepest sliding-window "
    "regression slope of ln(value - blank)), doubling time, lag time (tangent method) and a modified Gompertz fit "
    "(Zwietering 1990); at least 5 time points. mode 'generation': number of generations and generation time from "
    "n0, n and elapsed. mode 'cfu': CFU per mL (or per unit) from plate counts: the plates inside the countable "
    "range (setting biology.colony_range, 30-300 unless configured) give sum(colonies) / sum(volume x dilution); "
    "plates outside it are reported, TNTC accepted, and with no countable plate the result is labelled an estimate. "
    f"A curve writes {OUTPUT_FILES}. Offline.")
PLATE = {"type": "object", "properties": {
    "colonies": {"type": ["number", "string"], "description": "Colonies counted, or 'TNTC' (too numerous to count)"},
    "dilution": {"type": ["number", "string"],
                 "description": "Dilution of the plated suspension: 1e-5, '10^-5', '1:100000' or 100000"},
    "volume_ml": num("Volume plated, mL (> 0)"),
    "volume": num("Same as volume_ml (used when volume_ml is absent)")}, "required": ["colonies", "dilution"]}
GROWTH_SCHEMA = {"type": "object", "properties": {
    "mode": text("What to compute", enum=["curve", "generation", "cfu"], default="curve"),
    "times": numbers("Sampling times (mode curve), in time_unit"),
    "values": numbers("OD or cell counts at each time (mode curve)"),
    "blank": num("Blank OD subtracted from every value (mode curve)", default=0),
    "window": integer("Points in the sliding regression window (mode curve; >= 3, chosen from the data when "
                      "absent)"),
    "time_unit": text("Time unit of times / elapsed (labels and rates per unit)", default="h"),
    "n0": num("Initial cell number or density (mode generation, > 0)"),
    "n": num("Final cell number or density (mode generation, > n0)"),
    "elapsed": num("Time between n0 and n, in time_unit (mode generation, > 0)"),
    "plates": {"type": "array", "items": PLATE, "description": "Plate counts (mode cfu)"},
    "unit": text("What the CFU are per (mode cfu), e.g. mL or g", default="mL")}}
GROWTH_SPECS = {
    "curve": flat(("times", "values"), "Growth curve: mu_max, doubling time, lag, Gompertz fit"),
    "generation": flat(("n0", "n", "elapsed"), "Generations and generation time from N0, N and the time"),
    "cfu": flat(("plates",), "CFU per mL (or g) from the plates in the countable range"),
}

# --------------------------------------------------------------------------- #
# bio_antibiogram
# --------------------------------------------------------------------------- #

ANTIBIOGRAM_DESCRIPTION = (
    "Antimicrobial susceptibility read by CarlEgid's code against breakpoints the user supplies (CarlEgid ships no "
    "breakpoint table). mode 'interpret': the results of one organism (MIC in mg/L, censored values such as '<=0.25' "
    "handled, or zone diameter in mm) categorised S / I / R by the EUCAST definitions, using the breakpoints in the "
    "call, else breakpoints_file, else the setting biology.breakpoints_file (CSV columns organism, antibiotic, mic_s, "
    "mic_r, zone_s, zone_r, version); the most specific organism row is used (species, genus, Enterobacterales, then "
    "a row without organism). mode 'mic_series': the MIC of a broth dilution series (lowest concentration without "
    "growth; skipped wells flagged). A laboratory categorisation, not a therapy choice. Reads the breakpoint file "
    "only; writes no files; offline.")
RESULT = {"type": "object", "properties": {
    "antibiotic": text("Antibiotic name as in the breakpoint table"),
    "mic": {"type": ["number", "string"], "description": "MIC, mg/L (e.g. 0.5, '<=0.25', '>32')"},
    "zone_mm": {"type": ["number", "string"], "description": "Inhibition-zone diameter, mm (used when mic is absent)"}},
    "required": ["antibiotic"]}
BREAKPOINT_VALUE = {"type": ["number", "string"]}
BREAKPOINT = {"type": "object", "properties": {
    "organism": text("Organism or group the row applies to (empty: any organism)"),
    "antibiotic": text("Antibiotic name"),
    "mic_s": {**BREAKPOINT_VALUE, "description": "MIC S breakpoint, mg/L: S when MIC <= it"},
    "mic_r": {**BREAKPOINT_VALUE, "description": "MIC R breakpoint, mg/L: R when MIC > it"},
    "zone_s": {**BREAKPOINT_VALUE, "description": "Zone S breakpoint, mm: S when zone >= it"},
    "zone_r": {**BREAKPOINT_VALUE, "description": "Zone R breakpoint, mm: R when zone < it"},
    "version": text("Breakpoint table version, e.g. EUCAST v15.0 (stated in the answer)")}}
ANTIBIOGRAM_SCHEMA = {"type": "object", "properties": {
    "mode": text("What to do", enum=["interpret", "mic_series"], default="interpret"),
    "organism": text("Organism of the isolate (mode interpret), e.g. Escherichia coli"),
    "results": {"type": "array", "items": RESULT, "description": "Measured results (mode interpret)"},
    "breakpoints": {"type": "array", "items": BREAKPOINT,
                    "description": "Breakpoint rows given in the call (instead of a breakpoint file)"},
    "breakpoints_file": text("Breakpoint table CSV (organism, antibiotic, mic_s, mic_r, zone_s, zone_r, version); "
                             "the setting biology.breakpoints_file is used when absent"),
    "concentrations": numbers("Concentrations of the dilution series, mg/L (mode mic_series)"),
    "growth": {"type": "array", "items": {"type": "boolean"},
               "description": "Visible growth at each concentration, true / false (mode mic_series)"}}}
ANTIBIOGRAM_SPECS = {
    "interpret": flat(("results",), "S / I / R categories of MICs or zone diameters with the given breakpoints"),
    "mic_series": flat(("concentrations", "growth"), "MIC of a broth dilution series"),
}

# --------------------------------------------------------------------------- #
# bio_genetics
# --------------------------------------------------------------------------- #

GENETICS_DESCRIPTION = (
    "Classical and population genetics by CarlEgid's code (deterministic; drift uses seeded random sampling, "
    "reproducible with the same seed). mode 'cross': Mendelian cross of two genotypes (e.g. AaBb x Aabb, up to 6 "
    "genes, independent assortment) with genotype and phenotype ratios as fractions; 'chi_square': Pearson "
    "goodness of fit of observed counts to a ratio; 'hardy_weinberg': allele frequencies, chi-square and the exact "
    "test (Wigginton 2005) from AA, Aa, aa counts; 'map_distance': Haldane and Kosambi map distances (cM) from a "
    "recombination frequency or recombinants / total; 'drift': Wright-Fisher replicate populations; 'selection': "
    "allele frequency over generations under genotype fitnesses. Each mode's required arguments: find_tools "
    f"'bio_genetics <mode>'. drift and selection write {OUTPUT_FILES}. Offline.")
GENETICS_SCHEMA = {"type": "object", "properties": {
    "mode": text("What to compute", enum=["cross", "chi_square", "hardy_weinberg", "map_distance", "drift",
                                          "selection"]),
    "parent1": text("Genotype of parent 1, two letters per gene (e.g. AaBb; mode cross)"),
    "parent2": text("Genotype of parent 2, same genes in the same order (mode cross)"),
    "dominance": text("Dominance (mode cross): complete, incomplete or codominant (the last two both show every "
                      "genotype as a phenotype); any other value is treated as complete", default="complete"),
    "observed": numbers("Observed counts per class (mode chi_square)"),
    "ratio": {"type": ["string", "array"], "items": {"type": "number"},
              "description": "Expected ratio, e.g. '9:3:3:1' or [9, 3, 3, 1] (mode chi_square)"},
    "labels": {"type": "array", "items": {"type": "string"}, "description": "Class names (mode chi_square)"},
    "AA": integer("Count of homozygous AA (mode hardy_weinberg)", default=0),
    "Aa": integer("Count of heterozygous Aa (mode hardy_weinberg)", default=0),
    "aa": integer("Count of homozygous aa (mode hardy_weinberg)", default=0),
    "recombination": num("Recombination frequency, 0-0.5 (mode map_distance)"),
    "recombinants": integer("Recombinant offspring (mode map_distance, with total)"),
    "total": integer("Total offspring (mode map_distance, with recombinants)"),
    "population": integer("Population size N, >= 1 (mode drift)"),
    "p0": num("Starting frequency of allele A, 0-1 (modes drift, selection)", default=0.5),
    "generations": integer("Generations simulated, >= 1 (modes drift, selection)"),
    "replicates": integer("Replicate populations (mode drift)", default=10),
    "seed": integer("Random seed (mode drift)", default=1),
    "w_AA": num("Fitness of AA (mode selection)", default=1),
    "w_Aa": num("Fitness of Aa (mode selection)", default=1),
    "w_aa": num("Fitness of aa (mode selection)", default=1)}, "required": ["mode"]}
GENETICS_SPECS = {
    "cross": flat(("parent1", "parent2"), "Mendelian cross: offspring genotype and phenotype ratios"),
    "chi_square": flat(("observed", "ratio"), "Chi-square goodness of fit to an expected ratio"),
    "hardy_weinberg": flat((), "Hardy-Weinberg equilibrium from AA, Aa, aa counts (chi-square + exact test)"),
    "map_distance": flat((), "Map distance (Haldane, Kosambi) from recombination, or recombinants + total"),
    "drift": flat(("population", "generations"), "Wright-Fisher genetic drift in replicate populations"),
    "selection": flat(("generations",), "Allele frequency under selection (w_AA, w_Aa, w_aa)"),
}

# --------------------------------------------------------------------------- #
# bio_population_model
# --------------------------------------------------------------------------- #

MODEL_DESCRIPTION = (
    "Population and epidemic models by CarlEgid's code: model 'logistic', 'lotka_volterra' (predator-prey), "
    "'competition' (Lotka-Volterra competition with the isocline outcome), 'sir' and 'seir' simulated with "
    "fixed-step RK4 from t = 0 to t_end (deterministic; for SIR / SEIR: R0, epidemic peak, final size), or "
    "'epi_measures' (attack rate, incidence rate, prevalence, case fatality ratio with Wilson 95% intervals, "
    "herd-immunity threshold) without a simulation. The model's numbers go in params; each model's parameter names: "
    f"find_tools 'bio_population_model <model>'. Simulations write {OUTPUT_FILES} (the trajectories). Offline.")


def _params(names: dict[str, str], required: bool = True) -> dict:
    properties = {name: num(description) for name, description in names.items()}
    schema = obj(properties, list(names) if required else ())
    return {**schema, "description": "The model's parameters"}


SIMULATION = ("params", "t_end")
MODEL_SPECS = {
    "logistic": flat(SIMULATION, "dN/dt = r N (1 - N/K)", {"params": _params({
        "N0": "Initial population", "r": "Intrinsic growth rate, per time_unit", "K": "Carrying capacity"})}),
    "lotka_volterra": flat(SIMULATION, "Predator-prey: dx/dt = alpha x - beta x y; dy/dt = delta x y - gamma y",
                           {"params": _params({
                               "prey0": "Initial prey", "predator0": "Initial predators",
                               "alpha": "Prey growth rate", "beta": "Predation rate",
                               "delta": "Predator growth per prey eaten", "gamma": "Predator death rate"})}),
    "competition": flat(SIMULATION, "Two-species Lotka-Volterra competition", {"params": _params({
        "N1": "Initial species 1", "N2": "Initial species 2", "r1": "Growth rate of species 1",
        "r2": "Growth rate of species 2", "K1": "Carrying capacity of species 1", "K2": "Carrying capacity of "
        "species 2", "a12": "Effect of species 2 on species 1", "a21": "Effect of species 1 on species 2"})}),
    "sir": flat(SIMULATION, "SIR epidemic (R0 = beta / gamma)", {"params": _params({
        "S0": "Initial susceptible", "I0": "Initial infectious", "R0": "Initial recovered (not the reproduction "
        "number)", "beta": "Transmission rate, per time_unit", "gamma": "Recovery rate, per time_unit (> 0)"})}),
    "seir": flat(SIMULATION, "SEIR epidemic with incubation rate sigma", {"params": _params({
        "S0": "Initial susceptible", "E0": "Initial exposed", "I0": "Initial infectious",
        "R0": "Initial recovered (not the reproduction number)", "beta": "Transmission rate, per time_unit",
        "sigma": "Incubation rate (1 / mean latent period)", "gamma": "Recovery rate, per time_unit (> 0)"})}),
    "epi_measures": flat(("params",), "Epidemiological measures from counts (give the pairs you have)",
                         {"params": _params({
                             "new_cases": "New cases (attack rate with population, rate with person_time)",
                             "population": "Population at risk", "person_time": "Person-time at risk",
                             "existing_cases": "Existing cases (prevalence, with population)",
                             "deaths": "Deaths among the new cases (case fatality ratio)",
                             "r0": "Basic reproduction number (herd-immunity threshold)",
                             "beta": "Transmission rate (R0 = beta / gamma, with gamma)", "gamma": "Recovery rate"},
                             required=False)}),
}
MODEL_SCHEMA = {"type": "object", "properties": {
    "model": text("The model", enum=list(MODEL_SPECS)),
    "params": {**number_map("The model's parameters by name (each model's names: find_tools "
                            "'bio_population_model <model>'), e.g. {\"N0\": 10, \"r\": 0.5, \"K\": 1000}")},
    "t_end": num("Simulated time from 0, in time_unit (> 0; every model except epi_measures)"),
    "dt": num("RK4 step, in time_unit (t_end / 2000 when absent)"),
    "time_unit": text("Time unit of the rates and of t_end (labels)", default="days")},
    "required": ["model", "params"]}

# --------------------------------------------------------------------------- #
# bio_diversity
# --------------------------------------------------------------------------- #

DIVERSITY_DESCRIPTION = (
    "Biodiversity indices by CarlEgid's code: per sample individuals, richness, Shannon H' and exp(H'), Simpson D, "
    "Gini-Simpson, inverse Simpson, Pielou evenness, Berger-Parker dominance and, for integer counts, Chao1 and "
    "(rarefy_to) Hurlbert's rarefied richness; Bray-Curtis and Jaccard between every pair of samples. Data: samples "
    "{sample: {species: count}} in the call, or path to a CSV / TSV (occurrence records with scientificName and "
    "individualCount, grouped by the group_by column; or a samples x species table with the sample in the first "
    "column) or a Darwin Core Archive .zip. Reads the file only; writes no files; offline.")
DIVERSITY_SCHEMA = {"type": "object", "properties": {
    "samples": {"type": "object", "description": "Counts per species of each sample: {sample: {species: count}}",
                "additionalProperties": number_map("Counts of one sample: {species: count}")},
    "path": text("CSV / TSV table or Darwin Core Archive .zip (used when samples is absent); it is only read"),
    "group_by": text("Column that defines the samples of occurrence records, e.g. locality or eventID (all records "
                     "are one sample when absent)"),
    "rarefy_to": integer("Rarefy each sample to this many individuals (integer counts only)")}}

# --------------------------------------------------------------------------- #
# bio_flow_cytometry
# --------------------------------------------------------------------------- #

FLOW_DESCRIPTION = (
    "Reads flow cytometry FCS 2.0 / 3.0 / 3.1 files with CarlEgid's own reader (no extra library). action 'info': "
    "channels, markers and value ranges. action 'gate': rectangular / threshold gates on the raw channel values (or "
    "on values compensated with the file's $SPILLOVER matrix when compensate is true) applied in sequence, each on "
    "the events of the previous one, with counts, % of parent, % of all events and the medians of the final "
    "population; export true writes the final population as a new FCS 3.1 file in the chat's outputs folder. No "
    "transforms or polygon gates. The input file is only read; offline.")
GATE = {"type": "object", "properties": {
    "name": text("Gate name (gate <n> when absent)"),
    "channel": text("Channel short name or marker label, e.g. FSC-A or CD4"),
    "min": num("Lowest value kept on channel"), "max": num("Highest value kept on channel"),
    "channel_y": text("Second channel of a two-channel rectangle"),
    "min_y": num("Lowest value kept on channel_y"), "max_y": num("Highest value kept on channel_y")}}
FLOW_SCHEMA = {"type": "object", "properties": {
    "path": text("The .fcs file; it is only read"),
    "action": text("What to do", enum=["info", "gate"], default="info"),
    "gates": {"type": "array", "items": GATE,
              "description": "Gates applied in sequence (action gate); each needs a channel and min and / or max"},
    "compensate": flag("Compensate with the file's $SPILLOVER matrix first", default=False),
    "export": flag("Write the final gated population as a new FCS 3.1 file (action gate)", default=False)},
    "required": ["path"]}
FLOW_SPECS = {
    "info": flat((), "Channels, markers and ranges of the file"),
    "gate": flat(("gates",), "Sequential gates: counts, percentages, optional export of the population"),
}

# --------------------------------------------------------------------------- #
# bio_sbml
# --------------------------------------------------------------------------- #

SBML_DESCRIPTION = (
    "SBML (Systems Biology Markup Language) models with CarlEgid's own code. action 'read': compartments, species, "
    "parameters and reactions with their kinetic laws. action 'simulate': the model's ODEs integrated with "
    "fixed-step RK4 from t = 0 to t_end, kinetic laws evaluated from MathML; models with rules, events, function "
    "definitions, delays or algebraic constraints are refused (libRoadRunner / Tellurium or COPASI simulate them); "
    f"initial overrides starting values; writes {OUTPUT_FILES}. action 'write': a mass-action network (species, "
    "parameters, reactions with a rate-constant parameter) as a new SBML Level 3 Version 2 .sbml file in the chat's "
    "outputs folder. Existing files are not overwritten; the input file is only read; offline.")
REACTION = {"type": "object", "properties": {
    "id": text("Reaction id (r<n> when absent; letters, digits, _)"),
    "reactants": number_map("Reactant species id -> stoichiometry, e.g. {\"A\": 1}"),
    "products": number_map("Product species id -> stoichiometry, e.g. {\"B\": 1}"),
    "k": text("Id of the rate-constant parameter (one of parameters); rate = k x volume x product of the "
              "reactant concentrations")}, "required": ["k"]}
SBML_SCHEMA = {"type": "object", "properties": {
    "action": text("What to do", enum=["read", "simulate", "write"], default="read"),
    "path": text("The SBML file to read or simulate; it is only read"),
    "t_end": num("Simulated time from 0, in the model's time units (action simulate, > 0)"),
    "dt": num("RK4 step (t_end / 5000 when absent)"),
    "initial": number_map("Starting values that replace the model's: {species or parameter id: value}"),
    "model_id": text("Model id and file name (action write)", default="model"),
    "species": number_map("Species id -> initial concentration (action write)"),
    "parameters": number_map("Parameter id -> value (action write)"),
    "reactions": {"type": "array", "items": REACTION, "description": "Irreversible mass-action reactions (action "
                  "write)"},
    "volume": num("Size of the single compartment 'cell' (action write)", default=1)}}
SBML_SPECS = {
    "read": flat(("path",), "Species, reactions, kinetic laws and parameters of an SBML file"),
    "simulate": flat(("path", "t_end"), "Time course of an SBML model (built-in RK4)"),
    "write": flat((), "A mass-action network written as a new SBML L3V2 file"),
}

# --------------------------------------------------------------------------- #
# bio_read_data
# --------------------------------------------------------------------------- #

READ_DATA_DESCRIPTION = (
    "Reads field / bench data files with CarlEgid's readers, chosen by the extension: Sea-Bird CTD profiles .cnv "
    "(columns with their ranges, mixed-layer depth by the 0.2 °C criterion from 10 dbar, temperature profile chart) "
    "and qPCR .rdml (Cq of every reaction, mean Cq and SD per target and sample, undetermined reactions). For other "
    f"formats use inspect_file / read_file. Writes {OUTPUT_FILES} when the file gives a chart; the input file is "
    "only read; offline.")
READ_DATA_SCHEMA = {"type": "object", "properties": {"path": text("The .cnv or .rdml file; it is only read")},
                    "required": ["path"]}

# --------------------------------------------------------------------------- #
# bio_taxonomy
# --------------------------------------------------------------------------- #

TAXONOMY_DESCRIPTION = (
    "Taxonomy lookups. source 'ncbi': the NCBI Taxonomy offline, from the user's taxdump (names.dmp and nodes.dmp "
    "in biology.taxonomy_dir): a name or taxid -> taxid, rank, lineage, common names, children; the first lookup "
    "builds a local SQLite index in CarlEgid's data folder (a few minutes). Online sources (public, anonymous reads; "
    "the online use is declared and, where the service needs it, the user's consent is asked first): 'gbif' "
    "(backbone name match; occurrences > 0 adds occurrence records, optionally in one country), 'col' (Catalogue of "
    "Life accepted names and classification), 'obis' (marine occurrence records). Answers carry the URL of each item "
    "and citation numbers to cite.")
TAXONOMY_SCHEMA = {"type": "object", "properties": {
    "source": text("Where to look", enum=["ncbi", "gbif", "col", "obis"], default="ncbi"),
    "query": text("Scientific or common name (or an NCBI taxid for source ncbi)"),
    "occurrences": integer("GBIF occurrence records to list, 0-50 (source gbif; 0 = name match only)", default=0),
    "country": text("Two-letter ISO country code of the GBIF occurrences, e.g. IT (source gbif)"),
    "limit": integer("Results to list (sources ncbi, col, obis; col at most 20, obis at most 50)", default=5)},
    "required": ["query"]}
TAXONOMY_SPECS = {
    "ncbi": flat((), "NCBI Taxonomy offline: taxid, rank, lineage, common names"),
    "gbif": flat((), "GBIF backbone match and occurrence records (online)"),
    "col": flat((), "Catalogue of Life accepted names (online)"),
    "obis": flat((), "OBIS marine occurrence records (online)"),
}

# --------------------------------------------------------------------------- #
# bio_microscopy, bio_ephys, bio_identify_species (helper in the agent's Python)
# --------------------------------------------------------------------------- #

HELPER_NOTE = ("Runs in the agent's Python, sandboxed with the network off; optional libraries are used when "
               "installed (availability: doctor / capability discovery)")
MICROSCOPY_DESCRIPTION = (
    "Microscopy and plate images analysed locally. action 'info': shape, axes, channels, pixel size and data type "
    "(PNG / JPEG / BMP / WebP with Pillow; TIFF / OME-TIFF / LSM with tifffile; CZI / LIF / ND2 / OIB / VSI with bioio "
    "or aicsimageio) plus a preview PNG. action 'count_cells': cells / nuclei segmented with Cellpose or StarDist when "
    "installed and their models are already on this computer, else scikit-image (Otsu threshold + distance-transform "
    "watershed); per-object CSV and outline overlay PNG. action 'count_colonies': colonies on a plate photo by "
    "Laplacian-of-Gaussian blob detection inside a centred dish mask; overlay PNG. Counts are estimates: check the "
    f"overlay. {HELPER_NOTE}. Writes new files in the chat's outputs folder.")
MICROSCOPY_SCHEMA = {"type": "object", "properties": {
    "path": text("The image file; it is only read"),
    "action": text("What to do", enum=["info", "count_cells", "count_colonies"], default="info"),
    "channel": integer("Channel index (0-based) previewed or segmented (info, count_cells)", default=0),
    "method": text("Segmentation (count_cells): auto tries Cellpose, then StarDist, then classic scikit-image; "
                   "cellpose / stardist fail when not installed; classic or any other value uses scikit-image",
                   default="auto"),
    "diameter_px": num("Expected cell diameter, pixels (Cellpose; estimated when absent)"),
    "min_size_px": integer("Smallest object kept, pixels of area (count_cells; the classic method uses 30 when "
                           "absent)"),
    "pixel_size_um": num("Pixel size, µm, when the file does not carry it (areas in µm²)"),
    "dark_objects": flag("Objects darker than the background (count_cells, classic method)", default=False),
    "dish_fraction": num("Dish mask diameter as a fraction of the image's shorter side (count_colonies)", default=0.9),
    "min_radius_px": num("Smallest colony radius, pixels (count_colonies)", default=3),
    "max_radius_px": num("Largest colony radius, pixels (count_colonies)", default=30),
    "threshold": num("Blob-detection threshold, lower finds fainter colonies (count_colonies)", default=0.05),
    "dark_colonies": flag("Colonies darker than the agar (count_colonies)", default=False)}, "required": ["path"]}
MICROSCOPY_SPECS = {
    "info": flat(("path",), "Image metadata and a preview PNG"),
    "count_cells": flat(("path",), "Cell / nucleus segmentation and count: CSV + overlay PNG"),
    "count_colonies": flat(("path",), "Colony count on a plate photo: overlay PNG"),
}

EPHYS_DESCRIPTION = (
    "Electrophysiology recordings read locally: .abf with pyabf (protocol, sweeps, channels, sampling rate, units, "
    "min / max / mean of up to 50 sweeps, a PNG of the first sweeps when matplotlib is available) and .nwb with pynwb "
    "(acquisition, processing modules, devices, electrode and unit counts; subject identifiers are not reported). "
    f"{HELPER_NOTE}. The input file is only read; a plot goes to the chat's outputs folder as a new file.")
EPHYS_SCHEMA = {"type": "object", "properties": {"path": text("The .abf or .nwb recording; it is only read")},
                "required": ["path"]}

IDENTIFY_DESCRIPTION = (
    "Species identification with local models; the answer is a set of hypotheses with scores, to be confirmed. kind "
    "'birdsong': BirdNET (birdnetlib) on a WAV / FLAC / MP3 recording, species detections with time and confidence "
    "(lat, lon and date narrow the species list), saved also as a CSV. kind 'photo': BioCLIP (pybioclip) on a photo "
    "of a plant, animal or fungus, the top taxa at the chosen rank. Models must already be on this computer (nothing "
    f"is downloaded). {HELPER_NOTE}. For names and lineages of a known taxon use bio_taxonomy.")
IDENTIFY_SCHEMA = {"type": "object", "properties": {
    "path": text("The recording or photo; it is only read"),
    "kind": text("What the file is", enum=["birdsong", "photo"]),
    "lat": num("Recording latitude, decimal degrees (birdsong)"),
    "lon": num("Recording longitude, decimal degrees (birdsong)"),
    "date": text("Recording date, YYYY-MM-DD (birdsong)"),
    "min_confidence": num("Lowest detection confidence reported, 0-1 (birdsong)", default=0.25),
    "rank": text("Taxonomic rank of the predictions (photo), e.g. species, genus, family; unknown ranks fall back to "
                 "species", default="species"),
    "top": integer("Predictions listed (photo)", default=5)}, "required": ["path", "kind"]}
IDENTIFY_SPECS = {
    "birdsong": flat(("path",), "BirdNET detections in a recording"),
    "photo": flat(("path",), "BioCLIP taxa for a photo"),
}
