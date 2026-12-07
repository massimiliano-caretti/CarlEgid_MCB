"""
The cue lists of the catalogs read without the rest (LANG-1, engine/core/i18n.py _cues / _cue_entries):

  - for every catalog on disk, the same entries, in the same order, as the whole parse keeps;
  - escaped quotes and backslashes, "|" in values only, non-ASCII text, white space around ":";
  - a text that is not a flat object of strings gives None (the whole parse decides then);
  - a one-phrase list (no "|") is looked up in the whole catalog, and translations() keeps no catalog.
"""

from __future__ import annotations

import json

import pytest

from engine.core import i18n


@pytest.mark.parametrize("code", i18n.catalog_codes())
def test_every_catalog_gives_the_entries_of_the_whole_parse(code):
    text = (i18n.CATALOG_DIR / f"{code}.json").read_text(encoding="utf-8")
    whole = {key: value for key, value in json.loads(text).items() if "|" in key}
    found = i18n._cue_entries(text)
    assert found == whole and list(found) == list(whole)


TRICKY = {
    "plain": "text",
    'a "quoted" word|and|"more"': 'un "mot"|et|"plus"',
    "back\\slash\\|end\\\\": "x\\|y",
    "only the value": "a|b|c",
    "Ünïcödé|中文|ελληνικά": "ナ|ß| ",
    "tab\tand\nnew line|x": "|",
    "|": "",
}


@pytest.mark.parametrize("separators", [(", ", ": "), (",", ":"), (",\n  ", " : ")])
def test_the_tricky_strings(separators):
    text = json.dumps(TRICKY, ensure_ascii=False, separators=separators)
    assert i18n._cue_entries(text) == {key: value for key, value in TRICKY.items() if "|" in key}
    ascii_text = json.dumps(TRICKY, ensure_ascii=True, separators=separators)
    assert i18n._cue_entries(ascii_text) == {key: value for key, value in TRICKY.items() if "|" in key}


def test_a_value_that_is_no_string_gives_none():
    assert i18n._cue_entries(json.dumps({"a|b": ["x"]})) is None
    assert i18n._cue_entries(json.dumps({"a|b": 3})) is None
    assert i18n._cue_entries("{}") == {} and i18n._cue_entries('{"a": "b"}') == {}


def test_one_phrase_lists_and_translations():
    i18n._catalog.cache_clear()
    assert i18n.cue_list("it", "Delete") == i18n._read("it")["Delete"]          # no "|": the whole catalog
    i18n._catalog.cache_clear()
    found = i18n.translations("Delete")
    assert len(found) == len(i18n.catalog_codes()) and i18n._catalog.cache_info().currsize == 0
