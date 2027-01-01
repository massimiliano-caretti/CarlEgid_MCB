"""
The "Physics" domain agent: theoretical, computational and experimental physics, astrophysics included —
electromagnetism, optics, thermodynamics and statistical mechanics, quantum mechanics, special and general relativity,
nuclear and particle physics, condensed matter, waves and acoustics, plasma, fluids, biophysics basics, astrophysics
and cosmology; data analysis of the user's own experiments (fits with error bars, uncertainties, theory vs data,
video motion analysis, audio and photographed patterns, plots read from pictures, lab reports). The user has no lab:
instrument control and data acquisition are not built. Rigid-body mechanics, structures and machine design belong to
the Mechanics agent; observational astronomy (ephemerides, sky, eclipses) to the Astronomy agent.

Golden rule: the model never computes. Its tools (engine/domains/science/physics/tools/, logic in engine/domains/science/physics) compute in
CarlEgid's process with numpy, or through the free libraries the user installed in the agent's Python (OpenCV, h5py,
igor2, scikit-rf, uproot, pint, scipy, astropy: engine/sandbox/helpers/physics_engine.py, sandboxed and offline);
units and dimensions are checked, uncertainties always given, CODATA constants cited, and important results carry an
independent "check". FITS reading (engine/formats/scientific_files/fits.py) is shared with the Astronomy agent and inspect_file; the
astrophysics method guide is the "## Method guide: astrophysics" section of physics.md (I173: a main-loop
astrophysics turn gets it verbatim from engine/domains/framework/playbooks.py, and that topic offers this agent),
and the astronomy catalogues of science_db (SIMBAD, VizieR, Gaia, MAST, NASA ADS) are this agent's sources (arXiv is shared). A constant stays
in the main loop as the keyword-only phys_constant.
Offered only in the turns that need it (engine/domains/framework/on_demand.py): unrelated turns are byte-identical.
"""

from __future__ import annotations

from pathlib import Path

from engine.domains.framework.agent_files import load_agent
from engine.domains.framework.spec import PROGRAM, PYTHON, Dependency, OnlineService
from engine.domains.science.physics.tools import AGENT_TOOLS, PhysConstantTool  # noqa: F401  (main_tools: the .md)

AGENT_ENV = "in the agent's Python environment (agent.python_executable): "


def _pip(module: str) -> dict:
    return {"any": AGENT_ENV + f"pip install {module}"}


def _conda(package: str) -> dict:
    return {"any": AGENT_ENV + f"conda install -c conda-forge {package}"}


SCIENCE_DB = "through the science_db tool (read-only queries; object names and coordinates are sent)"
SIMBAD = OnlineService("simbad", "SIMBAD (CDS)", "astronomical objects: identifiers, coordinates, types " + SCIENCE_DB,
                       consent=False)
VIZIER = OnlineService("vizier", "VizieR (CDS)", "published astronomical catalogues " + SCIENCE_DB, consent=False)
GAIA = OnlineService("gaia", "Gaia archive (ESA)", "Gaia DR3 astrometry and photometry cone searches " + SCIENCE_DB,
                     consent=False)
MAST = OnlineService("mast", "MAST (STScI)", "Hubble / JWST / TESS / Kepler observations " + SCIENCE_DB, consent=False)
ADS = OnlineService("ads", "NASA ADS", "astrophysics literature " + SCIENCE_DB, consent=False,
                    note="needs the user's free ADS token (science_db settings)")
PDG = OnlineService("pdg", "Particle Data Group", "particle properties and reviews, read with fetch_webpage when the "
                    "offline `particle` package is not installed", consent=False,
                    note="public; cite the PDG edition (year) of every value")

AGENT = load_agent(
    Path(__file__).with_name("physics.md"),
    agent_tools=AGENT_TOOLS,
    dependencies=(
        # numerical core (agent's Python; CarlEgid's own tools need only numpy in the engine)
        Dependency("numpy", "NumPy", PYTHON, "numpy", "arrays of every computation in scripts and the helper",
                   "BSD-3-Clause", _pip("numpy"), url="https://numpy.org", optional=False),
        Dependency("scipy", "SciPy", PYTHON, "scipy", "ODEs, special functions, optimisation, sparse eigenproblems, "
                   "MATLAB .mat files, the CODATA check (scipy.constants)", "BSD-3-Clause", _pip("scipy"),
                   url="https://scipy.org"),
        Dependency("sympy", "SymPy", PYTHON, "sympy", "symbolic derivations (Lagrangians, commutators, series)",
                   "BSD-3-Clause", _pip("sympy"), url="https://www.sympy.org"),
        Dependency("pint", "Pint", PYTHON, "pint", "units in scripts and the independent check of conversions",
                   "BSD-3-Clause", _pip("pint"), url="https://pint.readthedocs.io"),
        Dependency("uncertainties", "uncertainties", PYTHON, "uncertainties", "first-order uncertainty propagation "
                   "with correlations in scripts", "BSD-3-Clause", _pip("uncertainties"),
                   url="https://pythonhosted.org/uncertainties/"),
        Dependency("numba", "Numba", PYTHON, "numba", "fast Monte Carlo loops (Ising, random walks) in scripts",
                   "BSD-2-Clause", _pip("numba"), url="https://numba.pydata.org"),
        Dependency("matplotlib", "Matplotlib", PYTHON, "matplotlib", "publication figures in scripts (the agent's "
                   "own charts need nothing)", "PSF-based (Matplotlib licence)", _pip("matplotlib"),
                   url="https://matplotlib.org"),
        # data analysis
        Dependency("lmfit", "lmfit", PYTHON, "lmfit", "non-linear fits with bounds, constraints and confidence "
                   "intervals in scripts", "BSD-3-Clause", _pip("lmfit"), url="https://lmfit.github.io/lmfit-py/"),
        Dependency("iminuit", "iminuit", PYTHON, "iminuit", "MINUIT minimisation with MINOS errors (the particle-"
                   "physics standard)", "MIT (MINUIT2 LGPL-2.1)", _pip("iminuit"), url="https://scikit-hep.org/iminuit/"),
        Dependency("emcee", "emcee", PYTHON, "emcee", "MCMC posteriors for hard fits", "MIT", _pip("emcee"),
                   url="https://emcee.readthedocs.io"),
        # data formats and media
        Dependency("opencv", "OpenCV", PYTHON, "cv2", "motion tracking in phone videos (pendulum, projectile, cart)",
                   "Apache-2.0", _pip("opencv-python-headless"), url="https://opencv.org"),
        Dependency("skimage", "scikit-image", PYTHON, "skimage", "lab images: fringes, spots, edges, distances in "
                   "scripts", "BSD-3-Clause", _pip("scikit-image"), url="https://scikit-image.org"),
        Dependency("h5py", "h5py", PYTHON, "h5py", "HDF5 / NeXus / netCDF-4 / MATLAB v7.3 files", "BSD-3-Clause",
                   _pip("h5py"), url="https://www.h5py.org"),
        Dependency("netcdf4", "netCDF4", PYTHON, "netCDF4", "netCDF files in scripts (xarray backend)", "MIT",
                   _pip("netCDF4"), url="https://unidata.github.io/netcdf4-python/"),
        Dependency("xarray", "xarray", PYTHON, "xarray", "labelled multidimensional data (netCDF, HDF5) in scripts",
                   "Apache-2.0", _pip("xarray"), url="https://xarray.dev"),
        Dependency("igor2", "igor2", PYTHON, "igor2", "Igor Pro waves (.ibw) and packed experiments (.pxp)",
                   "LGPL-3.0", _pip("igor2"), url="https://github.com/AFM-analysis/igor2"),
        Dependency("scikit_rf", "scikit-rf", PYTHON, "skrf", "Touchstone network files (.s1p / .s2p / .sNp)",
                   "BSD-3-Clause", _pip("scikit-rf"), url="https://scikit-rf.org"),
        # theory / computation
        Dependency("astropy", "astropy", PYTHON, "astropy", "astrophysics: units, coordinates, FITS / WCS, cosmology "
                   "(the independent cosmology check)", "BSD-3-Clause", _pip("astropy"), url="https://www.astropy.org"),
        Dependency("astroquery", "astroquery", PYTHON, "astroquery", "catalogue queries in scripts (SIMBAD, VizieR, "
                   "Gaia, MAST): online, declared", "BSD-3-Clause", _pip("astroquery"),
                   url="https://astroquery.readthedocs.io"),
        Dependency("photutils", "photutils", PYTHON, "photutils", "aperture / PSF photometry of FITS images",
                   "BSD-3-Clause", _pip("photutils"), url="https://photutils.readthedocs.io"),
        Dependency("qutip", "QuTiP", PYTHON, "qutip", "open quantum systems, spin dynamics, master equations",
                   "BSD-3-Clause", _pip("qutip"), url="https://qutip.org"),
        Dependency("einsteinpy", "EinsteinPy", PYTHON, "einsteinpy", "general relativity: metrics, geodesics, "
                   "symbolic tensors", "MIT", _pip("einsteinpy"), url="https://einsteinpy.org"),
        Dependency("particle", "particle", PYTHON, "particle", "PDG particle data offline (masses, widths, "
                   "lifetimes, quantum numbers)", "BSD-3-Clause", _pip("particle"),
                   url="https://github.com/scikit-hep/particle"),
        Dependency("pythtb", "PythTB", PYTHON, "pythtb", "tight-binding band structures in 1D-3D", "GPL-3.0",
                   _pip("pythtb"), url="https://www.physics.rutgers.edu/pythtb/"),
        Dependency("pymatgen", "pymatgen", PYTHON, "pymatgen", "crystals and CIF files (shared with Chemistry)", "MIT",
                   _pip("pymatgen"), url="https://pymatgen.org"),
        Dependency("fluids", "fluids", PYTHON, "fluids", "fluid dynamics correlations (drag, pipe flow, "
                   "atmosphere)", "MIT", _pip("fluids"), url="https://fluids.readthedocs.io"),
        Dependency("scikit_fem", "scikit-fem", PYTHON, "skfem", "finite elements (electrostatics, heat, waves)",
                   "BSD-3-Clause", _pip("scikit-fem"), url="https://scikit-fem.readthedocs.io"),
        # FDTD electromagnetics: MEEP has no native Windows build; the pure-Python fdtd package is Windows' choice
        Dependency("meep", "MEEP", PYTHON, "meep", "FDTD electromagnetic simulations (waveguides, cavities, "
                   "scattering)", "GPL-2.0+", {"linux": AGENT_ENV + "conda install -c conda-forge pymeep",
                                                "macos": AGENT_ENV + "conda install -c conda-forge pymeep"},
                   url="https://meep.readthedocs.io", oses=("linux", "macos")),
        Dependency("fdtd", "fdtd (Python)", PYTHON, "fdtd", "FDTD electromagnetic simulations on Windows, where MEEP "
                   "has no native build", "MIT", {"windows": AGENT_ENV + "pip install fdtd"},
                   url="https://github.com/flaport/fdtd", oses=("windows",)),
        # programs
        Dependency("gnuplot", "gnuplot", PROGRAM, "gnuplot", "plots from .gp scripts and .dat files", "gnuplot "
                   "licence (free)", {"linux": "sudo apt install gnuplot", "macos": "brew install gnuplot",
                                      "windows": "download the installer from "
                                                 "https://sourceforge.net/projects/gnuplot/files/gnuplot/"},
                   url="http://www.gnuplot.info"),
        Dependency("paraview", "ParaView", PROGRAM, "paraview|pvpython", "3D fields of simulations (VTK / VTU, "
                   "HDF5)", "BSD-3-Clause", {"linux": "sudo apt install paraview",
                                             "windows": "winget install Kitware.ParaView",
                                             "macos": "brew install --cask paraview"},
                   url="https://www.paraview.org"),
        Dependency("ffmpeg", "FFmpeg", PROGRAM, "ffmpeg", "converts phone videos / recordings (MOV, M4A) when OpenCV "
                   "or the WAV reader cannot open them", "LGPL-2.1+ / GPL-2.0+",
                   {"linux": "sudo apt install ffmpeg", "windows": "winget install Gyan.FFmpeg",
                    "macos": "brew install ffmpeg"}, url="https://ffmpeg.org"),
        # optional heavy modules: installed only if the user asks
        Dependency("uproot", "uproot (+ awkward)", PYTHON, "uproot", "ROOT files (.root) without ROOT: TTrees and "
                   "histograms", "BSD-3-Clause", _pip("uproot awkward"), url="https://uproot.readthedocs.io"),
        Dependency("root", "CERN ROOT (optional, ~1 GB)", PROGRAM, "root", "the full ROOT framework (only if asked)",
                   "LGPL-2.1+", {"linux": AGENT_ENV + "conda install -c conda-forge root",
                                 "macos": "brew install root",
                                 "windows": "download the Windows installer from https://root.cern/install/"},
                   url="https://root.cern"),
        Dependency("geant4", "Geant4 (optional, several GB with data)", PROGRAM, "geant4-config", "particle-matter "
                   "Monte Carlo (only if asked)", "Geant4 Software Licence (free)",
                   {"linux": AGENT_ENV + "conda install -c conda-forge geant4",
                    "macos": AGENT_ENV + "conda install -c conda-forge geant4",
                    "windows": "build from the sources: https://geant4.web.cern.ch/download/"},
                   url="https://geant4.web.cern.ch"),
        Dependency("openfoam", "OpenFOAM (optional)", PROGRAM, "simpleFoam|foamRun", "CFD (only if asked)", "GPL-3.0",
                   {"linux": "sudo apt install openfoam (openfoam.org packages)",
                    "macos": "run it in Docker: https://develop.openfoam.com/Development/openfoam/-/wikis/precompiled/docker",
                    "windows": "use WSL (Ubuntu) and install the Linux package, or blueCFD-Core from "
                               "https://bluecfd.github.io/Core/"}, url="https://openfoam.org"),
        Dependency("elmer", "Elmer FEM (optional)", PROGRAM, "ElmerSolver", "multiphysics finite elements (only if "
                   "asked)", "GPL-2.0+ / LGPL-2.1+",
                   {"linux": "sudo apt-add-repository ppa:elmer-csc-ubuntu/elmer-csc-ppa && sudo apt install elmerfem-csc",
                    "windows": "download the installer from https://www.elmerfem.org/blog/binaries/",
                    "macos": "brew tap elmercsc/homebrew-elmer && brew install elmer"},
                   url="https://www.elmerfem.org"),
    ),
    online=(SIMBAD, VIZIER, GAIA, MAST, ADS, PDG),
)
