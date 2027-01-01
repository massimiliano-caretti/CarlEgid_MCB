"""
The "Astronomy" domain agent: astronomical geography and observational astronomy (the Earth and its motions, seasons
and insolation, celestial coordinates, time and calendars, sundials, the Moon and eclipses, tides, ephemerides,
sky charts, "what can I see tonight", satellite passes, plate solving of night-sky photos, learning mode).
Astrophysics stays with the Physics agent; geographic coordinates and climate are shared with Geography.

Golden rule: positions, times, eclipses and ephemerides are computed by the tools (engine/domains/science/astronomy/tools.py:
astropy in the agent's Python, sandboxed and offline), never by the model; sources and precision always stated.
Offered only in the turns that need it (engine/domains/framework/on_demand.py): unrelated turns are byte-identical. The simple
daily read (sunrise / sunset / Moon phase) stays in the main loop as the keyword-only astro_sky_today.
"""

from __future__ import annotations

from pathlib import Path

from engine.domains.framework.agent_files import load_agent
from engine.domains.framework.spec import PATH, PROGRAM, PYTHON, Dependency, OnlineService
from engine.domains.science.astronomy.tools import (AstroComputeTool, AstroExportTool, AstroPlateSolveTool,
                                          AstroSatellitePassesTool, AstroSkyTodayTool, AstroSmallBodyTool,  # noqa: F401  (main_tools: the .md)
                                          AstroTidesTool)

AGENT_ENV = "in the agent's Python environment (agent.python_executable): "
DATA_DIR = "~/.local/share/carlegid/astronomy"
DE421_URL = "https://ssd.jpl.nasa.gov/ftp/eph/planets/bsp/de421.bsp"
BSC5_URL = "http://tdc-www.harvard.edu/catalogs/bsc5.dat.gz"

CELESTRAK = OnlineService("celestrak", "CelesTrak (satellite orbital elements)",
                          "current two-line elements (TLE) of the ISS and other satellites for their passes",
                          consent=False, note="public, anonymous; nothing about the user is sent")
NOAA_TIDES = OnlineService("noaa_tides", "NOAA CO-OPS (tide harmonic constants)",
                           "harmonic constants of US tide stations for tide predictions", consent=False,
                           note="public, anonymous; other coasts: constants from the national hydrographic office")
JPL_SBDB = OnlineService("jpl_sbdb", "JPL Small-Body Database (comet and asteroid orbits)",
                         "the current orbital elements of a comet or asteroid named by the user", consent=False,
                         note="public, anonymous; only the object's name is sent")


def _download(url: str, name: str) -> dict:
    """Install hints for a data file kept in DATA_DIR (downloaded only by the user, after their OK)."""
    unix = f"mkdir -p {DATA_DIR} && curl -L -o {DATA_DIR}/{name} {url}"
    windows = (f'powershell -c "New-Item -ItemType Directory -Force $HOME\\.local\\share\\carlegid\\astronomy; '
               f'Invoke-WebRequest {url} -OutFile $HOME\\.local\\share\\carlegid\\astronomy\\{name}"')
    return {"linux": unix, "macos": unix, "windows": windows}


AGENT = load_agent(
    Path(__file__).with_name("astronomy.md"),
    agent_tools=(AstroComputeTool, AstroExportTool, AstroSatellitePassesTool, AstroTidesTool, AstroPlateSolveTool,
                 AstroSmallBodyTool),
    dependencies=(
        Dependency("astropy", "astropy", PYTHON, "astropy", "coordinates, time scales, Sun / Moon / planet positions",
                   "BSD-3-Clause", {"any": AGENT_ENV + "pip install astropy"}, url="https://www.astropy.org",
                   optional=False),
        Dependency("numpy", "NumPy", PYTHON, "numpy", "numerical arrays of every computation", "BSD-3-Clause",
                   {"any": AGENT_ENV + "pip install numpy"}, url="https://numpy.org", optional=False),
        Dependency("matplotlib", "Matplotlib", PYTHON, "matplotlib", "sky charts, Sun-path and tide charts, "
                   "animations (PNG / SVG / PDF / GIF)", "PSF-based (Matplotlib licence)",
                   {"any": AGENT_ENV + "pip install matplotlib"}, url="https://matplotlib.org"),
        Dependency("sgp4", "sgp4", PYTHON, "sgp4", "ISS and satellite passes from TLE elements", "MIT",
                   {"any": AGENT_ENV + "pip install sgp4"}, url="https://pypi.org/project/sgp4/"),
        Dependency("jplephem", "jplephem", PYTHON, "jplephem", "reads the JPL DE421 ephemeris for astropy (best "
                   "precision)", "MIT", {"any": AGENT_ENV + "pip install jplephem"},
                   url="https://pypi.org/project/jplephem/"),
        Dependency("de421", "JPL DE421 ephemeris (~17 MB)", PATH, f"{DATA_DIR}/de421.bsp",
                   "high-precision planetary and lunar positions 1900-2050 (setting astronomy.ephemeris_file)",
                   "public domain (NASA JPL)", _download(DE421_URL, "de421.bsp"), url=DE421_URL),
        Dependency("bsc5", "Yale Bright Star Catalogue (~1 MB)", PATH, f"{DATA_DIR}/bsc5.dat.gz",
                   "all 9,100 naked-eye stars for sky charts (setting astronomy.star_catalogue; the agent has its "
                   "own list of the ~140 brightest stars)", "free (Yale University Observatory / NASA ADC)",
                   _download(BSC5_URL, "bsc5.dat.gz"), url=BSC5_URL),
        Dependency("skyfield", "Skyfield", PYTHON, "skyfield", "almanac searches in run_python scripts (optional: "
                   "the agent's tools use astropy)", "MIT", {"any": AGENT_ENV + "pip install skyfield"},
                   url="https://rhodesmill.org/skyfield/"),
        Dependency("astroplan", "astroplan", PYTHON, "astroplan", "observation planning in run_python scripts "
                   "(constraints, airmass charts)", "BSD-3-Clause", {"any": AGENT_ENV + "pip install astroplan"},
                   url="https://astroplan.readthedocs.io"),
        Dependency("pysolar", "Pysolar", PYTHON, "pysolar", "solar radiation models in run_python scripts (the "
                   "tools compute the Sun with astropy)", "GPL-3.0", {"any": AGENT_ENV + "pip install pysolar"},
                   url="https://pysolar.readthedocs.io"),
        Dependency("ffmpeg", "FFmpeg", PROGRAM, "ffmpeg", "MP4 sky animations (GIF works without it)",
                   "LGPL-2.1+ / GPL-2.0+", {"linux": "sudo apt install ffmpeg", "windows": "winget install Gyan.FFmpeg",
                                            "macos": "brew install ffmpeg"}, url="https://ffmpeg.org"),
        Dependency("stellarium", "Stellarium", PROGRAM, "stellarium", "planetarium to open the .ssc scripts the "
                   "agent writes", "GPL-2.0+", {"linux": "sudo apt install stellarium",
                                                "windows": "winget install Stellarium.Stellarium",
                                                "macos": "brew install --cask stellarium"},
                   url="https://stellarium.org"),
        Dependency("astrometry_net", "astrometry.net (solve-field)", PROGRAM, "solve-field",
                   "plate solving of night-sky photos (needs index files: astrometry-data-tycho2 ~ 200 MB, wide fields)",
                   "BSD-3-Clause (parts GPL)", {"linux": "sudo apt install astrometry.net astrometry-data-tycho2",
                                                "macos": "brew install astrometry-net"},
                   url="https://astrometry.net", oses=("linux", "macos")),
        Dependency("astap", "ASTAP", PROGRAM, "astap|astap_cli", "plate solving (fast; the best free solver on "
                   "Windows and macOS; needs its D50 / W08 star database)", "MPL-2.0",
                   {"windows": "download the installer and the D50 database from https://www.hnsky.org/astap.htm",
                    "macos": "download ASTAP and the D50 database from https://www.hnsky.org/astap.htm",
                    "linux": "download the .deb and the D50 database from https://www.hnsky.org/astap.htm"},
                   url="https://www.hnsky.org/astap.htm"),
    ),
    online=(CELESTRAK, NOAA_TIDES, JPL_SBDB),
)
