"""
scripts/ci/check_push_privacy.py on throw-away repositories: what a push would publish, commit by commit. Every name,
word and chat line here is invented; the made-up token is assembled at run time.
"""

from __future__ import annotations

import importlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

PROJECT = Path(__file__).resolve().parents[2]
TOKEN = "ghp_" + "Zx81Kq" * 6
CHAT_LINE = "domani porto la zia Ortensia dal dentista prima di pranzo e poi compro il pane"
ENV = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}


def _module():
    folder = str(PROJECT / "scripts" / "ci")
    if folder not in sys.path:
        sys.path.insert(0, folder)
    return importlib.import_module("check_push_privacy")


push = _module()


def _git(root: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=root, check=check, capture_output=True, text=True)


def _commit(root: Path, files: dict[str, str | bytes | None], message: str = "change") -> str:
    for relative, content in files.items():
        path = root / relative
        if content is None:
            path.unlink()
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))
        _git(root, "add", "-f", relative)
    _git(root, "commit", "-q", "-a", "-m", message, "--allow-empty")
    return _git(root, "rev-parse", "HEAD").stdout.strip()


@pytest.fixture()
def repo(tmp_path: Path, monkeypatch) -> Path:
    for key, value in ENV.items():
        monkeypatch.setenv(key, value)
    bare, root = tmp_path / "github.git", tmp_path / "clone"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(root)], check=True)
    _git(root, "config", "user.name", "Owner Person")
    _git(root, "config", "user.email", "owner.person@example.org")
    _git(root, "remote", "add", "origin", str(bare))
    (root / "config").mkdir()
    (root / "config" / "private_words.local.txt").write_text("# invented\nvillaverde\nperson\n", encoding="utf-8")
    _commit(root, {".gitignore": "/data/\n/notes/\n*.local.txt\n", "app.py": "print('hello')\n",
                   "LICENSE": "Copyright Owner Person\n"})
    _git(root, "push", "-q", "origin", "main")
    return root


def _found(root: Path) -> list[str]:
    return push.problems(root, _git(root, "rev-parse", "HEAD").stdout.strip())


def _chat(root: Path) -> None:
    (root / "data").mkdir(exist_ok=True)
    base = sqlite3.connect(root / "data" / "chat.sqlite3")
    base.executescript("CREATE TABLE conversations (id TEXT, code_folder TEXT);"
                       "CREATE TABLE messages (conversation_id TEXT, role TEXT, content TEXT);"
                       "CREATE TABLE task_runs (conversation_id TEXT, coding INTEGER);"
                       "CREATE TABLE contacts (name TEXT);")
    base.execute("INSERT INTO conversations VALUES ('c1', '')")
    base.execute("INSERT INTO messages VALUES ('c1', 'user', ?)", (CHAT_LINE,))
    base.execute("INSERT INTO contacts VALUES ('Ermenegilda Brambillotti')")
    base.commit()
    base.close()


def test_an_ordinary_push_passes_and_shows_the_author_freely(repo: Path):
    _commit(repo, {"app.py": "print('hello')\nprint('again')\n", "NOTICE": "by Owner Person\n"}, "by Owner Person")
    assert _found(repo) == []


def test_a_private_file_added_then_removed_is_still_published(repo: Path):
    _commit(repo, {"docs/trip.md": "the house of Villaverde\n"})
    _commit(repo, {"docs/trip.md": None})
    found = _found(repo)
    assert len(found) == 1 and found[0].startswith("docs/trip.md:1: a private word of the owner [")
    assert "illaverde" not in found[0]                                         # never printed


@pytest.mark.parametrize("path", ["data/chats/one.json", "export/chat.sqlite3", "config/settings.local.yaml",
                                  "engine.log", "notes/today.md"])
def test_private_paths_are_refused_even_when_added_by_force(repo: Path, path: str):
    _commit(repo, {path: "x\n"})
    assert any(path in problem for problem in _found(repo))


def test_a_folder_excluded_only_in_this_clone_is_refused(repo: Path):
    (repo / ".git" / "info").mkdir(exist_ok=True)
    (repo / ".git" / "info" / "exclude").write_text("/addon/\n", encoding="utf-8")
    _commit(repo, {"addon/readme.md": "hi\n"})
    assert _found(repo) == ["a path git is told to ignore is pushed: addon/readme.md"]


def test_a_nested_repository_is_refused(repo: Path):
    head = _git(repo, "rev-parse", "HEAD").stdout.strip()
    _git(repo, "update-index", "--add", "--cacheinfo", f"160000,{head},inner")
    _git(repo, "commit", "-q", "-m", "inner")
    assert _found(repo) == ["a nested repository is pushed: inner"]


def test_a_secret_is_refused_and_masked(repo: Path):
    _commit(repo, {"client.py": f'HEADERS = {{"Authorization": "token {TOKEN}"}}\n'})
    found = _found(repo)
    assert len(found) == 1 and "secret, github_token" in found[0] and TOKEN not in found[0]


def test_the_owners_address_and_a_message_are_read(repo: Path):
    _commit(repo, {"contact.md": "Write to OWNER.PERSON@example.org\n"}, "the garden of Villaverde")
    found = _found(repo)
    assert any(problem.startswith("contact.md:1: the owner's e-mail") for problem in found)
    assert any(problem.startswith("commit ") and "private word" in problem for problem in found)


def test_a_real_chat_line_and_a_contact_are_refused(repo: Path):
    _chat(repo)
    _commit(repo, {"docs/example.md": f"An example:\n\n> {CHAT_LINE}\n", "docs/who.md": "ask Ermenegilda Brambillotti\n"})
    found = _found(repo)
    assert any(problem.startswith("docs/example.md:3: a real line of a chat") for problem in found)
    assert any(problem.startswith("docs/who.md:1: the name of an account or a contact") for problem in found)
    assert not any("Ortensia" in problem or "Brambillotti" in problem for problem in found)


def test_other_private_folders_give_names_and_copies(repo: Path, tmp_path: Path):
    other = tmp_path / "elsewhere"
    (other / "one").mkdir(parents=True)
    (other / "one" / "person.json").write_text(json.dumps({"first_name": "Zelmira", "last_name": "Quontas"}))
    picture = b"\x89PNG\0" + bytes(range(256)) * 4
    (other / "one" / "made.png").write_bytes(picture)
    _git(repo, "config", "--add", "privacy.data", str(other))
    _commit(repo, {"docs/hero.png": picture, "docs/story.md": "Then Zelmira laughed\n"})
    found = _found(repo)
    assert any(problem.startswith("a copy of a private file is pushed: docs/hero.png") for problem in found)
    assert any(problem.startswith("docs/story.md:1: the name of a local profile") for problem in found)
    _git(repo, "config", "--add", "privacy.publicWord", "Zelmira")
    assert not any("docs/story.md" in problem for problem in _found(repo))
    shutil.rmtree(other)
    with pytest.raises(RuntimeError, match="privacy.data"):                    # what cannot be compared is not passed
        _found(repo)


def test_a_one_line_catalogue_is_read_in_its_entries(repo: Path):
    entries = ",".join(f'"key {number}":"value {number}"' for number in range(400))
    _commit(repo, {"words.json": "{" + entries + "}\n"})
    _git(repo, "push", "-q", "--no-verify", "origin", "main")
    _commit(repo, {"words.json": "{" + entries.replace('"value 7"', '"Villaverde"') + "}\n"})
    found = _found(repo)
    assert len(found) == 1 and found[0].startswith("words.json:1: a private word")


def test_without_the_private_words_nothing_passes(repo: Path, capsys):
    (repo / "config" / "private_words.local.txt").unlink()
    _commit(repo, {"app.py": "print(1)\n"})
    assert push.main(["--root", str(repo)]) == 1
    assert "private_words.local.txt is missing" in capsys.readouterr().err


def test_a_false_alarm_is_accepted_in_this_clone_only(repo: Path):
    _commit(repo, {"docs/city.md": "Villaverde is a district of Madrid\n"})
    mark = _found(repo)[0].rsplit("[", 1)[1].rstrip("]")
    assert push.main(["--root", str(repo), "--accept", mark]) == 0
    assert _found(repo) == []
    assert _git(repo, "status", "--porcelain").stdout == ""


def test_the_hook_stops_a_real_push_of_any_branch(repo: Path):
    """git push itself, through .githooks/pre-push: refused, nothing arrives; a clean side branch and a deletion pass."""
    _git(repo, "config", "core.hooksPath", str(PROJECT / ".githooks"))
    (repo / "scripts" / "ci").mkdir(parents=True)
    # the release rules have their own tests (tests/unit/app/test_updates.py): here they always agree
    _commit(repo, {"scripts/ci/check_release_notes.py": "raise SystemExit(0)\n"})
    _git(repo, "checkout", "-q", "-b", "side")
    assert _git(repo, "push", "origin", "side", check=False).returncode == 0
    _commit(repo, {"docs/trip.md": "the house of Villaverde\n"})
    for target in ("side", "HEAD:refs/heads/main", "HEAD:refs/heads/new"):
        refused = _git(repo, "push", "origin", target, check=False)
        assert refused.returncode != 0 and "the push is refused" in refused.stderr, target
    assert _git(repo, "ls-remote", "origin", "refs/heads/new").stdout == ""
    assert _git(repo, "push", "origin", "--delete", "side", check=False).returncode == 0
