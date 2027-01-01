"""
Neutral wording: what a user reads (the catalogs of the web interface and of the VS Code extension, the page's source,
the shipped settings and their comments, README, CHANGELOG, docs/OFF_FEATURES.md, the API documentation) uses none of
the retired or internal words of WORDS. ALLOWED lists the legitimate uses, each named; an entry that no longer
matches anything fails too, so the list only shrinks.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
WEB = ROOT / "interface" / "i18n"
VSCODE = ROOT / "integrations" / "vscode-carlegid"

TECHNICAL = r"\blegacy_persons?\b|\bskip_persons_\w+|\bpersons_rule\b|\bchat_spaces\b|CarlEgid\.SYSTEM"
WORDS = re.compile(r"\bpersonas?\b|\bpersonalit(?:y|ies)\b|\bpersons\b|" + TECHNICAL, re.IGNORECASE)   # English: the sources of the texts and the documents
# "a person / people" (a human user, a face in a photo) is ordinary in every language; these are the other words
TRANSLATED = {
    "cs": r"\bpersona\b|\bpersony\b", "de": r"\bpersonas?\b|persönlichkeit", "el": r"περσόν",
    "es": r"\bpersonalidad(?:es)?\b", "fr": r"\bpersonnages?\b|\bpersonnalités?\b",
    "hu": r"\bperson[aá]k?\b|személyiség", "it": r"\bpersonalità\b",
    "ja": "ペルソナ|人格", "ko": "페르소나|인격", "nl": r"\bpersona\b|persoonlijkheid",
    "pl": r"\bpersona\b|\bpersony\b|osobowoś", "pt": r"\bpersonas?\b|\bpersonalidades?\b",
    "ro": r"\bpersonas?\b|\bpersonalit", "ru": r"\bперсон[аыу]?\b|личност",
    "sv": r"\bpersona[ns]?\b|\bpersonas\b|personlighet", "uk": r"\bперсон[аиу]?\b|особист[оі]ст", "zh": "人格",
}
# file (relative to the project) -> the legitimate uses in it: a part of the text around the word
ALLOWED: dict[str, tuple[str, ...]] = {}


def _language(path: Path) -> str:
    name = path.stem.removeprefix("package.nls").strip(".")
    return name.split("-")[0].lower() or "en"


def _catalogs() -> list[Path]:
    web = [path for path in WEB.glob("*.json") if path.name != "keys.json"]
    pages = [path for path in WEB.glob("pages/*/*.json")]
    return sorted([*web, *pages, *(VSCODE / "l10n").glob("*.json"), *VSCODE.glob("package.nls*.json")])


def _found(name: str, texts: list[str], pattern: re.Pattern) -> list[str]:
    return [f"{name}: {match.group(0)!r} in {text[:160]!r}" for text in texts for match in pattern.finditer(text)
            if not any(part in text for part in ALLOWED.get(name, ()))]


def test_no_catalog_says_it_in_any_language():
    paths = _catalogs()
    assert len(paths) > 300 and {"it", "zh", "uk"} <= {_language(path) for path in paths}
    found = []
    for path in paths:
        name, language = path.relative_to(ROOT).as_posix(), _language(path)
        catalog = json.loads(path.read_text(encoding="utf-8"))
        words = WORDS if language == "en" else re.compile(f"{TECHNICAL}|{TRANSLATED[language]}", re.IGNORECASE)
        found += _found(name, list(catalog), WORDS) + _found(name, list(catalog.values()), words)
    assert not found, "\n".join(found)


def test_the_list_of_keys_says_it_nowhere():
    keys = json.loads((WEB / "keys.json").read_text(encoding="utf-8"))
    assert [key for key in keys if WORDS.search(key)] == []


@pytest.mark.parametrize("name", ["README.md", "CHANGELOG.md", "docs/OFF_FEATURES.md", "docs/QA.md", "docs/REPLAY.md",
                                  "config/settings.yaml", "config/settings.local.example.yaml"])
def test_no_document_or_shipped_setting_says_it(name):
    assert _found(name, (ROOT / name).read_text(encoding="utf-8").splitlines(), WORDS) == []


def test_the_page_s_source_says_it_nowhere():
    comments = re.findall(r"<!--.*?-->", (ROOT / "interface" / "index.html").read_text(encoding="utf-8"), re.DOTALL)
    assert not [text for text in comments if WORDS.search(text)]


def test_every_allowed_use_still_exists():
    for name, parts in ALLOWED.items():
        text = (ROOT / name).read_text(encoding="utf-8")
        assert not [part for part in parts if part not in text], name


def test_the_words_catch_what_they_must_and_nothing_ordinary():
    for text in ("Persona not found", "your chats, tools and persons", "storage.legacy_persons",
                 "Built-in personas"):
        assert WORDS.search(text), text
    for text in ("a person who may be recognisable", "People on the network", "Synthetic data", "personal",
                 "in the third person", "Session container", "the Blender add-on"):
        assert not WORDS.search(text), text
