"""
The "graphics" domain agent: advertising graphic designer and motion / 2D animation for ads and social media.

Offered on demand only (engine/domains/framework/on_demand.py): specific words of the trade (logo design, brand identity,
CMYK, abbondanza / bleed, crop marks, PDF/X, scontornare, vettorializzare, mockup, Lottie, motion graphics,
serigrafia, plotter da taglio, Inkscape, Scribus...), the file formats of design software (.psd, .xcf, .kra, .eps,
.sla, .idml, .sif, .lottie, .ase, .icc...) or "@graphics". Golden rule: sizes, colours, contrasts and conversions are
computed by programs (engine/domains/arts/graphics, engine/formats/graphics, engine/formats/photos, Pillow, Little CMS, Ghostscript, Inkscape...),
never by the model. Its own tools are in engine/domains/arts/graphics/tools/; the existing graphics tools
(create_svg, convert_graphic, convert_photo, generate_image, edit_image, upscale_image, list_fonts, create_document)
keep working in the main loop exactly as before and are also the agent's tools. Copywriting reuses the writing
agent's measured tools (writing_headlines, writing_readability). Two simple reads stay in the main loop as
keyword-only tools (graphics_colour: "contrasto WCAG di #333 su #fff"; graphics_sizes: "dimensioni di una storia
Instagram").

Animation split: motion graphics and advertising / social animation here; narrative animation (shorts, animatics),
video editing and screenplays belong to the Film & Video agent; the tools (Synfig, Blender, FFmpeg) are shared.
"""

from __future__ import annotations

from pathlib import Path

from engine.domains.framework.agent_files import load_agent
from engine.domains.framework.spec import ENGINE, PATH, PROGRAM, PYTHON, Dependency
from engine.domains.arts.graphics.tools import AGENT_TOOLS, GraphicsColourTool, GraphicsSizesTool  # noqa: F401  (main_tools: the .md)

ENGINE_PIP = "python -m pip install {name}   (in CarlEgid's engine environment)"
AGENT_PIP = "python -m pip install {name}   (in the agent's Python environment, agent.python_executable)"

AGENT = load_agent(
    Path(__file__).with_name("graphics.md"),
    agent_tools=AGENT_TOOLS,
    dependencies=(
        Dependency("inkscape", "Inkscape", PROGRAM, "inkscape", "SVG / PDF / EPS / AI / CDR export headless, text to "
                   "paths", "GPL-2.0+", {"linux": "sudo apt install inkscape", "windows": "winget install "
                   "Inkscape.Inkscape", "macos": "brew install --cask inkscape"}, url="https://inkscape.org"),
        Dependency("gimp", "GIMP", PROGRAM, "gimp|gimp-2.10|gimp-3.0|gimp-console", "raster editing, XCF export "
                   "(convert_graphic)", "GPL-3.0+", {"linux": "sudo apt install gimp", "windows": "winget install "
                   "GIMP.GIMP.3", "macos": "brew install --cask gimp"}, url="https://www.gimp.org"),
        Dependency("krita", "Krita", PROGRAM, "krita", "digital illustration and painting (the user's own work)",
                   "GPL-3.0+", {"linux": "sudo apt install krita", "windows": "winget install KDE.Krita",
                                "macos": "brew install --cask krita"}, url="https://krita.org"),
        Dependency("scribus", "Scribus", PROGRAM, "scribus", "page layout (.sla), PDF/X from layouts (the user's "
                   "own work)", "GPL-2.0+", {"linux": "sudo apt install scribus", "windows": "winget install "
                   "Scribus.Scribus", "macos": "brew install --cask scribus"}, url="https://www.scribus.net"),
        Dependency("ghostscript", "Ghostscript", PROGRAM, "gs|gswin64c|gswin32c", "PDF/X-3 output, EPS / AI "
                   "rendering", "AGPL-3.0", {"linux": "sudo apt install ghostscript", "windows": "winget install "
                   "ArtifexSoftware.GhostScript", "macos": "brew install ghostscript"},
                   url="https://www.ghostscript.com"),
        Dependency("ffmpeg", "FFmpeg", PROGRAM, "ffmpeg", "MP4 / WebM output of animations", "LGPL-2.1+ / GPL-2.0+",
                   {"linux": "sudo apt install ffmpeg", "windows": "winget install Gyan.FFmpeg",
                    "macos": "brew install ffmpeg"}, url="https://ffmpeg.org"),
        Dependency("synfig", "Synfig (CLI)", PROGRAM, "synfig", "2D vector animation rendering (.sif / .sifz)",
                   "GPL-3.0+", {"linux": "sudo apt install synfig", "macos": "brew install --cask synfig-studio"},
                   url="https://www.synfig.org/download-stable/"),
        Dependency("opentoonz", "OpenToonz", PROGRAM, "opentoonz|OpenToonz", "frame-by-frame 2D animation (the "
                   "user's own work)", "BSD-3-Clause", {"linux": "sudo snap install opentoonz",
                                                        "macos": "brew install --cask opentoonz"},
                   url="https://opentoonz.github.io/e/"),
        Dependency("blender", "Blender", PROGRAM, "blender", "3D / 2D (Grease Pencil) rendering and compositing",
                   "GPL-2.0+", {"linux": "sudo apt install blender", "windows": "winget install "
                   "BlenderFoundation.Blender", "macos": "brew install --cask blender"}, url="https://www.blender.org"),
        Dependency("natron", "Natron", PROGRAM, "NatronRenderer|Natron|natron", "node compositing (the user's own "
                   "work)", "GPL-2.0", {"linux": "flatpak install flathub fr.natron.Natron"},
                   url="https://natrongithub.github.io/"),
        Dependency("fontforge", "FontForge", PROGRAM, "fontforge", "font creation and conversion (.sfd -> OTF / TTF "
                   "/ WOFF2)", "GPL-3.0+", {"linux": "sudo apt install fontforge", "windows": "winget install "
                   "FontForge.FontForge", "macos": "brew install fontforge"}, url="https://fontforge.org"),
        Dependency("pyftsubset", "fontTools pyftsubset", PROGRAM, "pyftsubset", "web font subsetting to WOFF2",
                   "MIT", {"any": "python -m pip install fonttools brotli"}, url="https://github.com/fonttools/fonttools"),
        Dependency("potrace", "Potrace", PROGRAM, "potrace", "black-and-white tracing to smooth SVG curves",
                   "GPL-2.0+", {"linux": "sudo apt install potrace", "macos": "brew install potrace"},
                   url="https://potrace.sourceforge.net/#downloading"),
        Dependency("vtracer", "VTracer", ENGINE, "vtracer", "colour tracing of pictures to SVG", "MIT",
                   {"any": ENGINE_PIP.format(name="vtracer")}, url="https://github.com/visioncortex/vtracer"),
        Dependency("scour", "Scour", PROGRAM, "scour", "SVG optimisation (a built-in cleanup is used without it)",
                   "Apache-2.0", {"any": "python -m pip install scour"}, url="https://github.com/scour-project/scour"),
        Dependency("rembg", "rembg", PROGRAM, "rembg", "automatic background removal, offline", "MIT",
                   {"any": 'python -m pip install "rembg[cli]"'}, url="https://github.com/danielgatis/rembg"),
        Dependency("rembg_model", "rembg U2-Net model", PATH, "~/.u2net/u2net.onnx", "the background-removal model "
                   "(about 170 MB, downloaded once with the user's OK, then offline)", "Apache-2.0",
                   {"any": "rembg i any_picture.png out.png   (the first run downloads ~/.u2net/u2net.onnx, about "
                           "170 MB)"}, url="https://github.com/xuebinqin/U-2-Net"),
        Dependency("segno", "segno", ENGINE, "segno", "QR codes (ISO/IEC 18004)", "BSD-3-Clause",
                   {"any": ENGINE_PIP.format(name="segno")}, url="https://github.com/heuer/segno"),
        Dependency("zbarimg", "ZBar (zbarimg)", PROGRAM, "zbarimg", "reads QR codes back to verify they scan",
                   "LGPL-2.1+", {"linux": "sudo apt install zbar-tools", "macos": "brew install zbar"},
                   url="https://github.com/mchehab/zbar"),
        Dependency("fonttools", "fontTools (agent)", PYTHON, "fontTools", "font inspection, variable fonts and WOFF2 "
                   "in run_python", "MIT", {"any": AGENT_PIP.format(name="fonttools brotli")},
                   url="https://github.com/fonttools/fonttools"),
        Dependency("colour_science", "colour-science", PYTHON, "colour", "advanced colorimetry in run_python "
                   "(spectral data, other colour spaces)", "BSD-3-Clause",
                   {"any": AGENT_PIP.format(name="colour-science")}, url="https://www.colour-science.org"),
        Dependency("python_lottie", "python-lottie", PYTHON, "lottie", "editing Lottie animations in run_python",
                   "AGPL-3.0", {"any": AGENT_PIP.format(name="lottie")}, url="https://gitlab.com/mattbas/python-lottie"),
        Dependency("pyembroidery", "pyembroidery", PYTHON, "pyembroidery", "embroidery files DST / PES / JEF in "
                   "run_python", "MIT", {"any": AGENT_PIP.format(name="pyembroidery")},
                   url="https://github.com/EmbroidePy/pyembroidery"),
    ),
)
