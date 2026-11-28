"""
What a remote agent task posts back (engine/integrations/channels/task_report.py): the report shortened at a
paragraph with a closed code block, the forge link that only opens the pull-request form, and the branch / changed
files of the project's git repository (read-only git commands, nothing when nothing changed).
"""

from __future__ import annotations

import shutil
import subprocess

import pytest

from engine.integrations.channels.task_report import change_summary, pull_request_link, shorten_report


def test_short_reports_stay_and_long_ones_are_cut_at_a_paragraph():
    assert shorten_report("  All green.  ", 100, "chat") == "All green."
    text = "Intro paragraph.\n\n```python\n" + "x = 1\n" * 200 + "```\n\nTail."
    short = shorten_report(text, 300, "Tasks from Slack")
    assert len(short) <= 300 + 4 and short.startswith("Intro paragraph.") and 'chat "Tasks from Slack"' in short
    one_block = shorten_report("word " * 500, 300, "c")
    assert len(one_block) <= 300 and one_block.startswith("word word")
    fenced = shorten_report("```\n" + "line\n" * 300, 300, "c")
    assert fenced.count("```") % 2 == 0                           # a cut code block is closed again


@pytest.mark.parametrize("remote, link", [
    ("git@github.com:acme/app.git", "https://github.com/acme/app/compare/main...fix/login?expand=1"),
    ("https://github.com/acme/app", "https://github.com/acme/app/compare/main...fix/login?expand=1"),
    ("https://gitlab.example.org/acme/app.git",
     "https://gitlab.example.org/acme/app/-/merge_requests/new?merge_request%5Bsource_branch%5D=fix/login"
     "&merge_request%5Btarget_branch%5D=main"),
    ("https://bitbucket.org/acme/app.git", ""),
    ("", ""),
])
def test_pull_request_links_only_open_the_form(remote, link):
    assert pull_request_link(remote, "fix/login", "main") == link


def _git(folder, *args):
    subprocess.run(["git", "-C", str(folder), *args], check=True, capture_output=True,
                   env={"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.org", "GIT_COMMITTER_NAME": "t",
                        "GIT_COMMITTER_EMAIL": "t@example.org", "HOME": str(folder), "PATH": "/usr/bin:/bin"})


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
def test_change_summary_of_a_repository(tmp_path):
    assert change_summary(None) == "" and change_summary(tmp_path) == ""          # no repository
    _git(tmp_path, "init", "-q", "-b", "main")
    (tmp_path / "app.py").write_text("print(1)\n")
    _git(tmp_path, "add", "app.py")
    _git(tmp_path, "commit", "-q", "-m", "first")
    assert change_summary(tmp_path) == ""                                         # nothing changed
    _git(tmp_path, "remote", "add", "origin", "git@github.com:acme/app.git")
    _git(tmp_path, "checkout", "-q", "-b", "fix/login")
    (tmp_path / "app.py").write_text("print(2)\n")
    _git(tmp_path, "commit", "-q", "-am", "fix")
    (tmp_path / "notes.md").write_text("todo\n")
    summary = change_summary(tmp_path)
    assert "branch fix/login" in summary and "notes.md" in summary
    assert "https://github.com/acme/app/compare/main...fix/login?expand=1" in summary
