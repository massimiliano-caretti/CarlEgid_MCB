"""The words of a request about a game engine (Godot, Unity, Unreal...). Multilingual user-input data, matched on the
lower-cased request; keywords.py puts KEYWORD_TOOLS in OPTIONAL_KEYWORD_TOOLS, displacement.py applies DISPLACES.

Such a job is made of files and programs: find the engine and the project, write scripts and scenes, run them. Without
them "un'animazione con godot" matched the word "animazione" only: the turn had the AI video generator and neither the
shell nor the file search, and the model could not find the project."""

from __future__ import annotations

from engine.agents.tool_choice.tool_selector.scene3d_words import AI_VIDEO, STILL_PICTURE

# "unity" and "unreal" are also plain words: only as an engine ("unity 3d", "progetto unity", "con unity", "unreal engine")
_UNITY = (r"\bunity ?(?:3d|2d|engine|editor|hub|projects?|scenes?|scripts?|plugins?|packages?|games?)\b|"
          r"\b(?:progett\w*|scen[ae]|gioc\w*|script|plugin|projet|jeu|proyecto|juego|projeto|jogo|projekt|spiel)"
          r"(?: \w+){0,2} (?:unity|unreal)\b|\b(?:con|usando|usa|using|avec|mit) (?:unity|unreal)\b")
GAME_ENGINE = (r"\bgodot\w*|\bgdscript\b|\bgdextension\b|\bgdnative\b|\.tscn\b|\.tres\b|\.gd\b|"
               rf"{_UNITY}|\bunreal (?:engine|editor)\b|\bue[45]\b|\bbevy\b|\bgame ?maker\b|\bdefold\b|\bcocos2d\w*|"
               r"\bmotor[ei] (?:di gioco|grafic[oi] per (?:i )?(?:video)?giochi)\b|\bgame engines?\b|"
               r"\bmoteurs? de jeux?\b|\bmotor(?:es)? de (?:juegos?|videojuegos?|jogos?)\b|\bspiel-?engines?\b")
TOOLS = ("run_shell", "find_files", "search_code", "edit_file")          # read, write and list are in the base set
# game_playtest is registered only while games.godot_bridge is on
GODOT = r"\bgodot\w*|\bgdscript\b|\.tscn\b|\bgame_playtest\b"
KEYWORD_TOOLS = [(GAME_ENGINE, TOOLS), (GODOT, ("game_playtest",))]

# A picture may be asked for the game (a sprite, a texture, an icon)
_GAME_PICTURE = r"\bsprites?\b|\btextur\w*|\bicon[aes]?\b|\bsfond[oi]\b|\bbackgrounds?\b|\btilesets?\b"
NOTE = ("The request is about a game engine: the work is done in its project (find the engine's program and the project "
        "folder, write scripts and scenes there, run them), not with an AI video or picture generator. A plugin the "
        "user says is installed is in the project's addons folder or among the user's files: look there before the web.")
DISPLACES = {"intent": GAME_ENGINE, "takers": ("run_shell",), "note": NOTE,
             "rivals": {"generate_video": AI_VIDEO, "generate_image": f"{AI_VIDEO}|{STILL_PICTURE}|{_GAME_PICTURE}",
                        "create_3d_scene": r"\bblender\b|\brender\w*|\bcreate_3d_scene\b"}}
