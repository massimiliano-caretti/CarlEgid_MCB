"""F106b (G:001.0164): a project-wide answer never depends on how far a just-started server's own scan got."""

from __future__ import annotations

from pathlib import Path

from engine.coding.lsp import mentions
from engine.coding.lsp.client import LspClient
from engine.coding.lsp.servers import ServerSpec


def test_the_name_at_a_position():
    lines = ["from pkg.geometry import area, Rect", "    total = area(2, 3)"]
    assert mentions.name_at(lines, 2, 13) == "area" and mentions.name_at(lines, 2, 17) == "area"
    assert mentions.name_at(lines, 1, 32) == "Rect" and mentions.name_at(lines, 2, 2) == ""
    assert mentions.name_at(lines, 9, 1) == ""


def test_files_mentioning_the_name_as_a_word_of_the_same_language(tmp_path):
    files = {"app.py": "area(1, 2)\n", "pkg/geometry.py": "def area(): ...\n", "pkg/other.py": "surface_area = 1\n",
             "web/area.ts": "area()\n", "node_modules/x.py": "area\n", ".git/y.py": "area\n", "stub.pyi": "area: int\n"}
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    found = {p.relative_to(tmp_path).as_posix() for p in mentions.files_mentioning(tmp_path, tmp_path / "app.py", "area")}
    assert found == {"pkg/geometry.py", "stub.pyi"}                 # asked file, other languages, deps, words inside left out
    assert mentions.files_mentioning(tmp_path, tmp_path / "app.py", "") == []


def test_a_dynamically_registered_pull_diagnostic_is_used(tmp_path):
    client = LspClient(ServerSpec("s", "python", ["s"], ""), ["s"], tmp_path)
    assert not client.supports("diagnostic")
    client._answer_server_request("client/registerCapability",
                                  {"registrations": [{"id": "1", "method": "textDocument/diagnostic"}]})
    assert client.supports("diagnostic")
    client._answer_server_request("client/unregisterCapability",
                                  {"unregisterations": [{"id": "1", "method": "textDocument/diagnostic"}]})
    assert not client.supports("diagnostic")
    assert Path(client.root) == tmp_path.resolve()
