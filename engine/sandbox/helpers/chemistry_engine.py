"""
Helper of the Chemistry agent run in the AGENT's Python (agent.python_executable, where RDKit is installed by the
user), inside the task sandbox with the network off: python -I chemistry_engine.py '<json request>'.

Request: {"operation", "args", "outputs"}; the molecule is args.smiles | args.inchi | args.molblock | args.file
(.mol / .sdf: the first record, .smi, .mol2, .pdb). Answer: one line "CARLEGID_CHEM_RESULT {json}" with
{"ok", "result", "files", "notes", "error", "missing"}.

Operations: properties (formula, masses, logP, TPSA, H-bond donors / acceptors, rotatable bonds, rings, Lipinski,
canonical SMILES, InChI / InChIKey), functional_groups (SMARTS counts), stereo (stereocentres with CIP labels,
double-bond E/Z, number of stereoisomers), search (substructure by SMARTS / SMILES, or Morgan-fingerprint Tanimoto
similarity, over a .sdf / .smi file), draw (SVG or PNG 2D depiction), convert (MOL / SDF / SMILES / XYZ / PDB; 3D
coordinates by ETKDG + MMFF when needed), table (properties of every molecule of a file as CSV).
Nothing is written outside the outputs folder; nothing replaces an existing file.
"""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

MARKER = "CARLEGID_CHEM_RESULT "
MAX_MOLECULES = 200_000
MAX_SMILES_CHARS = 20_000      # far above any real molecule; a longer "SMILES" is junk (RDKit parses it very slowly)

FUNCTIONAL_GROUPS = {
    "carboxylic acid": "[CX3](=O)[OX2H1]", "carboxylate": "[CX3](=O)[O-]", "ester": "[#6][CX3](=O)[OX2H0][#6]",
    "amide": "[NX3][CX3](=[OX1])", "anhydride": "[CX3](=O)[OX2][CX3](=O)", "acyl halide": "[CX3](=O)[Cl,Br,I,F]",
    "aldehyde": "[CX3H1](=O)[#6]", "ketone": "[#6][CX3](=O)[#6]", "alcohol": "[OX2H][CX4]", "phenol": "[OX2H]c",
    "ether": "[OD2]([#6])[#6]", "primary amine": "[NX3;H2;!$(NC=O)][#6]",
    "secondary amine": "[NX3;H1;!$(NC=O)]([#6])[#6]", "tertiary amine": "[NX3;H0;!$(NC=O);!$(N=*)]([#6])([#6])[#6]",
    "nitrile": "[NX1]#[CX2]", "nitro": "[$([NX3](=O)=O),$([NX3+](=O)[O-])]", "imine": "[CX3]=[NX2]",
    "alkene": "[CX3]=[CX3]", "alkyne": "[CX2]#[CX2]", "aromatic ring": "a1aaaaa1",
    "halide (C-X)": "[#6][F,Cl,Br,I]", "thiol": "[SX2H]", "sulfide": "[SX2]([#6])[#6]", "sulfonamide":
    "[SX4](=O)(=O)[NX3]", "sulfonic acid": "[SX4](=O)(=O)[OX2H]", "epoxide": "C1OC1", "azide": "[N-]=[N+]=N",
    "phosphate ester": "P(=O)(O)(O)O[#6]",
}


def reply(payload: dict) -> None:
    print(MARKER + json.dumps(payload, ensure_ascii=False, default=str))


def unique(folder: Path, stem: str, suffix: str) -> Path:
    import re

    folder.mkdir(parents=True, exist_ok=True)
    stem = re.sub(r"[^\w.-]+", "_", stem).strip("._")[:60] or "molecule"
    candidate = folder / f"{stem}{suffix}"
    number = 2
    while candidate.exists():
        candidate = folder / f"{stem}_{number}{suffix}"
        number += 1
    return candidate


def molecules_of(path: Path):
    from rdkit import Chem

    suffix = path.suffix.lower()
    if suffix in (".sdf", ".sd", ".mol"):
        for mol in Chem.SDMolSupplier(str(path)):
            yield mol
    elif suffix in (".smi", ".smiles", ".txt", ".csv"):
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            parts = line.replace(",", " ").split()
            if not parts or parts[0].lower() == "smiles":
                continue
            if len(parts[0]) > MAX_SMILES_CHARS:
                yield None                      # counted as an unreadable record
                continue
            mol = Chem.MolFromSmiles(parts[0])
            if mol is not None and len(parts) > 1:
                mol.SetProp("_Name", " ".join(parts[1:]))
            yield mol
    elif suffix == ".mol2":
        yield Chem.MolFromMol2File(str(path))
    elif suffix == ".pdb":
        yield Chem.MolFromPDBFile(str(path))
    else:
        raise ValueError(f"RDKit reads .mol / .sdf / .smi / .mol2 / .pdb here; convert {suffix} with Open Babel first")


def molecule(args: dict):
    from rdkit import Chem

    if args.get("smiles"):
        mol = Chem.MolFromSmiles(str(args["smiles"]))
    elif args.get("inchi"):
        mol = Chem.MolFromInchi(str(args["inchi"]))
    elif args.get("molblock"):
        mol = Chem.MolFromMolBlock(str(args["molblock"]))
    elif args.get("file"):
        mol = next(iter(molecules_of(Path(args["file"]))), None)
    else:
        raise ValueError("give smiles, inchi, molblock or file")
    if mol is None:
        raise ValueError("RDKit could not read this structure (invalid SMILES / valence / file)")
    return mol


def properties(mol) -> dict:
    from rdkit import Chem
    from rdkit.Chem import Crippen, Descriptors, Lipinski, rdMolDescriptors

    mw, logp = Descriptors.MolWt(mol), Crippen.MolLogP(mol)
    hbd, hba = Lipinski.NumHDonors(mol), Lipinski.NumHAcceptors(mol)
    result = {"formula": rdMolDescriptors.CalcMolFormula(mol), "molecular_weight": mw,
              "exact_mass": Descriptors.ExactMolWt(mol), "logP_crippen": logp, "tpsa": rdMolDescriptors.CalcTPSA(mol),
              "h_bond_donors": hbd, "h_bond_acceptors": hba,
              "rotatable_bonds": rdMolDescriptors.CalcNumRotatableBonds(mol),
              "rings": rdMolDescriptors.CalcNumRings(mol), "aromatic_rings": rdMolDescriptors.CalcNumAromaticRings(mol),
              "heavy_atoms": mol.GetNumHeavyAtoms(), "formal_charge": Chem.GetFormalCharge(mol),
              "fraction_csp3": rdMolDescriptors.CalcFractionCSP3(mol),
              "lipinski_violations": sum((mw > 500, logp > 5, hbd > 5, hba > 10)),
              "canonical_smiles": Chem.MolToSmiles(mol)}
    try:
        result["inchi"] = Chem.MolToInchi(mol)
        result["inchikey"] = Chem.MolToInchiKey(mol)
    except Exception:                                   # RDKit built without InChI
        pass
    return result


def operation_properties(args: dict, outputs: Path) -> tuple[dict, list, list]:
    mol = molecule(args)
    return properties(mol), [], ["logP: Crippen's atom-contribution estimate; TPSA: Ertl's fragment method"]


def operation_functional_groups(args: dict, outputs: Path):
    from rdkit import Chem

    mol = molecule(args)
    found = {}
    for name, smarts in FUNCTIONAL_GROUPS.items():
        pattern = Chem.MolFromSmarts(smarts)
        count = len(mol.GetSubstructMatches(pattern))
        if count:
            found[name] = count
    return {"groups": found, "smiles": Chem.MolToSmiles(mol)}, [], ["SMARTS-based counts (overlapping groups are "
                                                                    "counted in each class, e.g. an acid is not an "
                                                                    "alcohol here)"]


def operation_stereo(args: dict, outputs: Path):
    from rdkit import Chem
    from rdkit.Chem.EnumerateStereoisomers import EnumerateStereoisomers, StereoEnumerationOptions

    mol = molecule(args)
    centres = Chem.FindMolChiralCenters(mol, includeUnassigned=True, useLegacyImplementation=False)
    bonds = []
    for bond in mol.GetBonds():
        stereo = str(bond.GetStereo())
        if stereo != "STEREONONE":
            bonds.append({"bond": [bond.GetBeginAtomIdx(), bond.GetEndAtomIdx()], "stereo": stereo.replace("STEREO", "")})
    options = StereoEnumerationOptions(onlyUnassigned=False, maxIsomers=1024, unique=True)
    isomers = sum(1 for _ in EnumerateStereoisomers(mol, options=options))
    return {"stereocentres": [{"atom": i, "symbol": mol.GetAtomWithIdx(i).GetSymbol(), "cip": label}
                              for i, label in centres],
            "double_bonds": bonds, "stereoisomers_possible": isomers}, [], [
        "'?' = a stereocentre whose configuration the input does not specify; the count includes all combinations"]


def operation_search(args: dict, outputs: Path):
    from rdkit import Chem, DataStructs
    from rdkit.Chem import rdFingerprintGenerator

    path = Path(args["file"])
    mode = str(args.get("mode") or "substructure")
    query_text = str(args.get("query") or "")
    hits, total = [], 0
    if mode == "substructure":
        query = Chem.MolFromSmarts(query_text) or Chem.MolFromSmiles(query_text)
        if query is None:
            raise ValueError("the query is not a valid SMARTS / SMILES")
    else:
        query_mol = Chem.MolFromSmiles(query_text)
        if query_mol is None:
            raise ValueError("the similarity query must be a valid SMILES")
        generator = rdFingerprintGenerator.GetMorganGenerator(radius=2, fpSize=2048)
        query_fp = generator.GetFingerprint(query_mol)
        threshold = float(args.get("threshold", 0.7))
    for index, mol in enumerate(molecules_of(path)):
        if index >= MAX_MOLECULES:
            break
        if mol is None:
            continue
        total += 1
        name = mol.GetProp("_Name") if mol.HasProp("_Name") else f"#{index + 1}"
        if mode == "substructure":
            if mol.HasSubstructMatch(query):
                hits.append({"index": index + 1, "name": name, "smiles": Chem.MolToSmiles(mol)})
        else:
            score = DataStructs.TanimotoSimilarity(query_fp, generator.GetFingerprint(mol))
            if score >= threshold:
                hits.append({"index": index + 1, "name": name, "smiles": Chem.MolToSmiles(mol), "tanimoto": score})
    if mode != "substructure":
        hits.sort(key=lambda h: -h["tanimoto"])
    limit = int(args.get("limit", 100))
    return {"mode": mode, "molecules_read": total, "hits": hits[:limit], "hit_count": len(hits)}, [], (
        ["similarity: Morgan fingerprints radius 2, 2048 bits, Tanimoto"] if mode != "substructure" else [])


def operation_draw(args: dict, outputs: Path):
    from rdkit import Chem
    from rdkit.Chem import rdDepictor
    from rdkit.Chem.Draw import rdMolDraw2D

    mol = molecule(args)
    rdDepictor.Compute2DCoords(mol)
    size = int(args.get("size", 500))
    fmt = str(args.get("format") or "svg").lower()
    drawer = rdMolDraw2D.MolDraw2DSVG(size, size) if fmt == "svg" else rdMolDraw2D.MolDraw2DCairo(size, size)
    if args.get("atom_indices"):
        drawer.drawOptions().addAtomIndices = True
    drawer.DrawMolecule(mol, legend=str(args.get("legend") or ""))
    drawer.FinishDrawing()
    target = unique(outputs, str(args.get("filename") or "structure"), ".svg" if fmt == "svg" else ".png")
    data = drawer.GetDrawingText()
    if fmt == "svg":
        target.write_text(data, encoding="utf-8")
    else:
        target.write_bytes(data)
    return {"smiles": Chem.MolToSmiles(mol)}, [str(target)], []


def _with_3d(mol):
    from rdkit import Chem
    from rdkit.Chem import AllChem

    if mol.GetNumConformers() and mol.GetConformer().Is3D():
        return mol, []
    mol = Chem.AddHs(mol)
    if AllChem.EmbedMolecule(mol, randomSeed=0xC0FFEE) != 0:
        raise ValueError("3D embedding failed")
    AllChem.MMFFOptimizeMolecule(mol)
    return mol, ["3D coordinates generated (ETKDG embedding + MMFF94 optimisation): one conformer, not the global "
                 "minimum"]


def operation_convert(args: dict, outputs: Path):
    from rdkit import Chem

    mol = molecule(args)
    to = str(args.get("to") or "sdf").lower().lstrip(".")
    notes = []
    target = unique(outputs, str(args.get("filename") or "molecule"), f".{to}")
    if to in ("mol", "sdf"):
        text = Chem.MolToMolBlock(mol) + ("$$$$\n" if to == "sdf" else "")
    elif to in ("smi", "smiles"):
        text = Chem.MolToSmiles(mol) + "\n"
    elif to == "xyz":
        mol, notes = _with_3d(mol)
        text = Chem.MolToXYZBlock(mol)
    elif to == "pdb":
        mol, notes = _with_3d(mol)
        text = Chem.MolToPDBBlock(mol)
    else:
        raise ValueError("RDKit writes mol, sdf, smi, xyz, pdb (other formats: Open Babel)")
    target.write_text(text, encoding="utf-8")
    return {"format": to}, [str(target)], notes


def operation_table(args: dict, outputs: Path):
    path = Path(args["file"])
    target = unique(outputs, f"{path.stem}_properties", ".csv")
    rows, bad = 0, 0
    fields = ["index", "name", "canonical_smiles", "formula", "molecular_weight", "exact_mass", "logP_crippen",
              "tpsa", "h_bond_donors", "h_bond_acceptors", "rotatable_bonds", "rings", "aromatic_rings",
              "heavy_atoms", "formal_charge", "fraction_csp3", "lipinski_violations", "inchikey"]
    with open(target, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for index, mol in enumerate(molecules_of(path)):
            if index >= MAX_MOLECULES:
                break
            if mol is None:
                bad += 1
                continue
            name = mol.GetProp("_Name") if mol.HasProp("_Name") else ""
            writer.writerow({"index": index + 1, "name": name, **properties(mol)})
            rows += 1
    return {"molecules": rows, "unreadable": bad}, [str(target)], []


OPERATIONS = {"properties": operation_properties, "functional_groups": operation_functional_groups,
              "stereo": operation_stereo, "search": operation_search, "draw": operation_draw,
              "convert": operation_convert, "table": operation_table}


def main(raw: str) -> dict:
    try:
        request = json.loads(raw)
    except ValueError as exc:
        return {"ok": False, "error": f"bad request: {exc}"}
    operation = request.get("operation")
    if operation not in OPERATIONS:
        return {"ok": False, "error": f"unknown operation {operation!r}"}
    try:
        import rdkit  # noqa: F401
    except ImportError:
        return {"ok": False, "missing": "rdkit", "error": "RDKit is not installed in the agent's Python"}
    try:
        from rdkit import RDLogger

        RDLogger.DisableLog("rdApp.*")
        result, files, notes = OPERATIONS[operation](request.get("args") or {}, Path(request.get("outputs") or "."))
    except ImportError as exc:
        return {"ok": False, "missing": getattr(exc, "name", "") or str(exc), "error": str(exc)}
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    import rdkit as _rdkit
    return {"ok": True, "result": result, "files": files, "notes": notes + [f"RDKit {_rdkit.__version__}"]}


if __name__ == "__main__":
    reply(main(sys.argv[1] if len(sys.argv) > 1 else sys.stdin.read()))
