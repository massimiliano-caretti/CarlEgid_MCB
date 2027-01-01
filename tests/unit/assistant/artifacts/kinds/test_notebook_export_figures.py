"""
A CodiCEBook's exports carry its large figures (kept in the asset store by runtime/kernel.py large_outputs): the .ipynb
opens anywhere with them, the .html page draws them without CarlEgid; a notebook with none is exported byte for byte.
"""

from __future__ import annotations

import base64
import json

import pytest

from engine.assistant.artifacts.service import ArtifactService
from engine.assistant.artifacts.store import ArtifactStore
from engine.formats import ipynb
from engine.storage.database import Database
from tests.unit.assistant.artifacts.kinds.page_driver import browser

FIGURE = b"\x89PNG\r\n\x1a\n" + b"figure" * 2000
OLD = b"\x89PNG\r\n\x1a\n" + b"of an older run" * 2000


@pytest.fixture
def service(tmp_path):
    database = Database(tmp_path / "main.db")
    yield ArtifactService(ArtifactStore(database, tmp_path / "artifacts"))
    database.close()


def _made(service, assets: dict, figure: bytes = FIGURE) -> str:
    """A notebook whose one cell's output keeps `assets` beside it; "FIGURE" stands for the stored figure."""
    made = service.create("u1", "Runs", [{"path": "notebook.ipynb", "content": ipynb.blank()}], kind="notebook")
    stored = service.add_asset(made["id"], "u1", "output-1.png", figure, "image/png")
    service.add_asset(made["id"], "u1", "output-1.png", OLD, "image/png")
    found = {mime: {"id": stored["id"], "url": stored["url"], "bytes": len(figure)} if asset == "FIGURE" else asset
             for mime, asset in assets.items()}
    data = json.loads(ipynb.blank())
    data["cells"] = [{"id": "c1", "cell_type": "code", "source": ["plot()"], "metadata": {}, "execution_count": 1,
                      "outputs": [{"output_type": "display_data", "data": {"text/plain": ["<Figure>"]},
                                   "metadata": {"image/png": {"width": 640}, "codicebook": {"assets": found}}}]}]
    service.publish(made["id"], "u1", [{"path": "notebook.ipynb", "content": json.dumps(data, indent=2)}])
    return made["id"]


def _export(service, aid: str, fmt: str) -> str:
    answer = service.export(aid, "u1", fmt)
    assert answer["ok"], answer["message"]
    return base64.b64decode(answer["base64"]).decode("utf-8")


def test_the_ipynb_and_the_page_carry_the_figure(service):
    aid = _made(service, {"image/png": "FIGURE"})
    output = json.loads(_export(service, aid, "ipynb"))["cells"][0]["outputs"][0]
    assert base64.b64decode(output["data"]["image/png"]) == FIGURE and output["data"]["text/plain"] == ["<Figure>"]
    assert output["metadata"] == {"image/png": {"width": 640}}                     # no address of this computer left
    page = _export(service, aid, "html")
    assert base64.b64encode(FIGURE).decode() in page and "/_assets/" not in page.split('id="nb-data">')[1].split("</script>")[0]
    assert base64.b64encode(OLD).decode() not in page                              # only what the notebook shows


def test_a_part_that_is_no_longer_there_keeps_its_note(service):
    gone = {"id": "0" * 32, "url": "/a/x/_assets/" + "0" * 32, "bytes": 5}
    output = json.loads(_export(service, _made(service, {"image/png": "FIGURE", "application/pdf": gone}), "ipynb"))[
        "cells"][0]["outputs"][0]
    assert output["metadata"]["codicebook"] == {"assets": {"application/pdf": gone}} and "image/png" in output["data"]


def test_a_figure_whose_bytes_are_gone_does_not_stop_the_export(service):
    aid = _made(service, {"image/png": "FIGURE"})
    lost = next(asset for asset in service.store.assets(aid) if asset["size"] == len(FIGURE))
    (service.store._blob_folder(aid) / lost["sha256"]).unlink()
    output = json.loads(_export(service, aid, "ipynb"))["cells"][0]["outputs"][0]
    assert output["metadata"]["codicebook"]["assets"]["image/png"]["id"] == lost["id"] and "image/png" not in output["data"]


def test_a_notebook_without_large_figures_is_exported_as_it_is(service):
    text = json.dumps(json.loads(ipynb.blank()), indent=3) + "\n\n"
    made = service.create("u1", "Runs", [{"path": "notebook.ipynb", "content": text}], kind="notebook")
    assert _export(service, made["id"], "ipynb") == \
        service.store.read_file(made["id"], 1, "notebook.ipynb")[0].decode("utf-8")


def test_the_exported_page_draws_the_figure_opened_alone(service, tmp_path):
    import io

    from PIL import Image

    playwright = pytest.importorskip("playwright.sync_api")
    drawn = io.BytesIO()
    Image.new("RGB", (32, 24), "teal").save(drawn, "PNG")
    index = tmp_path / "alone.html"
    index.write_text(_export(service, _made(service, {"image/png": "FIGURE"}, drawn.getvalue()), "html"), encoding="utf-8")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page = chrome.new_page()
            page.goto(index.as_uri())
            page.wait_for_function("(document.querySelector('.nb-picture') || {}).naturalWidth === 32", timeout=20_000)
        finally:
            chrome.close()
