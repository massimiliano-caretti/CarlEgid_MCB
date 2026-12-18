"""
The Biology domain agent: biochemistry, microbiology, cell and molecular biology, genetics, ecology and evolution,
epidemiology, physiology, histology, botany / zoology / mycology, marine biology, soil and agriculture, nutrition,
forensic biology, systems biology and the life-science lab.

Offered on demand (engine/domains/framework/on_demand.py) only when a request names the field (specific terms, Italian and
English), attaches one of its file formats (FCS, microscopy, whole-slide, SBML, ABF / NWB, CTD .cnv, RDML) or is close
to its description; unrelated turns stay byte-identical. Its tools (engine/domains/science/biology/tools/) compute every number:
kinetics, growth, antibiograms, genetics, population and epidemic models, diversity, buffers, assays, cytometry,
SBML, taxonomy, nutrition; images, recordings and photos are analysed in the agent's Python, sandboxed and offline.
Sequences, NGS, structures and the qPCR ddCt maths belong to the Bioinformatics agent; chemistry outside
biochemistry to the Chemistry agent (the playbook says when to hand over). The whole-slide reader read_slide stays
a keyword-only tool of the main loop for simple reads and is the agent's tool for histology.
"""

from __future__ import annotations

from pathlib import Path

from engine.domains.framework.agent_files import load_agent
from engine.domains.framework.spec import ENGINE, PATH, PROGRAM, PYTHON, Dependency, OnlineService
from engine.domains.science.biology.tools import (
    BioAntibiogramTool, BioAssayTool, BioBufferTool, BioDataFileTool, BioDiversityTool, BioEphysTool, BioFlowTool,
    BioGeneticsTool, BioGrowthTool, BioIdentifyTool, BioKineticsTool, BioMicroscopyTool, BioModelTool,
    BioSbmlTool, BioTaxonomyTool,
)
from engine.core.settings import PROJECT_ROOT
from engine.domains.everyday.cooking.tools import FoodNutritionTool

DEFAULT_DATA = PROJECT_ROOT / "data" / "biology"         # biology.*_dir "" = here (data folder of CarlEgid)

GBIF = OnlineService("gbif", "GBIF", "species names and occurrence records (public, anonymous)", consent=False)
CATALOGUE_OF_LIFE = OnlineService("col", "Catalogue of Life (ChecklistBank)", "accepted scientific names and "
                                  "classification (public, anonymous)", consent=False)
OBIS = OnlineService("obis", "OBIS", "marine species occurrence records (public, anonymous)", consent=False)


def _pip(package: str) -> dict[str, str]:
    """The same command on every OS: a package of the AGENT's Python environment."""
    return {"any": f"pip install {package} (in the agent's Python environment, agent.python_executable)"}


AGENT = load_agent(
    Path(__file__).with_name("biology.md"),
    agent_tools=(BioKineticsTool, BioBufferTool, BioAssayTool, BioGrowthTool, BioAntibiogramTool, BioGeneticsTool,
                 BioModelTool, BioDiversityTool, BioFlowTool, BioSbmlTool, BioDataFileTool, FoodNutritionTool,
                 BioTaxonomyTool, BioMicroscopyTool, BioEphysTool, BioIdentifyTool),
    dependencies=(
        Dependency("skimage", "scikit-image", PYTHON, "skimage",
                   "cell / nucleus segmentation (threshold + watershed) and colony counting", "BSD-3-Clause",
                   _pip("scikit-image"), url="https://scikit-image.org"),
        Dependency("tifffile", "tifffile", PYTHON, "tifffile", "TIFF / OME-TIFF / Zeiss LSM microscopy images",
                   "BSD-3-Clause", _pip("tifffile"), url="https://github.com/cgohlke/tifffile"),
        Dependency("bioio", "bioio (+ readers)", PYTHON, "bioio",
                   "Zeiss .czi, Leica .lif, Nikon .nd2, Olympus .oib / .vsi microscopy files", "BSD-3-Clause",
                   _pip("bioio bioio-ome-tiff bioio-czi bioio-lif bioio-nd2 bioio-bioformats"),
                   url="https://github.com/bioio-devs/bioio"),
        Dependency("cellpose", "Cellpose", PYTHON, "cellpose",
                   "deep-learning cell segmentation (its model is downloaded once, with the user's OK)", "BSD-3-Clause",
                   _pip("cellpose"), url="https://github.com/MouseLand/cellpose"),
        Dependency("stardist", "StarDist", PYTHON, "stardist",
                   "nucleus segmentation (star-convex shapes; pretrained model downloaded once, with the user's OK)",
                   "BSD-3-Clause", _pip("stardist tensorflow"), url="https://github.com/stardist/stardist"),
        Dependency("fiji", "Fiji (ImageJ)", PROGRAM, "ImageJ-linux64|ImageJ-win64.exe|ImageJ-macosx|fiji",
                   "ImageJ macros and plugins headless (with pyimagej in run_python)", "GPL-3.0 (ImageJ2 BSD-2)",
                   {"any": "download Fiji from https://imagej.net/software/fiji/downloads and unpack it into "
                           "~/.local/opt/Fiji.app (Windows: %USERPROFILE%\\.local\\opt\\Fiji.app, the folder "
                           "CarlEgid searches on every system)"},
                   url="https://imagej.net/software/fiji/"),
        Dependency("flowkit", "FlowKit", PYTHON, "flowkit",
                   "advanced flow cytometry: compensation, logicle transforms, polygon gates, GatingML", "BSD-3-Clause",
                   _pip("flowkit"), url="https://github.com/whitews/FlowKit"),
        Dependency("pyabf", "pyabf", PYTHON, "pyabf", "Axon .abf electrophysiology recordings", "MIT",
                   _pip("pyabf"), url="https://github.com/swharden/pyABF"),
        Dependency("pynwb", "PyNWB", PYTHON, "pynwb", "Neurodata Without Borders .nwb files", "BSD-3-Clause-LBNL",
                   _pip("pynwb"), url="https://github.com/NeurodataWithoutBorders/pynwb"),
        Dependency("birdnetlib", "BirdNET (birdnetlib)", PYTHON, "birdnetlib",
                   "bird species from song, offline (its model is CC BY-NC-SA 4.0: non-commercial use)",
                   "Apache-2.0 (library); BirdNET model CC BY-NC-SA 4.0",
                   _pip("birdnetlib librosa tflite-runtime (or tensorflow)"), url="https://github.com/joeweiss/birdnetlib"),
        Dependency("bioclip", "BioCLIP (pybioclip)", PYTHON, "bioclip",
                   "plants / animals / fungi from photos with a local model", "MIT", _pip("pybioclip"),
                   url="https://github.com/Imageomics/pybioclip"),
        Dependency("bioclip_model", "BioCLIP model weights", PATH,
                   "~/.cache/huggingface/hub/models--imageomics--bioclip",
                   "the BioCLIP model on this computer (~600 MB, downloaded once with the user's OK)", "MIT",
                   {"any": "python -c \"from bioclip import TreeOfLifeClassifier; TreeOfLifeClassifier()\" (one-time "
                           "download, in the agent's Python)"},
                   url="https://huggingface.co/imageomics/bioclip"),
        Dependency("skbio", "scikit-bio", PYTHON, "skbio", "diversity indices, ordination, phylogenetic diversity "
                   "(cross-check of bio_diversity)", "BSD-3-Clause", _pip("scikit-bio"), url="https://scikit.bio"),
        Dependency("lmfit", "lmfit", PYTHON, "lmfit", "custom non-linear models with bounds in run_python",
                   "BSD-3-Clause", _pip("lmfit"), url="https://lmfit.github.io/lmfit-py/"),
        Dependency("libsbml", "libSBML", PYTHON, "libsbml", "full SBML validation and conversion", "LGPL-2.1+",
                   _pip("python-libsbml"), url="https://sbml.org/software/libsbml/"),
        Dependency("libroadrunner", "libRoadRunner / Tellurium", PYTHON, "roadrunner",
                   "SBML models with rules, events and function definitions (run_python)", "Apache-2.0",
                   _pip("libroadrunner tellurium"), url="https://tellurium.analogmachine.org"),
        Dependency("copasi", "COPASI", PROGRAM, "CopasiSE|CopasiSE.exe",
                   "biochemical network simulation, parameter estimation, sensitivity (headless CopasiSE)",
                   "Artistic-2.0", {"any": "download the installer for this OS from https://copasi.org/Download/"},
                   url="https://copasi.org"),
        Dependency("openslide", "OpenSlide (openslide-python)", ENGINE, "openslide",
                   "whole-slide histology images (read_slide)", "LGPL-2.1",
                   {"linux": "sudo apt install openslide-tools && pip install openslide-python openslide-bin",
                    "windows": "pip install openslide-python openslide-bin",
                    "macos": "brew install openslide && pip install openslide-python"},
                   url="https://openslide.org"),
        Dependency("taxdump", "NCBI Taxonomy dump", PATH, str(DEFAULT_DATA / "taxdump" / "names.dmp"),
                   "offline taxonomy (names.dmp + nodes.dmp of taxdump.tar.gz, ~70 MB compressed)", "public domain",
                   {"any": "download https://ftp.ncbi.nlm.nih.gov/pub/taxonomy/taxdump.tar.gz and unpack names.dmp and "
                           f'nodes.dmp into "{DEFAULT_DATA / "taxdump"}" (or set biology.taxonomy_dir)'},
                   url="https://ftp.ncbi.nlm.nih.gov/pub/taxonomy/"),
    ),
    online=(GBIF, CATALOGUE_OF_LIFE, OBIS),
)
