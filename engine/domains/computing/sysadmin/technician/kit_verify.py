"""
The offline kit, part 2: a fetched kit is checked BEFORE anything is installed, then imported atomically.

verify() refuses, with the reason, a kit that is
  incompatible   another distribution, release or architecture than the target (or another kernel, when bound)
  incomplete     a .deb of the manifest is missing (a dependency of the transaction included)
  altered        a file whose size or SHA256 differs from the manifest, or whose control fields (dpkg-deb) name
                 another package, version or architecture
  unverifiable   a .deb whose SHA256 is not the one of the TARGET's own signed apt index (apt-cache show
                 name=version): the chain InRelease (gpgv) -> Packages -> .deb is the distribution's own
import_kit() copies only the manifest's files into <kits>/.incoming-*, checks them again there, then swaps the folder
in with renames: the last valid kit stays usable until the new one is complete, and a failure leaves it as it was.
The kits live in <data_dir>/technician/kits, apart from the owner's files. install_action() is the typed action
that installs from it: it needs root, so it is the owner's command (apt-get --no-download from the kit's folder:
apt checks every file against its index once more).
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from pathlib import Path

from engine.domains.computing.sysadmin.technician import probes
from engine.domains.computing.sysadmin.technician.kit import FORMAT

MANIFEST = "manifest.json"
DEBS = "debs"
CURRENT = "current"


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def read_manifest(folder: Path) -> dict:
    try:
        manifest = json.loads((folder / MANIFEST).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"no readable {MANIFEST} in {folder}: {exc}") from None
    if not isinstance(manifest, dict) or manifest.get("format") != FORMAT:
        raise ValueError(f"{MANIFEST} is not a CarlEgid offline kit ({FORMAT})")
    return manifest


# --------------------------------------------------------------------------- #
# Verification
# --------------------------------------------------------------------------- #

def compatible(manifest: dict, host: dict) -> list[str]:
    problems = []
    for key in ("distro", "release", "arch"):
        if str(manifest.get(key, "")) != str(host.get(key, "")):
            problems.append(f"incompatible: the kit is for {key} {manifest.get(key) or '?'}, this computer has "
                            f"{host.get(key) or '?'}")
    if manifest.get("kernel") and manifest["kernel"] != host.get("kernel"):
        problems.append(f"incompatible: the kit is for kernel {manifest['kernel']}, this computer runs "
                        f"{host.get('kernel') or '?'}")
    return problems


def check_deb(path: Path, row: dict) -> list[str]:
    """Size, SHA256, control fields and the target's signed index for one .deb of the manifest."""
    name = row.get("filename") or path.name
    if not path.is_file():
        return [f"incomplete: {name} is missing (wanted by {', '.join(row.get('wanted_by') or ['?'])})"]
    if not row.get("sha256"):
        return [f"unverifiable: {name} has no SHA256 in the manifest"]
    if path.stat().st_size != int(row.get("size") or -1):
        return [f"altered: {name} has {path.stat().st_size} bytes, the manifest says {row.get('size')}"]
    if sha256_of(path) != row["sha256"]:
        return [f"altered: {name} does not match its SHA256"]
    problems = []
    control = probes.run(["dpkg-deb", "-f", str(path), "Package", "Version", "Architecture"], timeout=15)
    fields = dict(line.split(": ", 1) for line in control.stdout.splitlines() if ": " in line)
    if not control.ok or (fields.get("Package"), fields.get("Version"), fields.get("Architecture")) != (
            row.get("name"), row.get("version"), row.get("arch")):
        problems.append(f"altered: {name} is {fields.get('Package', '?')} {fields.get('Version', '?')} "
                        f"{fields.get('Architecture', '?')}, the manifest says {row.get('name')} {row.get('version')} "
                        f"{row.get('arch')}")
    index = probes.run(["apt-cache", "show", f"{row.get('name')}={row.get('version')}"], timeout=15)
    hashes = {line.split(":", 1)[1].strip().lower() for line in index.stdout.splitlines() if line.startswith("SHA256:")}
    if row["sha256"] not in hashes:
        problems.append(f"unverifiable: {name}'s SHA256 is not in this computer's signed apt index")
    return problems


def list_prefix(source: str) -> str:
    """apt's list-file prefix of an archive URI: http://it.archive.ubuntu.com/ubuntu -> it.archive.ubuntu.com_ubuntu_"""
    return source.split("://", 1)[-1].strip("/").replace("/", "_") + "_"


def index_signatures(sources: list[str], root: Path = Path("/")) -> list[str]:
    """gpgv of the InRelease files of the kit's archives (the local apt lists) against the distribution's keyrings."""
    if not sources:
        return []
    prefixes = tuple(list_prefix(source) for source in sources)
    lists = sorted(item for item in (root / "var/lib/apt/lists").glob("*_InRelease") if item.name.startswith(prefixes))
    keyrings = sorted((root / "usr/share/keyrings").glob("*archive-keyring.gpg")) + sorted(
        (root / "etc/apt/trusted.gpg.d").glob("*.gpg"))
    if not lists or not keyrings:
        return ["signed indexes not re-checked here (no InRelease or no keyring found): apt checked them at its "
                "last update"]
    lines = []
    for item in lists:
        argv = ["gpgv", *[part for ring in keyrings for part in ("--keyring", str(ring))], str(item)]
        result = probes.run(argv, timeout=20)
        lines.append(f"{item.name}: " + ("signature good" if result.ok else
                                         "gpgv not installed" if result.missing else "SIGNATURE NOT VERIFIED"))
    return lines


def verify(folder: Path, host: dict, root: Path = Path("/")) -> dict:
    """{"ok", "refused": [reasons], "checked": [lines], "manifest"}: refused when any reason stands."""
    folder = Path(folder)
    try:
        manifest = read_manifest(folder)
    except ValueError as exc:
        return {"ok": False, "refused": [str(exc)], "checked": [], "manifest": {}}
    refused = compatible(manifest, host)
    checked = []
    if not refused:
        for row in manifest.get("packages", []):
            if row.get("state") != "to_fetch":
                continue
            problems = check_deb(folder / DEBS / str(row.get("filename") or ""), row)
            refused += problems
            if not problems:
                checked.append(f"{row['filename']}: size, SHA256, control fields and signed index OK")
        signatures = index_signatures(list(manifest.get("sources") or []), root)
        checked += signatures
        refused += [f"unverifiable: {line}" for line in signatures if "NOT VERIFIED" in line]
    return {"ok": not refused, "refused": refused, "checked": checked, "manifest": manifest}


# --------------------------------------------------------------------------- #
# Atomic import
# --------------------------------------------------------------------------- #

def import_kit(folder: Path, kits_root: Path, host: dict, root: Path = Path("/")) -> dict:
    """Verify, copy into a staging folder, verify there again, swap it in; the last valid kit survives a failure."""
    report = verify(folder, host, root)
    if not report["ok"]:
        return {**report, "imported": ""}
    manifest = report["manifest"]
    kit_id = str(manifest.get("kit_id") or "kit")
    kits_root.mkdir(parents=True, exist_ok=True)
    os.chmod(kits_root, 0o700)
    staging = kits_root / f".incoming-{kit_id}-{os.getpid()}"
    target, previous = kits_root / kit_id, kits_root / f"{kit_id}.previous"
    shutil.rmtree(staging, ignore_errors=True)
    try:
        (staging / DEBS / "partial").mkdir(parents=True)
        shutil.copy2(Path(folder) / MANIFEST, staging / MANIFEST)
        for row in manifest.get("packages", []):
            if row.get("state") == "to_fetch":
                shutil.copy2(Path(folder) / DEBS / row["filename"], staging / DEBS / row["filename"])
        again = verify(staging, host, root)
        if not again["ok"]:
            raise ValueError("; ".join(again["refused"][:5]))
        if target.exists():
            os.replace(target, previous)
        os.replace(staging, target)
        shutil.rmtree(previous, ignore_errors=True)
        _write_current(kits_root, kit_id)
    except (OSError, ValueError) as exc:
        shutil.rmtree(staging, ignore_errors=True)
        if previous.exists() and not target.exists():
            os.replace(previous, target)                    # the last valid kit stays usable
        return {**report, "ok": False, "refused": [f"import failed, nothing changed: {exc}"], "imported": ""}
    return {**report, "imported": str(target)}


def _write_current(kits_root: Path, kit_id: str) -> None:
    from engine.core.atomic_write import atomic_write

    atomic_write(kits_root / CURRENT, kit_id + "\n")


def current_kit(kits_root: Path) -> Path | None:
    try:
        kit_id = (kits_root / CURRENT).read_text(encoding="utf-8").strip()
    except OSError:
        return None
    folder = kits_root / kit_id
    return folder if kit_id and (folder / MANIFEST).is_file() else None


def install_action(kit_folder: Path) -> dict:
    """The typed action that installs the kit's wanted packages (root: the owner's command, never run here)."""
    from engine.domains.computing.sysadmin.technician import actions

    manifest = read_manifest(kit_folder)
    names = [f"{row['name']}={row['version']}" for row in manifest.get("packages", [])
             if row.get("state") == "to_fetch" and "dependency" not in (row.get("wanted_by") or [])]
    if not names:
        raise ValueError("the kit has nothing to install: every wanted package is already installed")
    return actions.build("install_packages", manager="apt", packages=names, kit=str(kit_folder / DEBS)).to_dict()
