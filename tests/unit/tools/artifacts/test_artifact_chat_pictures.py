"""
Decks and documents with the chat's pictures (the owner, 2026-11-16: slides on Gundam "con immagini, mettine molte",
generate_image refused four times and a deck could not hold a picture anyway): the picture tools offered only when the
request asks for pictures (assistant/artifacts/turn_intent.py), artifact_publish copying a picture of THIS chat
(tools/artifacts/chat_pictures.py: a file item with "from", or a reference in slides.md / index.md rewritten), the deck
rendering it and its .pptx holding it. A tmp data dir with a space in its name (the owner's is under "PYTHON CODE");
generate_image is never run (its output is a file written by the test).
"""

from __future__ import annotations

import asyncio
import importlib.util
import io
from types import SimpleNamespace

import pytest

from engine.assistant.artifacts import chat_turn, turn_intent as ti
from engine.assistant.artifacts.store import ArtifactStore
from engine.storage.database import Database
from engine.tools.artifacts import chat_pictures
from engine.tools.artifacts.artifact_publish import ArtifactPublishTool
from engine.tools.framework.arguments import tool_argument_check
from engine.tools.framework.base import ToolContext

CHAT = "c" * 32
OTHER_CHAT = "d" * 32
GUNDAM = "crea delle slide su gundam con immagini, mettine molte"


def _png(size: int = 8) -> bytes:
    from PIL import Image
    out = io.BytesIO()
    Image.new("RGB", (size, size), (200, 30, 30)).save(out, "PNG")
    return out.getvalue()


def _webp() -> bytes:
    from PIL import Image
    out = io.BytesIO()
    Image.new("RGB", (8, 6), (20, 30, 200)).save(out, "WEBP")
    return out.getvalue()


@pytest.fixture()
def svc(tmp_path):
    data = tmp_path / "data dir"
    database = Database(tmp_path / "main.db")
    paths = SimpleNamespace(data_dir=data, files_dir=data / "files", workspace_dir=data / "workspace")
    yield SimpleNamespace(database=database, settings=SimpleNamespace(paths=paths),
                          artifacts=ArtifactStore(database, data / "artifacts"))
    database.close()


def _context(svc, conversation=CHAT):
    async def emit(event):
        return None

    return ToolContext(conversation_id=conversation, model_name="m", services=svc, emit=emit, user_id="u1")


def run(svc, arguments, conversation=CHAT):
    return asyncio.run(ArtifactPublishTool().run(arguments, _context(svc, conversation)))


def _generated(svc, name="gundam_rx78.png", data=None, folder="outputs", conversation=CHAT):
    """A picture where generate_image puts it (the chat's working folder, outputs/)."""
    target = svc.settings.paths.workspace_dir / conversation / folder / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(_png() if data is None else data)
    return target


def _files(svc):
    record = svc.artifacts.list("u1")[0]
    version = record["current_version"]
    manifest = svc.artifacts.manifest(record["id"], version)
    return record, {path: svc.artifacts.read_file(record["id"], version, path)[0] for path in manifest}


# ----- the picture tools offered only when the request asks for pictures --------------------------------------------

class _Catalogue:
    tools = SimpleNamespace(get=lambda name: SimpleNamespace(name=name))


def _names(tools):
    return [tool.name for tool in tools]


def test_a_deck_asked_with_pictures_offers_generate_image_and_download_file():
    intent = ti.for_turn(GUNDAM, False, kind_hint="slides")
    assert intent["pictures"] and ti.with_pictures(intent)
    tools = ti.with_tools(_Catalogue(), [SimpleNamespace(name="web_search"), SimpleNamespace(name="generate_image")],
                          intent)
    assert _names(tools) == ["web_search", "generate_image", "artifact_publish", "download_file"]
    assert not {"generate_image", "download_file"} & ti.withheld(intent, [])
    note = ti.turn_note(intent)
    assert ti.PICTURE_NOTE in note and "Make the pictures first" in note and len(note) <= ti.MAX_NOTE_CHARS


@pytest.mark.parametrize("text", ["un artefatto documento con foto del Colosseo", "slides with pictures of cats",
                                  "une présentation avec des images", "eine Präsentation mit Bildern",
                                  "презентация с картинками", "带图片的演示文稿", "写真付きのスライド"])
def test_picture_words_in_the_interface_languages(text):
    assert ti.asks_pictures(text)


def test_without_pictures_the_deck_keeps_generate_image_out():
    intent = ti.for_turn("un artefatto presentazione di 4 slide sul riciclo", False)
    assert intent["kind"] == "slides" and "pictures" not in intent
    tools = ti.with_tools(_Catalogue(), [SimpleNamespace(name="generate_image")], intent)
    assert _names(tools) == ["artifact_publish"] and "generate_image" in ti.withheld(intent, tools)
    assert ti.PICTURE_NOTE not in ti.turn_note(intent)
    svg = ti.for_turn("un artefatto SVG: un logo con immagini", False)     # an svg never holds a generated picture
    assert svg["kind"] == "svg" and "generate_image" in ti.withheld(svg, [])


def test_a_deck_with_illustrations_is_a_deck_and_an_illustration_alone_an_svg():
    assert ti.guess_kind("una presentazione con illustrazioni") == "slides"
    assert ti.guess_kind("un'illustrazione di un gatto") == "svg"
    assert ti.guess_kind("un logo per la presentazione") == "svg"


def test_the_open_deck_offers_the_picture_tools_when_the_message_asks():
    request = SimpleNamespace(message="aggiungi delle immagini di Amuro")
    context = {"id": "a" * 32, "kind": "slides", "state": "1. Title", "can_edit": True, **chat_turn.pictures_of(request)}
    tools = chat_turn.with_tools(_Catalogue(), [SimpleNamespace(name="generate_image")], context)
    assert {"generate_image", "download_file", "artifact_publish"} <= set(_names(tools))
    assert ti.PICTURE_NOTE in chat_turn.turn_note({**context, "title": "G", "version": 2, "source": "1. Title"})
    plain = {**context, "pictures": None}
    assert "generate_image" not in _names(chat_turn.with_tools(_Catalogue(), [SimpleNamespace(name="generate_image")],
                                                               plain))


# ----- copying a picture of this chat (a file item with "from") -----------------------------------------------------

def test_the_schema_accepts_a_file_from_the_chat():
    checked = tool_argument_check(ArtifactPublishTool(), {"kind": "slides", "title": "G", "content": "# G",
                                                          "files": [{"path": "images/a.png", "from": "/x/a.png"}]}, True)
    assert not checked.violations, checked.violations


def test_a_generated_picture_is_copied_from_the_path_the_tool_returned(svc):
    source = _generated(svc)
    made = run(svc, {"kind": "slides", "title": "Gundam", "files": [{"path": "images/rx78.png", "from": str(source)}],
                     "content": "# Gundam\n\n---\n\n# RX-78\n<!-- layout: image-text -->\n![RX-78](images/rx78.png)\n- "
                                "1979"})
    assert made.ok, made.output
    _, files = _files(svc)
    assert files["images/rx78.png"] == source.read_bytes()
    assert 'images/rx78.png' in files["index.html"].decode("utf-8")


def test_an_uploaded_file_and_a_download_of_the_chat_may_be_copied(svc):
    upload = svc.settings.paths.files_dir / CHAT / "poster.png"
    upload.parent.mkdir(parents=True)
    upload.write_bytes(_png())
    _generated(svc, "web.webp", _webp(), folder="downloads")
    made = run(svc, {"kind": "document", "title": "Doc", "content": "# Doc",
                     "files": [{"from": str(upload)}, {"path": "images/web.webp", "from": "downloads/web.webp"}]})
    assert made.ok, made.output
    _, files = _files(svc)
    assert files["images/poster.png"] == upload.read_bytes() and files["images/web.webp"].startswith(b"RIFF")


@pytest.mark.parametrize("where", ["outside", "other chat", "dot dot"])
def test_a_picture_outside_this_chat_is_refused(svc, tmp_path, where):
    if where == "outside":
        source = tmp_path / "elsewhere.png"
        source.write_bytes(_png())
        given = str(source)
    elif where == "other chat":
        given = str(_generated(svc, conversation=OTHER_CHAT))
    else:
        _generated(svc, conversation=OTHER_CHAT)
        given = f"../{OTHER_CHAT}/outputs/gundam_rx78.png"
    made = run(svc, {"kind": "slides", "title": "G", "content": "# G",
                     "files": [{"path": "images/a.png", "from": given}]})
    assert not made.ok and "only a picture made or downloaded in this chat" in made.output
    assert svc.artifacts.list("u1") == []


def test_a_link_out_of_the_chat_folder_is_refused(svc, tmp_path):
    secret = tmp_path / "secret.png"
    secret.write_bytes(_png())
    link = svc.settings.paths.workspace_dir / CHAT / "outputs" / "link.png"
    link.parent.mkdir(parents=True)
    link.symlink_to(secret)
    made = run(svc, {"kind": "slides", "title": "G", "content": "# G", "files": [{"from": str(link)}]})
    assert not made.ok and svc.artifacts.list("u1") == []


def test_too_large_or_not_a_picture_is_refused(svc, monkeypatch):
    big = _generated(svc, "big.png", _png(64))
    monkeypatch.setattr(chat_pictures, "MAX_PICTURE_BYTES", 100)
    made = run(svc, {"kind": "slides", "title": "G", "content": "# G", "files": [{"from": str(big)}]})
    assert not made.ok and "too large" in made.output
    monkeypatch.undo()
    text = _generated(svc, "notes.txt", b"hello")
    made = run(svc, {"kind": "slides", "title": "G", "content": "# G", "files": [{"from": str(text)}]})
    assert not made.ok and "not a picture" in made.output
    fake = _generated(svc, "fake.png", b"<script>alert(1)</script>")
    made = run(svc, {"kind": "slides", "title": "G", "content": "# G", "files": [{"from": str(fake)}]})
    assert not made.ok and "not a picture" in made.output
    assert svc.artifacts.list("u1") == []


# ----- references in slides.md / index.md rewritten ------------------------------------------------------------------

def test_a_deck_naming_the_tools_path_gets_the_picture_and_the_image_layout(svc):
    first = _generated(svc)
    second = _generated(svc, "amuro.png", _png(12))
    content = (f"# Gundam\nLa saga\n\n---\n\n# Il Gundam RX-78\n![Il RX-78]({first})\n- Progettato da Kunio Okawara\n\n"
               f"---\n\n# Amuro Ray\n![Amuro](outputs/amuro.png)\n\n---\n\n# Di nuovo\n![Ancora]({first})\n\n---\n\n"
               "# Dal web\n![remoto](https://example.com/x.png)")
    made = run(svc, {"kind": "slides", "title": "Gundam", "content": content})
    assert made.ok, made.output
    record, files = _files(svc)
    source = files["slides.md"].decode("utf-8")
    assert str(first) not in source and "outputs/amuro.png" not in source
    assert "![Il RX-78](images/gundam_rx78.png)" in source and "![Amuro](images/amuro.png)" in source
    assert "![Ancora](images/gundam_rx78.png)" in source and "https://example.com/x.png" in source
    assert files["images/gundam_rx78.png"] == first.read_bytes() and files["images/amuro.png"] == second.read_bytes()
    assert sum(1 for path in files if path.startswith("images/")) == 2
    from engine.assistant.artifacts.kinds.slides_model import read
    deck = read({"slides.md": source})
    assert [(s.layout, s.image) for s in deck.slides[1:4]] == [
        ("image-text", "images/gundam_rx78.png"), ("image-text", "images/amuro.png"),
        ("image-text", "images/gundam_rx78.png")]
    assert "Progettato da Kunio Okawara" in deck.slides[1].regions["body"]
    assert deck.slides[0].layout == "title" and deck.slides[4].image == ""
    assert "images/amuro.png" in files["index.html"].decode("utf-8")


def test_a_document_naming_a_generated_picture_holds_it(svc):
    picture = _generated(svc)
    made = run(svc, {"kind": "document", "title": "Gundam", "content": f"# Gundam\n\n![RX-78](<{picture}>)\n\nTesto."})
    assert made.ok, made.output
    _, files = _files(svc)
    assert "![RX-78](images/gundam_rx78.png)" in files["index.md"].decode("utf-8")
    assert '<img src="images/gundam_rx78.png"' in files["index.html"].decode("utf-8")


def test_an_update_adds_a_picture_by_reference(svc):
    made = run(svc, {"kind": "slides", "title": "Gundam", "content": "# Gundam\n\n---\n\n# Zaku\n- verde"})
    assert made.ok, made.output
    record = svc.artifacts.list("u1")[0]
    picture = _generated(svc, "zaku.png")
    updated = run(svc, {"artifact_id": record["id"], "edits": [{"old": "- verde", "new": f"![Zaku]({picture})\n- verde"}]})
    assert updated.ok, updated.output
    _, files = _files(svc)
    assert "![Zaku](images/zaku.png)" in files["slides.md"].decode("utf-8") and "images/zaku.png" in files


def test_unknown_paths_and_other_chats_stay_as_written(svc):
    other = _generated(svc, conversation=OTHER_CHAT)
    content = f"# G\n\n---\n\n# A\n![x]({other})\n![y](/nowhere/z.png)"
    made = run(svc, {"kind": "slides", "title": "G", "content": content})
    assert made.ok, made.output
    _, files = _files(svc)
    assert files["slides.md"].decode("utf-8") == content and not any(path.startswith("images/") for path in files)


# ----- the exports hold the pictures ---------------------------------------------------------------------------------

@pytest.mark.skipif(importlib.util.find_spec("pptx") is None, reason="python-pptx is not installed")
@pytest.mark.parametrize("name, data", [("rx78.png", None), ("web.webp", "webp")])
def test_the_pptx_holds_the_copied_picture(svc, name, data):
    from pptx import Presentation

    from engine.assistant.artifacts import kinds
    picture = _generated(svc, name, _webp() if data else None)
    made = run(svc, {"kind": "slides", "title": "Gundam", "content": f"# Gundam\n\n---\n\n# RX-78\n![RX-78]({picture})"})
    assert made.ok, made.output
    _, files = _files(svc)
    result = kinds.export("slides", "pptx", files, "Gundam")
    assert result.ok, result.message
    deck = Presentation(io.BytesIO(result.content))
    pictures = [shape for shape in deck.slides[1].shapes if shape.shape_type == 13]       # MSO_SHAPE_TYPE.PICTURE
    assert len(pictures) == 1


def test_the_downloaded_page_carries_the_picture_inline(svc):
    from engine.assistant.artifacts.kinds.slides import export_page
    picture = _generated(svc)
    assert run(svc, {"kind": "slides", "title": "G", "content": f"# G\n\n---\n\n# A\n![a]({picture})"}).ok
    _, files = _files(svc)
    assert "data:image/png;base64," in export_page(files, "G")
