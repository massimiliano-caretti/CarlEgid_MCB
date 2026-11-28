"""CarlEgid's version (engine/core/version.py, scripts/ci/check_version.py; the owner, 2026-11-06)."""

from __future__ import annotations

import pytest

from engine.core import version


def test_the_format_and_the_next_version():
    assert version.parse("G:001.0001") == (1, 1)
    assert version.following("G:001.0001") == "G:001.0002"
    assert version.following("G:001.9999") == "G:002.0001"
    assert version.newer("G:001.0010", "G:001.0009") and not version.newer("G:001.0001", "G:001.0001")
    for wrong in ("1.0", "G:1.1", "G:001.001", "", "G:001.0001x"):
        with pytest.raises(ValueError):
            version.parse(wrong)


def test_the_project_has_a_valid_version_and_the_baked_copies_match():
    import sys
    from pathlib import Path

    current = version.current()
    assert version.parse(current)
    sys.path.insert(0, str(Path(version.ROOT) / "scripts" / "dev"))
    from bump_version import BAKED

    for path, template in BAKED.items():
        if path.exists():
            assert path.read_text() == template.format(v=current), path



def test_the_vscode_extension_carries_carlegids_number():
    """The owner, 2026-11-08: the extension has CarlEgid's number (semver digits in "version", in full in its name)."""
    import json
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(version.ROOT) / "scripts" / "dev"))
    from bump_version import EXTENSION_MANIFEST, extension_version

    assert extension_version("G:001.0055") == "1.55.0" and extension_version("G:012.0100") == "12.100.0"
    with pytest.raises(ValueError):
        extension_version("0.17.4")
    manifest = json.loads(EXTENSION_MANIFEST.read_text(encoding="utf-8"))
    current = version.current()
    assert manifest["version"] == extension_version(current) and manifest["displayName"] == f"CarlEgid {current}"


def test_every_turn_knows_the_version():
    from engine.core.awareness.time_awareness import temporal_context

    assert f"CarlEgid version: {version.current()}" in \
        temporal_context(None, None)


def test_the_version_route_is_public_and_in_the_config():
    from engine.security.auth.access_policy import PUBLIC_PATHS

    assert "/api/version" in PUBLIC_PATHS
