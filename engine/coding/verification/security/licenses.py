"""
Licenses: SPDX-like normalization, allow-list verdicts, license lookup of npm / cargo / Python packages.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable

from engine.coding.verification.security.common import _read

# --------------------------------------------------------------------------- #
# Licenses
# --------------------------------------------------------------------------- #

DEFAULT_LICENSE_ALLOW = (
    "MIT", "MIT-0", "BSD-2-Clause", "BSD-3-Clause", "0BSD", "Apache-2.0", "ISC", "Unlicense", "CC0-1.0", "Zlib", "PSF-2.0",
    "Python-2.0", "BSL-1.0", "X11", "BlueOak-1.0.0", "Artistic-2.0", "CC-BY-4.0", "WTFPL", "UPL-1.0", "NCSA",
    # weak copyleft
    "MPL-2.0", "LGPL-2.1", "LGPL-2.1-only", "LGPL-2.1-or-later", "LGPL-3.0", "LGPL-3.0-only", "LGPL-3.0-or-later",
    "EPL-1.0", "EPL-2.0", "CDDL-1.0", "CDDL-1.1",
)
LICENSE_ALIASES = (
    (r"\bAGPL|Affero", "AGPL-3.0"), (r"\bLGPL.*3|Lesser General Public License v3", "LGPL-3.0"),
    (r"\bLGPL|Lesser General Public License", "LGPL-2.1"), (r"\bGPL.*3|General Public License v3|GPLv3", "GPL-3.0"),
    (r"\bGPL|General Public License", "GPL-2.0"), (r"Mozilla Public License 2|MPL[- ]?2", "MPL-2.0"),
    (r"Apache", "Apache-2.0"), (r"\bMIT\b|Expat", "MIT"), (r"BSD.*3|New BSD|Modified BSD|BSD License", "BSD-3-Clause"),
    (r"BSD.*2|Simplified BSD|FreeBSD", "BSD-2-Clause"), (r"\bISC\b", "ISC"), (r"Unlicense", "Unlicense"),
    (r"CC0|Public Domain", "CC0-1.0"), (r"Python Software Foundation|PSF", "PSF-2.0"), (r"zlib", "Zlib"),
    (r"Boost", "BSL-1.0"), (r"Eclipse Public License 2|EPL[- ]?2", "EPL-2.0"), (r"Eclipse Public License|EPL", "EPL-1.0"),
    (r"Artistic", "Artistic-2.0"),
)


def normalize_license(text: str) -> str:
    """SPDX-like id of a license text / classifier / expression part ("" when unknown)."""
    text = str(text or "").strip()
    if not text or text.upper() in ("UNKNOWN", "NONE", "SEE LICENSE IN LICENSE", "UNLICENSED"):
        return ""
    if text.startswith("License ::"):
        text = text.split("::")[-1].strip()
    exact = {item.lower(): item for item in DEFAULT_LICENSE_ALLOW + ("GPL-2.0", "GPL-3.0", "AGPL-3.0")}
    cleaned = re.sub(r"\s+license$", "", text, flags=re.IGNORECASE).strip()
    if cleaned.lower() in exact:
        return exact[cleaned.lower()]
    if re.fullmatch(r"[A-Za-z0-9.+-]+", cleaned) and len(cleaned) <= 30 and re.search(r"\d|^[A-Z]{2,}", cleaned):
        base = re.sub(r"[-+](only|or-later)$|\+$", "", cleaned)
        for pattern, spdx in LICENSE_ALIASES:
            if re.search(pattern, base, re.IGNORECASE) and spdx.split("-")[0].lower() == base.split("-")[0].lower():
                return cleaned if cleaned.lower() in exact else spdx
        return cleaned
    for pattern, spdx in LICENSE_ALIASES:
        if re.search(pattern, text, re.IGNORECASE):
            return spdx
    return text[:40]


def license_verdict(expression: str, allow: Iterable[str]) -> str:
    """allowed | flagged | unknown for an SPDX-like expression ("MIT OR Apache-2.0", "GPL-3.0 AND MIT")."""
    if not expression:
        return "unknown"
    allowed = {item.lower() for item in allow}
    alternatives = re.split(r"\s+OR\s+|\s*/\s*|\s*\|\|\s*", expression.strip("() "), flags=re.IGNORECASE)
    for alternative in alternatives:
        parts = [normalize_license(p.strip("() ")) for p in re.split(r"\s+AND\s+", alternative, flags=re.IGNORECASE)]
        if parts and all(p and p.lower() in allowed for p in parts):
            return "allowed"
    return "flagged"


@dataclass
class LicenseRow:
    package: str
    version: str
    ecosystem: str
    license: str
    verdict: str                       # allowed | flagged | unknown
    source: str = ""                   # where the license was read
    blocking: bool = False

    def text(self) -> str:
        return f"{self.package} {self.version} ({self.ecosystem}): {self.license or 'license unknown'} [{self.verdict}]"

    def to_dict(self) -> dict:
        return asdict(self)


PYTHON_LICENSES_SCRIPT = (
    "import importlib.metadata as m, json, sys\n"
    "out = {}\n"
    "for d in m.distributions():\n"
    "    md = d.metadata\n"
    "    name = (md.get('Name') or '').strip()\n"
    "    if not name: continue\n"
    "    lic = (md.get('License-Expression') or '').strip()\n"
    "    if not lic:\n"
    "        cls = [c for c in (md.get_all('Classifier') or []) if c.startswith('License ::')]\n"
    "        lic = ' OR '.join(c.split('::')[-1].strip() for c in cls) if cls else (md.get('License') or '').strip()\n"
    "    out[name] = {'version': d.version, 'license': lic.splitlines()[0][:120] if lic else ''}\n"
    "print(json.dumps(out))\n"
)


def npm_license(root: Path, name: str, lock: dict | None = None) -> tuple[str, str]:
    """(license, source) of an npm package: node_modules/<name>/package.json, else package-lock.json."""
    data = None
    try:
        data = json.loads((Path(root) / "node_modules" / name / "package.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    if isinstance(data, dict):
        value = data.get("license") or data.get("licenses")
        if isinstance(value, dict):
            value = value.get("type")
        if isinstance(value, list):
            value = " OR ".join(str(v.get("type") if isinstance(v, dict) else v) for v in value)
        if value:
            return str(value), "node_modules"
    for key, entry in ((lock or {}).get("packages") or {}).items():
        if key.endswith("node_modules/" + name) and isinstance(entry, dict) and entry.get("license"):
            return str(entry["license"]), "package-lock.json"
    return "", ""


def cargo_license(name: str, version: str) -> tuple[str, str]:
    registry = Path.home() / ".cargo" / "registry" / "src"
    if not registry.is_dir():
        return "", ""
    for index in registry.iterdir():
        manifest = index / f"{name}-{version}" / "Cargo.toml"
        text = _read(manifest)
        if text:
            match = re.search(r"^license\s*=\s*\"([^\"]+)\"", text, re.MULTILINE)
            if match:
                return match.group(1), "cargo registry"
    return "", ""
