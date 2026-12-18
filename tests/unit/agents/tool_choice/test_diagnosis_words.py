"""
diagnose_turn is offered by the request's words (tool_selector/diagnosis_words.py) in the 9 languages, only while it
is registered, and never for an ordinary request: a seeded sample of ordinary prompts (plain "why" questions
included) leaves the tool list as it was.
"""

from __future__ import annotations

import random
from types import SimpleNamespace

import pytest

from engine.agents.tool_choice.tool_selector import ToolSelector, keyword_tool_names
from engine.tools.personal.diagnose import DiagnoseTurnTool

ABOUT_A_FAILURE = [
    "perché è venuto male?", "Perché il video è venuto male?", "come mai non ha funzionato?", "cosa è andato storto",
    "cos'è andato storto con l'immagine?", "cosa è successo al video?", "il cavallo non si vede nel video",
    "il render è venuto malissimo", "non è quello che ti ho chiesto", "perché lo script è fallito?",
    "why did it fail", "Why did the video come out wrong?", "what went wrong?", "why didn't it work?",
    "what's wrong with the picture?", "the render came out black", "that's not what I asked for",
    "pourquoi la vidéo a raté ?", "qu'est-ce qui s'est mal passé ?",
    "¿por qué salió mal el video?", "¿qué salió mal?",
    "por que o vídeo deu errado?", "o que deu errado?",
    "warum ist das Video schiefgegangen?", "was ist schief gelaufen?",
    "почему видео не получилось?", "что пошло не так?",
    "为什么视频失败了？", "哪里出错了", "なぜ動画は失敗したの？", "何が悪かったの？",
]
# Ordinary requests: plain "why" questions, failures of the world (not of a result), everyday work
ORDINARY = [
    "perché il cielo è blu?", "come mai le foglie cadono in autunno?", "why is the sky blue?", "why do startups fail?",
    "why did the Roman empire fall?", "pourquoi le ciel est bleu ?", "¿por qué el cielo es azul?",
    "por que o céu é azul?", "warum ist der Himmel blau?", "почему небо голубое?", "为什么天空是蓝色的？",
    "なぜ空は青いの？", "Fammi un video 3D di un cavallo che corre", "make a picture of a sunset",
    "scrivi una poesia sul mare", "write a python script that renames files", "fix the bug in parser.py",
    "what's the weather tomorrow?", "riassumi questo pdf", "traduci in inglese: buongiorno",
    "spiegami la fotosintesi", "che ore sono a Tokyo?", "crea una presentazione sul clima",
    "manda una mail a Luca", "aggiungi un evento domani alle 10", "explain how a transformer works",
    "perché si dice in bocca al lupo?", "why are cats afraid of cucumbers?", "come si fa il tiramisù?",
    "cosa è successo oggi nel mondo?", "cosa è successo nel mondo?", "what happened in 1969?",
    "list the files in my project", "esegui i test", "run the tests and tell me the result",
    "cerca notizie sull'economia",
    "why is my plant dying?", "perché il mio gatto miagola di notte?", "un video di 20 secondi su Roma",
]
PREFIXES = ["", "Ciao! ", "Please, ", "Senti, ", "Ok. ", "Hey, "]
SUFFIXES = ["", " grazie", " thanks", " :)", " per favore", "?"]


def selector(registered: bool) -> ToolSelector:
    tool = DiagnoseTurnTool()
    return ToolSelector(SimpleNamespace(get=lambda name: tool if registered and name == tool.name else None), None, "e")


@pytest.mark.parametrize("request_text", ABOUT_A_FAILURE)
def test_offered_for_a_question_about_a_failure_only_while_registered(request_text):
    lowered = request_text.lower()
    assert "diagnose_turn" not in keyword_tool_names(lowered)      # an optional keyword tool: only when registered
    assert selector(True).optional_keyword_tools(lowered) == ["diagnose_turn"]
    assert selector(False).optional_keyword_tools(lowered) == []


def test_never_for_ordinary_requests_a_seeded_sample():
    rng = random.Random(20261218)
    on = selector(True)
    samples = ORDINARY + [rng.choice(PREFIXES) + rng.choice(ORDINARY) + rng.choice(SUFFIXES) for _ in range(300)]
    offered = [text for text in samples if "diagnose_turn" in on.optional_keyword_tools(text.lower())]
    assert offered == []
