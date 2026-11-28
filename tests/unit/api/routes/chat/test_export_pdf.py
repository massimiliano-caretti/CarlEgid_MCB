"""
The chat's typeset PDF export (engine/api/chat_export_pdf.py typeset_pdf, the pdf_latex format): an image whose
address is a web page (a map embed) or any remote image becomes a link instead of a fetch, so the export neither
fails ("Unknown graphics extension") nor reaches the image hosts; a local PNG is still typeset.
"""

from __future__ import annotations

import asyncio
import base64
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.api import chat_export_pdf

PYTHON = Path.home() / "miniforge3" / "envs" / "chatbot_agent" / "bin" / "python"
NEEDS = shutil.which("lualatex") is not None and (PYTHON.parent / "pandoc").is_file()
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")


@pytest.mark.skipif(not NEEDS, reason="needs pandoc (chatbot_agent env) and lualatex")
def test_remote_images_become_links_and_a_local_png_is_kept(tmp_path):
    local = tmp_path / "dot.png"
    local.write_bytes(PNG)
    services = SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(python_executable=PYTHON)))
    markdown = ("# Chat\n\nThe map: ![map](https://www.google.com/maps/embed?pb=1)\n\n"
                "Unreachable: ![x](http://192.0.2.1/a.png)\n\n"
                f"Local: ![dot]({local})\n")
    pdf = asyncio.run(chat_export_pdf.typeset_pdf(services, markdown, "Chat"))
    assert pdf.startswith(b"%PDF") and b"/Image" in pdf                     # the local PNG is typeset
    if shutil.which("pdftotext"):
        target = tmp_path / "chat.pdf"
        target.write_bytes(pdf)
        text = subprocess.run(["pdftotext", str(target), "-"], capture_output=True, text=True, timeout=30).stdout
        assert "The map: map" in text and "Unreachable: x" in text            # the remote ones are links
