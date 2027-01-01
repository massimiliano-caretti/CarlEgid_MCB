"""
Input schemas and operation catalogues of the Chemistry tools (engine/domains/science/chemistry/tools/), read by
the strict argument check and by find_tools (engine/tools/framework/operations.py). chem_compute's catalogue is
derived from its functions' signatures (operation_specs.function_catalogue, in tools.py). The operations of
chem_analyze / chem_plot that read keys of `args` themselves ignore the others, so those schemas stay open; the
chem_plot titrations call the engine function with every key (an unknown one is refused), so theirs are closed.
"""

from __future__ import annotations

from engine.domains.framework.operation_specs import LazyCatalogue, from_signature, obj
from engine.tools.framework.operations import OperationSpec, operations_input_schema

NUMBERS = {"type": "array", "items": {"type": "number"}}
COLUMN = {"type": ["string", "integer"]}


def num(description: str, **extra) -> dict:
    return {"type": "number", "description": description, **extra}


def text(description: str, **extra) -> dict:
    return {"type": "string", "description": description, **extra}


def integer(description: str, **extra) -> dict:
    return {"type": "integer", "description": description, **extra}


# --------------------------------------------------------------------------- #
# chem_analyze
# --------------------------------------------------------------------------- #

TABLE_PATH = text("The data file (CSV / TSV / TXT / Excel table, or a JCAMP-DX / .spa / .spc / OPUS spectrum); "
                  "the first-level path argument works too")
COLUMNS = {"x_column": {**COLUMN, "description": "x column: name or 0-based index", "default": 0},
           "y_column": {**COLUMN, "description": "y column: name or 0-based index", "default": 1}}
TABLE = {"path": TABLE_PATH, **COLUMNS}

ANALYZE_SPECS = {
    "calibration": OperationSpec("Calibration line of a standards table (OLS / WLS, LOD / LOQ, unknowns with their "
                                 "uncertainty)", obj({
                                     **TABLE, "weights": {**NUMBERS, "description": "Weights of the points (WLS)"},
                                     "unknowns": {"type": "array", "description": "Signals of the unknowns: a number "
                                                  "or a list of replicates each",
                                                  "items": {"type": ["number", "array"], "items": {"type": "number"}}},
                                     "confidence": num("Confidence level", default=0.95)})),
    "end_point": OperationSpec("End point of a measured titration curve (volume vs pH / potential): derivatives, "
                               "optional Gran plot", obj({
                                   **TABLE, "gran": text("Gran method: weak_acid or strong_acid (any other value: none)",
                                                         default="none"),
                                   "v0": num("Initial sample volume, mL (Gran strong_acid)")})),
    "chromatogram": OperationSpec("HPLC / GC trace (time, signal): peaks, areas, plates, resolution, tailing, hints",
                                  obj({**TABLE,
                                       "baseline": text("Baseline", enum=["linear", "none"], default="linear"),
                                       "smoothing": integer("Moving-average window, points", default=1),
                                       "min_prominence_percent": num("Smallest peak, % of the tallest", default=1.0),
                                       "t0": num("Dead time (same unit as x), for retention factors")})),
    "ir_spectrum": OperationSpec("FTIR spectrum file: peaks and tentative band assignments", obj({
        "path": TABLE_PATH, "max_peaks": integer("Peaks reported", default=25)})),
    "peaks": OperationSpec("Peak list of any x-y spectrum (UV-Vis lambda max, Raman...)", obj({
        **TABLE, "min_prominence_percent": num("Smallest peak, % of the tallest", default=3.0)})),
    "library_match": OperationSpec("A spectrum against a folder of reference spectra (correlation and hit quality "
                                   "index)", obj({
                                       "path": TABLE_PATH,
                                       "library": text("Folder of the reference spectra (default: setting "
                                                       "chemistry.spectral_library)"),
                                       "preprocessing": text("Preprocessing: snv or derivative (any other value: none)",
                                                             default="snv"),
                                       "top": integer("Matches reported", default=10)})),
    "msms_match": OperationSpec("MS/MS spectrum against a .msp / .mgf library (cosine score)", obj({
        "peaks": {"type": "array", "description": "Query peaks [[m/z, intensity], ...] (or path)",
                  "items": {"type": "array", "items": {"type": "number"}}},
        "path": text("Query file (.mgf / .msp): its first spectrum, when peaks are absent"),
        "library": text("The .msp / .mgf library file (default: setting chemistry.ms_library)"),
        "tolerance": num("Fragment m/z tolerance, Da", default=0.01),
        "precursor_mz": num("Precursor m/z (from the query file when absent)"),
        "precursor_tolerance": num("Precursor m/z tolerance, Da", default=0.02),
        "top": integer("Matches reported", default=10)})),
    "kinetics": OperationSpec("Concentration vs time table: zero / first / second order fits", obj(TABLE)),
}

ANALYZE_SCHEMA = operations_input_schema(ANALYZE_SPECS, tool_name="chem_analyze", extra={
    "path": text("The data file (or args.path)"),
    "library": text("Reference library: folder of spectra (library_match) or .msp / .mgf file (msms_match)")})

# --------------------------------------------------------------------------- #
# chem_plot
# --------------------------------------------------------------------------- #

LABELS = {"title": text("Chart title (a default per operation when absent)"),
          "filename": text("File name without extension (the operation name when absent; never overwrites)")}
AXES = {"xlabel": text("x axis label"), "ylabel": text("y axis label")}
REVERSE = {"reverse_x": {"type": "boolean", "description": "Draw x from high to low", "default": False}}


def _plot_specs() -> dict[str, OperationSpec]:
    from engine.domains.science.chemistry import equilibria as eq

    titration = "Simulated {} titration curve with its equivalence line(s) (the chem_compute arguments)"
    specs = {name: from_signature(function, titration.format(kind), extra=LABELS) for name, function, kind in (
        ("titration_acid_base", eq.titration_acid_base, "acid-base"),
        ("titration_redox", eq.titration_redox, "redox"),
        ("titration_precipitation", eq.titration_precipitation, "precipitation"),
        ("titration_complexometric", eq.titration_complexometric, "complexometric (EDTA)"))}
    specs["speciation"] = from_signature(eq.speciation, "Speciation diagram (fraction of each species vs pH)",
                                         describe={"spec": "System name ('acetic', 'phosphoric'...) or {pka: [...], "
                                                           "z0, name}"}, extra=LABELS)
    specs["calibration"] = OperationSpec("Calibration points and the fitted line (values or a table file)", obj({
        "x": {**NUMBERS, "description": "Concentrations of the standards"},
        "y": {**NUMBERS, "description": "Their signals"}, "path": text("Table file instead of x / y"), **COLUMNS,
        "weights": {**NUMBERS, "description": "Weights of the points (WLS)"}, **AXES, **LABELS}))
    specs["chromatogram"] = OperationSpec("Chromatogram trace from a file", obj(
        {"path": TABLE_PATH, **COLUMNS, **REVERSE, **AXES, **LABELS}, ("path",)))
    specs["spectrum"] = OperationSpec("Spectrum from a file (IR in cm-1 drawn high to low)", obj(
        {"path": TABLE_PATH, **COLUMNS, **REVERSE, **AXES, **LABELS}, ("path",)))
    specs["xy"] = OperationSpec("Any x-y series", obj({
        "series": {"type": "array", "description": "The series", "items": {"type": "object", "properties": {
            "x": {**NUMBERS, "description": "x values"}, "y": {**NUMBERS, "description": "y values"},
            "label": text("Legend label"), "style": text("Drawing style: points, else line", default="line")},
            "required": ["x", "y"]}}, **REVERSE, **AXES, **LABELS}, ("series",)))
    return specs


PLOT_OPERATIONS = ("titration_acid_base", "titration_redox", "titration_precipitation", "titration_complexometric",
                   "speciation", "calibration", "chromatogram", "spectrum", "xy")
PLOT_SPECS = LazyCatalogue(_plot_specs, with_catalogue=False)
PLOT_SCHEMA = {"type": "object", "properties": {
    "operation": {"type": "string", "enum": list(PLOT_OPERATIONS), "description": "The chart"},
    "args": {"type": "object", "description": "The chart's arguments (each operation's list: find_tools "
                                              "'chem_plot <operation>')"}}, "required": ["operation"]}

# --------------------------------------------------------------------------- #
# chem_molecule, chem_structure_file (flat: the arguments are first-level properties)
# --------------------------------------------------------------------------- #

STRUCTURE = {"smiles": text("SMILES"), "inchi": text("InChI"), "molblock": text("MOL block text"),
             "file": text("Structure file (.mol .sdf .smi .mol2 .pdb); its first molecule")}
ONE_MOLECULE = obj(STRUCTURE)

MOLECULE_OPERATIONS = ("properties", "functional_groups", "stereo", "search", "name_to_structure", "image_to_smiles")
MOLECULE_SPECS = {
    "properties": OperationSpec("RDKit: formula, masses, logP (Crippen), TPSA, H-bond donors / acceptors, Lipinski, "
                                "InChI / InChIKey (give one of smiles / inchi / molblock / file)", ONE_MOLECULE),
    "functional_groups": OperationSpec("RDKit: SMARTS counts of functional groups", ONE_MOLECULE),
    "stereo": OperationSpec("RDKit: stereocentres (R/S), double-bond stereo (E/Z), possible stereoisomers",
                            ONE_MOLECULE),
    "search": OperationSpec("RDKit: substructure or similarity search in a .sdf / .smi collection",
                            obj({"file": text("The collection (.sdf / .smi)")}, ("file", "query"))),
    "name_to_structure": OperationSpec("OPSIN: IUPAC / systematic names to SMILES and InChI", obj({}, ("names",))),
    "image_to_smiles": OperationSpec("OSRA: picture of a drawn structure to SMILES (to be confirmed by the user)",
                                     obj({}, ("image",))),
}
MOLECULE_SCHEMA = {"type": "object", "properties": {
    "operation": {"type": "string", "enum": list(MOLECULE_OPERATIONS), "description": "What to do"},
    **STRUCTURE,
    "image": text("Picture of a drawn structure (image_to_smiles)"),
    "names": {"type": "array", "items": {"type": "string"}, "description": "IUPAC / systematic names "
                                                                           "(name_to_structure)"},
    "query": text("SMARTS or SMILES (substructure), SMILES (similarity) (search)"),
    "mode": text("Search mode: substructure, else similarity", default="substructure"),
    "threshold": num("Lowest Tanimoto similarity (Morgan radius 2, 2048 bits) of a hit", default=0.7),
    "limit": integer("Hits reported (search)", default=100)}, "required": ["operation"]}

STRUCTURE_FILE_OPERATIONS = ("draw", "convert", "table")
STRUCTURE_FILE_SPECS = {
    "draw": OperationSpec("RDKit 2D drawing (SVG / PNG) of one molecule", ONE_MOLECULE),
    "convert": OperationSpec("Format conversion: RDKit writes mol / sdf / smi / xyz / pdb (3D coordinates generated "
                             "when needed); Open Babel the others and reads ChemDraw .cdx / .cdxml (file only)",
                             ONE_MOLECULE),
    "table": OperationSpec("CSV of the RDKit properties of every molecule of a .sdf / .smi file",
                           obj({"file": text("The collection (.sdf / .smi)")}, ("file",))),
}
STRUCTURE_FILE_SCHEMA = {"type": "object", "properties": {
    "operation": {"type": "string", "enum": list(STRUCTURE_FILE_OPERATIONS), "description": "What to write"},
    **STRUCTURE,
    "to": text("Target format of convert: mol, sdf, smi, xyz, pdb (RDKit) or mol2, cml, cdxml, inchi, inchikey, "
               "can, gjf, mdl, rxn, svg, png (Open Babel)", default="sdf"),
    "via": text("Converter: auto, rdkit or openbabel (any other value: rdkit)", default="auto"),
    "format": text("Drawing format: svg, else png", default="svg"),
    "size": integer("Drawing size, pixels (square)", default=500),
    "atom_indices": {"type": "boolean", "description": "Number the atoms in the drawing", "default": False},
    "legend": text("Caption under the drawing"),
    "filename": text("Output file name without extension (RDKit; Open Babel uses the source file's name)")},
    "required": ["operation"]}

# --------------------------------------------------------------------------- #
# chem_pubchem, chem_molar_mass
# --------------------------------------------------------------------------- #

PUBCHEM_SPECS = {
    "properties": OperationSpec("Formula, masses, IUPAC name, SMILES, InChI / InChIKey, XLogP, TPSA, CID, link "
                                "(up to 10 compounds)", obj({}, ("identifier",))),
    "safety": OperationSpec("GHS classification: pictograms, signal word, H statements, P codes", obj({},
                                                                                                     ("identifier",))),
}
PUBCHEM_SCHEMA = {"type": "object", "properties": {
    "operation": {"type": "string", "enum": list(PUBCHEM_SPECS), "description": "What to look up",
                  "default": "properties"},
    "identifier": text("Compound name, SMILES, InChIKey, CID or formula"),
    "namespace": text("What the identifier is; when absent: cid for an all-digit identifier, else name",
                      enum=["name", "smiles", "inchikey", "cid", "formula"])}, "required": ["identifier"]}

MOLAR_MASS_SCHEMA = {"type": "object", "properties": {
    "formulas": {"type": ["array", "string"], "items": {"type": "string"},
                 "description": "Chemical formulas (up to 50; one formula as text works too), e.g. 'CuSO4·5H2O', "
                                "'Ca(OH)2', 'SO42-'"}}, "required": ["formulas"]}
