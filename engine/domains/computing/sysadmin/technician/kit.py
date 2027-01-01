"""
The offline kit, part 1: what to prepare so a diagnosis (and its fixes) work without the Internet, decided from the
profile of the TARGET machine and nothing else. No download happens here, ever: plan() reads the target's own
package database and its local apt index (the one apt verified at its last update) and writes

  the manifest   kit id and version, distribution, release, architecture, kernel (when a profile depends on it),
                 every package with its version, architecture, state (installed: reused; to_fetch: wanted), the
                 archive it comes from, its SHA256 and size from the signed index, its licence when readable
  the request    the commands the owner runs on a CONNECTED machine of the same release and architecture to fetch
                 exactly those files (apt-get download name=version...), and the size before anything is fetched

kit_verify.py checks a fetched kit against the manifest and the target (compatibility, hashes, the index chain,
completeness) and imports it atomically. Profiles: a minimal one for the diagnosis and optional ones per hardware or
repair. Adapters per distribution family: Debian / Ubuntu (apt) is the one tested (recorded outputs); Fedora, Arch
and openSUSE give their native commands, marked as not yet proven.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from pathlib import Path

from engine.domains.computing.sysadmin.technician import probes

FORMAT = "carlegid-offline-kit/1"
# profile -> packages per family (names validated against the exact release before use)
PROFILES: dict[str, dict[str, tuple[str, ...]]] = {
    "diagnosis": {"debian": ("pciutils", "usbutils", "kmod", "v4l-utils"),
                  "fedora": ("pciutils", "usbutils", "kmod", "v4l-utils"),
                  "arch": ("pciutils", "usbutils", "kmod", "v4l-utils"),
                  "suse": ("pciutils", "usbutils", "kmod", "v4l-utils")},
    "video": {"debian": ("v4l-utils", "libcamera-tools", "ffmpeg"), "fedora": ("v4l-utils", "libcamera-tools"),
              "arch": ("v4l-utils", "libcamera-tools"), "suse": ("v4l-utils", "libcamera-tools")},
    # the sound case: amixer / aplay, pactl, wpctl (pipewire-bin / pipewire-utils: pw-cli, pw-top)
    "audio": {"debian": ("alsa-utils", "pulseaudio-utils", "pipewire-bin", "wireplumber"),
              "fedora": ("alsa-utils", "pulseaudio-utils", "pipewire-utils", "wireplumber"),
              "arch": ("alsa-utils", "libpulse", "pipewire", "wireplumber"),
              "suse": ("alsa-utils", "pulseaudio-utils", "pipewire-tools", "wireplumber")},
    # the Wi-Fi case: nmcli, iw, rfkill (util-linux elsewhere), ip, ethtool
    "network": {"debian": ("network-manager", "iw", "rfkill", "ethtool", "iproute2"),
                "fedora": ("NetworkManager", "iw", "ethtool", "iproute"),
                "arch": ("networkmanager", "iw", "ethtool", "iproute2"),
                "suse": ("NetworkManager", "iw", "ethtool", "iproute2")},
    # the Bluetooth case: bluetoothd and bluetoothctl
    "bluetooth": {"debian": ("bluez",), "fedora": ("bluez",), "arch": ("bluez", "bluez-utils"), "suse": ("bluez",)},
    # firmware the sound, Wi-Fi and Bluetooth cases may need (names differ per release: Debian splits it)
    "firmware": {"debian": ("linux-firmware", "firmware-sof-signed"), "fedora": ("linux-firmware",
                                                                                  "alsa-sof-firmware"),
                 "arch": ("linux-firmware", "sof-firmware"), "suse": ("kernel-firmware-all", "sof-firmware")},
    # the disk space case needs nothing beyond coreutils / systemd; SMART health for the disk's own state
    "disk": {"debian": ("smartmontools",), "fedora": ("smartmontools",), "arch": ("smartmontools",),
             "suse": ("smartmontools",)},
    "apt-recovery": {"debian": ("apt-offline",)},
}
KERNEL_BOUND = frozenset()                       # profiles whose packages depend on the running kernel (none yet)
# what each adapter is proven on (the report says it)
COVERAGE = {"debian": "tested with recorded outputs (Ubuntu 24.04 noble, Debian); a real import needs the owner",
            "fedora": "commands only (dnf download --resolve): not yet proven", "arch": "commands only (pacman -Sw "
            "on a coherent snapshot, never a partial upgrade): not yet proven", "suse": "commands only (zypper "
            "download; Leap and Tumbleweed are separate targets): not yet proven"}
URI_LINE = re.compile(r"^'(?P<uri>[^']+)'\s+(?P<file>\S+)\s+(?P<size>\d+)\s+(?P<hash>\S+)")


@dataclass
class Package:
    name: str
    version: str = ""
    arch: str = ""
    state: str = ""                       # installed | to_fetch | unknown (not in this release's index)
    filename: str = ""
    size: int = 0
    sha256: str = ""
    uri: str = ""
    licence: str = ""
    wanted_by: list[str] = field(default_factory=list)


# --------------------------------------------------------------------------- #
# Parsers (pure: tested on recorded outputs)
# --------------------------------------------------------------------------- #

def parse_dpkg_query(text: str) -> dict[str, dict]:
    """dpkg-query -W -f '${Package}\\t${Version}\\t${Architecture}\\t${Installed-Size}\\t${db:Status-Abbrev}\\n'"""
    found = {}
    for line in text.splitlines():
        parts = line.split("\t")
        if len(parts) >= 5 and parts[4].strip().startswith("ii"):
            found[parts[0]] = {"version": parts[1], "arch": parts[2], "installed_kb": int(parts[3] or 0)}
    return found


def parse_policy(text: str) -> dict[str, str]:
    """apt-cache policy a b c: package -> candidate version ("" = none in this release's index)."""
    found, current = {}, ""
    for line in text.splitlines():
        if line and not line.startswith(" ") and line.rstrip().endswith(":"):
            current = line.rstrip()[:-1].strip()
            found[current] = ""
        elif current and line.strip().startswith("Candidate:"):
            value = line.split(":", 1)[1].strip()
            found[current] = "" if value == "(none)" else value
    return found


def parse_print_uris(text: str) -> list[dict]:
    """apt-get --print-uris -qq install ...: one row per .deb to fetch (dependencies included)."""
    rows = []
    for line in text.splitlines():
        match = URI_LINE.match(line.strip())
        if not match:
            continue
        digest = match.group("hash")
        algorithm, _, value = digest.partition(":")
        name, version, arch = _deb_name(match.group("file"))
        rows.append({"uri": match.group("uri"), "filename": match.group("file"), "size": int(match.group("size")),
                     "sha256": value.lower() if algorithm.upper() == "SHA256" else "", "name": name,
                     "version": version, "arch": arch})
    return rows


def parse_show(text: str) -> dict[tuple[str, str], str]:
    """apt-cache show a=1 b=2: (package, version) -> SHA256 of its .deb in the signed index."""
    found: dict[tuple[str, str], str] = {}
    for record in text.split("\n\n"):
        fields = dict(line.split(": ", 1) for line in record.splitlines() if ": " in line and not line[0].isspace())
        if fields.get("Package") and fields.get("SHA256"):
            found.setdefault((fields["Package"], fields.get("Version", "")), fields["SHA256"].strip().lower())
    return found


def _deb_name(filename: str) -> tuple[str, str, str]:
    from urllib.parse import unquote

    stem = filename[:-4] if filename.endswith(".deb") else filename
    parts = stem.split("_")
    if len(parts) != 3:
        return stem, "", ""
    return parts[0], unquote(parts[1]), parts[2]


def licence_of(package: str, root: Path = Path("/")) -> str:
    """The licences a DEP-5 copyright file names ("" when the file is absent or free-form)."""
    try:
        text = (root / "usr/share/doc" / package / "copyright").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    names = sorted({line.split(":", 1)[1].strip() for line in text.splitlines()
                    if line.startswith("License:") and line.split(":", 1)[1].strip()})
    return ", ".join(names[:6])


# --------------------------------------------------------------------------- #
# The plan (on the target, offline)
# --------------------------------------------------------------------------- #

def wanted(profiles: list[str], family: str) -> dict[str, list[str]]:
    """package -> the profiles that want it, for this distribution family."""
    found: dict[str, list[str]] = {}
    for name in profiles:
        table = PROFILES.get(name)
        if table is None:
            raise ValueError(f"unknown profile {name!r}; the profiles: {', '.join(PROFILES)}")
        for package in table.get(family, ()):
            found.setdefault(package, []).append(name)
    return found


def plan(profiles: list[str], host: dict, root: Path = Path("/")) -> dict:
    """The kit's manifest for this target (nothing fetched): reuse what is installed, list what to fetch."""
    family = _family(host)
    packages = wanted(profiles, family)
    manifest = {"format": FORMAT, "kit_version": 1, "kit_id": kit_id(host, profiles), "created": int(time.time()),
                "distro": host.get("distro", ""), "release": host.get("release", ""),
                "codename": host.get("codename", ""), "arch": host.get("arch", ""), "family": family,
                "kernel": host.get("kernel", "") if KERNEL_BOUND.intersection(profiles) else "",
                "profiles": list(profiles), "coverage": COVERAGE.get(family, "no adapter for this distribution"),
                "packages": [], "problems": []}
    if family != "debian":
        manifest["fetch_commands"] = _other_family_commands(family, list(packages))
        manifest["packages"] = [Package(name, state="unknown", wanted_by=by).__dict__ for name, by in packages.items()]
        return manifest
    installed = parse_dpkg_query(probes.run(["dpkg-query", "-W", "-f",
                                             "${Package}\t${Version}\t${Architecture}\t${Installed-Size}\t"
                                             "${db:Status-Abbrev}\n", *packages], timeout=20).stdout)
    policy_run = probes.run(["apt-cache", "policy", *packages], timeout=20)
    policy = parse_policy(policy_run.stdout)
    rows: list[Package] = []
    missing = [name for name in packages if name not in installed]
    for name, by in packages.items():
        if name in installed:
            item = installed[name]
            rows.append(Package(name, item["version"], item["arch"], "installed", size=item["installed_kb"] * 1024,
                                licence=licence_of(name, root), wanted_by=by))
        elif not policy.get(name):
            rows.append(Package(name, state="unknown", wanted_by=by))
            manifest["problems"].append(f"{name}: not in this release's local apt index (wrong name for "
                                        f"{host.get('codename') or host.get('release')}, or the index is old)")
    fetchable = [name for name in missing if policy.get(name)]
    if fetchable:
        uris = probes.run(["apt-get", "--print-uris", "-qq", "install", *fetchable], timeout=60)
        if not uris.ok and not uris.stdout.strip():
            why = (uris.stderr.strip() or uris.problem()).splitlines()
            manifest["problems"].append(f"apt could not resolve the transaction: {why[-1][:200] if why else '?'}")
        fetched = parse_print_uris(uris.stdout)
        # --print-uris gives MD5 only: the SHA256 comes from the same signed index (apt-cache show name=version)
        shown = parse_show(probes.run(["apt-cache", "show", *[f"{r['name']}={r['version']}" for r in fetched]],
                                      timeout=30).stdout) if fetched else {}
        for row in fetched:
            digest = row["sha256"] or shown.get((row["name"], row["version"]), "")
            if not digest:
                manifest["problems"].append(f"{row['filename']}: no SHA256 in the local index (it would be refused)")
            rows.append(Package(row["name"], row["version"], row["arch"], "to_fetch", row["filename"], row["size"],
                                digest, row["uri"], wanted_by=packages.get(row["name"], ["dependency"])))
    manifest["packages"] = [row.__dict__ for row in rows]
    to_fetch = [row for row in rows if row.state == "to_fetch"]
    manifest["size_to_fetch"] = sum(row.size for row in to_fetch)
    manifest["size_reused"] = sum(row.size for row in rows if row.state == "installed")
    manifest["sources"] = sorted({_archive(row.uri) for row in to_fetch if row.uri})
    manifest["signature"] = {"method": "apt index chain: InRelease (signed, gpgv) -> Packages (hash in InRelease) -> "
                                       ".deb (SHA256 in Packages)", "keyrings": "/usr/share/keyrings/*-archive-keyring.gpg"}
    manifest["fetch_commands"] = fetch_commands(to_fetch, host)
    return manifest


def fetch_commands(to_fetch: list[Package], host: dict) -> list[str]:
    """What the owner runs on a CONNECTED machine of the same release and architecture (CarlEgid never does)."""
    if not to_fetch:
        return []
    names = " ".join(f"{row.name}={row.version}" for row in to_fetch)
    return [f"# on a connected {host.get('distro', '')} {host.get('release', '')} {host.get('arch', '')} machine, "
            "in an empty folder named debs:", f"apt-get download {names}",
            "# then copy the folder debs and this manifest next to each other onto the target and import them"]


def _other_family_commands(family: str, names: list[str]) -> list[str]:
    joined = " ".join(names)
    return {"fedora": [f"dnf download --resolve --alldeps --destdir debs {joined}"],
            "arch": [f"pacman -Sw --cachedir debs {joined}   # from a coherent repository snapshot of the target"],
            "suse": [f"zypper --pkg-cache-dir debs download {joined}"]}.get(family, [])


def kit_id(host: dict, profiles: list[str]) -> str:
    parts = [host.get("distro", "linux"), host.get("release", "") or host.get("codename", ""),
             host.get("arch", ""), "+".join(sorted(profiles)), time.strftime("%Y%m%d")]
    return re.sub(r"[^A-Za-z0-9.+_-]", "_", "-".join(part for part in parts if part))


def _family(host: dict) -> str:
    from engine.domains.computing.sysadmin.technician.host import family_of

    return family_of(host.get("distro", ""), host.get("like") or [])


def _archive(uri: str) -> str:
    match = re.match(r"^[a-z]+://[^/]+(?:/[^/]+)?", uri)
    return match.group(0) if match else ""
