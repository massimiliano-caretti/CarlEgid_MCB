"""
The "film" domain agent: director and editor — screenplays, breakdowns, shot lists, storyboards, schedules and call
sheets (pre-production and shooting); rough cuts, timelines for the editors, colour, sound to spec, effects and
delivery (post-production); documentaries, music videos, advertising spots, animatics; film analysis.

Offered on demand only (engine/domains/framework/on_demand.py): specific words of the trade (sceneggiatura, spoglio della
sceneggiatura, piano di lavorazione, color grading, rough cut, FCPXML, DaVinci Resolve, Kdenlive...), the file formats
of the field (.fountain, .fdx, .edl, .fcpxml, .otio, .mlt / .kdenlive, .aaf, .mxf, .cube / .3dl LUTs, .dpx) or
"@film". Golden rule: timings, sync, loudness, page lengths and colour are measured by programs (engine/domains/arts/film, ffmpeg,
MLT, PySceneDetect, OpenTimelineIO), never by the model. Its computed tools are in engine/domains/arts/film/tools/. The
existing video tools (generate_video, extend_video, add_audio_to_video, analyze_video, subtitles, speakers,
transcribe_audio, generate_image, media_control) keep working in the main loop exactly as before and are also the
agent's tools; Music (beats, loudness passes) and speaker diarization are reused, not duplicated. One simple read stays
in the main loop as a keyword-only tool (film_timecode: "quanti frame sono 00:01:30:12 a 25 fps").
"""

from __future__ import annotations

from pathlib import Path

from engine.domains.framework.agent_files import load_agent
from engine.domains.framework.spec import ENGINE, PROGRAM, PYTHON, Dependency
from engine.domains.arts.film.tools import AGENT_TOOLS, FilmTimecodeTool  # noqa: F401  (main_tools: the .md)

ENGINE_PIP = "python -m pip install {name}   (in CarlEgid's engine environment)"
AGENT_PIP = "python -m pip install {name}   (in the agent's Python environment, agent.python_executable)"
RESOLVE_URL = "https://www.blackmagicdesign.com/products/davinciresolve"

AGENT = load_agent(
    Path(__file__).with_name("film.md"),
    agent_tools=AGENT_TOOLS,
    dependencies=(
        Dependency("ffmpeg", "FFmpeg", PROGRAM, "ffmpeg", "probing, cut detection (scdet), loudness (EBU R128), "
                   "stabilisation (vid.stab), chroma key, LUTs, slow motion, proxies, delivery, timeline renders",
                   "LGPL-2.1+ / GPL-2.0+",
                   {"linux": "sudo apt install ffmpeg", "windows": "winget install Gyan.FFmpeg",
                    "macos": "brew install ffmpeg"}, url="https://ffmpeg.org"),
        Dependency("ffmpeg_vidstab", "FFmpeg with vid.stab", PROGRAM, "ffmpeg", "stabilisation needs an ffmpeg built "
                   "with libvidstab (the builds below have it)", "GPL-2.0+",
                   {"linux": "sudo apt install ffmpeg (Debian / Ubuntu builds include libvidstab)",
                    "windows": "winget install Gyan.FFmpeg (the full build includes libvidstab)",
                    "macos": "brew install ffmpeg (Homebrew's build includes libvidstab)"},
                   url="https://github.com/georgmartius/vid.stab"),
        Dependency("melt", "MLT (melt)", PROGRAM, "melt|melt-7|melt7", "headless renders of MLT timelines (the engine "
                   "of Kdenlive and Shotcut)", "LGPL-2.1+ / GPL-2.0+",
                   {"linux": "sudo apt install melt", "macos": "brew install mlt",
                    "windows": "winget install Meltytech.Shotcut (melt.exe is in Shotcut's folder: add it to PATH or "
                               "to tools.extra_program_dirs)"}, url="https://www.mltframework.org"),
        Dependency("resolve_linux", "DaVinci Resolve (free edition)", PROGRAM, "resolve|/opt/resolve/bin/resolve",
                   "the most professional free editor and grading suite: opens the FCPXML / EDL / OTIO timelines",
                   "proprietary freeware", {"linux": f"download the free edition from {RESOLVE_URL} and run its "
                                                     "installer (registration form, no payment)"},
                   url=RESOLVE_URL, oses=("linux",)),
        Dependency("resolve_windows", "DaVinci Resolve (free edition)", PROGRAM,
                   "Resolve|C:\\Program Files\\Blackmagic Design\\DaVinci Resolve\\Resolve.exe",
                   "the most professional free editor and grading suite: opens the FCPXML / EDL / OTIO timelines",
                   "proprietary freeware", {"windows": f"download the free edition from {RESOLVE_URL} and run its "
                                                       "installer"}, url=RESOLVE_URL, oses=("windows",)),
        Dependency("resolve_macos", "DaVinci Resolve (free edition)", PROGRAM,
                   "/Applications/DaVinci Resolve/DaVinci Resolve.app/Contents/MacOS/Resolve",
                   "the most professional free editor and grading suite: opens the FCPXML / EDL / OTIO timelines",
                   "proprietary freeware", {"macos": "install DaVinci Resolve (free) from the Mac App Store or from "
                                                     f"{RESOLVE_URL}"}, url=RESOLVE_URL, oses=("macos",)),
        Dependency("kdenlive", "Kdenlive", PROGRAM, "kdenlive", "open-source editor (MLT): opens OTIO timelines",
                   "GPL-3.0", {"linux": "sudo apt install kdenlive (or flatpak install flathub org.kde.kdenlive)",
                               "windows": "winget install KDE.Kdenlive", "macos": "brew install --cask kdenlive"},
                   url="https://kdenlive.org"),
        Dependency("shotcut", "Shotcut", PROGRAM, "shotcut", "open-source editor (MLT): opens the .mlt timelines",
                   "GPL-3.0", {"linux": "flatpak install flathub org.shotcut.Shotcut",
                               "windows": "winget install Meltytech.Shotcut", "macos": "brew install --cask shotcut"},
                   url="https://shotcut.org"),
        Dependency("blender", "Blender", PROGRAM, "blender", "video sequence editor, VFX, 3D animation and animatics",
                   "GPL-2.0+", {"linux": "sudo snap install blender --classic",
                                "windows": "winget install BlenderFoundation.Blender",
                                "macos": "brew install --cask blender"}, url="https://www.blender.org"),
        Dependency("scenedetect", "PySceneDetect", ENGINE, "scenedetect", "content-aware cut / scene detection "
                   "(ffmpeg scdet is used without it)", "BSD-3-Clause",
                   {"any": ENGINE_PIP.format(name="scenedetect[opencv-headless]")}, url="https://www.scenedetect.com"),
        Dependency("opentimelineio", "OpenTimelineIO", ENGINE, "opentimelineio", "timeline interchange library "
                   "(CarlEgid writes .otio itself; AAF goes through it)", "Apache-2.0",
                   {"any": ENGINE_PIP.format(name="opentimelineio")}, url="https://opentimeline.io"),
        Dependency("otio_aaf", "OTIO AAF adapter", ENGINE, "otio_aaf_adapter", "AAF export for Avid / Pro Tools "
                   "(brings pyaaf2)", "Apache-2.0", {"any": ENGINE_PIP.format(name="otio-aaf-adapter")},
                   url="https://github.com/OpenTimelineIO/otio-aaf-adapter"),
        Dependency("pyaaf2", "pyaaf2", ENGINE, "aaf2", "the AAF reader / writer used by the adapter", "MIT",
                   {"any": ENGINE_PIP.format(name="pyaaf2")}, url="https://github.com/markreidvfx/pyaaf2"),
        Dependency("mediapipe", "MediaPipe", ENGINE, "mediapipe", "face detection for the face-following vertical "
                   "reframe (a centre crop is used without it)", "Apache-2.0",
                   {"any": ENGINE_PIP.format(name="mediapipe")},
                   url="https://ai.google.dev/edge/mediapipe/solutions/vision/face_detector"),
        Dependency("noisereduce", "noisereduce", PYTHON, "noisereduce", "spectral-gating dialogue noise reduction in "
                   "run_python scripts (ffmpeg afftdn is used by film_process)", "MIT",
                   {"any": AGENT_PIP.format(name="noisereduce")}, url="https://github.com/timsainb/noisereduce"),
        Dependency("rife", "RIFE (rife-ncnn-vulkan)", PROGRAM, "rife-ncnn-vulkan", "neural frame interpolation for "
                   "smoother slow motion (ffmpeg minterpolate is used without it; needs a Vulkan GPU)", "MIT",
                   {"any": "download the release zip for this OS from "
                           "https://github.com/nihui/rife-ncnn-vulkan/releases, unpack it into ~/.local/opt (Windows: "
                           "%USERPROFILE%\\.local\\opt) and put its folder on PATH"},
                   url="https://github.com/nihui/rife-ncnn-vulkan"),
        Dependency("dcpomatic", "DCP-o-matic", PROGRAM, "dcpomatic2_cli", "Digital Cinema Packages for cinema "
                   "screenings", "GPL-2.0+",
                   {"linux": "download the package for your distribution from https://dcpomatic.com/download and "
                             "install it (sudo apt install ./dcpomatic*.deb)",
                    "windows": "download the installer from https://dcpomatic.com/download",
                    "macos": "download the disk image from https://dcpomatic.com/download"},
                   url="https://dcpomatic.com"),
        Dependency("synfig", "Synfig Studio", PROGRAM, "synfigstudio|synfig", "2D vector animation (animatics, "
                   "motion)", "GPL-3.0",
                   {"linux": "sudo apt install synfigstudio",
                    "windows": "download the installer from https://www.synfig.org/download-stable/",
                    "macos": "download the disk image from https://www.synfig.org/download-stable/"},
                   url="https://www.synfig.org"),
        Dependency("opentoonz", "OpenToonz", PROGRAM, "opentoonz|OpenToonz", "2D cel animation (the Studio Ghibli "
                   "toolkit)", "BSD-3-Clause",
                   {"linux": "flatpak install flathub io.github.OpenToonz",
                    "windows": "download the installer from https://opentoonz.github.io/e/",
                    "macos": "download the disk image from https://opentoonz.github.io/e/"},
                   url="https://opentoonz.github.io/e/"),
    ),
    online=(),
)
