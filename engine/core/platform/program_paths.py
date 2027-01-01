"""
Where CarlEgid looks for the optional programs it uses when they are installed (never installed by CarlEgid).

Every optional-program lookup (document readers in engine/formats/common/programs.py, fluidsynth for MIDI, the
archive programs, Blender and the slicers, the doctor) goes through which(): a program is found

  1. on the PATH (shutil.which), as before: a program installed system-wide always wins;
  2. in the folders of the setting tools.extra_program_dirs, in their order (for programs installed outside the PATH,
     e.g. a conda environment, /opt/<program>/bin, a portable folder);
  3. in the program folders of a conda environment named tools.conda_env (default "carlegid_tools"), looked for in the
     usual places of miniforge / mambaforge / miniconda / anaconda / micromamba (in HOME, /opt, /usr/local, the
     base of the running conda when CONDA_EXE / MAMBA_ROOT_PREFIX say where it is). An environment of that name is
     the documented way to add the optional programs without administrator rights:
         conda create -n carlegid_tools -c conda-forge fluidsynth djvulibre ...
     "" turns this detection off;
  4. in the bin folders of the programs unpacked under ~/.local/opt (~/.local/opt/<program>-<version>/bin: e.g. the
     LilyPond, Blender or Calibre archives that need no installation), at most LOCAL_OPT_MAX folders, by name;
  5. in the program folder of the Python running CarlEgid and, when it is a conda environment, of that conda's base
     (where `pip install` of the base puts its commands): an engine started at login has a short PATH without them.

The extra folders come AFTER the PATH, so a conda environment full of generic tools (bzip2, zstd, clear...) never
shadows the system's own copies. The folders are re-read at most every DIRS_CACHE_S seconds.

SoundFonts for the MIDI rendering (find_soundfonts): when midi.soundfont is empty, the usual SoundFont folders of the
distributions, the user's own folder and the share/soundfonts folder of the conda environment are searched; a
General MIDI SoundFont known by name is preferred (MuseScore General, FluidR3, GeneralUser, TimGM6mb), else the
largest .sf2 / .sf3 found.

The automatic detection (conda environment, SoundFont folders) can be turned off for a whole process with the
environment variable CARLEGID_PROGRAM_AUTODETECT=0 (the test suite does it, so its results never depend on what this
machine has installed); the configured folders still apply.
"""

from __future__ import annotations

import os
import shutil
import sys
import time
from pathlib import Path

DEFAULT_CONDA_ENV = "carlegid_tools"
DIRS_CACHE_S = 60.0
# Installation folders of conda distributions (relative to HOME when they start with "~")
CONDA_BASES = ("~/miniforge3", "~/mambaforge", "~/miniconda3", "~/miniconda", "~/anaconda3", "~/anaconda",
               "~/micromamba", "~/.local/share/mamba", "~/.conda", "~/opt/miniconda3", "~/opt/anaconda3",
               "/opt/conda", "/opt/miniforge3", "/opt/mambaforge", "/opt/miniconda3", "/opt/anaconda3",
               "/usr/local/miniforge3", "/usr/local/miniconda3", "/usr/local/anaconda3",
               "/opt/homebrew/Caskroom/miniforge/base", "/opt/homebrew/Caskroom/miniconda/base",
               "~/AppData/Local/miniforge3", "~/AppData/Local/miniconda3", "~/AppData/Local/anaconda3")
LOCAL_OPT = "~/.local/opt"
LOCAL_OPT_MAX = 50
SOUNDFONT_DIRS = ("/usr/share/sounds/sf2", "/usr/share/sounds/sf3", "/usr/share/soundfonts", "/usr/share/sounds/sf",
                  "/usr/local/share/soundfonts", "/usr/local/share/sounds/sf2", "/opt/homebrew/share/soundfonts",
                  "~/.local/share/soundfonts", "~/.soundfonts", "~/Library/Audio/Sounds/Banks")
# General MIDI SoundFonts known to sound right, best first (lower-case name fragments)
PREFERRED_SOUNDFONTS = ("musescore_general", "musescore general", "fluidr3_gm", "fluidr3", "generaluser", "timgm6mb",
                        "default-gm", "default")
SOUNDFONT_SUFFIXES = (".sf2", ".sf3")
MAX_SOUNDFONTS_LISTED = 200

_cache: dict[str, tuple[float, object]] = {}


def autodetect_enabled() -> bool:
    return os.environ.get("CARLEGID_PROGRAM_AUTODETECT", "1").strip().lower() not in ("0", "false", "no", "off")


def _tools_settings() -> tuple[list[str], str]:
    """(tools.extra_program_dirs, tools.conda_env) of the running configuration; the defaults when it cannot be read."""
    try:
        from engine.core.settings import get_settings

        tools = getattr(get_settings(), "tools", None)
    except Exception:                  # no configuration (a helper, a test without settings): the defaults
        tools = None
    folders = [str(item) for item in (getattr(tools, "extra_program_dirs", None) or []) if str(item).strip()]
    return folders, str(getattr(tools, "conda_env", DEFAULT_CONDA_ENV) or "")


def _conda_bases() -> list[Path]:
    bases = [Path(os.path.expanduser(base)) for base in CONDA_BASES]
    for variable, levels in (("CONDA_EXE", 2), ("MAMBA_EXE", 2), ("MAMBA_ROOT_PREFIX", 0), ("CONDA_ROOT", 0)):
        value = os.environ.get(variable)
        if value:
            base = Path(value)
            for _ in range(levels):
                base = base.parent
            bases.insert(0, base)
    prefix = os.environ.get("CONDA_PREFIX")                     # the active environment: its base is two levels up
    if prefix and Path(prefix).parent.name == "envs":
        bases.insert(0, Path(prefix).parent.parent)
    return list(dict.fromkeys(bases))


def env_program_dirs(prefix: Path) -> list[Path]:
    """The folders of a conda environment that hold programs (bin on POSIX; Library/bin, Scripts and the root on Windows)."""
    if sys.platform.startswith("win"):
        return [prefix / "Library" / "bin", prefix / "Scripts", prefix]
    return [prefix / "bin"]


def conda_env_prefix(name: str) -> Path | None:
    """The folder of the conda environment `name` in the usual places, None when there is none."""
    if not name:
        return None
    for base in _conda_bases():
        candidate = base / "envs" / name
        if (candidate / "conda-meta").is_dir():
            return candidate
    return None


def local_opt_dirs() -> list[Path]:
    """~/.local/opt/<program>/bin folders (programs unpacked without installation), sorted by name; a <name>.app
    folder without bin is searched itself (Fiji.app keeps ImageJ-linux64 at its top)."""
    root = Path(os.path.expanduser(LOCAL_OPT))
    try:
        entries = sorted(entry for entry in root.iterdir() if entry.is_dir())
    except OSError:
        return []
    return [entry / "bin" if (entry / "bin").is_dir() else entry for entry in entries[:LOCAL_OPT_MAX]
            if (entry / "bin").is_dir() or entry.suffix.lower() == ".app"]


def own_program_dirs() -> list[Path]:
    """The running Python's program folder, then its conda base's (an environment under <base>/envs/<name>)."""
    prefix = Path(sys.prefix)
    folders = env_program_dirs(prefix)
    if prefix.parent.name == "envs":
        folders += env_program_dirs(prefix.parent.parent)
    return folders


def extra_program_dirs() -> list[Path]:
    """The folders searched after the PATH (configured first, then the conda environment), existing ones only."""
    cached = _cache.get("dirs")
    if cached and time.monotonic() - cached[0] < DIRS_CACHE_S:
        return list(cached[1])                              # type: ignore[arg-type]
    configured, env_name = _tools_settings()
    folders = [Path(os.path.expanduser(item)) for item in configured]
    if autodetect_enabled():
        prefix = conda_env_prefix(env_name)
        if prefix is not None:
            folders += env_program_dirs(prefix)
        folders += local_opt_dirs()
        folders += own_program_dirs()
    found = list(dict.fromkeys(folder.resolve() for folder in folders if folder.is_dir()))
    _cache["dirs"] = (time.monotonic(), found)
    return list(found)


def clear_cache() -> None:
    _cache.clear()


def _executable(path: Path) -> bool:
    return path.is_file() and os.access(path, os.X_OK)


def which(name: str) -> str | None:
    """Absolute path of the program: the PATH first (shutil.which), then the extra folders; None when missing."""
    found = shutil.which(name)
    if found or not name:
        return found
    if os.sep in name or (os.altsep and os.altsep in name):
        return None                                             # a path: shutil.which already checked it
    suffixes = [""]
    if sys.platform.startswith("win"):
        suffixes += [ext.lower() for ext in os.environ.get("PATHEXT", ".EXE;.BAT;.CMD").split(";") if ext]
    for folder in extra_program_dirs():
        for suffix in suffixes:
            candidate = folder / f"{name}{suffix}"
            if _executable(candidate):
                return str(candidate)
    return None


def which_any(*names: str) -> str | None:
    return next((found for found in map(which, names) if found), None)


def find_configured(configured: str) -> str | None:
    """A program setting: a bare name is looked up like which(); a path must be an existing file."""
    if not configured:
        return None
    text = os.path.expanduser(configured)
    if os.sep in text or (os.altsep and os.altsep in text):
        return text if Path(text).is_file() else None
    return which(text)


def find_installed(names: tuple[str, ...], folder_patterns: tuple[str, ...] = (), fixed: tuple[str, ...] = ()) -> str | None:
    """
    A program installed outside the usual folders: which() for each name first, then (with the automatic detection
    on) the folders matching the glob patterns, newest version first (e.g. "~/.local/opt/audiveris*/opt/audiveris/bin",
    where an unpacked .deb puts it), then fixed paths (a macOS application bundle, a Windows program folder).
    """
    import glob

    found = which_any(*names)
    if found or not autodetect_enabled():
        return found
    for pattern in folder_patterns:
        for folder in sorted(glob.glob(os.path.expanduser(pattern)), reverse=True)[:LOCAL_OPT_MAX]:
            for name in names:
                candidate = Path(folder) / name
                if _executable(candidate):
                    return str(candidate)
    # The expanded path is returned: a program started with "~/..." as its argv[0] is never found
    expanded = (Path(os.path.expanduser(path)) for path in fixed)
    return next((str(path) for path in expanded if _executable(path)), None)


def program_location(path: str | None) -> str:
    """'PATH' or 'extra folder' for the doctor: where a found program comes from."""
    if not path:
        return ""
    parent = Path(path).resolve().parent
    return "extra folder" if any(parent == folder for folder in extra_program_dirs()) else "PATH"


# ---------------------------------------------------------------------------
# SoundFonts
# ---------------------------------------------------------------------------

def soundfont_dirs() -> list[Path]:
    folders = [Path(os.path.expanduser(item)) for item in SOUNDFONT_DIRS]
    for folder in extra_program_dirs():
        folders.append(folder.parent / "share" / "soundfonts")          # <env>/bin -> <env>/share/soundfonts
    return [folder for folder in dict.fromkeys(folders) if folder.is_dir()]


def _soundfont_rank(path: Path) -> tuple[int, int]:
    lowered = path.name.lower()
    preference = next((index for index, fragment in enumerate(PREFERRED_SOUNDFONTS) if fragment in lowered),
                      len(PREFERRED_SOUNDFONTS))
    try:
        size = path.stat().st_size
    except OSError:
        size = 0
    return preference, -size


def find_soundfonts() -> list[Path]:
    """The SoundFonts in the usual folders (one level of sub-folders), best first; [] when auto-detection is off."""
    if not autodetect_enabled():
        return []
    cached = _cache.get("soundfonts")
    if cached and time.monotonic() - cached[0] < DIRS_CACHE_S:
        return list(cached[1])                              # type: ignore[arg-type]
    found: list[Path] = []
    for folder in soundfont_dirs():
        try:
            entries = list(folder.iterdir())
        except OSError:
            continue
        for entry in entries[:MAX_SOUNDFONTS_LISTED]:
            if entry.is_dir():
                try:
                    found += [item for item in list(entry.iterdir())[:MAX_SOUNDFONTS_LISTED]
                              if item.suffix.lower() in SOUNDFONT_SUFFIXES and item.is_file()]
                except OSError:
                    continue
            elif entry.suffix.lower() in SOUNDFONT_SUFFIXES and entry.is_file():
                found.append(entry)
    ranked = sorted(dict.fromkeys(item.resolve() for item in found), key=_soundfont_rank)
    _cache["soundfonts"] = (time.monotonic(), ranked)
    return list(ranked)


def find_soundfont() -> Path | None:
    soundfonts = find_soundfonts()
    return soundfonts[0] if soundfonts else None
