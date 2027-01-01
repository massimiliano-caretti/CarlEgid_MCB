"""
Known vulnerabilities matched OFFLINE against the OSV database (https://osv.dev, CC-BY 4.0 data).

The database is downloaded ONCE per ecosystem, only after the user's OK (the tool calls online.ensure_online for the
"osv" service first), from the public OSV bucket (<ecosystem>/all.zip), into
    <data_dir>/secaudit/osv/osv-scanner/<Ecosystem>/all.zip
which is also the layout of osv-scanner's own offline database (OSV_SCANNER_LOCAL_DB_CACHE_DIRECTORY): one download
serves both the built-in matcher and osv-scanner when it is installed. After the download every match is local:
no package name or version ever leaves the computer.

  packages      what to check: a project's manifests / lockfiles (engine/coding/verification/security/dependencies),
                a CycloneDX or SPDX SBOM (purl), the packages installed on this computer (dpkg on Debian / Ubuntu,
                the engine's own Python packages)
  match()       OSV "affected" ranges (ECOSYSTEM / SEMVER events introduced / fixed / last_affected, the explicit
                versions list) evaluated with versions.compare; a small per-ecosystem index (name -> entries) is built
                from the zip once and rebuilt when the zip changes
  osv-scanner   its JSON report (`--format json`) read into the same matches
  SARIF 2.1.0   the matches written as a SARIF log (code-scanning viewers), and SARIF logs read back
"""

from __future__ import annotations

import json
import re
import time
import zipfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Iterable

from engine.domains.computing.security import versions

BUCKET = "https://osv-vulnerabilities.storage.googleapis.com"
INDEX_VERSION = 1
# The internal ecosystem names of the coding security gate -> OSV names
GATE_TO_OSV = {"pypi": "PyPI", "npm": "npm", "cargo": "crates.io", "golang": "Go", "gem": "RubyGems",
               "nuget": "NuGet"}
PURL_TO_OSV = {"pypi": "PyPI", "npm": "npm", "cargo": "crates.io", "golang": "Go", "gem": "RubyGems",
               "nuget": "NuGet", "maven": "Maven", "composer": "Packagist", "deb": "Debian", "hex": "Hex",
               "pub": "Pub", "alpine": "Alpine", "apk": "Alpine"}
DOWNLOADABLE = ("PyPI", "npm", "crates.io", "Go", "RubyGems", "NuGet", "Maven", "Packagist", "Debian", "Ubuntu",
                "Alpine", "Hex", "Pub")


@dataclass(frozen=True)
class Package:
    ecosystem: str          # OSV name: "PyPI", "npm", "Debian:12", "Ubuntu:22.04"
    name: str
    version: str
    source: str = ""        # where it was found (manifest, SBOM, dpkg)


@dataclass
class Match:
    package: Package
    id: str
    summary: str = ""
    aliases: list[str] = field(default_factory=list)
    severity: str = ""      # critical | high | medium | low | "" (from CVSS or the database's own rating)
    fixed: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["package"] = asdict(self.package)
        return {k: v for k, v in data.items() if v not in ("", [], None)}


def family(ecosystem: str) -> str:
    """'Debian:12' -> 'Debian' (the zip of the bucket); the OSV names keep their case."""
    return (ecosystem or "").split(":", 1)[0].strip()


def normalize(ecosystem: str, name: str) -> str:
    name = (name or "").strip()
    if family(ecosystem) == "PyPI":
        return re.sub(r"[-_.]+", "-", name).lower()
    return name.lower() if family(ecosystem) in ("NuGet", "RubyGems", "Packagist") else name


# --------------------------------------------------------------------------- #
# The database on disk
# --------------------------------------------------------------------------- #

def db_dir(settings: Any) -> Path:
    configured = str(getattr(getattr(settings, "security_agent", None), "osv_dir", "") or "").strip()
    if configured:
        return Path(configured).expanduser()
    return Path(settings.paths.data_dir) / "secaudit" / "osv"


def zip_path(root: Path, ecosystem: str) -> Path:
    return root / "osv-scanner" / family(ecosystem) / "all.zip"


def download_url(ecosystem: str) -> str:
    return f"{BUCKET}/{family(ecosystem)}/all.zip"


def status(root: Path) -> list[dict]:
    """The ecosystems downloaded: size, date, age in days."""
    rows = []
    base = root / "osv-scanner"
    for path in sorted(base.glob("*/all.zip")) if base.is_dir() else []:
        stat = path.stat()
        rows.append({"ecosystem": path.parent.name, "mb": round(stat.st_size / 1e6, 1),
                     "downloaded": time.strftime("%Y-%m-%d", time.localtime(stat.st_mtime)),
                     "age_days": int((time.time() - stat.st_mtime) // 86400)})
    return rows


def _index_path(root: Path, ecosystem: str) -> Path:
    return root / "index" / f"{family(ecosystem)}.json"


def _compact(entry: dict, wanted_family: str) -> list[tuple[str, dict]]:
    """(normalized name, compact record) for every affected package of the ecosystem in one OSV entry."""
    rows = []
    severity = _severity(entry)
    for affected in entry.get("affected") or []:
        package = affected.get("package") or {}
        ecosystem = str(package.get("ecosystem") or "")
        if family(ecosystem) != wanted_family or not package.get("name"):
            continue
        ranges = [{"type": r.get("type"), "events": r.get("events") or []}
                  for r in affected.get("ranges") or [] if r.get("type") in ("ECOSYSTEM", "SEMVER")]
        rows.append((normalize(ecosystem, package["name"]), {
            "id": entry.get("id", ""), "summary": str(entry.get("summary") or entry.get("details") or "")[:200],
            "aliases": list(entry.get("aliases") or [])[:6], "severity": severity, "ecosystem": ecosystem,
            "ranges": ranges, "versions": list(affected.get("versions") or []),
            "withdrawn": bool(entry.get("withdrawn"))}))
    return rows


def build_index(root: Path, ecosystem: str) -> dict[str, list[dict]]:
    """name -> compact entries, cached next to the zip and rebuilt when the zip is newer."""
    source = zip_path(root, ecosystem)
    if not source.is_file():
        return {}
    target = _index_path(root, ecosystem)
    stamp = source.stat().st_mtime
    if target.is_file():
        try:
            cached = json.loads(target.read_text(encoding="utf-8"))
            if cached.get("version") == INDEX_VERSION and cached.get("zip_mtime") == stamp:
                return cached["packages"]
        except (OSError, ValueError, KeyError):
            pass
    index: dict[str, list[dict]] = {}
    wanted = family(ecosystem)
    with zipfile.ZipFile(source) as archive:
        for info in archive.infolist():
            if not info.filename.endswith(".json") or info.file_size > 20_000_000:
                continue
            try:
                entry = json.loads(archive.read(info))
            except (ValueError, KeyError, zipfile.BadZipFile):
                continue
            for name, record in _compact(entry, wanted):
                index.setdefault(name, []).append(record)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(".tmp")
    temporary.write_text(json.dumps({"version": INDEX_VERSION, "zip_mtime": stamp, "packages": index}),
                         encoding="utf-8")
    temporary.replace(target)
    return index


# --------------------------------------------------------------------------- #
# Matching
# --------------------------------------------------------------------------- #

def affected(ecosystem: str, version: str, record: dict) -> bool:
    """The OSV evaluation of one affected package: explicit versions, then each range's events in version order."""
    if not version:
        return False
    if version in record.get("versions", []):
        return True
    for item in record.get("ranges", []):
        events = []
        for event in item.get("events", []):
            for kind in ("introduced", "fixed", "last_affected"):
                if kind in event:
                    events.append((kind, str(event[kind])))
        if not events:
            continue

        def key(event: tuple[str, str]):
            return (0, "") if event[1] == "0" else (1, event[1])

        ordered = sorted(events, key=lambda e: (key(e)[0], versions.sort_key(ecosystem)(e[1])))
        vulnerable = False
        for kind, value in ordered:
            if kind == "introduced" and (value == "0" or versions.compare(ecosystem, version, value) >= 0):
                vulnerable = True
            elif kind == "fixed" and versions.compare(ecosystem, version, value) >= 0:
                vulnerable = False
            elif kind == "last_affected" and versions.compare(ecosystem, version, value) > 0:
                vulnerable = False
        if vulnerable:
            return True
    return False


def _fixed_versions(record: dict) -> list[str]:
    return sorted({str(e["fixed"]) for r in record.get("ranges", []) for e in r.get("events", []) if "fixed" in e})


def _same_release(wanted: str, found: str) -> bool:
    """'Debian:12' matches entries of 'Debian:12'; a bare family ('Debian', 'PyPI') matches every release."""
    if ":" not in wanted or ":" not in found:
        return True
    return found.split(":")[1].strip() == wanted.split(":")[1].strip()


def match(packages: Iterable[Package], root: Path) -> tuple[list[Match], list[str]]:
    """(matches, ecosystems without a downloaded database)."""
    matches: list[Match] = []
    missing: list[str] = []
    indexes: dict[str, dict] = {}
    for package in packages:
        fam = family(package.ecosystem)
        if fam not in indexes:
            indexes[fam] = build_index(root, fam)
            if not indexes[fam]:
                missing.append(fam)
        for record in indexes[fam].get(normalize(fam, package.name), []):
            if record.get("withdrawn") or not _same_release(package.ecosystem, record.get("ecosystem", "")):
                continue
            if affected(package.ecosystem, package.version, record):
                matches.append(Match(package, record["id"], record.get("summary", ""), record.get("aliases", []),
                                     record.get("severity", ""), _fixed_versions(record)))
    return matches, sorted(set(missing))


def _severity(entry: dict) -> str:
    rating = str((entry.get("database_specific") or {}).get("severity") or "").lower()
    if rating in ("critical", "high", "moderate", "medium", "low"):
        return "medium" if rating == "moderate" else rating
    for item in entry.get("severity") or []:
        score = str(item.get("score") or "")
        if score.startswith("CVSS:3"):
            from engine.coding.verification.security.vulnerabilities import cvss3_base_score
            value = cvss3_base_score(score)
            if value is not None:
                return "critical" if value >= 9 else "high" if value >= 7 else "medium" if value >= 4 else "low"
    return ""


# --------------------------------------------------------------------------- #
# Packages to check
# --------------------------------------------------------------------------- #

def project_packages(root: Path) -> list[Package]:
    from engine.coding.verification.security.dependencies import project_dependencies
    found = []
    for (ecosystem, name), version in project_dependencies(Path(root)).items():
        osv = GATE_TO_OSV.get(ecosystem)
        if osv and version:
            found.append(Package(osv, name, version.lstrip("=v") if osv != "Go" else version, "project manifest"))
    return found


def parse_purl(purl: str) -> tuple[str, str, str, dict] | None:
    """pkg:type/namespace/name@version?qualifiers -> (OSV ecosystem, name, version, qualifiers)."""
    match_ = re.match(r"^pkg:([a-zA-Z0-9.+-]+)/(.+?)(?:@([^?#]+))?(?:\?([^#]*))?(?:#.*)?$", purl or "")
    if not match_:
        return None
    kind, path, version, query = match_.group(1).lower(), match_.group(2), match_.group(3) or "", match_.group(4) or ""
    from urllib.parse import unquote
    qualifiers = dict(part.split("=", 1) for part in query.split("&") if "=" in part)
    path = unquote(path)
    ecosystem = PURL_TO_OSV.get(kind)
    if not ecosystem:
        return None
    if kind == "maven":
        name = path.replace("/", ":")
    elif kind in ("deb", "apk", "alpine"):
        name = path.split("/")[-1]
        distro = qualifiers.get("distro", "")
        release = re.search(r"(\d+(?:\.\d+)?)", distro)
        if kind == "deb" and path.lower().startswith("ubuntu"):
            ecosystem = "Ubuntu"
        if release:
            ecosystem = f"{ecosystem}:{release.group(1)}"
    else:
        name = path
    return ecosystem, name, unquote(version), qualifiers


def sbom_packages(data: dict) -> tuple[list[Package], str]:
    """(packages, format) of a CycloneDX or SPDX JSON document (purl first, then the declared name / version)."""
    found: list[Package] = []
    if data.get("bomFormat") == "CycloneDX" or "components" in data:
        def walk(components):
            for component in components or []:
                parsed = parse_purl(str(component.get("purl") or ""))
                if parsed and (parsed[2] or component.get("version")):
                    found.append(Package(parsed[0], parsed[1], parsed[2] or str(component.get("version")),
                                         "CycloneDX SBOM"))
                walk(component.get("components"))
        walk(data.get("components"))
        return found, f"CycloneDX {data.get('specVersion', '')}".strip()
    if "spdxVersion" in data or "packages" in data:
        for package in data.get("packages") or []:
            for ref in package.get("externalRefs") or []:
                if str(ref.get("referenceType")).lower() == "purl":
                    parsed = parse_purl(str(ref.get("referenceLocator") or ""))
                    if parsed:
                        found.append(Package(parsed[0], parsed[1], parsed[2] or str(package.get("versionInfo") or ""),
                                             "SPDX SBOM"))
                    break
        return found, str(data.get("spdxVersion") or "SPDX")
    return found, ""


def os_release(text: str) -> dict[str, str]:
    return {k: v.strip('"') for k, v in re.findall(r"^([A-Z_]+)=(.*)$", text or "", re.M)}


def dpkg_packages(text: str, release: dict[str, str]) -> list[Package]:
    """`dpkg-query -W -f '${source:Package}\\t${Version}\\t${db:Status-Abbrev}\\n'` -> installed packages under their
    SOURCE package name (the name Debian / Ubuntu advisories use)."""
    distro = release.get("ID", "").lower()
    if distro == "debian":
        ecosystem = f"Debian:{release.get('VERSION_ID', '')}".rstrip(":")
    elif distro == "ubuntu":
        ecosystem = f"Ubuntu:{release.get('VERSION_ID', '')}".rstrip(":")
    else:
        return []
    found = {}
    for line in (text or "").splitlines():
        parts = line.split("\t")
        if len(parts) >= 2 and parts[0] and parts[1] and (len(parts) < 3 or parts[2].startswith("ii")):
            found[(parts[0], parts[1])] = Package(ecosystem, parts[0], parts[1], "dpkg")
    return list(found.values())


def engine_python_packages() -> list[Package]:
    from importlib import metadata
    found = {}
    for distribution in metadata.distributions():
        name = distribution.metadata.get("Name")
        if name and distribution.version:
            found[normalize("PyPI", name)] = Package("PyPI", name, distribution.version, "CarlEgid's Python")
    return list(found.values())


# --------------------------------------------------------------------------- #
# osv-scanner and SARIF
# --------------------------------------------------------------------------- #

def parse_osv_scanner(data: dict) -> list[Match]:
    """osv-scanner `--format json`: results[].packages[].{package, vulnerabilities, groups}."""
    matches = []
    if not isinstance(data, dict):
        raise ValueError("not an osv-scanner JSON report (an object with results expected)")
    for result in data.get("results") or []:
        source = str((result.get("source") or {}).get("path") or "")
        for item in result.get("packages") or []:
            info = item.get("package") or {}
            package = Package(str(info.get("ecosystem") or ""), str(info.get("name") or ""),
                              str(info.get("version") or ""), source)
            for vuln in item.get("vulnerabilities") or []:
                fixed = sorted({str(e["fixed"]) for a in vuln.get("affected") or []
                                if normalize(package.ecosystem, (a.get("package") or {}).get("name", ""))
                                == normalize(package.ecosystem, package.name)
                                for r in a.get("ranges") or [] for e in r.get("events") or [] if "fixed" in e})
                matches.append(Match(package, str(vuln.get("id") or ""),
                                     str(vuln.get("summary") or vuln.get("details") or "")[:200],
                                     list(vuln.get("aliases") or [])[:6], _severity(vuln), fixed))
    return matches


SARIF_LEVEL = {"critical": "error", "high": "error", "medium": "warning", "low": "note", "": "warning"}


def to_sarif(matches: list[Match], tool_name: str = "CarlEgid security agent (OSV offline)") -> dict:
    rules, results, seen = [], [], set()
    for item in matches:
        if item.id not in seen:
            seen.add(item.id)
            rules.append({"id": item.id, "shortDescription": {"text": item.summary or item.id},
                          "helpUri": f"https://osv.dev/vulnerability/{item.id}"})
        fix = f" Fixed in: {', '.join(item.fixed)}." if item.fixed else ""
        results.append({"ruleId": item.id, "level": SARIF_LEVEL.get(item.severity, "warning"),
                        "message": {"text": f"{item.package.name} {item.package.version} ({item.package.ecosystem}) "
                                            f"is affected by {item.id}.{fix}"},
                        "locations": [{"physicalLocation": {"artifactLocation": {
                            "uri": item.package.source or item.package.ecosystem}}}]})
    return {"$schema": "https://json.schemastore.org/sarif-2.1.0.json", "version": "2.1.0",
            "runs": [{"tool": {"driver": {"name": tool_name, "rules": rules}}, "results": results}]}


def read_sarif(data: dict) -> list[dict]:
    """The results of a SARIF log: tool, rule, level, message, location."""
    rows = []
    if not isinstance(data, dict):
        raise ValueError("not a SARIF log (an object with runs expected)")
    for run in data.get("runs") or []:
        tool = ((run.get("tool") or {}).get("driver") or {}).get("name", "")
        for result in run.get("results") or []:
            location = ""
            for item in result.get("locations") or []:
                physical = item.get("physicalLocation") or {}
                uri = (physical.get("artifactLocation") or {}).get("uri", "")
                line = (physical.get("region") or {}).get("startLine")
                location = f"{uri}:{line}" if line else uri
                break
            rows.append({"tool": tool, "rule": result.get("ruleId", ""), "level": result.get("level", "warning"),
                         "message": str((result.get("message") or {}).get("text", ""))[:300],
                         "location": location})
    return rows
