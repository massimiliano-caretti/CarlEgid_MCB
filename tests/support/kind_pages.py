"""Shared by the kinds' tests: a rendered page read whole, as a browser gets it (its kind code is files of the version,
kinds/kind_code.py), and the labels' translations its script carries."""

from __future__ import annotations

import json

from engine.assistant.artifacts.kinds import kind_code


def whole(files: dict[str, bytes]) -> str:
    """index.html with the version's kind code written inline (scripts and style sheets)."""
    return kind_code.inline_files(files["index.html"].decode("utf-8"), files)


def texts(page: str) -> dict:
    """{language: {English: translation}} of the page's #carlegid-texts, as a static island or as the shared script
    writes it."""
    if 's.id = "carlegid-texts"; s.textContent = ' in page:
        return json.loads(json.loads(page.split('s.id = "carlegid-texts"; s.textContent = ', 1)[1].split(";\n", 1)[0]))
    found = page.split('id="carlegid-texts">', 1)[1].split("</script>", 1)[0]
    return json.loads(found)
