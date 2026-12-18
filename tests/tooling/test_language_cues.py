"""
LANG-1: the seven languages added with their catalogs (pl, sv, el, ro, cs, hu, uk):
  - every language the engine names has a babel name for its PDFs and a web-search region;
  - a PDF in one of them without babel's classic .ldf file loads the babel locale (none of the seven ships one here);
  - the language guesses: Greek by its script (never a lone formula letter), Ukrainian by its own letters or words
    (Russian unchanged), the new Latin-script languages by their function words, which collide with no other list;
    each new language is told from typical sentences (stray_message and the register); Dutch joins the register's
    guess once its common words are its own (no "de", "en", "is", "je");
  - no one-word cue phrase the new catalogs add to the union of the "|" lists fires on a typical sentence of another
    language, but for the few that mean the same there (ALLOWED);
  - the keyboard: a Ukrainian layout says uk, a Greek one el, and the Czech, Hungarian, Polish 214 and Romanian
    layouts their language, before QWERTZ (Slovak stays German, Swedish says nothing: Finnish is the same layout).
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from engine.agents.intent import stray_message, stray_words
from engine.core import i18n
from engine.core.i18n import LANGUAGE_NAMES
from engine.domains.everyday.presence import cue_words, register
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


# Typical everyday sentences (chat-like, no technical words), with the false friends the new lists had: en dog, mall,
# her, operation, memories, tracking; it mese; fr vers, chemin; es / pt este; de fest; nl het, typ; ro din, ani;
# pl poza; sv skicka, låt; ru до, год
SENTENCES = {
    "en": ["My dog is sleeping on the sofa again.", "We went to the mall yesterday and bought shoes.",
           "I gave her the book she wanted.", "The operation failed, so I tried again later.",
           "Our memories of that summer are still vivid.", "The tracking number arrived this morning.",
           "Can you tell me what time the train leaves?", "I think it will rain tomorrow afternoon."],
    "it": ["Il mese prossimo vado al mare con mia sorella.", "Domani mattina devo passare in banca.",
           "Ho comprato il pane e un po' di frutta.", "Ti va di andare al cinema stasera?",
           "Il treno per Milano parte alle nove.", "Non ho ancora finito di leggere quel libro."],
    "fr": ["Je vais vers la gare à pied.", "Je prends le chemin le plus court pour rentrer.",
           "Nous avons dîné chez mes parents hier soir.", "Tu peux m'appeler demain matin ?",
           "Il fait beau aujourd'hui, on sort se promener.", "J'ai oublié mes clés au bureau."],
    "es": ["Este mes trabajo mucho y estoy cansada.", "Mañana vamos a la playa con los niños.",
           "¿Puedes decirme dónde está la estación?", "Compré pan y leche en la tienda de la esquina.",
           "Mi hermano vive en Sevilla desde hace dos años.", "Hoy hace mucho calor en la ciudad."],
    "de": ["Das Fest war schön, und der Termin steht fest.", "Ich war noch nie in Wien.",
           "Kannst du mir sagen, wann der Zug fährt?", "Wir haben gestern Abend bei Freunden gegessen.",
           "Morgen früh gehe ich zum Bäcker.", "Mein Bruder wohnt seit zwei Jahren in Hamburg."],
    "pt": ["Este é o meu som favorito do verão.", "Amanhã vou ao mercado com a minha mãe.",
           "Você pode me dizer onde fica a estação?", "Comprei pão e leite na padaria.",
           "Nem eu sei por que ele não veio.", "O meu irmão mora em Lisboa há dois anos."],
    "nl": ["Het is koud vandaag en het regent al de hele dag.", "Morgen ga ik met mijn zus naar de markt.",
           "Kun je me zeggen hoe laat de trein vertrekt?", "We hebben gisteren bij vrienden gegeten.",
           "Ik heb mijn sleutels op kantoor laten liggen.", "Het type fiets dat ik wil is uitverkocht."],
    "ru": ["Я жду тебя до вечера.", "Прошлый год был трудным, но интересным.",
           "Завтра утром я пойду в магазин за хлебом.", "Ты можешь сказать, когда уходит поезд?",
           "Мой брат живёт в Москве уже два года.", "Сегодня очень холодно и идёт снег."],
    "pl": ["Wszyscy poza mną już wyszli z biura.", "Jutro rano idę do sklepu po chleb, bo jestem głodny.",
           "Czy możesz mi powiedzieć, o której odjeżdża pociąg?", "Wczoraj wieczorem jedliśmy u przyjaciół.",
           "Mój brat mieszka w Krakowie już od dwóch lat.", "Dzisiaj jest bardzo zimno i pada śnieg."],
    "sv": ["Kan du skicka filen till mig i kväll?", "Imorgon bitti går jag och köper bröd, jag är hungrig.",
           "Vi åt middag hos mina föräldrar i går och det var mycket trevligt.", "Min bror bor i Göteborg sedan två år.",
           "Låt mig tänka på saken till i morgon.", "Det är kallt i dag och det snöar."],
    "el": ["Αύριο το πρωί θα πάω στον φούρνο για ψωμί.", "Μπορείς να μου πεις τι ώρα φεύγει το τρένο;",
           "Χθες το βράδυ φάγαμε στο σπίτι των φίλων μας.", "Ο αδερφός μου μένει στη Θεσσαλονίκη εδώ και δύο χρόνια.",
           "Σήμερα κάνει πολύ κρύο και χιονίζει.", "Ξέχασα τα κλειδιά μου στο γραφείο."],
    "ro": ["Am venit din Cluj azi dimineață.", "Mâine dimineață merg la magazin pentru că vreau pâine.",
           "Poți să-mi spui la ce oră pleacă trenul?", "Aseară am mâncat la niște prieteni.",
           "Fratele meu locuiește la Iași de doi ani.", "Astăzi e foarte frig și ninge."],
    "cs": ["Zítra ráno půjdu do obchodu pro chleba, protože mám hlad.", "Můžeš mi říct, kdy odjíždí vlak?",
           "Včera večer jsme jedli u přátel a bylo to fajn, že jsme se viděli.", "Můj bratr bydlí v Brně už dva roky.",
           "Dnes je velká zima a sněží.", "Zapomněl jsem klíče v kanceláři."],
    "hu": ["Holnap reggel elmegyek a boltba kenyérért.", "Meg tudod mondani, hogy mikor indul a vonat?",
           "Tegnap este a barátainknál vacsoráztunk, és nagyon jó volt.", "A bátyám két éve Debrecenben lakik.",
           "Ma nagyon hideg van és havazik.", "A kulcsaimat az irodában felejtettem, ezt nem hiszem el."],
    "uk": ["Завтра вранці я піду до магазину по хліб.", "Ти можеш сказати, коли відходить потяг?",
           "Учора ввечері ми вечеряли в друзів.", "Мій брат живе у Львові вже два роки.",
           "Сьогодні дуже холодно і йде сніг.", "Я забув ключі в офісі."],
}
# (code, phrase): a new one-word phrase that fires in another language where it means the same thing
ALLOWED = {("pl", "nie"): "de nie (never): a negation there too", ("hu", "nem"): "pt nem (nor): a negation there too",
           ("cs", "ti"): "it ti after a feeling word (felice ti sia utile): the same courtesy idiom"}
# Not cue lists read as a union: the register's common words (each language's own), the Italian gender pairs
# Lists never matched alone: SG-10's prepositions and joiners only match right before an audience word or a platform
# name (engine/agents/intent/written_for/detect.py), so a bare "do" / "la" / "a" cannot fire on another language
NOT_UNION = ("the|and|is|you|what|", "stanco>stanca|", "for|to|at|addressed to|aimed at|meant for|intended for|during",
             "of|from", "on|in|for|via")


def test_each_new_language_is_told_from_its_typical_sentences():
    for code in NEW:
        for text in SENTENCES[code][:4]:
            if code in ("el", "uk"):                                    # the script decides
                assert stray_message.language_of(text) == code == register.language_of(text), text
        found = register.language_of(" ".join(SENTENCES[code]))
        assert found == code, (code, found)
        assert stray_message.language_of(" ".join(SENTENCES[code])) in (code, None), code
    for code in ("en", "it", "fr", "es", "de", "pt"):                    # the older ones unchanged by the new lists
        assert register.language_of(" ".join(SENTENCES[code])) == code, code


# Typical Dutch messages: the register guessed them "" or fr / en before nl joined LATIN with its own words
DUTCH = ["Het is koud vandaag en het regent al de hele dag.", "Morgen ga ik met mijn zus naar de markt.",
         "Kun je me zeggen hoe laat de trein vertrekt?", "Ik heb mijn sleutels op kantoor laten liggen.",
         "Ik weet niet wat ik moet doen.", "Heb jij ook tijd morgen?", "Dank je wel, dat is precies wat ik zocht.",
         LATIN["nl"]]


def test_dutch_in_the_register_guess_by_its_own_common_words():
    common = cue_words.by_language(register.COMMON_WORDS)
    assert "nl" in register.LATIN
    for code in register.LATIN:
        if code != "nl":
            assert not set(common["nl"]) & set(common[code]), code
    assert not {"de", "en", "is", "je", "van", "met", "hallo"} & set(common["nl"])
    for text in DUTCH:
        assert register.language_of(text) == "nl", text
    assert register.language_of(" ".join(SENTENCES["nl"])) == "nl"
    for code, texts in SENTENCES.items():                               # no other language becomes Dutch
        if code != "nl":
            assert register.language_of(" ".join(texts)) == code, code
            assert all(register.language_of(text) != "nl" for text in texts), code
    for code, text in LATIN.items():
        assert register.language_of(text) == code, text
    assert register.language_of("Can you tell me how to do this?") == "en"
    assert register.language_of("Je ne sais pas ce que je veux.") == "fr"


def test_no_new_one_word_cue_fires_on_another_language():
    keys = json.loads((ROOT / "interface" / "i18n" / "keys.json").read_text(encoding="utf-8"))
    lists = [key for key in keys if "|" in key and " | " not in key and not key.startswith(NOT_UNION)]
    fired = []
    for key in lists:
        before = set(cue_words._split(key)).union(*(cue_words._split(i18n.cue_list(code, key))
                                                    for code in i18n.catalog_codes() if code not in NEW))
        for code in NEW:
            for phrase in cue_words._split(i18n.cue_list(code, key)):
                if " " in phrase or phrase in before or (code, phrase) in ALLOWED:
                    continue
                found = re.compile(cue_words.alternative(phrase), re.IGNORECASE)
                fired += [(code, phrase, other, text) for other, texts in SENTENCES.items() if other != code
                          for text in texts if found.search(text)]
    assert not fired, fired[:10]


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
  el: { KeyQ: ";", KeyE: "ε" }, de: { KeyY: "z", KeyZ: "y" }, us: { KeyQ: "q", Semicolon: ";" },
  cs: { KeyY: "z", KeyZ: "y", Digit2: "ě", Digit5: "ř", Semicolon: "ů" },
  hu: { KeyY: "z", KeyZ: "y", BracketLeft: "ő", Backslash: "ű", Semicolon: "é" },
  pl: { KeyY: "z", KeyZ: "y", Semicolon: "ł", Quote: "ą" }, ro: { BracketLeft: "ă", Semicolon: "ș" },
  sk: { KeyY: "z", KeyZ: "y", Digit2: "ľ", Digit5: "ť", Semicolon: "ô" }, sv: { Semicolon: "ö", Quote: "ä" } };
const out = {};
for (const [name, keys] of Object.entries(layouts)) { current = new Map(Object.entries(keys));
  out[name] = await i18n.detectKeyboardLanguage(); }
console.log(JSON.stringify(out));
"""


def _layouts(index_js: Path) -> dict:
    done = subprocess.run(["node", "--input-type=module", "-e", KEYBOARD, str(index_js)], capture_output=True,
                          text=True, timeout=60, check=True)
    return json.loads(done.stdout)


@needs_node
def test_the_keyboard_layouts():
    index_js = ROOT / "interface" / "js" / "i18n" / "index.js"
    listed = {line.split('"')[1] for line in index_js.read_text(encoding="utf-8").splitlines()
              if line.strip().startswith('{ code: "')}
    assert set(NEW) <= listed
    assert _layouts(index_js) == {"ru": "ru", "uk": "uk", "el": "el", "de": "de", "us": None, "cs": "cs", "hu": "hu",
                                  "pl": "pl", "ro": "ro", "sk": "de", "sv": None}
