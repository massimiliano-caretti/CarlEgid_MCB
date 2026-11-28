"""
The "Chemistry" domain agent: general / inorganic, analytical (the priority: equilibria, titrations, calibration,
validation, uncertainty, lab statistics, spectroscopy, chromatography, chemometrics), physical, organic and
computational chemistry, environmental, food and forensic analytical chemistry. Biochemistry belongs to the Biology
agent.

Golden rule: the model never computes. Its tools (engine/domains/science/chemistry/tools/, logic in engine/domains/science/chemistry) compute
in CarlEgid's process with numpy, or through the free programs the user installed (RDKit in the agent's Python, Open
Babel, OPSIN, OSRA; xTB / PySCF / Cantera / pymatgen / nmrglue / pyOpenMS through run_python), sandboxed and
offline; important results carry an independent "check". The infrared spectroscopy CarlEgid already had
(engine/formats/scientific_files/spectra.py, ftir.py) is the agent's IR module (chem_analyze ir_spectrum, chem_plot spectrum); the
simple reads stay in the main loop as before (inspect_file on a spectrum; the FTIR method guide is the "## Method
guide: FTIR / IR spectra" section of chemistry.md, given verbatim to a main-loop FTIR turn by
engine/domains/framework/playbooks.py, I173), and the molar mass stays there as the keyword-only chem_molar_mass.
Offered only in the turns that need it (engine/domains/framework/on_demand.py): unrelated turns are byte-identical.
"""

from __future__ import annotations

from pathlib import Path

from engine.domains.framework.agent_files import load_agent
from engine.domains.framework.spec import PATH, PROGRAM, PYTHON, Dependency, OnlineService
from engine.domains.science.chemistry.tools import AGENT_TOOLS, ChemMolarMassTool  # noqa: F401  (main_tools: the .md)

AGENT_ENV = "in the agent's Python environment (agent.python_executable): "
DATA_DIR = "~/.local/share/carlegid/chemistry"
OPSIN_URL = "https://github.com/dan2097/opsin/releases"
MASSBANK_URL = "https://github.com/MassBank/MassBank-data/releases"

PUBCHEM = OnlineService("pubchem", "PubChem (NCBI)", "compound properties, identifiers and GHS hazard statements",
                        consent=False, note="public, anonymous; only the compound identifier is sent")
NIST_WEBBOOK = OnlineService("nist_webbook", "NIST Chemistry WebBook", "thermochemical data and reference IR / mass "
                             "spectra, read with fetch_webpage", consent=False,
                             note="public; cite the page and its data source")


def _pip(module: str) -> dict:
    return {"any": AGENT_ENV + f"pip install {module}"}


def _conda(package: str) -> dict:
    return {"any": AGENT_ENV + f"conda install -c conda-forge {package}"}


def _jar_download(url: str, folder: str, name: str) -> dict:
    unix = f"mkdir -p {folder} && download the jar from {url} and save it as {folder}/{name}"
    windows = (f"download the jar from {url} and save it as "
               f"%USERPROFILE%\\{folder.replace('~/', '').replace('/', chr(92))}\\{name}")
    return {"linux": unix, "macos": unix, "windows": windows}


AGENT = load_agent(
    Path(__file__).with_name("chemistry.md"),
    agent_tools=AGENT_TOOLS,
    dependencies=(
        # structures (agent's Python)
        Dependency("rdkit", "RDKit", PYTHON, "rdkit", "molecules: properties, functional groups, stereochemistry, "
                   "substructure / similarity search, 2D drawings, conversions", "BSD-3-Clause", _pip("rdkit"),
                   url="https://www.rdkit.org"),
        Dependency("openbabel", "Open Babel", PROGRAM, "obabel", "conversions between 100+ chemical formats "
                   "(ChemDraw .cdx / .cdxml, MOL2, CML, XYZ, Gaussian input)", "GPL-2.0",
                   {"linux": "sudo apt install openbabel", "macos": "brew install open-babel",
                    "windows": "download the Windows installer from https://github.com/openbabel/openbabel/releases"},
                   url="https://openbabel.org"),
        Dependency("java", "Java runtime", PROGRAM, "java", "runs OPSIN", "GPL-2.0 with Classpath Exception",
                   {"linux": "sudo apt install default-jre", "windows": "winget install EclipseAdoptium.Temurin.21.JRE",
                    "macos": "brew install openjdk"}, url="https://adoptium.net"),
        Dependency("opsin", "OPSIN (~15 MB jar)", PATH, "~/.local/opt/opsin/opsin-cli.jar", "IUPAC / systematic "
                   "name -> structure, offline (setting chemistry.opsin_jar)", "MIT",
                   _jar_download(OPSIN_URL, "~/.local/opt/opsin", "opsin-cli.jar"), url=OPSIN_URL),
        Dependency("osra", "OSRA", PROGRAM, "osra", "picture of a drawn structure -> SMILES, offline", "GPL-2.0",
                   {"linux": "sudo apt install osra",
                    "macos": "build from the sources at https://sourceforge.net/projects/osra/ (no Homebrew formula)",
                    "windows": "download the Windows build from https://sourceforge.net/projects/osra/"},
                   url="https://sourceforge.net/projects/osra/"),
        # numerical libraries of run_python scripts (agent's Python)
        Dependency("scipy", "SciPy", PYTHON, "scipy", "curve fitting, signal processing, optimisation in scripts",
                   "BSD-3-Clause", _pip("scipy"), url="https://scipy.org"),
        Dependency("sklearn", "scikit-learn", PYTHON, "sklearn", "chemometrics: PCA, PLS / PLS-DA, clustering of "
                   "spectra", "BSD-3-Clause", _pip("scikit-learn"), url="https://scikit-learn.org"),
        Dependency("matplotlib", "Matplotlib", PYTHON, "matplotlib", "publication charts in scripts (the agent's "
                   "own charts need nothing)", "PSF-based (Matplotlib licence)", _pip("matplotlib"),
                   url="https://matplotlib.org"),
        Dependency("lmfit", "lmfit", PYTHON, "lmfit", "non-linear fits with parameter uncertainties (peaks, "
                   "kinetics, binding)", "BSD-3-Clause", _pip("lmfit"), url="https://lmfit.github.io/lmfit-py/"),
        Dependency("nmrglue", "nmrglue", PYTHON, "nmrglue", "NMR files: Bruker (fid / ser / acqus / procs), Varian / "
                   "Agilent (fid + procpar), processing, peaks, integrals", "BSD-3-Clause", _pip("nmrglue"),
                   url="https://www.nmrglue.com"),
        Dependency("pyopenms", "pyOpenMS", PYTHON, "pyopenms", "mass spectrometry: mzML / mzXML, peak picking, "
                   "isotope patterns, identification workflows", "BSD-3-Clause", _pip("pyopenms"),
                   url="https://pyopenms.readthedocs.io"),
        Dependency("pymzml", "pymzml", PYTHON, "pymzml", "fast mzML reading", "MIT", _pip("pymzml"),
                   url="https://github.com/pymzml/pymzML"),
        Dependency("mendeleev", "mendeleev", PYTHON, "mendeleev", "element properties (electronegativity, radii, "
                   "ionisation energies, electron configurations)", "MIT", _pip("mendeleev"),
                   url="https://mendeleev.readthedocs.io"),
        Dependency("molmass", "molmass", PYTHON, "molmass", "second, independent molar-mass / isotope computation",
                   "BSD-3-Clause", _pip("molmass"), url="https://github.com/cgohlke/molmass"),
        Dependency("chempy", "ChemPy", PYTHON, "chempy", "equilibria and kinetics systems in scripts",
                   "BSD-2-Clause", _pip("chempy"), url="https://github.com/bjodah/chempy"),
        Dependency("cantera", "Cantera", PYTHON, "cantera", "combustion and complex kinetics, thermodynamic "
                   "equilibrium of gas mixtures", "BSD-3-Clause", _conda("cantera"), url="https://cantera.org"),
        Dependency("pymatgen", "pymatgen", PYTHON, "pymatgen", "crystallography: CIF files, simulated X-ray "
                   "diffraction patterns, structure analysis", "MIT", _pip("pymatgen"), url="https://pymatgen.org"),
        # quantum chemistry: the best free option per OS
        Dependency("pyscf", "PySCF", PYTHON, "pyscf", "quantum chemistry (HF, DFT, MP2, CCSD)", "Apache-2.0",
                   {"linux": AGENT_ENV + "pip install pyscf", "macos": AGENT_ENV + "pip install pyscf"},
                   url="https://pyscf.org", oses=("linux", "macos")),
        Dependency("psi4", "Psi4", PYTHON, "psi4", "quantum chemistry on Windows, where PySCF has no native build",
                   "LGPL-3.0", {"windows": AGENT_ENV + "conda install -c conda-forge psi4"}, url="https://psicode.org",
                   oses=("windows",)),
        Dependency("xtb", "xTB", PROGRAM, "xtb", "fast semi-empirical geometries, conformers, energies (GFN2-xTB)",
                   "LGPL-3.0", {"linux": "conda install -c conda-forge xtb (or the static binary from "
                                         "https://github.com/grimme-lab/xtb/releases)",
                                "macos": "conda install -c conda-forge xtb",
                                "windows": "download the Windows binary from https://github.com/grimme-lab/xtb/releases"},
                   url="https://github.com/grimme-lab/xtb"),
        Dependency("thermorawfileparser", "ThermoRawFileParser", PROGRAM, "ThermoRawFileParser|thermorawfileparser",
                   "Thermo .raw files -> mzML", "Apache-2.0",
                   {"linux": "conda install -c bioconda thermorawfileparser",
                    "macos": "conda install -c bioconda thermorawfileparser",
                    "windows": "download the release zip from https://github.com/compomics/ThermoRawFileParser/releases"},
                   url="https://github.com/compomics/ThermoRawFileParser"),
        # offline data (downloaded only by the user)
        Dependency("massbank", "MassBank MS/MS library (~1 GB, .msp)", PATH, f"{DATA_DIR}/MassBank_NISTformat.msp",
                   "MS/MS spectral matching offline (setting chemistry.ms_library)", "CC BY 4.0 / CC BY-SA (per record)",
                   {"any": f"download MassBank_NISTformat.msp from {MASSBANK_URL} into {DATA_DIR}"},
                   url=MASSBANK_URL),
        Dependency("chembl", "ChEMBL SQLite (~25 GB unpacked)", PATH, f"{DATA_DIR}/chembl", "bioactive molecules "
                   "searched offline with run_python (sqlite3)", "CC BY-SA 3.0",
                   {"any": f"download chembl_<version>_sqlite.tar.gz from https://ftp.ebi.ac.uk/pub/databases/chembl/"
                           f"ChEMBLdb/latest/ and unpack it into {DATA_DIR}/chembl"},
                   url="https://www.ebi.ac.uk/chembl/"),
        Dependency("cod", "Crystallography Open Database (CIF files, ~100 GB)", PATH, f"{DATA_DIR}/cod",
                   "crystal structures offline (CIF) for XRD matching", "public domain (CC0)",
                   {"any": f"rsync -av --delete rsync://www.crystallography.net/cif/ {DATA_DIR}/cod/ (only the "
                           "subset you need is advisable)"}, url="https://www.crystallography.net"),
    ),
    online=(PUBCHEM, NIST_WEBBOOK),
)
