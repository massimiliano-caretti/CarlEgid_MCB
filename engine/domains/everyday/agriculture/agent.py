"""
The "Agriculture & Garden" domain agent: vegetable garden, orchard, fields, olive grove and vineyard, with small
livestock / bees basics.

Golden rule: doses, water, dates and indices are COMPUTED by its tools (engine/domains/everyday/agriculture/tools/ over
engine/domains/everyday/agriculture: FAO-56 Penman-Monteith tested on the paper's worked examples, the FAO-56 crop and soil tables,
degree days, published risk rules, the EU organic and quarantine lists, the regional fertilisation method, cellar
stoichiometry) from cited tables and the user's data; never a pesticide dose from memory.
Reused, not duplicated: the Geography agent's weather sources (Open-Meteo, the `weather` tool) and raster tools
(geo_raster: NDVI from Sentinel-2 bands), the Astronomy agent's place and Moon computations (the lunar calendar only
as folklore), Home Assistant's control and history tools (valves always confirmed, refused unattended unless the
owner wrote the rule; soil-moisture sensors read), the Cameras agent's snapshots (plant photos), and the Chemistry
agent as a helper for analyses beyond the cellar maths.
Offered only in the turns that need it (engine/domains/framework/on_demand.py): unrelated turns are byte-identical.
"""

from __future__ import annotations

from pathlib import Path

from engine.domains.humanities.geography.agent import OPEN_METEO, OPEN_METEO_GEOCODING
from engine.domains.framework.agent_files import load_agent
from engine.domains.framework.spec import ENGINE, PATH, PROGRAM, PYTHON, Dependency, OnlineService
from engine.domains.everyday.cameras.tools import CameraSnapshotTool
from engine.domains.everyday.homeassistant.access import LOCAL_SERVICE, REMOTE_SERVICE
from engine.domains.everyday.homeassistant.tools import HAControlTool, HAHistoryTool
from engine.domains.everyday.agriculture.tools import AGENT_TOOLS
from engine.domains.science.astronomy.tools import AstroComputeTool
from engine.domains.humanities.geography.tools import GeoRasterTool

ENGINE_ENV = "in CarlEgid's own Python environment: "
AGENT_ENV = "in the agent's Python environment (agent.python_executable): "
DATA_DIR = "~/.local/share/carlegid/agriculture"

PLANTNET = OnlineService("plantnet", "Pl@ntNet identification API", "plant identification from a photo when the "
                         "offline classifier is missing or unsure", consent=True,
                         note="the PHOTO is sent to Pl@ntNet (my-api.plantnet.org) with the user's own free API key")
COPERNICUS = OnlineService("copernicus", "Copernicus Data Space Ecosystem (ESA)", "Sentinel-2 scenes over the "
                           "user's parcels for NDVI", consent=True,
                           note="the parcel's position is sent to the catalogue; downloads need the user's free "
                                "Copernicus account")


def _model_hint(kind: str, file_name: str) -> dict:
    text = (f"choose an open {kind} classifier whose licence allows your use (for species e.g. the Pl@ntNet "
            "PlantCLEF 2024 model PlantNet/vit_base_patch14_reg4_dinov2_lvd142m.pc24_all, 7806 species, Apache-2.0, "
            "or a PlantNet-300K model, 1081 species: check the weights' licence), export it to ONNX "
            f"(torch.onnx.export) and save it as {DATA_DIR}/{file_name}.onnx with its labels, one per line, in "
            f"{DATA_DIR}/{file_name}_labels.txt (settings agriculture.*). A one-time download, only with the user's OK")
    return {"any": text}


AGENT = load_agent(
    Path(__file__).with_name("agriculture.md"),
    agent_tools=AGENT_TOOLS + (GeoRasterTool, AstroComputeTool, HAControlTool, HAHistoryTool, CameraSnapshotTool),
    dependencies=(
        Dependency("onnxruntime", "ONNX Runtime", ENGINE, "onnxruntime", "runs the offline plant / disease "
                   "classifiers", "MIT", {"any": ENGINE_ENV + "pip install onnxruntime"},
                   url="https://onnxruntime.ai"),
        Dependency("pillow", "Pillow", ENGINE, "PIL", "photos (JPEG / PNG) for identification", "MIT-CMU (HPND)",
                   {"any": ENGINE_ENV + "pip install pillow"}, url="https://python-pillow.org"),
        Dependency("pillow_heif", "pillow-heif", ENGINE, "pillow_heif", "iPhone HEIC photos", "BSD-3-Clause "
                   "(libheif LGPL-3.0)", {"any": ENGINE_ENV + "pip install pillow-heif"},
                   url="https://github.com/bigcat88/pillow_heif"),
        Dependency("openpyxl", "openpyxl", ENGINE, "openpyxl", "the field register and reports as .xlsx", "MIT",
                   {"any": ENGINE_ENV + "pip install openpyxl"}, url="https://openpyxl.readthedocs.io"),
        Dependency("httpx", "httpx", ENGINE, "httpx", "Pl@ntNet API (with consent)", "BSD-3-Clause",
                   {"any": ENGINE_ENV + "pip install httpx"}, url="https://www.python-httpx.org"),
        Dependency("plant_model", "offline plant species classifier (ONNX, ~50-400 MB)", PATH,
                   f"{DATA_DIR}/plant_species.onnx", "plant species from photos, offline (setting "
                   "agriculture.plant_model)", "depends on the model chosen (check before downloading)",
                   _model_hint("species", "plant_species"), url="https://github.com/plantnet/PlantNet-300K"),
        Dependency("disease_model", "offline plant disease classifier (ONNX)", PATH, f"{DATA_DIR}/plant_disease.onnx",
                   "leaf diseases / pest damage from photos, offline (setting agriculture.disease_model)",
                   "depends on the model chosen (check before downloading)", _model_hint("disease", "plant_disease"),
                   url="https://onnx.ai/models/"),
        Dependency("gdal", "GDAL (gdal_translate)", PROGRAM, "gdal_translate", "converts Sentinel-2 JPEG 2000 bands "
                   "(.jp2) to GeoTIFF for the NDVI", "MIT",
                   {"linux": "sudo apt install gdal-bin", "macos": "brew install gdal",
                    "windows": "install QGIS (winget install OSGeo.QGIS), which includes gdal_translate, or "
                               "conda install -c conda-forge gdal"}, url="https://gdal.org"),
        Dependency("rasterio", "rasterio", PYTHON, "rasterio", "large GeoTIFF / JP2 rasters in run_python scripts "
                   "(zonal NDVI per parcel)", "BSD-3-Clause", {"any": AGENT_ENV + "pip install rasterio"},
                   url="https://rasterio.readthedocs.io"),
    ),
    online=(OPEN_METEO, OPEN_METEO_GEOCODING, PLANTNET, COPERNICUS, LOCAL_SERVICE, REMOTE_SERVICE),
)
