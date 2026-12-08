"""
Instruction-pack triggers and file references (engine/agents/prompts/instruction_packs.py, review 2026-12-08):

  - a trigger word inside a path, a file name or a URL ("tests/docker_utils.py", "src/react_helpers.js",
    "https://react.dev/learn") does not select a pack;
  - the same word typed as a word still does, also next to such a path, and one slash between words is prose;
  - the triggers that name a file's type or the file itself keep working (".csv", "requirements.txt",
    "pyproject.toml", "CMakeLists.txt", "Next.js"), in the built-in packs and the language guides.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from engine.agents.prompts.instruction_packs import InstructionPack, InstructionPackLibrary, parse_pack

ROOT = Path(__file__).resolve().parents[4]
PACKS = ROOT / "config" / "instruction_packs"


def _pack(name: str, triggers: str) -> InstructionPack:
    return InstructionPack(name, "", "", re.compile(triggers, re.IGNORECASE))


DOCKER, REACT = _pack("docker", "docker"), _pack("react", "react")


@pytest.mark.parametrize("text", [
    "fix the failing test in tests/docker_utils.py",
    "rename the helper in src/react_helpers.js",
    "look at `test_docker.py` and (react_helpers.js)",
    "the stack trace points to src/react_helpers.js:12:3.",
    "open C:\\work\\docker_compose_helpers.py",
    "frontend/src/react_hooks/useData",
    "docker/compose.yml and react/App.jsx",                         # folders
    "see https://react.dev/learn and https://hub.docker.com/_/python",
    "www.reactjs.org",
    "the bug is https://github.com/facebook/react/issues/1 and http://localhost:8080/api/docker?q=1",
])
def test_a_trigger_inside_a_file_reference_selects_nothing(text):
    assert DOCKER.matches(text) == 0 and REACT.matches(text) == 0


@pytest.mark.parametrize("text, docker, react", [
    ("set up docker for tests/docker_utils.py", 1, 0),
    ("the React component in src/react_helpers.js re-renders twice", 0, 1),
    ("Docker or React?", 1, 1),
    ("React/Vue: which one?", 0, 1),                                  # one slash between words: prose
    ("docker-compose up fails", 1, 0),
    ("is React.js still a good choice", 0, 1),                       # the library's name: the whole name part
    ("the build of ./Dockerfile fails", 1, 0),                       # a tool's configuration file
    ("dockerize the app.Then add react", 1, 1),                      # a missing space is not a file name
    ("npm i @testing-library/react", 0, 1),
])
def test_a_trigger_typed_as_a_word_still_selects(text, docker, react):
    assert (DOCKER.matches(text), REACT.matches(text)) == (docker, react)


def test_built_in_packs_ignore_paths_and_keep_their_file_triggers():
    library = InstructionPackLibrary(PACKS, ROOT / "missing-user-packs")

    def names(text: str) -> list[str]:
        return [pack.name for pack in library.match(text, limit=5)]

    assert names("rename the function in src/build_report.py") == []            # documents' "report"
    assert names("fix the slide_utils.py and video_helpers.py imports") == []
    assert names("check the code in src/review_utils.py") == ["code-review"]    # typed, the path adds nothing
    assert library.get("code-review").matches("check the code in src/review_utils.py") == 1
    assert names("load data/sales.csv and plot it") == ["data-analysis"]
    assert names("install requirements.txt, then edit pyproject.toml") == ["python"]
    assert names("edit https://example.com/files/report.docx") == ["documents"]
    assert names("fammi una presentazione.Grazie") == ["presentations"]


def test_language_guides_ignore_paths_and_keep_config_files():
    guide = {name: parse_pack(PACKS / "languages" / f"{name}.md", "built-in") for name in ("javascript", "cfamily")}
    javascript, cfamily = guide["javascript"], guide["cfamily"]
    assert javascript.matches("rename the helper in src/react_helpers.js") == 0
    assert javascript.matches("this react component re-renders twice") == 1
    assert javascript.matches("fix the paths in tsconfig.json") == 1
    assert javascript.matches("frontend/package.json has a bad script") == 1
    assert javascript.matches("a Next.js question") == 1
    assert cfamily.matches("fix CMakeLists.txt") == 1
    assert cfamily.matches("rename src/header_utils.cpp") == 0
