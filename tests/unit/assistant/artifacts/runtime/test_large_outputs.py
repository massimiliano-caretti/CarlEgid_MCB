"""
A CodiCEBook output over interface.notebook_output_mb (runtime/kernel.py large_outputs): a figure goes to the asset
store; what the store refuses (an HTML table, an SVG, a full store) is kept as a file of the notebook's working folder,
beside the whole texts of the cut outputs, and never written through a link a cell left there.
"""

from __future__ import annotations

import asyncio
import base64
import json
from types import SimpleNamespace

import pytest

from engine.assistant.artifacts.runtime.access import open_artifact
from engine.assistant.artifacts.runtime.kernel import folder_of, large_outputs
from engine.assistant.artifacts.runtime.provenance import outputs_digest
from engine.assistant.artifacts.service import artifact_service
from engine.assistant.artifacts.store import ArtifactStore
from engine.formats import ipynb
from engine.storage.database import Database
from tests.unit.assistant.artifacts.kinds.page_driver import opened

OWNER = {"id": "u1", "username": "owner"}
TABLE = "<table>" + "<tr><td>città</td></tr>" * 5000 + "</table>"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x01\x02\x03" * 40_000


@pytest.fixture
def notebook(tmp_path):
    """(move: the hook over 100 KB, the notebook's working folder)."""
    database = Database(tmp_path / "main.db")
    services = SimpleNamespace(database=database, artifacts=ArtifactStore(database, tmp_path / "artifacts"),
                               settings=SimpleNamespace(paths=SimpleNamespace(data_dir=tmp_path)))
    made = artifact_service(services).create("u1", "Runs", [{"path": "notebook.ipynb", "content": ipynb.blank()}],
                                             kind="notebook")
    opened = open_artifact(services, made["id"], OWNER, False, False)
    hook = large_outputs(services, opened, 100_000)
    yield lambda **data: asyncio.run(hook({"output_type": "display_data", "data": data, "metadata": {}})), \
        folder_of(services, made["id"])
    database.close()


def _asset(output: dict, mime: str) -> dict:
    return output["metadata"]["codicebook"]["assets"][mime]


@pytest.mark.parametrize("mime, text, extension", [("text/html", TABLE, "html"),
                                                   ("image/svg+xml", f"<svg>{TABLE}</svg>", "svg")], ids=["html", "svg"])
def test_what_the_asset_store_refuses_is_kept_in_the_notebooks_folder(notebook, mime, text, extension):
    move, folder = notebook
    output = move(**{mime: text, "text/plain": "<Table>"})
    kept = _asset(output, mime)
    assert "error" not in kept and kept["bytes"] == len(text.encode("utf-8"))
    assert kept["file"].startswith("codicebook_outputs/") and kept["file"].endswith("." + extension)
    assert (folder / kept["file"]).read_text(encoding="utf-8") == text
    assert output["data"] == {"text/plain": "<Table>"}
    # the same result again is the same file; another result reads as another one (the run records' comparison)
    assert _asset(move(**{mime: text}), mime)["file"] == kept["file"]
    other = move(**{mime: text + " ", "text/plain": "<Table>"})
    assert outputs_digest([other]) != outputs_digest([output])


def test_a_large_figure_stays_an_asset(notebook):
    move, folder = notebook
    kept = _asset(move(**{"image/png": base64.b64encode(PNG).decode()}), "image/png")
    assert kept["url"].endswith("/_assets/" + kept["id"]) and "file" not in kept and not folder.exists()


def test_nothing_is_written_through_a_link_left_in_the_folder(notebook, tmp_path):
    move, folder = notebook
    outside = tmp_path / "outside"
    outside.mkdir()
    folder.mkdir(parents=True)
    (folder / "codicebook_outputs").symlink_to(outside)
    kept = _asset(move(**{"text/html": TABLE}), "text/html")
    assert kept["error"] and "file" not in kept and list(outside.iterdir()) == []


def test_the_page_names_the_file(tmp_path):
    data = json.loads(ipynb.blank())
    kept = {"text/html": {"file": "codicebook_outputs/output-ab12.html", "bytes": 2_097_152}}
    data["cells"] = [{"id": "c1", "cell_type": "code", "source": ["table"], "metadata": {}, "execution_count": 1, "outputs": [
        {"output_type": "display_data", "data": {"text/plain": ["<Table>"]}, "metadata": {"codicebook": {"assets": kept}}}]}]
    with opened(tmp_path, "notebook", {"notebook.ipynb": json.dumps(data)}) as (page, errors):
        page.wait_for_selector(".nb-rich .nb-note")
        assert page.inner_text(".nb-rich .nb-note") == \
            "Too large to show (2.0 MB): kept in the notebook's folder as codicebook_outputs/output-ab12.html"
        assert "<Table>" in page.inner_text(".nb-rich") and errors == []
