"""
`@file` / `@folder` mentions of the web interface (engine/integrations/file_mentions.py and the routes
GET /api/conversations/{id}/mentions, POST /api/conversations/{id}/mentions/resolve):

  - completion from the chat's project folder, best match first, build folders / hidden / secret files never listed;
  - resolution into "context" cards the chat route accepts (sanitize_user_cards keeps them);
  - never outside the folder (.. or a symbolic link pointing elsewhere), never a denied path, secrets redacted;
  - owner of CarlEgid only (a network user gets 403), and only on their own chat.
"""

from __future__ import annotations

import os

import pytest
from fastapi.testclient import TestClient

from engine.integrations import file_mentions


@pytest.fixture()
def project(tmp_path):
    root = tmp_path / "proj"
    (root / "src").mkdir(parents=True)
    (root / "node_modules" / "lib").mkdir(parents=True)
    (root / ".git").mkdir()
    (root / "src" / "main.py").write_text("print('main')\n", encoding="utf-8")
    (root / "src" / "maths.py").write_text("API_KEY = 'sk-abcdefghijklmnopqrstuvwxyz0123456789ABCD'\n", encoding="utf-8")
    (root / "README.md").write_text("# Project\n", encoding="utf-8")
    (root / ".env").write_text("TOKEN=1\n", encoding="utf-8")
    (root / "node_modules" / "lib" / "main.js").write_text("x", encoding="utf-8")
    (root / "image.bin").write_bytes(b"\0\1\2")
    outside = tmp_path / "outside.txt"
    outside.write_text("private", encoding="utf-8")
    os.symlink(outside, root / "link.txt")
    file_mentions._cache.clear()
    return root


def test_suggestions_rank_and_skip_hidden_build_and_links(project):
    files = file_mentions.list_files(project)
    assert "src/main.py" in files and "README.md" in files
    assert not any(p.startswith(("node_modules", ".git")) or p == ".env" or p == "link.txt" for p in files)
    items = file_mentions.suggest(project, "file", "ma")
    assert [i["detail"] for i in items][:2] == ["src/main.py", "src/maths.py"]
    assert items[0]["insert"] == "@file:src/main.py"
    assert [i["detail"] for i in file_mentions.suggest(project, "folder", "")] == ["src"]


def test_resolution_into_context_cards(project):
    from engine.integrations.channels.cards import sanitize_user_cards

    text = 'look at @file:src/main.py and @folder:src, also @file:"README.md" @file:src/maths.py'
    result = file_mentions.resolve(project, text)
    assert result["missing"] == []
    cards = {card["label"]: card for card in result["cards"]}
    assert cards["src/main.py"]["text"] == "print('main')\n" and cards["src/main.py"]["mention"] == "file"
    assert cards["src/"]["text"].splitlines() == ["main.py", "maths.py"]
    assert "sk-abcdefghijklmnopqrstuvwxyz" not in cards["src/maths.py"]["text"]          # secret redacted
    assert len(sanitize_user_cards(result["cards"])) == 4                                 # accepted by the chat route


def test_never_outside_never_denied_never_secret(project):
    text = "@file:../outside.txt @file:link.txt @file:.env @file:image.bin @file:missing.py @file:src/main.py"
    result = file_mentions.resolve(project, text, denied=lambda path: path.name == "main.py")
    assert result["cards"] == []
    assert result["missing"] == ["@file:../outside.txt", "@file:link.txt", "@file:.env", "@file:image.bin",
                                 "@file:missing.py", "@file:src/main.py"]


def test_routes_owner_only_and_own_chat(isolated_settings, project):
    from engine.main import create_app

    app = create_app()
    with TestClient(app, client=("127.0.0.1", 50000)) as local:
        chat = local.post("/api/conversations", json={}).json()
        assert local.get(f"/api/conversations/{chat['id']}/mentions?kind=file&q=ma").status_code == 400   # no folder
        assert local.patch(f"/api/conversations/{chat['id']}", json={"code_folder": str(project)}).status_code == 200
        items = local.get(f"/api/conversations/{chat['id']}/mentions?kind=file&q=ma").json()["items"]
        assert items[0]["detail"] == "src/main.py"
        assert local.get(f"/api/conversations/{chat['id']}/mentions?kind=symbol").status_code == 400
        resolved = local.post(f"/api/conversations/{chat['id']}/mentions/resolve", json={"text": "@file:src/main.py"}).json()
        assert resolved["cards"][0]["text"] == "print('main')\n"
        # A deny rule on the folder (file reads) is respected
        rule = local.post("/api/permission-rules", json={"action": "deny", "path": str(project / "src"), "scope": "file_read"})
        assert rule.status_code == 200, rule.text
        denied = local.post(f"/api/conversations/{chat['id']}/mentions/resolve", json={"text": "@file:src/main.py"}).json()
        assert denied["cards"] == [] and denied["missing"] == ["@file:src/main.py"]
        owner = local.post("/api/auth/register", json={"username": "owner", "password": "secret1234-test-passphrase"})
        user = local.post("/api/auth/register", json={"username": "mario", "password": "secret1234-test-passphrase"}).json()["token"]
        network = TestClient(app, client=("192.168.1.50", 50000))
        headers = {"Authorization": f"Bearer {user}"}
        assert owner.status_code == 200
        assert network.get(f"/api/conversations/{chat['id']}/mentions?kind=file", headers=headers).status_code == 403
        assert network.post(f"/api/conversations/{chat['id']}/mentions/resolve", json={"text": "@file:README.md"},
                            headers=headers).status_code == 403
