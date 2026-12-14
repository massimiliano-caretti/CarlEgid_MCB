"""
No made-up pictures of real events (live 2026-12-14: "mi dai le notizie di oggi e me le impagini dentro un applice?"
got four generated photos of a brawl, an interview and a crash beside the real headlines; the result check had read
"impagini" as "immagini"). Three layers, each tested alone: the artifact turn does not offer generate_image, the
image and video tools refuse in such a turn, the result check drops a demand for pictures the request never made.
Also: a web search never carries a path of this computer (the same turn searched the web for a data folder).
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from engine.agents.specialists.result_verifier import asked_only
from engine.assistant.artifacts import turn_intent as ti
from engine.assistant.factual_requests import NO_FAKE_PICTURE, about_news
from engine.tools.media.generation import GenerateImageTool, GenerateVideoTool, made_up_event
from engine.tools.web.query_privacy import local_path
from engine.tools.web.web import WebSearchTool

THE_REQUEST = "mi dai le notizie di oggi e me le impagini dentro un applice?"


@pytest.mark.parametrize("text", [THE_REQUEST, "Dammi le ultime news", "cosa è successo oggi a Milano?",
                                  "fammi la rassegna stampa", "what happened in Paris last night",
                                  "les nouvelles du jour", "die Nachrichten von heute", "今天的新闻"])
def test_requests_about_real_events_are_recognised(text):
    assert about_news(text)


@pytest.mark.parametrize("text", ["disegnami un gatto astronauta", "fammi una slide sul riciclo con immagini",
                                  "una presentazione sui giornali italiani del Novecento", "scrivi una poesia",
                                  "genera un logo per la mia panetteria"])
def test_other_requests_are_not(text):
    assert not about_news(text)


def test_the_news_applice_turn_never_offers_generate_image():
    intent = ti.for_turn(THE_REQUEST, coding=False)
    assert intent and intent.get("news")
    assert "generate_image" in ti.rivals(intent)


def test_an_applice_without_pictures_asked_never_offers_generate_image():
    for text in ("crea un'AppliCE pagina web per la mia panetteria", "fammi un documento artefatto sul riciclo"):
        intent = ti.for_turn(text, coding=False)
        assert intent is not None, text
        assert "generate_image" in ti.rivals(intent), text


def test_pictures_asked_in_words_keep_generate_image():
    intent = ti.for_turn("fammi un documento artefatto sul riciclo con immagini", coding=False)
    assert intent and ti.generates_pictures(intent)
    assert "generate_image" not in ti.rivals(intent)


def test_news_with_pictures_asked_gets_only_the_sources_photos():
    intent = ti.for_turn("fammi un documento artefatto con le notizie di oggi e le immagini", coding=False)
    assert intent and intent.get("news") and ti.with_pictures(intent)
    assert "generate_image" in ti.rivals(intent)
    offered = {"generate_image": SimpleNamespace(name="generate_image"),
               "download_file": SimpleNamespace(name="download_file")}
    services = SimpleNamespace(tools=SimpleNamespace(get=offered.get))
    assert [tool.name for tool in ti.picture_tools(services, [], intent)] == ["download_file"]


def _context(request: str):
    return SimpleNamespace(delegation=SimpleNamespace(request_text=request), services=None)


@pytest.mark.parametrize("tool", [GenerateImageTool(), GenerateVideoTool()])
def test_the_media_tools_refuse_in_a_news_turn(tool):
    result = asyncio.run(tool.run({"prompt": "football stadium at night, players fighting"}, _context(THE_REQUEST)))
    assert not result.ok
    assert NO_FAKE_PICTURE in str(result.output)


def test_the_media_tools_keep_working_elsewhere():
    assert not made_up_event(_context("disegnami un gatto astronauta"))
    assert not made_up_event(SimpleNamespace(delegation=None))       # Media Studio and other callers: no request


def test_the_result_check_drops_pictures_the_request_never_asked():
    problems = ["L'utente ha richiesto esplicitamente le immagini ('immagini') da includere nel documento",
                "the document misses the sources"]
    assert asked_only(THE_REQUEST, problems) == ["the document misses the sources"]
    assert asked_only("un documento sul riciclo con immagini", problems) == problems


@pytest.mark.parametrize("query, found", [
    ("list files in folder /home/someone/PYTHON CODE/data", "/home/someone/PYTHON"),
    ("contents of ~/notes.txt", "~/notes.txt"),
    ("C:\\Users\\someone\\Documents report", "C:\\Users\\someone\\Documents"),
    ("files in CARLEGID_SYSTEM/media/files", "CARLEGID_SYSTEM/media/files"),
    ("nginx /etc/nginx/nginx.conf syntax", ""),
    ("https://example.com/media/x.png", ""),
    ("python pathlib list directory", ""),
])
def test_local_paths_in_a_search_query(query, found):
    assert local_path(query) == found


def test_web_search_never_sends_a_local_path():
    async def no_status(*_args, **_kwargs):
        raise AssertionError("nothing may be searched")

    context = SimpleNamespace(status=no_status, services=None, conversation_id="c")
    result = asyncio.run(WebSearchTool().run({"query": "list files in /home/someone/data"}, context))
    assert not result.ok
    assert "is ever sent to a search engine" in str(result.output)
