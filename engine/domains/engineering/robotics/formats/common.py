"""Limits and the untrusted-XML / number helpers shared by the robotics readers."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path


from engine.domains.engineering.robotics import RoboticsError


MAX_READ = 512 * 1024 * 1024
MAX_LISTED = 200
MAX_CHAINS = 1000


def _parse_xml(data: bytes | str, name: str = "the file") -> ET.Element:
    """Untrusted XML: entity declarations refused (engine/knowledge/format_safety), malformed XML reported."""
    from engine.formats.common.safety import UnsafeDocument, safe_xml

    try:
        return safe_xml(data)
    except UnsafeDocument as exc:
        raise RoboticsError(f"{name}: {exc}") from None
    except ET.ParseError as exc:
        raise RoboticsError(f"{name}: not well-formed XML ({exc})") from None


def _xml(path: Path) -> ET.Element:
    return _parse_xml(path.read_bytes(), path.name)


def _floats(text: str | None, count: int, default: float = 0.0) -> list[float]:
    values = [float(v) for v in (text or "").split()]
    return (values + [default] * count)[:count]
