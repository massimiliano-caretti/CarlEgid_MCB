"""
Code references of the answers (GET /api/conversations/{id}/code, engine/coding/workspace/code_excerpt.py): the owner of
the chat gets the lines around `path/file.py:42` of a file inside the chat's folders; another user's chat, '..' and
absolute escapes, links that leave every folder, secrets, folder rules, binary and oversized files are refused.
"""

from __future__ import annotations

import asyncio
import os

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from engine.api.routes.chat import workspace as routes
from engine.coding.workspace import code_excerpt

LOCAL = ("127.0.0.1", 50000)
LAN = ("192.168.1.50", 50001)


def project_chat(services, tmp_path, user_id="owner"):
    main = tmp_path / "proj"
    (main / "src").mkdir(parents=True)
    (main / "src" / "app.py").write_text("".join(f"line {n}\n" for n in range(1, 1001)))
    (main / "README.md").write_text("# Title\n\nText\n")
    chat = services.conversations.create_conversation(user_id=user_id)
    services.conversations.update_conversation(chat["id"], code_folder=str(main))
    return chat["id"], main


def call(services, conversation_id, path, line=None, end=None, user_id="owner"):
    return asyncio.run(routes.code_excerpt_of(conversation_id, path=path, line=line, end=end, user_id=user_id,
                                              services=services))


def refused(services, conversation_id, path, user_id="owner", **kwargs) -> int:
    with pytest.raises(HTTPException) as error:
        call(services, conversation_id, path, user_id=user_id, **kwargs)
    return error.value.status_code


# --------------------------------------------------------------------------- #
# The owner gets the excerpt around the reference
# --------------------------------------------------------------------------- #

def test_owner_gets_the_window_around_the_line(services, tmp_path):
    from engine.api.dependencies import require_owner

    assert any(dep.dependency is require_owner for dep in routes.router.dependencies)     # network users: 403
    chat_id, main = project_chat(services, tmp_path)
    excerpt = call(services, chat_id, "src/app.py", line=500, end=502)
    assert excerpt["path"] == "src/app.py" and excerpt["root"] == os.path.realpath(main)
    assert excerpt["language"] == "python" and excerpt["total_lines"] == 1000
    assert (excerpt["line"], excerpt["line_end"]) == (500, 502)
    assert excerpt["end"] - excerpt["start"] + 1 == code_excerpt.WINDOW_LINES
    assert excerpt["start"] < 500 and excerpt["end"] > 502
    lines = excerpt["text"].splitlines()
    assert lines[500 - excerpt["start"]] == "line 500" and len(lines) == code_excerpt.WINDOW_LINES
    # Near the top: the window starts at line 1; no line: the start of the file; a bare file name works
    top = call(services, chat_id, "./src/app.py", line=3)
    assert top["start"] == 1 and top["line"] == 3 and top["text"].startswith("line 1\n")
    whole = call(services, chat_id, "README.md")
    assert (whole["start"], whole["end"], whole["line"], whole["total_lines"]) == (1, 3, 0, 3)
    assert whole["language"] == "markdown" and whole["text"] == "# Title\n\nText\n"
    # A range longer than the window is cut to it; a line past the end is a clear 400
    long = call(services, chat_id, "src/app.py", line=10, end=900)
    assert long["start"] == 10 and long["line_end"] == 10 + code_excerpt.WINDOW_LINES - 1
    assert refused(services, chat_id, "src/app.py", line=5000) == 400
    # Absolute path inside the project: accepted
    assert call(services, chat_id, str(main / "README.md"))["path"] == "README.md"


def test_added_folders_are_reachable_with_their_absolute_path(services, tmp_path):
    from engine.coding.workspace.added_folders import add_folder

    chat_id, _ = project_chat(services, tmp_path)
    data = tmp_path / "extdata"
    data.mkdir()
    (data / "notes.txt").write_text("hello\n")
    assert refused(services, chat_id, str(data / "notes.txt")) == 403
    add_folder(services, services.conversations.get_conversation(chat_id), str(data), "owner")
    excerpt = call(services, chat_id, str(data / "notes.txt"), line=1)
    assert excerpt["path"] == "notes.txt" and excerpt["root"] == os.path.realpath(data) and excerpt["language"] == ""


# --------------------------------------------------------------------------- #
# Refusals: other users, escapes, links, secrets, rules, binary, size
# --------------------------------------------------------------------------- #

def test_other_user_and_chat_without_project_get_404(services, tmp_path):
    chat_id, _ = project_chat(services, tmp_path)
    assert refused(services, chat_id, "README.md", user_id="someone") == 404
    plain = services.conversations.create_conversation(user_id="owner")
    assert refused(services, plain["id"], "README.md") == 404
    assert refused(services, chat_id, "src/missing.py", line=1) == 404


def test_escapes_and_links_out_of_the_project_are_refused(services, tmp_path):
    chat_id, main = project_chat(services, tmp_path)
    outside = tmp_path / "outside.py"
    outside.write_text("secret = 1\n")
    assert refused(services, chat_id, "../outside.py") == 403
    assert refused(services, chat_id, "src/../../outside.py") == 403
    assert refused(services, chat_id, str(outside)) == 403
    assert refused(services, chat_id, "/etc/passwd") == 403
    (main / "link.py").symlink_to(outside)                              # a link inside that points outside
    assert refused(services, chat_id, "link.py") == 403
    (main / "linkdir").symlink_to(tmp_path)
    assert refused(services, chat_id, "linkdir/outside.py") == 403
    (main / "inner.py").symlink_to(main / "README.md")                  # a link that stays inside: fine
    assert call(services, chat_id, "inner.py")["path"] == "README.md"
    assert refused(services, chat_id, "") == 400 and refused(services, chat_id, "a\0b.py") == 400


def test_secrets_rules_binary_and_size_are_refused(services, tmp_path, monkeypatch):
    chat_id, main = project_chat(services, tmp_path)
    (main / ".env").write_text("API_KEY=x\n")
    (main / "config").mkdir()
    (main / "config" / "secrets.yaml").write_text("password: x\n")
    (main / ".git").mkdir()
    (main / ".git" / "config").write_text("[core]\n")
    for path in (".env", "config/secrets.yaml", ".git/config"):
        assert refused(services, chat_id, path) == 403, path
    (main / "key.py").symlink_to(main / ".env")                         # a harmless name for a secret: refused too
    assert refused(services, chat_id, "key.py") == 403
    # The user's folder rules for file reads: deny and ask refuse (nobody can answer here)
    local_id, local = project_chat(services, tmp_path / "local", user_id=None)        # rules belong to a real user
    (local / "private").mkdir()
    (local / "private" / "a.py").write_text("x = 1\n")
    assert call(services, local_id, "private/a.py", user_id=None)["text"] == "x = 1\n"
    services.path_rules.add(None, "ask", str(local / "private"), "file_read")
    assert refused(services, local_id, "private/a.py", user_id=None) == 403
    (main / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n\0\0\0")
    assert refused(services, chat_id, "logo.png") == 415
    monkeypatch.setattr(code_excerpt, "MAX_FILE_BYTES", 100)
    assert refused(services, chat_id, "src/app.py", line=1) == 413


def test_byte_cap_cuts_the_window(services, tmp_path, monkeypatch):
    chat_id, main = project_chat(services, tmp_path)
    (main / "wide.txt").write_text("".join("x" * 99 + "\n" for _ in range(50)))
    monkeypatch.setattr(code_excerpt, "WINDOW_BYTES", 1000)
    excerpt = call(services, chat_id, "wide.txt", line=1)
    assert excerpt["truncated"] is True and (excerpt["start"], excerpt["end"]) == (1, 10)
    assert len(excerpt["text"]) == 1000 and excerpt["total_lines"] == 50
    (main / "one.txt").write_text("é" * 2000)                           # one line alone above the cap: cut, valid UTF-8
    single = call(services, chat_id, "one.txt")
    assert single["truncated"] is True and set(single["text"]) == {"é"} and len(single["text"].encode()) <= 1000


def test_line_window_bounds():
    assert code_excerpt.line_window(None, None) == (1, code_excerpt.WINDOW_LINES, 0, 0)
    first, last, line, end = code_excerpt.line_window(1000, 990)                  # an end before the line: one line
    assert (line, end) == (1000, 1000) and last - first + 1 == code_excerpt.WINDOW_LINES and first < 1000 < last


def test_http_round_trip_and_network_users_refused(isolated_settings, tmp_path):
    from engine.main import create_app

    main = tmp_path / "webproj"
    main.mkdir()
    (main / "a.py").write_text("print(1)\nprint(2)\nprint(3)\n")
    application = create_app()
    with TestClient(application, client=LOCAL) as local:
        chat = local.post("/api/conversations", json={}).json()
        assert local.patch(f"/api/conversations/{chat['id']}", json={"code_folder": str(main)}).status_code == 200
        answer = local.get(f"/api/conversations/{chat['id']}/code", params={"path": "a.py", "line": 2})
        assert answer.status_code == 200
        body = answer.json()
        assert (body["path"], body["start"], body["end"], body["line"], body["line_end"]) == ("a.py", 1, 3, 2, 2)
        assert body["text"].splitlines()[1] == "print(2)" and body["language"] == "python"
        assert local.get(f"/api/conversations/{chat['id']}/code", params={"path": "../x.py"}).status_code == 403
        assert local.get(f"/api/conversations/{chat['id']}/code", params={"path": "a.py", "line": 0}).status_code == 422
        lan = TestClient(application, client=LAN)
        token = lan.post("/api/auth/register", json={"username": "rete", "password": "segreta123-test-passphrase"}).json()["token"]
        refused = lan.get(f"/api/conversations/{chat['id']}/code", params={"path": "a.py"},
                          headers={"Authorization": f"Bearer {token}"})
        assert refused.status_code == 403
