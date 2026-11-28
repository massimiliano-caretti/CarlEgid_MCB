"""
The "Architecture & Civil Engineering" domain agent: the engineer, the architect and the GEOMETRA, with the Italian
regulations — architectural design and dwelling rules, BIM (IFC), structures (reinforced concrete, steel through the
Mechanics tools, timber and X-LAM / CLT), NTC 2018 seismic action and analyses, geotechnics (foundations, retaining
walls, slopes, piles), building physics (U-values, Glaser, mould, energy, acoustics, daylight), urban indices and
permits, computo metrico, SAL and site schedules, topographic survey and coordinate systems, cadastre, valuations,
condominium tables.

Golden rule: the model never computes. Its tools (engine/domains/engineering/architecture/tools.py, logic in engine/domains/engineering/architecture)
compute in CarlEgid's process with numpy and cite the norm clause; every result on a real structure or building says
that it does not replace the qualified engineer / architect / geometra who signs it, nor the municipal / Genio Civile
authorisations. Reused, not duplicated: the Mechanics tools (sections IPE / HEA / HEB, beams, frames, trusses,
buckling, steel; mech_drawing sheets for dimensioned boards), the Geography tools (geo_compute for geodesy and areas
on the ellipsoid, geo_raster for terrain models), create_dxf / create_3d_model, the legislation lookup. Home energy
systems and electrical installations belong to the Electrical & Energy agent; renders and boards to the Graphic
Design and Film & Video agents. Offered only in the turns that need it (engine/domains/framework/on_demand.py): unrelated turns
are byte-identical.
"""

from __future__ import annotations

from pathlib import Path

from engine.domains.framework.agent_files import load_agent
from engine.domains.framework.spec import ENGINE, PATH, PROGRAM, PYTHON, Dependency, OnlineService
from engine.domains.engineering.architecture.tools import AGENT_TOOLS, GRID_PATH
from engine.domains.humanities.geography.tools import GeoComputeTool, GeoRasterTool
from engine.domains.engineering.mechanics.tools import MechComputeTool, MechDrawingTool, MechPlotTool

AGENT_ENV = "in the agent's Python environment (agent.python_executable): "
ENGINE_ENV = "in CarlEgid's own Python environment: "
ODA_URL = "https://www.opendesign.com/guestfiles/oda_file_converter"


def _agent_pip(package: str) -> dict:
    return {"any": AGENT_ENV + f"pip install {package}"}


def _download(url: str, what: str = "the installer") -> dict:
    return {"linux": f"download {what} for Linux from {url}", "windows": f"download {what} for Windows from {url}",
            "macos": f"download {what} for macOS from {url}"}


OMI = OnlineService("omi", "Agenzia delle Entrate - OMI quotations", "property market quotations (€/m² ranges by "
                    "municipality, zone and type) for valuations", consent=False,
                    note="public pages read with web_search / fetch_webpage; the half-year of the quotation is cited")
INGV = OnlineService("ingv_hazard", "INGV seismic hazard maps", "ag, F0, Tc* and hazard maps of a site when the NTC "
                     "grid file is not installed", consent=False, note="public, anonymous; the coordinates are sent")
PRICE_LISTS = OnlineService("price_lists", "Regional price lists (prezzari regionali)", "unit prices of the works of "
                            "the region and year for the computo metrico", consent=False,
                            note="public pages / downloads of the regions; the list, year and item code are cited")
NORMATTIVA = OnlineService("normattiva", "Normattiva and the official journals", "the text in force of laws and "
                           "decrees (DPR 380/2001, DM 236/89, D.Lgs 81/08, NTC 2018...)", consent=False,
                           note="public; the legislation tool is used first")

AGENT = load_agent(
    Path(__file__).with_name("architecture.md"),
    agent_tools=(*AGENT_TOOLS, MechComputeTool, MechPlotTool, MechDrawingTool, GeoComputeTool, GeoRasterTool),
    dependencies=(
        Dependency("numpy", "NumPy (engine)", ENGINE, "numpy", "the agent's own computations (spectra, modal "
                   "analysis, slopes, Glaser)", "BSD-3-Clause", {"any": ENGINE_ENV + "pip install numpy"},
                   url="https://numpy.org", optional=False),
        Dependency("pyproj", "pyproj (PROJ)", ENGINE, "pyproj", "exact coordinate transformations (Gauss-Boaga, "
                   "UTM-ETRF2000, with the IGM .gsb grids when the user has them); without it a 7-parameter "
                   "Helmert shift (metre level)", "MIT", {"any": ENGINE_ENV + "pip install pyproj"},
                   url="https://pyproj4.github.io/pyproj"),
        Dependency("ifcopenshell", "IfcOpenShell (engine)", ENGINE, "ifcopenshell", "IFC models: quantities of "
                   "spaces and elements, properties (without it only a text summary)", "LGPL-3.0",
                   {"any": ENGINE_ENV + "pip install ifcopenshell"}, url="https://ifcopenshell.org"),
        Dependency("ifcopenshell_scripts", "IfcOpenShell (scripts)", PYTHON, "ifcopenshell", "IFC editing, clash "
                   "detection (ifcclash), schedules and COBie in run_python", "LGPL-3.0",
                   _agent_pip("ifcopenshell"), url="https://ifcopenshell.org"),
        Dependency("ntc_grid", "NTC 2018 seismic grid (Allegato B)", PATH, GRID_PATH, "ag, F0 and Tc* of any "
                   "Italian site for the 9 return periods (10,751 nodes)", "public (annex of the DM 14/1/2008, "
                   "confirmed by the NTC 2018)",
                   {"any": "save the Allegato B table (ID LON LAT and ag F0 Tc* for TR = 30 ... 2475 years) as a "
                           f"CSV / text file at {GRID_PATH} (from the Spettri-NTC package of the Consiglio "
                           "Superiore dei Lavori Pubblici or the published annex)"},
                   url="https://www.cslp.mit.gov.it"),
        Dependency("pynite", "PyNite", PYTHON, "Pynite", "3D frames and plates in scripts (second opinion on "
                   "frames beyond the Mechanics tools)", "MIT", _agent_pip("PyNiteFEA"),
                   url="https://github.com/JWock82/Pynite"),
        Dependency("openseespy", "OpenSeesPy", PYTHON, "openseespy", "nonlinear static (pushover) and dynamic "
                   "analyses of existing buildings", "OpenSees licence (free for education, research and "
                   "non-profit use)", _agent_pip("openseespy"), url="https://openseespydoc.readthedocs.io"),
        Dependency("pyroomacoustics", "pyroomacoustics", PYTHON, "pyroomacoustics", "room acoustics simulation "
                   "(image source, ray tracing) beyond Sabine / Eyring", "MIT", _agent_pip("pyroomacoustics"),
                   url="https://github.com/LCAV/pyroomacoustics"),
        Dependency("ladybug", "Ladybug Tools (core)", PYTHON, "ladybug", "EPW weather files, sun paths, radiation "
                   "and comfort for daylight / energy studies", "AGPL-3.0", _agent_pip("ladybug-core"),
                   url="https://www.ladybug.tools"),
        Dependency("laspy", "laspy", PYTHON, "laspy", "reading LAS / LAZ point clouds in scripts (sections, "
                   "volumes, densities)", "BSD-2-Clause", _agent_pip("laspy[lazrs]"),
                   url="https://laspy.readthedocs.io"),
        Dependency("ezdxf", "ezdxf", PYTHON, "ezdxf", "full DXF plans in scripts (layers, hatches, dimensions, "
                   "blocks)", "MIT", _agent_pip("ezdxf"), url="https://ezdxf.mozman.at"),
        # DWG (decision of the user: both converters, each installed only after the user's go-ahead)
        Dependency("oda_converter", "ODA File Converter", PROGRAM, "ODAFileConverter|ODAFileConverter.exe",
                   "DWG <-> DXF conversion, every DWG version (the most complete)", "freeware (Open Design "
                   "Alliance terms, no fee)",
                   {"linux": f"download the .deb or .rpm from {ODA_URL} and install it (sudo apt install "
                             "./ODAFileConverter_*.deb); headless use needs xvfb (sudo apt install xvfb)",
                    "windows": f"download and run the installer from {ODA_URL}",
                    "macos": f"download the .dmg from {ODA_URL}"}, url=ODA_URL),
        Dependency("libredwg", "LibreDWG (dwg2dxf)", PROGRAM, "dwg2dxf|dwg2dxf.exe", "DWG -> DXF conversion when "
                   "ODA File Converter is missing (partial on recent DWG versions)", "GPL-3.0+",
                   {"linux": "sudo apt install libredwg-tools (recent Debian / Ubuntu; otherwise build it from "
                             "https://www.gnu.org/software/libredwg/)",
                    "windows": "download the win64 zip from https://github.com/LibreDWG/libredwg/releases, unpack "
                               "it and add the folder to PATH",
                    "macos": "brew install libredwg"}, url="https://www.gnu.org/software/libredwg/"),
        Dependency("freecad", "FreeCAD (BIM and FEM workbenches)", PROGRAM, "freecadcmd|FreeCADCmd", "BIM models "
                   "(IFC import / export), TechDraw boards, FEM of structural elements", "LGPL-2.0+",
                   {"linux": "sudo apt install freecad (or the AppImage / flatpak from freecad.org)",
                    "windows": "winget install FreeCAD.FreeCAD", "macos": "brew install --cask freecad"},
                   url="https://www.freecad.org"),
        Dependency("blender", "Blender (+ the Bonsai BIM extension)", PROGRAM, "blender|blender.exe",
                   "photorealistic renders and walkthrough videos; Bonsai (BlenderBIM) for IFC authoring",
                   "GPL-2.0+ (Bonsai: GPL-3.0)",
                   {"linux": "sudo snap install blender --classic (then Bonsai from Edit > Preferences > Get "
                             "Extensions)",
                    "windows": "winget install BlenderFoundation.Blender (then the Bonsai extension)",
                    "macos": "brew install --cask blender (then the Bonsai extension)"},
                   url="https://www.blender.org"),
        Dependency("energyplus", "EnergyPlus", PROGRAM, "energyplus|EnergyPlus|energyplus.exe", "dynamic building "
                   "energy simulation (IDF / epJSON models, hourly)", "BSD-3-Clause (EnergyPlus licence)",
                   _download("https://energyplus.net/downloads"), url="https://energyplus.net"),
        Dependency("radiance", "Radiance", PROGRAM, "rtrace|rtrace.exe", "physically based daylight and glare "
                   "simulation", "Radiance licence (BSD-like)",
                   {"linux": "sudo apt install radiance",
                    "windows": "download the installer from https://github.com/LBNL-ETA/Radiance/releases",
                    "macos": "download the .pkg from https://github.com/LBNL-ETA/Radiance/releases"},
                   url="https://www.radiance-online.org"),
        Dependency("cloudcompare", "CloudCompare", PROGRAM, "CloudCompare|cloudcompare|cloudcompare.CloudCompare",
                   "point clouds (E57 / LAS / PLY): registration, sections, distances, volumes", "GPL-2.0+",
                   {"linux": "sudo snap install cloudcompare (or flatpak install org.cloudcompare.CloudCompare)",
                    "windows": "winget install CloudCompare.CloudCompare",
                    "macos": "download the .dmg from https://www.cloudcompare.org"},
                   url="https://www.cloudcompare.org"),
        Dependency("opendronemap", "OpenDroneMap (Docker)", PROGRAM, "docker|docker.exe", "drone photogrammetry: "
                   "orthophotos, DSM, point clouds (runs as the opendronemap/odm Docker image, pulled only with the "
                   "user's OK)", "AGPL-3.0",
                   {"linux": "sudo apt install docker.io, then docker pull opendronemap/odm",
                    "windows": "winget install Docker.DockerDesktop, then docker pull opendronemap/odm",
                    "macos": "brew install --cask docker, then docker pull opendronemap/odm"},
                   url="https://opendronemap.org"),
        Dependency("sweethome3d", "Sweet Home 3D", PROGRAM, "sweethome3d|SweetHome3D|SweetHome3D.exe",
                   "interior design: furnished plans and 3D views (.sh3d)", "GPL-2.0+",
                   {"linux": "sudo apt install sweethome3d", "windows": "winget install eTeks.SweetHome3D",
                    "macos": "brew install --cask sweet-home3d"}, url="https://www.sweethome3d.com"),
        Dependency("librecad", "LibreCAD", PROGRAM, "librecad|LibreCAD|librecad.exe", "2D CAD drawing of plans "
                   "and details (DXF)", "GPL-2.0+",
                   {"linux": "sudo apt install librecad", "windows": "winget install LibreCAD.LibreCAD",
                    "macos": "brew install --cask librecad"}, url="https://librecad.org"),
        Dependency("openlca", "openLCA", PROGRAM, "openLCA|openlca|openLCA.exe", "life cycle assessment of "
                   "materials and buildings (with free databases)", "MPL-2.0",
                   _download("https://www.openlca.org/download/"), url="https://www.openlca.org"),
        Dependency("code_aster", "Code_Aster (salome_meca)", PROGRAM, "run_aster|as_run", "advanced finite element "
                   "analysis of structures (nonlinear, dynamics)", "GPL-3.0",
                   {"linux": "download salome_meca (container) from https://code-aster.org/spip.php?rubrique21"},
                   url="https://code-aster.org", oses=("linux",)),
        Dependency("rtklib", "RTKLIB", PROGRAM, "rnx2rtkp|rnx2rtkp.exe", "GNSS post-processing of RINEX "
                   "observations (static, PPK) against a CORS station", "BSD-2-Clause",
                   {"linux": "sudo apt install rtklib",
                    "windows": "download RTKLIB from https://www.rtklib.com and add its bin folder to PATH",
                    "macos": "build it from https://github.com/tomojitakasu/RTKLIB (make in app/consapp)"},
                   url="https://www.rtklib.com"),
        # cadastral programs of the Agenzia delle Entrate: Windows only (elsewhere guidance, or Wine)
        Dependency("pregeo", "PREGEO (Agenzia delle Entrate)", PROGRAM, "PREGEO10.exe|Pregeo.exe|pregeo10",
                   "frazionamenti and tipi mappali (survey updates of the cadastral map)",
                   "free (Agenzia delle Entrate)",
                   {"windows": "download PREGEO from https://www.agenziaentrate.gov.it (Schede > Aggiornamento dati "
                               "catastali e ipotecari > software)"},
                   url="https://www.agenziaentrate.gov.it", oses=("windows",)),
        Dependency("docfa", "DOCFA (Agenzia delle Entrate)", PROGRAM, "DOCFA.exe|Docfa.exe|docfa",
                   "accatastamenti and variations of building units (planimetries, classification)",
                   "free (Agenzia delle Entrate)",
                   {"windows": "download DOCFA from https://www.agenziaentrate.gov.it (Schede > Aggiornamento dati "
                               "catastali e ipotecari > software)"},
                   url="https://www.agenziaentrate.gov.it", oses=("windows",)),
    ),
    online=(NORMATTIVA, OMI, INGV, PRICE_LISTS),
)
