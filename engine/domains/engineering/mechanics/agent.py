"""
The "Mechanics" domain agent: study, design and workshop — rational mechanics, statics and structures, strength of
materials and fatigue, machine elements, tolerances and fits, parametric CAD and technical drawing, finite elements,
mechanisms, vibrations, fluids and fluid power, thermodynamics and heat transfer, materials, robotics, automotive,
building services, welding, machinery regulations (guidance), pressure vessels, tribology, metrology and quality,
reliability, sheet metal, part cost.

Golden rule: the model never computes. Its tools (engine/domains/engineering/mechanics/tools.py, logic in engine/domains/engineering/mechanics) compute
in CarlEgid's process with numpy, reading every input as a quantity with its unit; important results carry an
independent "check" and warnings for absurd or unsafe values. CadQuery / build123d / FreeCAD, gmsh + CalculiX /
scikit-fem, SymPy mechanics, PyChrono / pymunk, fluids, CoolProp and the Robotics Toolbox run through run_python when
the user installed them (never installed by CarlEgid). The DXF drawings (create_dxf, engine/formats/cad/dxf*) and the 3D
models (create_3d_model, engine/formats/mesh3d) CarlEgid already had are the agent's drawing and modelling tools, shared with
the electronics enclosures; their simple uses stay in the main loop as before (keyword-only), and the quick ISO fit
lookup stays there as mech_fit. 3D printing and CNC belong to the Digital Fabrication agent.
Offered only in the turns that need it (engine/domains/framework/on_demand.py): unrelated turns are byte-identical.
"""

from __future__ import annotations

from pathlib import Path

from engine.domains.framework.agent_files import load_agent
from engine.domains.framework.spec import PROGRAM, PYTHON, Dependency
from engine.domains.engineering.mechanics.tools import AGENT_TOOLS, MechFitTool  # noqa: F401  (main_tools: the .md)

AGENT_ENV = "in the agent's Python environment (agent.python_executable): "


def _pip(module: str) -> dict:
    return {"any": AGENT_ENV + f"pip install {module}"}


def _conda(package: str, channel: str = "conda-forge") -> dict:
    return {"any": AGENT_ENV + f"conda install -c {channel} {package}"}


AGENT = load_agent(
    Path(__file__).with_name("mechanics.md"),
    agent_tools=AGENT_TOOLS,
    dependencies=(
        Dependency("sympy", "SymPy", PYTHON, "sympy", "symbolic mechanics: Lagrange / Kane equations "
                   "(sympy.physics.mechanics), exact derivations", "BSD-3-Clause", _pip("sympy"),
                   url="https://www.sympy.org"),
        Dependency("pint", "Pint", PYTHON, "pint", "units in run_python scripts (the agent's tools check units "
                   "themselves)", "BSD-3-Clause", _pip("pint"), url="https://pint.readthedocs.io"),
        Dependency("scipy", "SciPy", PYTHON, "scipy", "ODE integration, optimisation, eigenproblems in scripts",
                   "BSD-3-Clause", _pip("scipy"), url="https://scipy.org"),
        Dependency("matplotlib", "Matplotlib", PYTHON, "matplotlib", "publication charts and animations in "
                   "scripts (the agent's own charts need nothing)", "PSF-based (Matplotlib licence)",
                   _pip("matplotlib"), url="https://matplotlib.org"),
        Dependency("anastruct", "anaStruct", PYTHON, "anastruct", "second opinion on 2D frames and trusses",
                   "GPL-3.0", _pip("anastruct"), url="https://github.com/ritchie46/anaStruct"),
        Dependency("fluids", "fluids", PYTHON, "fluids", "pipe fittings, valves, compressible flow, pump and fan "
                   "correlations", "MIT", _pip("fluids"), url="https://github.com/CalebBell/fluids"),
        Dependency("coolprop", "CoolProp", PYTHON, "CoolProp", "properties of water / steam, air, refrigerants: "
                   "Rankine and refrigeration cycles, psychrometrics", "MIT", _pip("CoolProp"),
                   url="http://www.coolprop.org"),
        Dependency("cadquery", "CadQuery", PYTHON, "cadquery", "parametric CAD from a description: parts, "
                   "assemblies, STEP / STL / DXF export", "Apache-2.0", _pip("cadquery"),
                   url="https://cadquery.readthedocs.io"),
        Dependency("build123d", "build123d", PYTHON, "build123d", "parametric CAD (alternative API on the same "
                   "OpenCascade kernel)", "Apache-2.0", _pip("build123d"), url="https://build123d.readthedocs.io"),
        Dependency("freecad", "FreeCAD (headless)", PROGRAM, "freecadcmd|FreeCADCmd", "opening / converting "
                   ".FCStd and STEP models, TechDraw sheets, FEM workbench", "LGPL-2.0+",
                   {"linux": "sudo apt install freecad (or the AppImage / flatpak from freecad.org)",
                    "windows": "winget install FreeCAD.FreeCAD", "macos": "brew install --cask freecad"},
                   url="https://www.freecad.org"),
        Dependency("gmsh", "Gmsh (Python API)", PYTHON, "gmsh", "finite element meshes from geometry or STEP",
                   "GPL-2.0+", _pip("gmsh"), url="https://gmsh.info"),
        Dependency("scikit_fem", "scikit-fem", PYTHON, "skfem", "finite elements in pure Python: elasticity, "
                   "heat, modal analysis on small models", "BSD-3-Clause", _pip("scikit-fem"),
                   url="https://scikit-fem.readthedocs.io"),
        Dependency("meshio", "meshio", PYTHON, "meshio", "mesh conversions (gmsh .msh, Abaqus / CalculiX .inp, "
                   "VTK)", "MIT", _pip("meshio"), url="https://github.com/nschloe/meshio"),
        # FEM solver: the best free option per OS
        Dependency("calculix", "CalculiX (ccx)", PROGRAM, "ccx|ccx_static|ccx_2.21", "finite element solver: "
                   "static stress, frequencies, buckling, heat (Abaqus-like .inp input)", "GPL-2.0",
                   {"linux": "sudo apt install calculix-ccx", "macos": "conda install -c conda-forge calculix"},
                   url="http://www.calculix.de", oses=("linux", "macos")),
        Dependency("prepomax", "PrePoMax (with CalculiX)", PROGRAM, "PrePoMax|PrePoMax.exe", "finite elements on "
                   "Windows: pre/post-processor bundling the CalculiX solver", "GPL-3.0",
                   {"windows": "download the zip from https://prepomax.fs.um.si/downloads/ and unpack it (no "
                               "installer); add its folder to PATH"},
                   url="https://prepomax.fs.um.si", oses=("windows",)),
        Dependency("pymunk", "pymunk", PYTHON, "pymunk", "2D rigid-body simulation of mechanisms", "MIT",
                   _pip("pymunk"), url="https://www.pymunk.org"),
        Dependency("pychrono", "PyChrono", PYTHON, "pychrono", "3D multibody dynamics (joints, contacts, "
                   "vehicles)", "BSD-3-Clause", _conda("pychrono", "projectchrono"),
                   url="https://projectchrono.org/pychrono/"),
        Dependency("ezdxf", "ezdxf", PYTHON, "ezdxf", "full DXF reading / writing in scripts (dimensions, "
                   "hatches, blocks beyond create_dxf)", "MIT", _pip("ezdxf"), url="https://ezdxf.mozman.at"),
        Dependency("trimesh", "trimesh", PYTHON, "trimesh", "mesh volume, mass properties, sections of STL / OBJ "
                   "models in scripts", "MIT", _pip("trimesh"), url="https://trimesh.org"),
        Dependency("roboticstoolbox", "Robotics Toolbox for Python", PYTHON, "roboticstoolbox", "robot arm models, "
                   "kinematics, Jacobians, trajectories", "MIT", _pip("roboticstoolbox-python"),
                   url="https://github.com/petercorke/robotics-toolbox-python"),
        Dependency("reliability", "reliability", PYTHON, "reliability", "Weibull with censored data, "
                   "accelerated life testing, system reliability", "LGPL-3.0", _pip("reliability"),
                   url="https://reliability.readthedocs.io"),
    ),
)
