"""
A file or a folder looked for by name offers find_files (engine/agents/tool_choice/tool_selector/file_search_words.py).
Before, outside coding mode no word of a request offered it, and a model that had to find a folder listed the whole
home folder, then gave up.
"""

from __future__ import annotations

import random

import pytest

from engine.agents.tool_choice.tool_selector import keyword_tool_names

# Looking for a file or a folder by name (the 9 languages of keywords.py)
A_FILE_SEARCH = [
    "cerca un file", "trova una cartella", "cerca il file project.godot", "trova i file .gd",
    "dov'è il plugin TERRENO", "dove si trova il progetto godot", "locate file",
    "find a file on the computer", "search for a folder on disk", "where is the plugin",
    "cherche un dossier", "busca un archivo", "procura um arquivo", "suche einen ordner",
    "найди папку", "搜索文件", "ファイルを検索",
]
# Reading, writing or opening a named file is not a search; nor is the owner's own location, nor text inside a file
NOT_A_FILE_SEARCH = [
    "leggi il file config.yaml", "scrivi un file nuovo", "apri il file", "cancella la cartella vecchia",
    "dove siamo?", "dove mi trovo", "che tempo fa vicino a me",
    "cerca su internet come si usa godot", "trova la soluzione al problema", "cerca nel testo la parola errore",
]
PREFIXES = ["", "Ciao! ", "Please, ", "Senti, ", "Ok. "]
SUFFIXES = ["", " grazie", " thanks", " per favore", "?"]


@pytest.mark.parametrize("request_text", A_FILE_SEARCH)
def test_looking_for_a_file_or_a_folder_offers_find_files(request_text):
    assert "find_files" in keyword_tool_names(request_text.lower())


@pytest.mark.parametrize("request_text", NOT_A_FILE_SEARCH)
def test_reading_writing_or_locating_is_not_a_file_search(request_text):
    assert "find_files" not in keyword_tool_names(request_text.lower())


def test_find_files_never_for_ordinary_requests_a_seeded_sample():
    rng = random.Random(20261228)
    samples = NOT_A_FILE_SEARCH + [rng.choice(PREFIXES) + rng.choice(NOT_A_FILE_SEARCH) + rng.choice(SUFFIXES)
                                  for _ in range(300)]
    assert [text for text in samples if "find_files" in keyword_tool_names(text.lower())] == []
