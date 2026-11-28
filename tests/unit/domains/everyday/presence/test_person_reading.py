"""
Reading the other person, Presence's side (TODO_PERSONALITY R15.5 a-c; engine/domains/everyday/presence/
person_reading.py; the self's side is tested in tests/unit/assistant/personality/test_selfperson_appraisal.py):

  - (a) what the message reports happened: a bad outcome, a loss, a good outcome and the coping, in the nine
    languages; a question and a negated phrase are no report; a corpus of everyday sentences gives nothing;
  - (b) the per-person text baseline: no cue below its minimum, deviations as tone.voice_cues does for the voice
    (shorter and quicker -> hurried, an unusual late hour -> tired, flatter -> only a support of upset), numbers only;
  - (c) the fusion: the words alone unchanged, a noisy-OR of the sources, a support only with a direct cue, upset and
    happy damping each other; the voice's last reading fresh for a while, in memory only;
  - every cue list is translated in the 8 catalogs.
"""

from __future__ import annotations

import json
import math
from datetime import datetime
from pathlib import Path

import pytest

from engine.domains.everyday.presence import person_reading as reading

ROOT = Path(__file__).resolve().parents[5]
CODES = ("it", "fr", "es", "de", "pt", "ru", "zh", "ja")
KEYS = (reading.OUTCOME_BAD, reading.LOSS, reading.OUTCOME_GOOD, reading.COPING_LOW, reading.COPING_HIGH)

# language -> (a bad outcome, a good one, a bad one with low coping, a loss, [everyday sentences: no outcome])
CORPUS = {
    "en": ("My exam went badly.", "I passed my driving test!", "They turned me down again. I don't know what to do.",
           "My grandfather passed away last night.",
           ["The meeting is at noon in the main room.", "I bought bread and milk this morning.",
            "Did your exam go badly?", "The deadline has passed.", "My phone died, I'll charge it."]),
    "it": ("L'esame è andato male.", "Il colloquio è andato benissimo!", "Mi hanno scartato. Non so cosa fare.",
           "Mio nonno è morto stanotte.",
           ["Domani vado al mercato con mia madre.", "Il treno parte alle nove.", "Com'è andato l'esame?",
            "Stasera non c'è niente da fare in TV.", "Non è andata male, dai."]),
    "fr": ("Mon examen s'est mal passé.", "J'ai réussi mon permis !", "J'ai échoué encore. Je ne sais pas quoi faire.",
           "Mon grand-père est décédé hier.",
           ["Le marché ouvre à huit heures.", "J'ai acheté du pain ce matin.", "Ton examen s'est bien passé ?"]),
    "es": ("Mi examen salió mal.", "¡Aprobé el examen!", "Me rechazaron otra vez. No sé qué hacer.",
           "Mi abuelo falleció anoche.",
           ["El mercado abre a las ocho.", "Compré pan esta mañana.", "¿Te salió bien el examen?"]),
    "de": ("Meine Prüfung lief schlecht.", "Ich habe die Prüfung bestanden!",
           "Ich bin durchgefallen. Ich weiß nicht, was ich tun soll.", "Mein Opa ist gestorben.",
           ["Der Markt öffnet um acht Uhr.", "Ich habe heute Brot gekauft.", "Lief deine Prüfung gut?"]),
    "pt": ("O meu exame correu mal.", "Passei no exame!", "Fui reprovado. Não sei o que fazer.",
           "O meu avô faleceu ontem.",
           ["O mercado abre às oito.", "Comprei pão hoje de manhã.", "O teu exame correu bem?"]),
    "ru": ("Экзамен прошёл плохо.", "Я сдал экзамен!", "Меня уволили. Не знаю, что делать.", "Мой дедушка умер.",
           ["Рынок открывается в восемь.", "Я купил хлеб утром.", "Как прошёл экзамен?"]),
    "zh": ("我的考试没考好。", "我考过了！", "我被拒绝了。不知道该怎么办。", "我爷爷去世了。",
           ["市场八点开门。", "我早上买了面包。", "你的考试顺利吗？"]),
    "ja": ("試験に落ちた。", "試験に合格した！", "また断られた。どうしたらいいかわからない。", "祖父が亡くなった。",
           ["市場は八時に開きます。", "今朝パンを買いました。", "試験はうまくいった？"]),
}


@pytest.mark.parametrize("lang", sorted(CORPUS))
def test_what_happened_in_every_language(lang):
    bad, good, stuck, loss, everyday = CORPUS[lang]
    assert reading.outcome_of(bad)["congruence"] == -1, bad
    assert reading.outcome_of(good)["congruence"] == 1, good
    found = reading.outcome_of(stuck)
    assert found["congruence"] == -1 and found["coping"] == "low", stuck
    lost = reading.outcome_of(loss)
    assert lost["congruence"] == -1 and lost["loss"], loss
    for sentence in everyday:
        assert reading.outcome_of(sentence) == {"congruence": 0, "loss": False, "coping": "", "sentences": []}, sentence


def test_a_question_and_a_negation_are_no_report_and_bad_wins_in_a_sentence():
    assert reading.outcome_of("Did it go badly?")["congruence"] == 0
    assert reading.outcome_of("Non è andata male.")["congruence"] == 0
    assert reading.outcome_of("Mi examen no salió mal.")["congruence"] == 0
    assert reading.outcome_of("L'esame non è andato bene.")["congruence"] == -1        # holds "è andato bene"
    assert reading.outcome_of("The talk went well. The exam went badly.")["congruence"] == 0      # mixed
    assert reading.outcome_of("I failed the exam. I'll try again next month.")["coping"] == "high"
    assert reading.outcome_of("I'll try again next month.")["coping"] == ""          # no outcome: no coping read


def test_every_cue_list_is_translated_in_the_8_catalogs():
    for code in CODES:
        catalog = json.loads((ROOT / "interface" / "i18n" / f"{code}.json").read_text(encoding="utf-8"))
        for key in KEYS:
            assert catalog.get(key), (code, key[:40])


# --------------------------------------------------------------------------------------------------------------- #
# (b) the text baseline
# --------------------------------------------------------------------------------------------------------------- #

def _usual(count=10, hour=18):
    texts = ["Ciao! Oggi giornata piena ma bella, ti racconto dopo cena cosa è successo 😊",
             "Ho finito il lavoro presto! Domani andiamo al lago con gli amici, che dici? 😄"]
    return [reading.text_features(texts[index % 2], datetime(2026, 10, 5, hour + index % 2, 0), 40.0 + 20 * (index % 3))
            for index in range(count)]


def test_the_features_are_numbers_and_marks_never_words():
    found = reading.text_features("Va bene... 😊!", datetime(2026, 10, 5, 23, 0), 30.0)
    assert found == {"words": round(math.log1p(2), 3), "emoji": True, "exclaim": True, "ellipsis": True, "hour": 23,
                     "latency": round(math.log1p(30.0), 3)}
    assert reading.text_features("ok", None, 3 * 3600.0)["latency"] is None              # a return, not a reply
    assert "bene" not in json.dumps(found)


def test_no_cue_below_the_baseline_minimum():
    found = reading.text_deviations(reading.text_features("ok"), _usual(reading.MIN_SAMPLES - 1))
    assert found == {"baseline_samples": reading.MIN_SAMPLES - 1, "differences": [], "cues": {}}


def test_shorter_and_quicker_reads_as_hurried_and_the_usual_reads_as_nothing():
    usual = _usual()
    same = reading.text_deviations(usual[0], usual)
    assert same["differences"] == [] and same["cues"] == {}
    found = reading.text_deviations(reading.text_features("ok 😊!", datetime(2026, 10, 5, 18, 0), 2.0), usual)
    assert {"shorter", "quicker"} <= set(found["differences"]) and found["cues"] == {"hurried": reading.HURRIED_FROM_TEXT}


def test_an_unusual_late_hour_reads_as_tired_and_flatter_only_supports_upset():
    usual = _usual()
    late = reading.text_deviations(reading.text_features("ok", datetime(2026, 10, 6, 2, 0), 300.0), usual)
    assert "hour" in late["differences"] and late["cues"]["tired"] == reading.TIRED_FROM_TEXT
    assert "flatter" in late["differences"] and late["cues"]["upset_support"] == reading.SUPPORT
    assert "upset" not in late["cues"]


# --------------------------------------------------------------------------------------------------------------- #
# (c) the fusion and the voice
# --------------------------------------------------------------------------------------------------------------- #

def test_the_words_alone_come_out_unchanged():
    words = {"upset": 0.5, "tired": 1.0}
    fused = reading.fuse({"words": words, "appraisal": {}, "baseline": {}, "voice": {}})
    assert fused["cues"] == words and fused["main"] == "tired" and fused["by"] == {"tired": ["words"], "upset": ["words"]}
    assert reading.fuse({})["cues"] == {} and reading.fuse({})["main"] == ""


def test_sources_agree_support_needs_a_direct_cue_and_upset_and_happy_damp_each_other():
    fused = reading.fuse({"appraisal": {"upset": 0.62}, "baseline": {"upset_support": 0.3}, "voice": {"tired": 0.5}})
    assert fused["cues"]["upset"] == round(1 - 0.38 * 0.7, 2) and fused["main"] == "upset"
    assert fused["by"]["upset"] == ["appraisal", "baseline"] and fused["confidence"] == fused["cues"]["upset"]
    assert reading.fuse({"baseline": {"upset_support": 0.3}})["cues"] == {}               # a support alone: nothing
    mixed = reading.fuse({"words": {"happy": 0.5}, "appraisal": {"upset": 0.62}})["cues"]
    assert mixed["upset"] < 0.62 and mixed["happy"] < 0.5


def test_the_voice_reading_is_fresh_for_a_while_and_keeps_labels_only():
    voice = {"differences": [{"measure": "pitch_mean_hz", "value": 90.0, "reads_as": "lower pitch"},
                             {"measure": "loudness_db", "value": 50.0, "reads_as": "quieter"}], "style": "x"}
    reading.voice_heard("owner-test", voice, at=1000.0)
    assert reading.voice_now("owner-test", 1000.0 + 60) == {"tired": reading.VOICE_CUE}
    assert reading.voice_now("owner-test", 1000.0 + reading.VOICE_FRESH_S + 1) == {}
    assert reading.voice_now("someone-else", 1000.0) == {}
    reading.voice_heard("owner-test", {"differences": [{"reads_as": "faster speech"}]}, at=2000.0)
    assert reading.voice_now("owner-test", 2000.0) == {"hurried": reading.VOICE_CUE}
    assert "90.0" not in json.dumps(reading._voice)


def test_the_voice_tone_tool_hands_its_reading_over_only_with_the_setting_on(services, tmp_path, monkeypatch):
    import asyncio

    from engine.domains.everyday.presence import tone
    from engine.domains.everyday.presence.diary import user_key
    from engine.domains.everyday.presence.tools import PresenceVoiceToneTool
    from engine.domains.framework import dependencies
    from tests.unit.domains.everyday.presence.test_presence_agent import _context

    clip = tmp_path / "voice.wav"
    clip.write_bytes(b"RIFF")
    context, _events = _context(services)
    services.settings.presence.tone_from_voice = True
    monkeypatch.setattr(dependencies, "require", lambda *args, **kwargs: "")
    monkeypatch.setattr(tone, "voice_measures", lambda path, scratch: {"duration_s": 2.0})
    monkeypatch.setattr(tone, "voice_cues", lambda *args, **kwargs: {"differences": [
        {"reads_as": "lower pitch"}, {"reads_as": "slower speech"}], "style": ""})
    monkeypatch.setattr(reading, "_voice", {})
    assert asyncio.run(PresenceVoiceToneTool().run({"path": str(clip)}, context)).ok
    assert reading._voice == {}                                        # personality.person_appraisal off
    services.settings.personality.person_appraisal = True
    assert asyncio.run(PresenceVoiceToneTool().run({"path": str(clip)}, context)).ok
    assert reading.voice_now(user_key(context.user_id)) == {"tired": reading.VOICE_CUE}
