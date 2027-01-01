"""
The "Geography" domain agent: Earth geography, cartography / GIS, terrain and hydrology, climate, geology and
seismology, meteorology, natural hazards, remote sensing, human geography and spatial statistics, regional geography,
coordinates and orientation, place search, field work and a learning mode.

Golden rule: the model never computes. Distances, areas, conversions, terrain, statistics and classifications come
from the tools (engine/domains/humanities/geography/tools/ over engine/domains/humanities/geography, pure Python + numpy, offline) or from
run_python with the optional GIS libraries; weather, earthquakes, places and indicators from declared public sources;
every fact with its source. Reused, not duplicated: the geographic files of engine/formats/geodata (create_geo_file /
convert_geo_file / inspect_file: GeoJSON, GPX, KML / KMZ, Shapefile, and the FIT / TCX sport files shared with the
Garmin agent), locate_me (available to everyone) and the place resolution of the Astronomy agent
(engine.domains.science.astronomy.resolve_place). Sunrise / sunset, day length, insolation and Milankovitch cycles belong to the
Astronomy agent (one owner: its astro_compute), the playbook says so.
Offered only in the turns that need it (engine/domains/framework/on_demand.py): unrelated turns are byte-identical.
"""

from __future__ import annotations

from pathlib import Path

from engine.domains.framework.agent_files import load_agent
from engine.domains.framework.spec import ENGINE, PATH, PROGRAM, PYTHON, Dependency, OnlineService
from engine.domains.humanities.geography.tools import (GeoComputeTool, GeoEarthquakesTool, GeoIndicatorsTool, GeoPlaceTool,
                                          GeoRasterTool, GeoWeatherTool, GeoWebMapTool)

AGENT_ENV = "in the agent's Python environment (agent.python_executable): "
ENGINE_ENV = "in CarlEgid's own Python environment: "
DATA_DIR = "~/.local/share/carlegid/geography"
GEONAMES_URL = "https://download.geonames.org/export/dump/cities15000.zip"


def _agent_pip(package: str, conda: str = "") -> dict:
    """pip in the agent's environment; conda-forge is the easier route for the GDAL-based libraries on Windows."""
    hint = {"any": AGENT_ENV + f"pip install {package}"}
    if conda:
        hint["windows"] = AGENT_ENV + f"conda install -c conda-forge {conda}"
    return hint


def _geonames_download() -> dict:
    unix = f"mkdir -p {DATA_DIR} && curl -L -o {DATA_DIR}/cities15000.zip {GEONAMES_URL} && unzip -o " \
           f"{DATA_DIR}/cities15000.zip -d {DATA_DIR}"
    windows = (f'powershell -c "New-Item -ItemType Directory -Force $HOME\\.local\\share\\carlegid\\geography; '
               f'Invoke-WebRequest {GEONAMES_URL} -OutFile $HOME\\.local\\share\\carlegid\\geography\\cities15000.zip; '
               'Expand-Archive -Force $HOME\\.local\\share\\carlegid\\geography\\cities15000.zip '
               '$HOME\\.local\\share\\carlegid\\geography"')
    return {"linux": unix, "macos": unix, "windows": windows}


OPEN_METEO = OnlineService("open_meteo", "Open-Meteo (weather forecasts and ERA5 archive)",
                           "weather forecasts, current conditions, past weather and climate normals for a point",
                           consent=False, note="public, anonymous, free for non-commercial use (CC BY 4.0); only the "
                                               "coordinates are sent")
USGS = OnlineService("usgs_earthquakes", "USGS earthquake catalogue", "recent and historical earthquakes by area, "
                     "period and magnitude", consent=False, note="public, anonymous (public domain data)")
NOMINATIM = OnlineService("nominatim", "OpenStreetMap Nominatim (place search)", "coordinates of a place name, and "
                          "the places near a point, when no offline GeoNames file is installed", consent=False,
                          note="public, anonymous: the place name typed is sent; one request at a time (usage policy)")
OPEN_METEO_GEOCODING = OnlineService("open_meteo_geocoding", "Open-Meteo geocoding (place search)",
                                     "the coordinates of a place name asked to the weather tool, when no offline "
                                     "GeoNames file is installed", consent=False,
                                     note="public, anonymous (CC BY 4.0): the place name typed is sent")
WORLD_BANK = OnlineService("world_bank", "World Bank open data", "development indicators (population, density, GDP, "
                           "life expectancy, migration) by country and year", consent=False,
                           note="public, anonymous (CC BY 4.0)")
OSM_TILES = OnlineService("osm_tiles", "OpenStreetMap tiles and Leaflet (in the browser)", "the background of the "
                          "interactive maps, loaded by the browser when the map page is opened", consent=False,
                          note="CarlEgid contacts nothing: the browser loads Leaflet from unpkg.com and the tiles from "
                               "tile.openstreetmap.org (tile usage policy; © OpenStreetMap contributors)")

AGENT = load_agent(
    Path(__file__).with_name("geography.md"),
    agent_tools=(GeoComputeTool, GeoRasterTool, GeoWeatherTool, GeoEarthquakesTool, GeoPlaceTool,
                 GeoIndicatorsTool, GeoWebMapTool),
    dependencies=(
        Dependency("numpy", "NumPy (engine)", ENGINE, "numpy", "rasters, terrain, hydrology and spatial statistics of "
                   "the agent's own tools", "BSD-3-Clause", {"any": ENGINE_ENV + "pip install numpy"},
                   url="https://numpy.org", optional=False),
        Dependency("timezonefinder", "timezonefinder", ENGINE, "timezonefinder", "the time zone of any point, "
                   "offline (~50 MB with its data)", "MIT", {"any": ENGINE_ENV + "pip install timezonefinder"},
                   url="https://github.com/jannikmi/timezonefinder"),
        Dependency("geonames", "GeoNames cities15000 (~3 MB zip, 7 MB unpacked)", PATH, f"{DATA_DIR}/cities15000.txt",
                   "offline place search: all places with more than 15,000 inhabitants (setting "
                   "geography.geonames_file; a country file such as IT.txt also works)", "CC BY 4.0 (GeoNames)",
                   _geonames_download(), url="https://download.geonames.org/export/dump/"),
        Dependency("geopandas", "GeoPandas", PYTHON, "geopandas", "vector GIS in run_python: GeoPackage, "
                   "FlatGeobuf, GML, reprojection, buffer / intersect / clip / spatial joins, choropleths",
                   "BSD-3-Clause", _agent_pip("geopandas", "geopandas"), url="https://geopandas.org"),
        Dependency("pyproj_engine", "pyproj (PROJ) in the engine", ENGINE, "pyproj", "projected geographic files of "
                   "any coordinate system (Gauss-Boaga / Monte Mario, ED50...) read by the agent's own tools; UTM on "
                   "WGS84 / ETRS89 and Web Mercator are converted without it", "MIT",
                   {"any": ENGINE_ENV + "pip install pyproj"}, url="https://pyproj4.github.io/pyproj/"),
        Dependency("pyproj", "pyproj (PROJ)", PYTHON, "pyproj", "any coordinate reference system and projection "
                   "(EPSG codes, Gauss-Boaga / Monte Mario, ETRS89)", "MIT", _agent_pip("pyproj", "pyproj"),
                   url="https://pyproj4.github.io/pyproj/"),
        Dependency("shapely", "Shapely", PYTHON, "shapely", "geometry operations (buffer, intersection, union, "
                   "simplification) in run_python", "BSD-3-Clause", _agent_pip("shapely"),
                   url="https://shapely.readthedocs.io"),
        Dependency("rasterio", "rasterio (GDAL)", PYTHON, "rasterio", "every GeoTIFF / COG / JPEG2000 raster, "
                   "reprojection, Sentinel-2 and Landsat bands", "BSD-3-Clause (GDAL: MIT)",
                   _agent_pip("rasterio", "rasterio"), url="https://rasterio.readthedocs.io"),
        Dependency("fiona", "Fiona (GDAL)", PYTHON, "fiona", "vector formats through GDAL (GeoPackage, GML, "
                   "FlatGeobuf, DXF)", "BSD-3-Clause", _agent_pip("fiona", "fiona"),
                   url="https://fiona.readthedocs.io"),
        Dependency("cartopy", "Cartopy", PYTHON, "cartopy", "printed maps in any projection with coastlines and "
                   "graticules (PNG / SVG / PDF)", "BSD-3-Clause", _agent_pip("cartopy", "cartopy"),
                   url="https://scitools.org.uk/cartopy/"),
        Dependency("matplotlib", "Matplotlib", PYTHON, "matplotlib", "climographs, age pyramids, charts and static "
                   "maps in run_python", "PSF-based (Matplotlib licence)", _agent_pip("matplotlib"),
                   url="https://matplotlib.org"),
        Dependency("xarray", "xarray + netCDF4", PYTHON, "xarray", "climate and weather grids (netCDF)",
                   "Apache-2.0", _agent_pip("xarray netCDF4"), url="https://xarray.dev"),
        Dependency("cfgrib", "cfgrib (ecCodes)", PYTHON, "cfgrib", "GRIB weather model files through xarray",
                   "Apache-2.0", {"any": AGENT_ENV + "conda install -c conda-forge cfgrib"},
                   url="https://github.com/ecmwf/cfgrib"),
        Dependency("metpy", "MetPy", PYTHON, "metpy", "meteorological calculations and charts (skew-T, "
                   "soundings, station plots)", "BSD-3-Clause", _agent_pip("metpy"),
                   url="https://unidata.github.io/MetPy/"),
        Dependency("obspy", "ObsPy", PYTHON, "obspy", "seismology: miniSEED waveforms, QuakeML catalogues, "
                   "travel times", "LGPL-3.0", _agent_pip("obspy", "obspy"), url="https://www.obspy.org"),
        Dependency("richdem", "RichDEM", PYTHON, "richdem", "large-DEM hydrology (depression filling, flow "
                   "accumulation) beyond the agent's own cell limit", "GPL-3.0", _agent_pip("richdem", "richdem"),
                   url="https://richdem.readthedocs.io"),
        Dependency("whitebox", "WhiteboxTools (whitebox)", PYTHON, "whitebox", "terrain and hydrology toolbox "
                   "(watersheds, stream ordering, lidar): its binary is fetched by the package on first use, so "
                   "ask the user first", "MIT", _agent_pip("whitebox"), url="https://www.whiteboxgeo.com"),
        Dependency("pysal", "PySAL (libpysal + esda)", PYTHON, "esda", "spatial statistics: local Moran (LISA), "
                   "Getis-Ord, spatial regression", "BSD-3-Clause", _agent_pip("libpysal esda"),
                   url="https://pysal.org"),
        Dependency("pykrige", "PyKrige", PYTHON, "pykrige", "kriging interpolation of point measurements",
                   "BSD-3-Clause", _agent_pip("pykrige"), url="https://github.com/GeoStat-Framework/PyKrige"),
        Dependency("osmnx", "OSMnx", PYTHON, "osmnx", "road / trail networks and routes from OpenStreetMap extracts "
                   "of the area asked", "MIT", _agent_pip("osmnx", "osmnx"), url="https://osmnx.readthedocs.io"),
        Dependency("laspy", "laspy", PYTHON, "laspy", "lidar point clouds LAS / LAZ", "BSD-2-Clause",
                   _agent_pip("laspy[lazrs]"), url="https://laspy.readthedocs.io"),
        Dependency("qgis_process", "QGIS (qgis_process)", PROGRAM, "qgis_process|qgis_process-qgis|qgis_process.bat",
                   "QGIS processing algorithms headless and .qgz / .qgs projects (optional, large)", "GPL-2.0+",
                   {"linux": "sudo apt install qgis", "windows": "winget install OSGeo.QGIS",
                    "macos": "brew install --cask qgis"}, url="https://qgis.org"),
        Dependency("gdal", "GDAL command-line tools", PROGRAM, "gdalinfo|ogr2ogr", "format conversion and "
                   "reprojection from the command line (ogr2ogr / gdalwarp)", "MIT",
                   {"linux": "sudo apt install gdal-bin", "windows": "winget install OSGeo.QGIS (includes GDAL)",
                    "macos": "brew install gdal"}, url="https://gdal.org"),
    ),
    online=(OPEN_METEO, OPEN_METEO_GEOCODING, USGS, NOMINATIM, WORLD_BANK, OSM_TILES),
)
