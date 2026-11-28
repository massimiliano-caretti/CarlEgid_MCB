"""
SBOM: minimal CycloneDX 1.5 JSON document of the project dependencies (generate_sbom tool).
"""

from __future__ import annotations

import re
import time
import uuid
from pathlib import Path

from engine.coding.verification.security.dependencies import GO, NPM
from engine.coding.verification.security.licenses import DEFAULT_LICENSE_ALLOW, normalize_license

# --------------------------------------------------------------------------- #
# SBOM (CycloneDX 1.5, minimal)
# --------------------------------------------------------------------------- #

def purl(ecosystem: str, name: str, version: str) -> str:
    version = re.sub(r"^[=^~<>v ]+", "", version or "") if ecosystem != GO else (version or "")
    if ecosystem == NPM and name.startswith("@"):
        name = "%40" + name[1:]
    suffix = f"@{version}" if version and re.match(r"^[\w.+-]+$", version) else ""
    return f"pkg:{ecosystem}/{name}{suffix}"


def build_sbom(root: Path, dependencies: dict[tuple[str, str], str], licenses: dict[tuple[str, str], str] | None = None,
               project_name: str = "") -> dict:
    """CycloneDX 1.5 JSON document (dict) of the given dependencies."""
    licenses = licenses or {}
    components = []
    for (ecosystem, name), version in sorted(dependencies.items()):
        clean = re.sub(r"^[=^~<>v ]+", "", version or "") if ecosystem != GO else version
        component = {"type": "library", "bom-ref": purl(ecosystem, name, version), "name": name,
                     "version": clean or "", "purl": purl(ecosystem, name, version)}
        expression = licenses.get((ecosystem, name), "")
        if expression:
            spdx = normalize_license(expression)
            component["licenses"] = ([{"expression": expression}] if re.search(r"\s(OR|AND)\s", expression)
                                     else [{"license": {"id": spdx}}] if spdx in DEFAULT_LICENSE_ALLOW + ("GPL-2.0", "GPL-3.0", "AGPL-3.0")
                                     else [{"license": {"name": expression[:120]}}])
        components.append(component)
    return {
        "bomFormat": "CycloneDX", "specVersion": "1.5", "serialNumber": f"urn:uuid:{uuid.uuid4()}", "version": 1,
        "metadata": {"timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                     "tools": {"components": [{"type": "application", "name": "CarlEgid security gate"}]},
                     "component": {"type": "application", "name": project_name or Path(root).name,
                                   "bom-ref": project_name or Path(root).name}},
        "components": components,
    }
