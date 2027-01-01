"""A request about a game engine gets the tools of a project (shell, file search, code edit), not the AI video generator
(engine/agents/tool_choice/tool_selector/game_engine_words.py). """

from engine.agents.tool_choice.tool_selector import displacement
from tests.unit.agents.tool_choice.test_displacement import _names

PROJECT_TOOLS = {"run_shell", "find_files", "search_code", "edit_file"}
WITH_A_PLUGIN = "prepara l'animazione di un ciclista in salita, usa Godot con il plugin che ho installato"
ENGINE_REQUESTS = (
    WITH_A_PLUGIN, "crea un gioco con unity", "un'animazione nel progetto unity", "make a video of a car in Unreal Engine",
    "apri player.tscn e cambia la velocità", "une animation avec Godot", "un juego en godot", "ein Spiel mit Unity",
    "quale motore di gioco ho installato?",
)
OTHER_REQUESTS = (
    "fammi un'animazione di un cavallo", "a video about unity among nations", "un discorso sull'unità d'Italia",
    "an unreal sunset video", "il motore della macchina fa rumore", "crea un video di un gioco di carte",
)


def test_a_game_engine_request_has_the_tools_of_a_project():
    for text in ENGINE_REQUESTS:
        names = set(_names(text))
        assert PROJECT_TOOLS <= names, text
        assert not {"generate_video", "generate_image"} & names, text
        assert "game engine" in displacement.note(text, names), text


def test_other_requests_are_unchanged():
    for text in OTHER_REQUESTS:
        names = _names(text)
        assert "search_code" not in names and "game engine" not in displacement.note(text, names), text
    assert "generate_video" in _names(OTHER_REQUESTS[0])


def test_what_the_request_names_stays():
    assert "generate_video" in _names("un video generato con l'intelligenza artificiale da usare in godot")
    assert "generate_image" in _names("disegna uno sprite per il mio gioco in godot")
    assert "create_3d_scene" in _names("un'animazione 3d con blender da importare in godot")
    assert "create_3d_scene" not in _names("un'animazione 3d in godot")


def test_without_the_shell_nothing_is_displaced():
    names = _names(WITH_A_PLUGIN, missing=("run_shell",))
    assert "generate_video" in names and displacement.note(WITH_A_PLUGIN, names) == ""
