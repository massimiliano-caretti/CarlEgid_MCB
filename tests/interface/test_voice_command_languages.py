"""
The voice commands in every language whose interface tells the user what to say (LANG-1;
interface/js/components/voice_commands.js):

  - each phrase a hint of the catalogs puts in quotes ("speak slower", "normal speed", "longer answers", "stop") is
    recognised as its command, in Dutch, Korean, the seven new languages and Portuguese, Russian, Chinese and Japanese
    (their hints now quote their own phrases, and the common natural phrasings of the four parse too);
  - each word the /speech hints list ("Reading of this chat: slower, faster, shorter, longer or reset", its argument
    "slower | faster | ...") is recognised by speechCommandFrom, and "Say or type ..." lists the same words;
  - stop / continue / show me the diff in the same languages, and real requests in them are never commands;
  - Korean is compared composed again (NFC) after the accents are removed, and so is Japanese ストップ;
  - Chinese and Japanese, written without spaces, match the whole string with its polite words, and a word that is also
    a real follow-up request (подробнее, 详细一点, もっと詳しく, mais detalhes) is no command.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from tests.interface.test_slash_menu import needs_node, run_node

ROOT = Path(__file__).resolve().parents[2]
LANGS = ("nl", "ko", "pl", "sv", "el", "ro", "cs", "hu", "uk", "pt", "ru", "zh", "ja")
QUOTES = re.compile(r'["“„«「]([^"“”„«»「」]+)["”“»」]')
OR = re.compile(r"\s*[,、，]\s*|\s+(?:or|of|또는|lub|eller|ή|sau|nebo|vagy|або|чи|ou|или|或)\s+")
SETTINGS = 'Voice commands: "speak slower", "faster", "shorter", "normal speed" change the reading of the chat'
SPEED = 'Reading speed of this chat: {speed}x (say "normal speed" to reset)'
SHORTER = 'Shorter spoken answers in this chat (say "longer answers" to undo)'
BUSY = 'Still working: say "stop" to stop'
LIST = "Reading of this chat: slower, faster, shorter, longer or reset"
SAY = "Say or type slower, faster, shorter, longer or reset"
ARGUMENT = "slower | faster | shorter | longer | reset"
ORDER = ["slower", "faster", "shorter", "longer", "reset"]

SCRIPT = """
const { parseSpeechCommand, parseTurnCommand, speechCommandFrom, normalizeCommandText } =
  await import("__JS__/components/voice_commands.js");
const cases = __CASES__;
console.log(JSON.stringify({
  speech: cases.speech.map((text) => parseSpeechCommand(text)), ids: cases.ids.map((text) => speechCommandFrom(text)),
  turn: cases.turn.map((text) => parseTurnCommand(text)),
  plain: cases.plain.map((text) => [parseSpeechCommand(text), parseTurnCommand(text)]),
  nfc: normalizeCommandText("천천히 말해 줘") === "천천히 말해 줘" }));
"""

TURN = {
    "nl": ["stop", "ga door", "laat me de wijzigingen zien"], "ko": ["멈춰", "계속해", "변경 사항 보여 줘"],
    "pl": ["zatrzymaj się", "kontynuuj", "pokaż mi zmiany"], "sv": ["stoppa", "fortsätt", "visa mig ändringarna"],
    "el": ["σταμάτα", "συνέχισε", "δείξε μου τις αλλαγές"], "ro": ["oprește-te", "continuă", "arată-mi modificările"],
    "cs": ["přestaň", "pokračuj", "ukaž mi změny"], "hu": ["állj meg", "folytasd", "mutasd meg a változásokat"],
    "uk": ["зупинись", "продовжуй", "покажи зміни"], "pt": ["pare", "continue", "mostre-me as alterações"],
    "ru": ["остановись", "продолжай", "покажи изменения"], "zh": ["停下", "继续", "显示修改"],
    "ja": ["止めて", "続けて", "変更を見せて"],
}
PLAIN = ["kun je de trein van negen uur langzamer laten rijden", "왜 빛이 소리보다 빠르게 움직여?",
         "dlaczego światło jest szybsze niż dźwięk", "varför är ljuset snabbare än ljudet",
         "γιατί το φως είναι πιο γρήγορο από τον ήχο", "de ce lumina e mai repede decât sunetul",
         "proč je světlo rychlejší než zvuk", "miért gyorsabb a fény a hangnál",
         "чому світло швидше за звук", "zatrzymaj serwer na porcie 8080 i uruchom go ponownie",
         "por que a luz é mais rápida que o som?", "почему свет быстрее звука?", "为什么光比声音快？",
         "なぜ光は音より速いのですか", "a internet está mais devagar hoje", "мой компьютер работает медленнее обычного",
         "说慢一点的人更容易被理解吗", "ゆっくり話してくれる先生が好きです"]


def _catalog(code: str) -> dict:
    found = {}
    for path in [ROOT / "interface" / "i18n" / f"{code}.json", *(ROOT / "interface" / "i18n" / "pages").glob(f"*/{code}.json")]:
        found.update(json.loads(path.read_text(encoding="utf-8")))
    return found


def _items(text: str) -> list[str]:
    return [item.strip(" .«»„“”\"") for item in OR.split(re.split(r"[:：]", text)[-1].strip()) if item.strip()]


@needs_node
def test_every_hint_shows_phrases_that_work():
    speech, speech_expected, ids, ids_expected, turn, turn_expected = [], [], [], [], [], []
    for code in LANGS:
        catalog = _catalog(code)
        quoted = QUOTES.findall(catalog[SETTINGS])
        assert len(quoted) == 4, (code, catalog[SETTINGS])
        speech += [*quoted, *QUOTES.findall(catalog[SPEED]), *QUOTES.findall(catalog[SHORTER])]
        speech_expected += ["slower", "faster", "shorter", "reset", "reset", "longer"]
        turn += QUOTES.findall(catalog[BUSY]) + TURN[code]
        turn_expected += ["stop", "stop", "continue", "diff"]
        listed, argument = _items(catalog[LIST]), [item.strip() for item in catalog[ARGUMENT].split("|")]
        assert len(listed) == 5 == len(argument), (code, listed, argument)
        say = re.sub(r"[«»„“”\"]", "", catalog[SAY]).lower()
        assert all(item.lower() in say for item in listed), (code, catalog[SAY])
        ids += listed + argument
        ids_expected += ORDER + ORDER
    cases = {"speech": speech, "ids": ids, "turn": turn, "plain": PLAIN}
    out = run_node(SCRIPT.replace("__CASES__", json.dumps(cases, ensure_ascii=False)))
    assert list(zip(speech, out["speech"])) == list(zip(speech, speech_expected))
    assert list(zip(ids, out["ids"])) == list(zip(ids, ids_expected))
    assert list(zip(turn, out["turn"])) == list(zip(turn, turn_expected))
    assert out["plain"] == [[None, None]] * len(PLAIN)
    assert out["nfc"]


@needs_node
def test_the_marks_of_japanese_and_korean_are_composed_again():
    out = run_node("""
const { parseTurnCommand, parseSpeechCommand } = await import("__JS__/components/voice_commands.js");
console.log(JSON.stringify([parseTurnCommand("ストップ"), parseTurnCommand("止めて"), parseSpeechCommand("더 천천히 말해 줘"),
  parseSpeechCommand("좀 빠르게"), parseSpeechCommand("보통 속도로 말해 줘"), parseTurnCommand("그만")]));
""")
    assert out == ["stop", "stop", "slower", "faster", "reset", "stop"]


# The common natural phrasings of the four languages whose hints quoted English phrases until now
PHRASINGS = {
    "slower": ["Você pode falar um pouco mais devagar, por favor?", "mais devagar", "говори помедленнее, пожалуйста",
               "Можешь говорить чуть-чуть медленнее?", "说慢一点", "请说慢一点吧", "慢点", "もっとゆっくり",
               "もう少しゆっくり話してください", "CarlEgid、ゆっくり話して"],
    "faster": ["fale mais rápido", "побыстрее", "читай быстрее", "说快一点", "加快语速", "もっと速く", "速く読んで"],
    "shorter": ["respostas mais curtas", "seja mais breve", "покороче", "отвечай короче", "回答简短一点", "简短一点",
                "もっと短く", "簡潔に答えてください"],
    "longer": ["respostas mais longas", "более длинные ответы", "отвечай подробнее", "回答详细一点", "回答长一点",
               "もっと長く答えて"],
    "reset": ["velocidade normal", "redefinir a velocidade", "обычная скорость", "сбросить скорость", "正常速度",
              "恢复正常语速", "普通の速度で話して", "速度をリセットして"],
}
FOLLOW_UPS = ["mais detalhes", "подробнее", "расскажи подробнее про этот алгоритм", "详细一点", "说详细一点", "もっと詳しく",
              "早く", "como deixar o meu código mais rápido", "сделай этот код быстрее", "把这段代码改得更快一点",
              "このコードをもっと速くして", "短くして", "恢复", "restaurar"]


@needs_node
def test_portuguese_russian_chinese_and_japanese_phrasings():
    texts = [text for texts in PHRASINGS.values() for text in texts]
    expected = [command for command, texts in PHRASINGS.items() for _ in texts]
    out = run_node("""
const { parseSpeechCommand } = await import("__JS__/components/voice_commands.js");
const cases = __CASES__;
console.log(JSON.stringify([cases.texts.map(parseSpeechCommand), cases.follow.map(parseSpeechCommand)]));
""".replace("__CASES__", json.dumps({"texts": texts, "follow": FOLLOW_UPS}, ensure_ascii=False)))
    assert list(zip(texts, out[0])) == list(zip(texts, expected))
    assert list(zip(FOLLOW_UPS, out[1])) == [(text, None) for text in FOLLOW_UPS]
