"""Systems engineering models: Capella summaries, SysML v2 requirements and summaries."""

from __future__ import annotations

import re
from pathlib import Path

from engine.domains.engineering.astronautics.formats.common import FormatError

# --------------------------------------------------------------------------- #
# Capella and SysML v2
# --------------------------------------------------------------------------- #

def summarise_capella(path: Path, limit: int = 60) -> dict:
    """Element types (xsi:type) and named elements of a Capella model (.capella) or its diagrams (.aird)."""
    import xml.etree.ElementTree as ET

    types: dict[str, int] = {}
    names: dict[str, list[str]] = {}
    xsi = "{http://www.w3.org/2001/XMLSchema-instance}type"
    for _event, element in ET.iterparse(str(path), events=("end",)):
        kind = element.get(xsi) or element.tag.split("}")[-1]
        kind = kind.split(":")[-1]
        types[kind] = types.get(kind, 0) + 1
        label = element.get("name")
        if label and len(names.setdefault(kind, [])) < 15:
            names[kind].append(label)
        element.clear()
    if not types:
        raise FormatError("empty model")
    top = sorted(types.items(), key=lambda kv: -kv[1])[:limit]
    return {"element_types": dict(top), "named_elements": {k: names[k] for k, _ in top if names.get(k)},
            "note": "summary of the XML; open the model in Eclipse Capella (or py-capellambse in run_python) to "
                    "edit it"}


def _sysml_name(text: str) -> str:
    words = re.findall(r"[A-Za-z0-9]+", text)
    name = words[0].lower() + "".join(w.capitalize() for w in words[1:]) if words else "requirement"
    return name if not name[0].isdigit() else "r" + name


def sysml_requirements(requirements: list[dict], package: str = "MissionRequirements") -> str:
    """SysML v2 textual notation: a package of requirements [{id, name?, text, verification?, parent?}]."""
    if not requirements:
        raise FormatError("no requirements")
    lines = [f"package {_sysml_name(package)[0].upper() + _sysml_name(package)[1:]} {{"]
    for k, req in enumerate(requirements, 1):
        rid = str(req.get("id") or f"REQ-{k:03d}").replace("'", "")
        name = _sysml_name(str(req.get("name") or req.get("text") or rid)[:40])
        text = str(req.get("text") or "").replace("*/", "* /")
        lines.append(f"    requirement <'{rid}'> {name} {{")
        lines.append(f"        doc /* {text} */")
        if req.get("verification"):
            lines.append(f"        // verification: {str(req['verification']).replace(chr(10), ' ')}")
        if req.get("parent"):
            lines.append(f"        // derived from: {req['parent']}")
        lines.append("    }")
    lines.append("}")
    return "\n".join(lines) + "\n"


def summarise_sysml(text: str) -> dict:
    """Definitions and usages of a SysML v2 textual model (packages, parts, requirements, ports...)."""
    found: dict[str, list[str]] = {}
    pattern = re.compile(r"\b(package|part def|part|requirement def|requirement|port def|port|attribute def|"
                         r"attribute|action def|action|item def|interface def|connection def|constraint def|"
                         r"use case def|state def|verification def)\s+(?:<'[^']*'>\s*)?('?[\w.]+'?)")
    for match in pattern.finditer(str(text or "")):
        found.setdefault(match.group(1), [])
        if len(found[match.group(1)]) < 50:
            found[match.group(1)].append(match.group(2))
    if not found:
        raise FormatError("no SysML v2 definitions found")
    return {"elements": found}
