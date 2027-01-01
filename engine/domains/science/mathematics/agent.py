"""
The "Mathematics" domain agent: a complete mathematical laboratory — analysis, algebra (elementary and abstract),
linear algebra, Euclidean and NON-Euclidean geometry (hyperbolic models, sphere, Riemannian metrics), differential
equations, probability and statistics, discrete mathematics, number theory, graphs, logic, numerical analysis,
optimisation, transforms, applied mathematics, finance, games, experimental mathematics; step-by-step checks of
derivations, graded exercises, figures and the file formats of the field.

Golden rule: the model never computes. It understands the problem, declares the setup (and for non-Euclidean work
the space, model and curvature), picks the method and explains the steps; programs compute (carlegid_math through
engine/domains/science/mathematics, or a free CAS through math_cas) and every important result is checked a second, independent way
(the status of each answer says whether the checks agree). The `math` tool of the main loop keeps the quick
calculations available without delegating. Physics and mechanics agents reuse engine/domains/science/mathematics for their maths.
Offered only in the turns that need it (engine/domains/framework/on_demand.py): unrelated turns are byte-identical.
"""

from __future__ import annotations

from pathlib import Path

from engine.domains.framework.agent_files import load_agent
from engine.domains.framework.spec import PROGRAM, PYTHON, Dependency
from engine.domains.science.mathematics.tools import AGENT_TOOLS

AGENT_ENV = "in the agent's Python environment (agent.python_executable): "


def _pip(package: str) -> dict:
    return {"any": AGENT_ENV + f"pip install {package}"}


def _python(key: str, label: str, module: str, purpose: str, licence: str, package: str, url: str,
            install: dict | None = None, oses: tuple[str, ...] = ()) -> Dependency:
    return Dependency(key, label, PYTHON, module, purpose, licence, install or _pip(package), url=url, oses=oses)


AGENT = load_agent(
    Path(__file__).with_name("mathematics.md"),
    agent_tools=AGENT_TOOLS,
    dependencies=(
        # the core of the laboratory (agent's Python)
        _python("sympy", "SymPy", "sympy", "symbolic mathematics: the laboratory's CAS", "BSD-3-Clause", "sympy",
                "https://www.sympy.org"),
        _python("mpmath", "mpmath", "mpmath", "arbitrary-precision numerics: the independent numeric checks, PSLQ",
                "BSD-3-Clause", "mpmath", "https://mpmath.org"),
        _python("numpy", "NumPy", "numpy", "numeric arrays and linear algebra (LAPACK)", "BSD-3-Clause", "numpy",
                "https://numpy.org"),
        _python("scipy", "SciPy", "scipy", "integration, ODE solvers, optimisation (HiGHS), statistics, signals",
                "BSD-3-Clause", "scipy", "https://scipy.org"),
        _python("networkx", "NetworkX", "networkx", "graph theory", "BSD-3-Clause", "networkx", "https://networkx.org"),
        _python("matplotlib", "Matplotlib", "matplotlib", "graphs, surfaces, phase portraits, animations",
                "PSF-based (Matplotlib licence)", "matplotlib", "https://matplotlib.org"),
        _python("pint", "pint", "pint", "quantities with units", "BSD-3-Clause", "pint", "https://pint.readthedocs.io"),
        _python("statsmodels", "statsmodels", "statsmodels", "second regression engine, advanced statistics",
                "BSD-3-Clause", "statsmodels", "https://www.statsmodels.org"),
        _python("numba", "Numba", "numba", "fast loops for experimental mathematics in run_python", "BSD-2-Clause",
                "numba", "https://numba.pydata.org"),
        _python("h5py", "h5py", "h5py", "MATLAB .mat v7.3 files (HDF5)", "BSD-3-Clause", "h5py", "https://www.h5py.org"),
        # optional libraries of specific areas
        _python("shapely", "Shapely", "shapely", "computational geometry: polygon intersections / unions",
                "BSD-3-Clause", "shapely", "https://shapely.readthedocs.io"),
        _python("z3", "Z3 (z3-solver)", "z3", "SMT / first-order logic, constraint problems", "MIT", "z3-solver",
                "https://github.com/Z3Prover/z3"),
        _python("cvxpy", "CVXPY", "cvxpy", "convex optimisation (through run_python)", "Apache-2.0", "cvxpy",
                "https://www.cvxpy.org"),
        _python("highspy", "HiGHS (highspy)", "highspy", "LP / MIP models from .lp / .mps files", "MIT", "highspy",
                "https://highs.dev"),
        _python("cyipopt", "IPOPT (cyipopt)", "cyipopt", "large nonlinear optimisation (through run_python)",
                "EPL-2.0", "cyipopt", "https://cyipopt.readthedocs.io",
                install={"any": AGENT_ENV + "conda install -c conda-forge cyipopt"}),
        _python("control", "python-control", "control", "control systems: root locus, margins, state space",
                "BSD-3-Clause", "control", "https://python-control.org"),
        _python("skfem", "scikit-fem", "skfem", "finite elements in 2D / 3D (through run_python)", "BSD-3-Clause",
                "scikit-fem", "https://scikit-fem.readthedocs.io"),
        _python("dolfinx", "FEniCSx (optional)", "dolfinx", "large finite-element models", "LGPL-3.0", "fenics-dolfinx",
                "https://fenicsproject.org", install={"linux": AGENT_ENV + "conda install -c conda-forge fenics-dolfinx",
                                                      "macos": AGENT_ENV + "conda install -c conda-forge fenics-dolfinx"},
                oses=("linux", "macos")),
        _python("einsteinpy", "EinsteinPy", "einsteinpy", "general-relativity metrics and geodesics (second engine)",
                "MIT", "einsteinpy", "https://einsteinpy.org"),
        _python("geomstats", "geomstats", "geomstats", "statistics and learning on manifolds (hyperbolic spaces)",
                "MIT", "geomstats", "https://geomstats.github.io"),
        _python("pix2tex", "pix2tex (LaTeX-OCR, weights ~100 MB downloaded once)", "pix2tex",
                "formula photo / scan -> LaTeX, offline", "MIT", "pix2tex",
                "https://github.com/lukas-blecher/LaTeX-OCR",
                install={"any": AGENT_ENV + "pip install \"pix2tex[api]\", then run 'latexocr' once with the network "
                                            "on to download the model weights (with the user's permission)"}),
        _python("antlr4", "ANTLR runtime 4.11 (for SymPy's LaTeX parser)", "antlr4", "LaTeX formulas -> SymPy",
                "BSD-3-Clause", "antlr4-python3-runtime==4.11", "https://www.antlr.org"),
        # external free computer-algebra programs (math_cas)
        Dependency("pari", "PARI/GP", PROGRAM, "gp", "number theory, elliptic curves, very large integers",
                   "GPL-2.0-or-later", {"linux": "sudo apt install pari-gp", "macos": "brew install pari",
                                        "windows": "download the installer from https://pari.math.u-bordeaux.fr/download.html"},
                   url="https://pari.math.u-bordeaux.fr"),
        Dependency("gap", "GAP", PROGRAM, "gap", "computational group theory", "GPL-2.0-or-later",
                   {"linux": "sudo apt install gap", "macos": "brew install gap",
                    "windows": "download the installer from https://www.gap-system.org/install/windows/"},
                   url="https://www.gap-system.org"),
        Dependency("singular", "Singular", PROGRAM, "Singular", "commutative algebra, Groebner bases, singularities",
                   "GPL-2.0 / GPL-3.0", {"linux": "sudo apt install singular",
                                         "macos": "conda install -c conda-forge singular",
                                         "windows": "no native build: install it in WSL (wsl --install, then "
                                                    "sudo apt install singular)"},
                   url="https://www.singular.uni-kl.de"),
        Dependency("macaulay2", "Macaulay2", PROGRAM, "M2", "commutative algebra and algebraic geometry",
                   "GPL-2.0-or-later", {"linux": "sudo apt install macaulay2", "macos": "brew install Macaulay2/tap/M2"},
                   url="https://macaulay2.com", oses=("linux", "macos")),
        Dependency("maxima", "Maxima", PROGRAM, "maxima", "a second general CAS for cross-checks", "GPL-2.0",
                   {"linux": "sudo apt install maxima wxmaxima", "macos": "brew install maxima",
                    "windows": "download the installer from https://sourceforge.net/projects/maxima/files/"},
                   url="https://maxima.sourceforge.io"),
        Dependency("octave", "GNU Octave", PROGRAM, "octave-cli|octave", "MATLAB-compatible numerics, .m scripts",
                   "GPL-3.0-or-later", {"linux": "sudo apt install octave", "macos": "brew install octave",
                                        "windows": "winget install GNU.Octave"}, url="https://octave.org"),
        Dependency("julia", "Julia", PROGRAM, "julia", "fast numerical exploration, large searches", "MIT",
                   {"linux": "curl -fsSL https://install.julialang.org | sh",
                    "macos": "curl -fsSL https://install.julialang.org | sh",
                    "windows": "winget install --name Julia --id 9NJNWW8PVKMN -e -s msstore"},
                   url="https://julialang.org"),
        Dependency("lean", "Lean 4 (+ Mathlib: several GB, optional)", PROGRAM, "lean", "formal proofs",
                   "Apache-2.0", {"linux": "curl https://elan.lean-lang.org/elan-init.sh -sSf | sh",
                                  "macos": "curl https://elan.lean-lang.org/elan-init.sh -sSf | sh",
                                  "windows": "download and run elan-init.ps1 from https://github.com/leanprover/elan"},
                   url="https://lean-lang.org"),
    ),
    online=(),
)
