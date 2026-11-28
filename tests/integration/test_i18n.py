"""
Translation catalogs: every string the interface can show must be translated in all
languages, with the same {placeholders} as the English source.
"""

import json
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
from tests.support.script_folders import add_script_folders  # noqa: E402
add_script_folders("i18n")

import extract_i18n  # noqa: E402


@pytest.fixture(scope="module")
def keys():
    return set(extract_i18n.collect_keys())


def test_there_are_translatable_strings(keys):
    assert len(keys) > 300
    assert "New chat" in keys


@pytest.mark.parametrize("code", extract_i18n.LANGUAGES)
def test_catalog_is_complete(keys, code):
    path = extract_i18n.CATALOG_DIR / f"{code}.json"
    assert path.exists(), f"missing catalog {path.name}"
    catalog = json.loads(path.read_text(encoding="utf-8"))
    missing, _, broken = extract_i18n.catalog_problems(keys, code)
    assert not missing, f"{code}: {len(missing)} strings not translated, e.g. {missing[:3]}"
    assert not broken, f"{code}: placeholders differ from the source in {broken[:3]}"
    assert all(isinstance(value, str) for value in catalog.values())


def test_language_list_matches_the_interface():
    source = (PROJECT_ROOT / "interface" / "js" / "i18n" / "index.js").read_text(encoding="utf-8")
    for code in (*extract_i18n.LANGUAGES, "en"):
        assert f'code: "{code}"' in source
