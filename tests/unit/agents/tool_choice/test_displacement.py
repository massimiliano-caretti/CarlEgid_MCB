"""A tool that takes a job displaces its rivals (engine/agents/tool_choice/tool_selector/displacement.py): a 3D video
request offers create_3d_scene (Blender) and not generate_video / generate_image, unless the request asks for an
AI-generated video in so many words; without create_3d_scene registered (scene3d off) nothing changes. The live
failure of 2026-12-17 (qwen3.5:4b called generate_video for a "video 3d renderizzato") is the first case."""

import asyncio
from types import SimpleNamespace

from engine.agents.tool_choice.tool_selector import ToolSelector, displacement

OWNER_REQUEST = ("voglio che mi crei un video 3d di 20 secondi renderizzato dove si vede un cavallo ch ecorre in un "
                 "bosco tra gli alberi e arriva ad un lago bellissimo tra le montagne e li si ferma a pascolare")
THREE_D_REQUESTS = (
    OWNER_REQUEST,
    "animazione 3d di un cavallo che galoppa", "rendering 3D di un cavallo in un bosco",
    "fammi con Blender un video di un cavallo",
    "make a 3d video of a horse running through a forest", "a 3D animation of a horse, rendered in Blender",
    "fais une vidéo 3D d'un cheval qui court dans la forêt", "une animation 3d d'un cheval",
    "haz un vídeo 3d de un caballo corriendo en el bosque", "una animación 3D de un caballo",
    "erstelle ein 3D-Video von einem Pferd im Wald", "eine 3D-Animation eines Pferdes mit Blender",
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


def test_an_ai_video_asked_in_so_many_words_keeps_generate_video():
    names = _names("crea un video con l'IA di un cavallo")
    assert "generate_video" in names and "create_3d_scene" not in names
    for text in ("un video 3d generato con l'intelligenza artificiale di un cavallo",
                 "an AI-generated 3D video of a horse", "a 3d text-to-video clip of a horse",
                 "une vidéo 3d générée par l'IA", "ein 3D-Video mit KI von einem Pferd"):
        offered = ["create_3d_scene", "generate_video", "generate_image"]
        assert displacement.displaced(text.lower(), offered) == set(), text
        assert displacement.note(text, offered) == "", text
    for text in ("un video 3d generato con l'intelligenza artificiale di un cavallo", "an AI-generated 3D video"):
        assert {"generate_video", "generate_image", "create_3d_scene"} <= set(_names(text)), text


def test_a_plain_video_request_is_unchanged():
    names = _names("crea un video di un cavallo")
    assert {"generate_video", "generate_image", "show_to_user", "web_search", "run_python"} <= set(names)
    assert "create_3d_scene" not in names and displacement.note("crea un video di un cavallo", names) == ""


def test_a_still_picture_asked_too_keeps_generate_image():
    names = _names("fammi un video 3d di un cavallo e anche un'immagine per la locandina")
    assert "create_3d_scene" in names and "generate_image" in names and "generate_video" not in names


def test_italian_ai_as_to_the_is_not_an_ai_request():
    assert "generate_video" not in _names("un video 3d da mostrare ai bambini")


def test_without_create_3d_scene_registered_nothing_is_displaced():
    names = _names(OWNER_REQUEST, missing=("create_3d_scene",))
    assert "generate_video" in names and "generate_image" in names
    assert displacement.note(OWNER_REQUEST, names) == ""


def test_the_artifact_rule_is_unchanged_and_has_no_note():
    text = "Crea un artefatto foglio di calcolo con la spesa"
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
