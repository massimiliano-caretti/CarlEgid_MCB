"""
scripts/ci/check_privacy.py (TODO_LIST L6.2) on throw-away git repositories: the hardware body's paths, the
.gitignore safeguard, tracked env files, secrets (masked, with the accepted baseline) and the owner's e-mail in file
contents; commit metadata and untracked files are never flagged. The secrets are built at run time, so this file
holds none.
"""

from __future__ import annotations

import importlib
import subprocess
import sys
from pathlib import Path

import pytest

PROJECT = Path(__file__).resolve().parents[2]
EMAIL = "owner.person@example.org"
TOKEN = "ghp_" + "Zx81Kq" * 6                       # a GitHub-shaped token, assembled here
OTHER_TOKEN = "ghp_" + "Pw47Lm" * 6


def _module():
    """Imported by its own name: the parallel scan sends its worker function to the subprocesses by that name."""
    folder = str(PROJECT / "scripts" / "ci")
    if folder not in sys.path:
        sys.path.insert(0, folder)
    return importlib.import_module("check_privacy")


privacy = _module()


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, text=True)


def _commit(root: Path, files: dict[str, str], force: tuple[str, ...] = ()) -> None:
    for relative, content in files.items():
        (root / relative).parent.mkdir(parents=True, exist_ok=True)
        (root / relative).write_text(content, encoding="utf-8")
    _git(root, "add", "-A")
    if force:
        _git(root, "add", "-f", *force)
    _git(root, "commit", "-q", "-m", "change", "--allow-empty")


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q")
    (tmp_path / "no_excludes").write_text("", encoding="utf-8")
    _git(root, "config", "core.excludesFile", str(tmp_path / "no_excludes"))     # no global ignore rules
    _git(root, "config", "user.name", "Owner Person")
    _git(root, "config", "user.email", EMAIL)                                    # authorship: never a leak
    _commit(root, {".gitignore": "/CarlEgid_corpo/\n.env\n", "engine/app.py": "print('hello')\n"})
    return root


def _problems(root: Path, tmp_path: Path, **options) -> list[str]:
    return privacy.check(root, baseline=tmp_path / "baseline.json", workers=1, **options)


def test_clean_repository_passes(repo: Path, tmp_path: Path):
    assert _problems(repo, tmp_path) == []


def test_tracked_body_paths_are_flagged_without_being_read(repo: Path, tmp_path: Path):
    _commit(repo, {"CarlEgid_corpo/wiring.md": f"{TOKEN}\n", "docs/Electronic_Nose_build.md": f"{TOKEN}\n"},
            force=("CarlEgid_corpo/wiring.md",))
    assert sorted(_problems(repo, tmp_path)) == ["private body path is tracked: CarlEgid_corpo/wiring.md",
                                                 "private body path is tracked: docs/Electronic_Nose_build.md"]
    assert privacy.scan_contents(repo, ["CarlEgid_corpo/wiring.md"], workers=1) == []      # never opened


def test_gitignore_must_exclude_the_body_folder(repo: Path, tmp_path: Path):
    _commit(repo, {".gitignore": ".env\n"})
    assert _problems(repo, tmp_path) == [".gitignore no longer excludes CarlEgid_corpo/"]
    _commit(repo, {".gitignore": "CarlEgid_corpo\n"})                           # any rule that ignores it is fine
    assert _problems(repo, tmp_path) == []


def test_an_installations_data_is_flagged_wherever_it_is(repo: Path, tmp_path: Path):
    private = ["data/artifacts/a1/index.html", "data/uploads/photo.png", "backup/chat_history.sqlite3", "x/chats.db-wal",
               "engine.log", "config/settings.local.yaml", "CLAUDE.local.md"]
    fine = ["config/settings.local.example.yaml", "engine/food/data/recipes.json", "docs/catalog.md", "tests/dialog.py"]
    _commit(repo, dict.fromkeys(private + fine, "x\n"), force=tuple(private))
    found = [problem for problem in _problems(repo, tmp_path) if "personal data" in problem]
    assert sorted(problem.rsplit(": ", 1)[1] for problem in found) == sorted(private)


def test_tracked_env_files_are_flagged_templates_are_not(repo: Path, tmp_path: Path):
    _commit(repo, {".env.example": "API_TOKEN=\n", "config/secrets.yaml": "a: 1\n"})
    assert _problems(repo, tmp_path) == ["env or secrets file is tracked: config/secrets.yaml"]


def test_secret_is_flagged_masked_and_accepted_by_the_baseline(repo: Path, tmp_path: Path, capsys):
    _commit(repo, {"engine/client.py": f'HEADERS = {{"Authorization": "token {TOKEN}"}}\n'})
    found = _problems(repo, tmp_path)
    assert len(found) == 1 and found[0].startswith("engine/client.py:1: github_token (")
    assert TOKEN not in found[0] and TOKEN[4:] not in found[0]

    assert _problems(repo, tmp_path, update_baseline=True) == []                 # reviewed and accepted
    assert TOKEN not in (tmp_path / "baseline.json").read_text(encoding="utf-8")
    assert _problems(repo, tmp_path) == []

    _commit(repo, {"engine/other.py": f'KEY = "{OTHER_TOKEN}"\n'})               # a new secret is not covered
    assert [p.split(":")[0] for p in _problems(repo, tmp_path)] == ["engine/other.py"]
    capsys.readouterr()
    code = privacy.main(["--root", str(repo), "--baseline", str(tmp_path / "baseline.json"), "--workers", "2"])
    output = capsys.readouterr().out
    assert code == 1 and "engine/other.py:1: github_token" in output and OTHER_TOKEN not in output


def test_private_key_block_is_flagged(repo: Path, tmp_path: Path):
    block = "-----BEGIN " + "OPENSSH PRIVATE KEY-----\nb3BlbnNzaC1rZXktdjEAAAAA\n-----END " + "OPENSSH PRIVATE KEY-----\n"
    _commit(repo, {"deploy/id_ed25519": block})
    found = _problems(repo, tmp_path)
    assert len(found) == 1 and "private_key" in found[0] and "b3BlbnNzaC1rZXktdjEAAAAA" not in found[0]


def test_owner_email_in_contents_is_flagged_not_in_authorship(repo: Path, tmp_path: Path):
    assert _problems(repo, tmp_path) == []                                       # only the commits carry it
    _commit(repo, {"docs/contact.md": f"Write to {EMAIL.upper()} for help\n"})
    found = _problems(repo, tmp_path)
    assert found == ["docs/contact.md:1: the owner's e-mail address"]
    assert EMAIL not in found[0]


def test_untracked_and_ignored_files_are_not_checked(repo: Path, tmp_path: Path):
    (repo / ".env").write_text(f"GITHUB_TOKEN={TOKEN}\n", encoding="utf-8")       # ignored
    (repo / "notes.txt").write_text(f"{TOKEN} {EMAIL}\n", encoding="utf-8")       # untracked
    assert _problems(repo, tmp_path) == []

