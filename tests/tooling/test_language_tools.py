"""
UNS-19: adding an interface language is cheap (scripts/i18n/language_tools.py). The languages are read from the one
list of interface/js/i18n/index.js; every listed language has its start-up catalog and every page's own one, and no
catalog exists for a language that is not listed; the engine's list (office pages' labels, cue lists) and its
language names follow the same list. On a temporary
catalog folder: --new makes empty catalogs without touching an existing one, --todo lists the missing strings,
--fill puts each translation into its own catalog (start-up or page), refuses one with other {placeholders} and never
changes a translation already there.
"""

from __future__ import annotations

import json

import pytest

from tests.support.script_folders import add_script_folders

add_script_folders("i18n")

import extract_i18n  # noqa: E402
import language_tools  # noqa: E402


def test_the_languages_come_from_the_interface_and_every_one_has_its_catalogs():
    languages = language_tools.interface_languages()
    codes = [language["code"] for language in languages]
    assert codes[0] == "en" and len(codes) == len(set(codes)) and all(language["locale"] for language in languages)
    assert tuple(codes[1:]) == extract_i18n.LANGUAGES == tuple(language_tools.catalog_codes())
    for code in extract_i18n.LANGUAGES:
        for page in ("", *extract_i18n.PAGE_CATALOGS):
            assert extract_i18n.catalog_path(code, page).exists(), (code, page or "start-up")
    on_disk = {path.stem for path in extract_i18n.CATALOG_DIR.glob("*.json")} - {"keys"}
    assert on_disk == set(extract_i18n.LANGUAGES)                      # no catalog without its language
    from engine.core.i18n import LANGUAGE_NAMES, catalog_codes
    assert set(catalog_codes()) == set(extract_i18n.LANGUAGES)          # the engine's list (office pages, cues): same
    assert {"en", *extract_i18n.LANGUAGES} <= set(LANGUAGE_NAMES)        # every one named in the model's prompts


@pytest.fixture()
def catalogs(tmp_path, monkeypatch):
    keys = {"Save": {"interface/js/main.js"}, "Hello {name}": {"interface/js/main.js"},
            "Results": {"interface/js/components/command_palette.js"}}
    monkeypatch.setattr(extract_i18n, "CATALOG_DIR", tmp_path)
    monkeypatch.setattr(extract_i18n, "collect_keys", lambda: {key: set(files) for key, files in keys.items()})
    (tmp_path / "xx.json").write_text(json.dumps({"Save": "Salva"}, ensure_ascii=False) + "\n", encoding="utf-8")
    return tmp_path


def test_new_todo_and_fill_on_a_temporary_catalog_folder(catalogs):
    made = language_tools.new_language("xx")
    assert catalogs / "xx.json" not in made                                 # the existing one is never touched
    assert (catalogs / "pages" / "palette" / "xx.json").read_text(encoding="utf-8") == "{}\n"
    assert language_tools.missing_strings("xx") == {"Hello {name}": "", "Results": ""}
    added, refused = language_tools.fill("xx", {"Hello {name}": "Ciao {nome}", "Results": "Risultati", "Save": "Salvare",
                                                "Unknown": "x"})
    assert (added, refused) == (1, ["Hello {name}"])
    assert json.loads((catalogs / "pages" / "palette" / "xx.json").read_text(encoding="utf-8")) == {"Results": "Risultati"}
    start_up = (catalogs / "xx.json").read_text(encoding="utf-8")
    assert json.loads(start_up) == {"Save": "Salva"} and '": "' in start_up       # kept, in its own spaced shape
    assert language_tools.fill("xx", {"Hello {name}": "Ciao {name}"}) == (1, [])
    assert language_tools.missing_strings("xx") == {}
