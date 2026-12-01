"""
LANG-1: the code of the seven languages still without catalogs (pl, sv, el, ro, cs, hu, uk), ready before them:
  - every language the engine names has a babel name for its PDFs and a web-search region;
  - a PDF in one of them without babel's classic .ldf file loads the babel locale (none of the seven ships one here);
  - the language guesses: Greek by its script (never a lone formula letter), Ukrainian by its own letters or words
    (Russian unchanged), the new Latin-script languages by their function words, which collide with no other list;
  - the keyboard: a Ukrainian layout says uk and a Greek one el only once the language is listed in index.js
    (until then the Ukrainian one still says ru and the Greek one nothing, as before).
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from engine.agents.intent import stray_message, stray_words
from engine.core.i18n import LANGUAGE_NAMES
from engine.domains.everyday.presence import register
from engine.tools.files import tex_language
from engine.tools.web import web

ROOT = Path(__file__).resolve().parents[2]
NEW = ("pl", "sv", "el", "ro", "cs", "hu", "uk")
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node not available")


def test_every_named_language_has_a_babel_name_and_a_search_region():
    assert set(LANGUAGE_NAMES) <= set(tex_language.BABEL_NAMES)
    assert set(LANGUAGE_NAMES) <= set(web.REGION_BY_LANGUAGE)
    assert web.search_region("uk-UA") == "ua-uk" and web.search_region("el") == "gr-el"
    assert web.search_region("cs") == "cz-cs" and web.search_region("sv") == "se-sv"


@pytest.mark.parametrize("code", NEW)
def test_a_pdf_without_the_classic_file_loads_the_babel_locale(monkeypatch, code):
    monkeypatch.setattr(tex_language, "_found", lambda name: name == f"babel-{code}.ini")
    args = tex_language.pandoc_language_args(code, latex=True)
    name = tex_language.BABEL_NAMES[code]
    assert args[-1] == f"header-includes=\\babelprovide[import={code},main]{{{name}}}"
    assert tex_language.pandoc_language_args(code, latex=False) == ["-M", f"lang={code}"]


GUESSES = {
    "el": ["δεν μπορώ να ανοίξω το αρχείο που μου έστειλες χθες", "Καλημέρα"],
    "uk": ["я не можу відкрити файл, який ти надіслав учора", "дякую, це працює"],
    "ru": ["я не могу открыть файл, который ты прислал вчера", "спасибо, это работает"],
}
LATIN = {
    "nl": "kun jij deze fout met mij bekijken, het werkt nog steeds niet",
    "sv": "vad är det bästa sättet att lösa det här problemet",
    "pl": "jestem teraz w domu, ale jutro też mam czas",
    "cs": "nemůžu otevřít soubor, který jsi mi včera poslal, proč to není hotové",
    "ro": "sunt acasă acum, dar mâine am și eu timp pentru asta",
    "hu": "meg tudod nézni velem ezt a hibát, még mindig nem működik",
}
FORMULAS = ["α = 0.5 and β = 2 in the loss", "ΔT, Δp, σ²", "θ φ ψ ω"]


@pytest.mark.parametrize("guess", [stray_message.language_of, register.language_of])
def test_the_script_guesses(guess):
    for code, texts in GUESSES.items():
        for text in texts:
            assert guess(text) == code, text
    for text in FORMULAS:
        assert guess(text) != "el", text


def test_ukrainian_and_russian_are_never_foreign_to_each_other():
    """A Ukrainian message without і ї є ґ reads as ru: in a Ukrainian chat it is no "foreign" message (as before)."""
    def situation(languages):
        return stray_message.Situation(earlier=True, chat_languages=languages, interface_language="en",
                                       recent_text="we talked about the weather")
    unmarked = "зроби тест для цього модуля"
    assert stray_message.language_of(unmarked) == "ru"
    assert stray_message.foreign_language(unmarked, situation(["uk"] * 4)) is None
    assert stray_message.foreign_language(GUESSES["uk"][0], situation(["ru"] * 4)) is None
    assert stray_message.foreign_language(unmarked, situation(["uk", "ru", "uk", "uk"])) is None
    found = stray_message.foreign_language(GUESSES["el"][0], situation(["uk", "ru", "uk", "uk"]))
    assert found == {"language": LANGUAGE_NAMES["el"], "chat_language": LANGUAGE_NAMES["uk"]}


def test_the_new_latin_languages_by_their_function_words():
    for code, text in LATIN.items():
        assert stray_message.language_of(text) == code, text


def test_the_new_function_words_collide_with_no_other_list():
    for code in ("nl", "sv", "pl", "cs", "ro", "hu"):
        others = set().union(*(words for other, words in stray_words.STOPWORDS.items() if other != code))
        assert not stray_words.STOPWORDS[code] & others, code
        # the everyday words of the other languages (en, de, fr, es, it, pt) they would fire on
        assert not {"to", "na", "ale", "nu", "je", "of", "als", "de", "la", "in", "si", "is", "a", "nie", "som",
                    "kan", "most", "nem", "este", "eu"} & stray_words.STOPWORDS[code], code
    russian = " ".join(GUESSES["ru"]).lower()
    assert not any(re.search(rf"\b{word}\b", russian) for word in stray_words.UKRAINIAN_WORDS)


KEYBOARD = """
import { pathToFileURL } from "node:url";
let current = new Map();
Object.defineProperty(globalThis, "navigator", { configurable: true,
  value: { keyboard: { getLayoutMap: async () => current }, languages: [] } });
const i18n = await import(pathToFileURL(process.argv[1]).href);
const layouts = { ru: { KeyQ: "й", KeyS: "ы", Quote: "э" }, uk: { KeyQ: "й", KeyS: "і", Quote: "є" },
  el: { KeyQ: ";", KeyE: "ε" }, de: { KeyY: "z", KeyZ: "y" }, us: { KeyQ: "q", Semicolon: ";" } };
const out = {};
for (const [name, keys] of Object.entries(layouts)) { current = new Map(Object.entries(keys));
  out[name] = await i18n.detectKeyboardLanguage(); }
console.log(JSON.stringify(out));
"""


def _layouts(index_js: Path) -> dict:
    import json
    done = subprocess.run(["node", "--input-type=module", "-e", KEYBOARD, str(index_js)], capture_output=True,
                          text=True, timeout=60, check=True)
    return json.loads(done.stdout)


@needs_node
def test_the_keyboard_says_uk_and_el_only_once_listed(tmp_path):
    index_js = ROOT / "interface" / "js" / "i18n" / "index.js"
    listed = {line.split('"')[1] for line in index_js.read_text(encoding="utf-8").splitlines()
              if line.strip().startswith('{ code: "')}
    found = _layouts(index_js)
    assert found["ru"] == "ru" and found["de"] == "de" and found["us"] is None
    assert found["uk"] == ("uk" if "uk" in listed else "ru") and found["el"] == ("el" if "el" in listed else None)
    source = index_js.read_text(encoding="utf-8").replace(
        '  { code: "en", name: "English", locale: "en-GB" },',
        '  { code: "en", name: "English", locale: "en-GB" },\n  { code: "uk", name: "uk", locale: "uk-UA" },\n'
        '  { code: "el", name: "el", locale: "el-GR" },')
    copy = tmp_path / "index.mjs"
    copy.write_text(source, encoding="utf-8")
    found = _layouts(copy)
    assert found == {"ru": "ru", "uk": "uk", "el": "el", "de": "de", "us": None}
