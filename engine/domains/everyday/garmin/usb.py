"""
The watch over USB: OFFLINE import of its FIT files, and the delivery of a workout file (only on confirmation).

Finding the watch: a mounted folder holding GARMIN/ (mass-storage models) or an MTP device mounted by the desktop:
  Linux    /media/<user>/*, /run/media/<user>/*, /mnt/*, and MTP through GVFS (/run/user/<uid>/gvfs/mtp:*/<storage>)
           or a jmtpfs / simple-mtpfs mount point (garmin.usb_paths)
  macOS    /Volumes/*  (MTP models need an MTP app such as OpenMTP, whose folder goes into garmin.usb_paths)
  Windows  the drive letters D: to Z:  (MTP models appear only in Explorer, not as a drive: copy the GARMIN folder
           and import it as a folder)
plus every folder of garmin.usb_paths. GARMIN/GarminDevice.xml, when present, names the model.

Import: the FIT files of GARMIN/Activity, Monitor, Sleep, HRVStatus, Metrics (and every other .fit under GARMIN/)
are COPIED into the importer's media folder (<home>/media/garmin/<folder>, engine/storage/media_places.py) and
read from there (health_fit.import_file); a file already imported (same SHA-256) is skipped. Nothing on the watch
is changed or deleted.

Delivery: send_workout copies a FIT workout into GARMIN/NewFiles (the watch installs it at the next disconnect);
never replaces a file there. The tool asks the user's confirmation before calling it.
"""

from __future__ import annotations

import getpass
import logging
import os
import re
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

from engine.domains.everyday.garmin.health_fit import TRACK_SUFFIXES, ImportResult, import_file
from engine.domains.everyday.garmin.store import GarminStore
from engine.storage.output_names import clean_stem, free_file

logger = logging.getLogger(__name__)

FIT_FOLDERS = ("Activity", "Monitor", "Sleep", "HRVStatus", "Metrics", "Workouts", "Weight")
MAX_FILES = 20_000


@dataclass
class Watch:
    root: Path                          # the mount point
    garmin: Path                        # its GARMIN folder
    model: str = ""

    def label(self) -> str:
        return f"{self.model or 'Garmin device'} at {self.root}"


def _children(folder: Path) -> list[Path]:
    try:
        return [p for p in folder.iterdir() if p.is_dir()]
    except OSError:
        return []


def candidate_roots(extra: list[str] | None = None) -> list[Path]:
    roots: list[Path] = [Path(os.path.expanduser(p)) for p in extra or [] if p]
    if sys.platform.startswith("win"):
        roots += [Path(f"{letter}:\\") for letter in "DEFGHIJKLMNOPQRSTUVWXYZ"]
    elif sys.platform == "darwin":
        roots += _children(Path("/Volumes"))
    else:
        try:
            user = getpass.getuser()
        except Exception:
            user = ""
        for base in (Path("/media") / user, Path("/run/media") / user, Path("/mnt")):
            roots += _children(base)
        gvfs = Path(f"/run/user/{os.getuid()}/gvfs") if hasattr(os, "getuid") else None
        if gvfs is not None:
            for device in _children(gvfs):
                if device.name.startswith("mtp:"):
                    roots += [device] + _children(device)          # MTP storages ("Primary", "Internal Storage")
    return roots


def _model(garmin: Path) -> str:
    try:
        text = (garmin / "GarminDevice.xml").read_text(encoding="utf-8", errors="replace")[:200_000]
    except OSError:
        return ""
    match = re.search(r"<Description>([^<]{1,80})</Description>", text)
    return match.group(1).strip() if match else ""


def find_watches(extra: list[str] | None = None) -> list[Watch]:
    found: list[Watch] = []
    seen: set[str] = set()
    for root in candidate_roots(extra):
        for name in ("GARMIN", "Garmin", "garmin"):
            garmin = root / name
            try:
                ok = garmin.is_dir()
            except OSError:
                ok = False
            if ok and str(garmin.resolve()) not in seen:
                seen.add(str(garmin.resolve()))
                found.append(Watch(root, garmin, _model(garmin)))
                break
    return found


def fit_files(folder: Path, tracks: bool = False) -> list[Path]:
    """
    The .fit files of a GARMIN folder (the known folders first), or of any folder given by the user; tracks=True
    (a folder of the user's, not the watch's routes) also the .gpx / .kml / .kmz tracks.
    """
    folder = Path(folder)
    garmin = folder / "GARMIN" if (folder / "GARMIN").is_dir() else folder
    files: list[Path] = []
    for name in FIT_FOLDERS:
        sub = garmin / name
        if sub.is_dir():
            files += sorted(p for p in sub.rglob("*") if p.suffix.lower() == ".fit")
    known = {str(p) for p in files}
    suffixes = (".fit", ".tcx", *(TRACK_SUFFIXES if tracks else ()))
    files += sorted(p for p in garmin.rglob("*") if p.suffix.lower() in suffixes and str(p) not in known
                    and "NewFiles" not in p.parts)
    return files[:MAX_FILES]


def import_folder(folder: Path, store: GarminStore, copies: Path, source: str = "watch") -> list[ImportResult]:
    """Imports every new FIT / TCX file of a watch's GARMIN folder (or any folder) into the store."""
    results = []
    for path in fit_files(folder, tracks=source == "files"):
        relative = path.parent.name if path.parent != folder else "files"
        try:
            results.append(import_file(path, store, copy_to=Path(copies) / relative, source=source))
        except Exception as exc:                     # one damaged file never stops the import of the others
            logger.warning("Garmin file not imported: %s: %s", path.name, exc)
            results.append(ImportResult(path.name, skipped=f"not imported: {type(exc).__name__}"))
    return results


def send_workout(fit_path: Path, watch: Watch) -> Path:
    """Copies a workout FIT into GARMIN/NewFiles (never replacing a file there); returns the copy."""
    target_dir = watch.garmin / "NewFiles"
    target_dir.mkdir(parents=True, exist_ok=True)
    stem = clean_stem(Path(fit_path).stem, "workout", limit=40, dots=False, strip=False)
    target = free_file(target_dir, stem, ".fit", mkdir=False)
    shutil.copyfile(fit_path, target)
    return target
