"""A tool that takes a job displaces its rivals (engine/agents/tool_choice/tool_selector/displacement.py): a 3D video
request offers create_3d_scene (Blender) and not generate_video / generate_image, unless the request asks for an
AI-generated video in so many words; without create_3d_scene registered (scene3d off) nothing changes. The first
case is a long request in everyday words, which a small model takes for a generated video."""

import asyncio
from types import SimpleNamespace

from engine.agents.tool_choice.tool_selector import ToolSelector, displacement

LONG_REQUEST = ("mi serve un filmato 3d di 20 secondi con un cane che cammna sulla collina in mezzo ai cespugli poi "
                "arriva a un fiume vicino a un bosco e alla fine si ferma e beve")
THREE_D_REQUESTS = (
    LONG_REQUEST,
    "animazione 3d di una mela che gira", "rendering 3D di una mela su uno scaffale",
    "fammi con Blender un video di una mela",
    "make a 3d video of a dog walking over a hill", "a 3D animation of an apple, rendered in Blender",
    "fais une vidéo 3D d'un chien qui marche sur la colline", "une animation 3d d'une pomme",
    "haz un vídeo 3d de un perro caminando por la colina", "una animación 3D de una manzana",
    "erstelle ein 3D-Video von einem Hund auf dem Hügel", "eine 3D-Animation eines Apfels mit Blender",
)


class _Registry:
    def __init__(self, missing=()):
        self.missing = set(missing)

    def all(self):
        return []

    def select(self, names, computer_access=True):
        return [SimpleNamespace(name=name) for name in names if name not in self.missing]

    def get(self, name):
        return None if name in self.missing else SimpleNamespace(name=name)


def _names(text, coding=False, missing=()):
    selector = ToolSelector(_Registry(missing), None, "embed")
    return [tool.name for tool in asyncio.run(selector.select(text, True, coding=coding))]


def test_a_3d_video_request_offers_blender_and_not_the_video_generators():
    for text in THREE_D_REQUESTS:
        names = _names(text)
        assert "create_3d_scene" in names, text
        assert "generate_video" not in names and "generate_image" not in names, text
        assert "run_python" in names, text                       # other needs of the turn
        assert "create_3d_scene (Blender)" in displacement.note(text, names), text


def test_blender_named_far_from_the_scene_still_offers_the_scene_tool():
    assert "create_3d_scene" in _names("mi serve una ruota animata che gira in un'officina, e per farla usa blender")
    for text in ("apri blender", "che versione di blender ho?", "il plugin di blender non funziona"):
        assert "create_3d_scene" not in _names(text), text


def test_an_ai_video_asked_in_so_many_words_keeps_generate_video():
    names = _names("crea un video con l'IA di una mela")
    assert "generate_video" in names and "create_3d_scene" not in names
    for text in ("un video 3d generato con l'intelligenza artificiale di una mela",
                 "an AI-generated 3D video of an apple", "a 3d text-to-video clip of an apple",
                 "une vidéo 3d générée par l'IA", "ein 3D-Video mit KI von einem Apfel"):
        offered = ["create_3d_scene", "generate_video", "generate_image"]
        assert displacement.displaced(text.lower(), offered) == set(), text
        assert displacement.note(text, offered) == "", text
    for text in ("un video 3d generato con l'intelligenza artificiale di una mela", "an AI-generated 3D video"):
        assert {"generate_video", "generate_image", "create_3d_scene"} <= set(_names(text)), text


def test_a_plain_video_request_is_unchanged():
    names = _names("crea un video di una mela")
    assert {"generate_video", "generate_image", "show_to_user", "web_search", "run_python"} <= set(names)
    assert "create_3d_scene" not in names and displacement.note("crea un video di una mela", names) == ""


def test_a_still_picture_asked_too_keeps_generate_image():
    names = _names("fammi un video 3d di una mela e anche un'immagine per la locandina")
    assert "create_3d_scene" in names and "generate_image" in names and "generate_video" not in names


def test_italian_ai_as_to_the_is_not_an_ai_request():
    assert "generate_video" not in _names("un video 3d da mostrare ai visitatori")


def test_without_create_3d_scene_registered_nothing_is_displaced():
    names = _names(LONG_REQUEST, missing=("create_3d_scene",))
    assert "generate_video" in names and "generate_image" in names
    assert displacement.note(LONG_REQUEST, names) == ""


def test_the_artifact_rule_is_unchanged_and_has_no_note():
    text = "Crea un artefatto foglio di calcolo con i prestiti"
    names = _names(text)
    assert "artifact_publish" in names and "create_spreadsheet" not in names and "create_document" not in names
    assert displacement.note(text, names) == ""
    assert "write_file" in _names("write the artifact loader in engine/x.py", coding=True)


def test_every_rule_names_its_rivals_and_its_patterns_compile():
    from engine.agents.tool_choice.tool_selector.keywords import compiled
    for rule in displacement.DISPLACEMENTS:
        assert rule.rivals and compiled(rule.intent)
        for keep in rule.rivals.values():
            assert keep == "" or compiled(keep)
