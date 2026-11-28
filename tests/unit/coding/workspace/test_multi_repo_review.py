"""
T47: diffs of every repository a turn touched (the open project and the /add-dir folders) and inline review comments.

  - engine/coding/workspace/repo_changes.py: one section per repository with branch, status, prefix and diff;
  - the delivery report carries the sections and per-repository undo commands (`git -C` beside the project);
  - the git tools: no `repo` = every open repository; an added folder by its name; an absolute path picks its repo;
  - the review on demand diffs the added folders' repositories too, each returned apart;
  - "review_comments" cards: validated, stored on the user message, read by the model as "[Review comments]" lines;
  - through the real ChatRunner: turn 1 edits both repositories -> the card has both diffs; turn 2 carries comments
    -> the model's request has the block; turn 3 still works and still sees it (stored with the message).
"""

from __future__ import annotations

import asyncio
import os
import shutil
import subprocess

import pytest

from tests.unit.agents.loop.test_tools_turns import MODEL, drain, offline_runner, tool_call
from tests.unit.coding.workspace.test_agent_web_hooks import make_context

needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")
GIT_ENV = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@t"}


def make_repo(folder, branch: str, files: dict[str, str]):
    folder.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", "-b", branch], cwd=folder, check=True, env=GIT_ENV)
    for name, text in files.items():
        (folder / name).write_text(text, encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=folder, check=True, env=GIT_ENV)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=folder, check=True, env=GIT_ENV)
    return folder.resolve()


def two_repos(tmp_path):
    main = make_repo(tmp_path / "app", "main", {"calc.py": "def add(a, b):\n    return a + b\n"})
    lib = make_repo(tmp_path / "libfoo", "feature/x", {"util.py": "X = 1\n"})
    return main, lib


# --------------------------------------------------------------------------- #
# Sections per repository
# --------------------------------------------------------------------------- #

@needs_git
def test_one_section_per_repository_with_branch_status_and_diff(tmp_path):
    from engine.coding.workspace.repo_changes import open_repositories, repo_sections

    main, lib = two_repos(tmp_path)
    loose = tmp_path / "notes"
    loose.mkdir()
    (main / "calc.py").write_text("def add(a, b):\n    return a + b\n\ndef sub(a, b):\n    return a - b\n")
    (lib / "util.py").write_text("X = 2\n")
    (lib / "new.py").write_text("Y = 3\n")
    (loose / "todo.txt").write_text("call\n")
    changes = [(main / "calc.py", "def add(a, b):\n    return a + b\n"), (lib / "util.py", "X = 1\n"),
               (lib / "new.py", None), (loose / "todo.txt", None), (main / "same.txt", None)]

    sections = repo_sections(changes, main, (lib, loose))

    assert [s["name"] for s in sections] == ["app", "libfoo", "notes"]
    app, foo, notes = sections
    assert app["project"] and app["git"] and app["branch"] == "main" and app["prefix"] == ""
    assert app["files"] == ["calc.py"] and app["status"] == {"staged": 0, "modified": 1, "untracked": 0}
    assert "+def sub(a, b):" in app["diff"] and (app["added"], app["removed"]) == (3, 0)
    assert foo["branch"] == "feature/x" and foo["prefix"] == f"{lib}/" and not foo["project"]
    assert foo["files"] == ["util.py", "new.py"] and foo["status"] == {"staged": 0, "modified": 1, "untracked": 1}
    assert "-X = 1" in foo["diff"] and "+Y = 3" in foo["diff"]
    assert not notes["git"] and notes["branch"] == "" and notes["status"] is None and notes["files"] == ["todo.txt"]
    assert open_repositories(main, (lib, loose, lib)) == [main, lib]


@needs_git
def test_delivery_report_carries_both_repositories_and_their_undo(tmp_path):
    from types import SimpleNamespace

    from engine.agents.review.delivery import build_report
    from engine.agents.review.evidence_port import TurnEvidence

    main, lib = two_repos(tmp_path)
    (main / "calc.py").write_text("def add(a, b):\n    return a + b + 0\n")
    (lib / "util.py").write_text("X = 2\n")
    (lib / "made.py").write_text("Z = 1\n")
    changes = [(main / "calc.py", "def add(a, b):\n    return a + b\n"), (lib / "util.py", "X = 1\n"),
               (lib / "made.py", None)]
    services = SimpleNamespace(checkpoints=SimpleNamespace(turn_changes=lambda cid: changes, list=lambda cid: []),
                               working_memory=SimpleNamespace(get=lambda cid: ""))
    loop = SimpleNamespace(modified_files=[p for p, _ in changes], requirements=None, tool_log=[], tool_outputs=[],
                           turn_review=SimpleNamespace(evidence=TurnEvidence(edits=1), findings=[], skipped=[],
                                                       sent_to_fix=set()))
    context = SimpleNamespace(conversation_id="c", project_root=main, code_root=main, extra_roots=(lib,))

    report = build_report(services, loop, context, "Change both")

    assert [r["name"] for r in report["repos"]] == ["app", "libfoo"]
    assert [f["path"] for f in report["files"]] == ["calc.py", f"{lib}/util.py", f"{lib}/made.py"]
    commands = report["undo"]["commands"]
    assert "git restore -- calc.py" in commands
    assert f"git -C {lib} restore -- util.py" in commands and f"rm {lib}/made.py" in commands


# --------------------------------------------------------------------------- #
# Git tools with several repositories open
# --------------------------------------------------------------------------- #

@needs_git
def test_git_tools_cover_every_open_repository_and_take_an_added_folder_by_name(services, tmp_path):
    from engine.tools.git.git import GitDiffTool, GitStatusTool

    main, lib = two_repos(tmp_path)
    (main / "calc.py").write_text("changed = True\n")
    (lib / "util.py").write_text("X = 99\n")
    context, _ = make_context(services, project_root=main, extra_roots=(lib,))

    status = asyncio.run(GitStatusTool().run({}, context)).output
    assert f"=== {main} ===" in status and f"=== {lib} ===" in status and "## feature/x" in status
    both = asyncio.run(GitDiffTool().run({}, context)).output
    assert "+changed = True" in both and "+X = 99" in both
    by_name = asyncio.run(GitDiffTool().run({"repo": "libfoo"}, context)).output
    assert "+X = 99" in by_name and "changed = True" not in by_name
    by_path = asyncio.run(GitDiffTool().run({"path": str(lib / "util.py")}, context)).output
    assert "+X = 99" in by_path
    only_project = asyncio.run(GitStatusTool().run({"repo": "."}, context)).output
    assert "===" not in only_project and "calc.py" in only_project and "util.py" not in only_project
    # One repository open: exactly as before (no headings)
    alone, _ = make_context(services, project_root=main)
    assert "===" not in asyncio.run(GitStatusTool().run({}, alone)).output


@needs_git
def test_review_on_demand_diffs_the_added_folders_too(services, tmp_path):
    from engine.coding.strategies.review_on_demand import repositories_diff

    main, lib = two_repos(tmp_path)
    (main / "calc.py").write_text("changed = True\n")
    (lib / "util.py").write_text("X = 5\n")
    (lib / "extra.py").write_text("NEW = 1\n")
    conversation = {"extra_folders": [str(lib)]}

    diff, repos = repositories_diff(main, conversation, 100_000)

    assert [r["name"] for r in repos] == ["app", "libfoo"] and repos[1]["branch"] == "feature/x"
    assert "b/calc.py" in diff and "b/../libfoo/util.py" in diff and "b/../libfoo/extra.py" in diff
    assert repos[0]["status"]["modified"] == 1 and repos[1]["status"]["untracked"] == 1


# --------------------------------------------------------------------------- #
# Review comments cards
# --------------------------------------------------------------------------- #

def test_review_comments_card_is_validated_and_read_by_the_model_as_a_block():
    from engine.integrations.channels.cards import MAX_REVIEW_COMMENTS, sanitize_user_cards
    from engine.llm.context.context_builder import describe_attachment_reference

    comments = [{"path": "calc.py", "line": 2, "text": "  use   a constant  "},
                {"path": "", "line": 3, "text": "no path"}, {"path": "a.py", "line": "x", "text": "bad line"},
                {"path": "a.py", "line": 0, "text": "zero"}, "garbage",
                {"path": "/r/lib/util.py", "line": "7", "text": "rename X"}]
    cards = sanitize_user_cards([{"kind": "review_comments", "comments": comments},
                                 {"kind": "review_comments", "comments": [{"path": "b.py", "line": 1, "text": "dup"}]}])
    assert len(cards) == 1
    card = cards[0]
    assert card["kind"] == "review_comments" and card["id"] and "path" not in card
    assert card["comments"] == [{"path": "calc.py", "line": 2, "text": "use a constant"},
                                {"path": "/r/lib/util.py", "line": 7, "text": "rename X"}]
    assert describe_attachment_reference(card) == "[Review comments]\n- calc.py:2: use a constant\n- /r/lib/util.py:7: rename X"
    many = sanitize_user_cards([{"kind": "review_comments", "comments": [{"path": "a", "line": 1, "text": "t"}] * 99}])
    assert len(many[0]["comments"]) == MAX_REVIEW_COMMENTS
    assert sanitize_user_cards([{"kind": "review_comments", "comments": [{"path": "a", "line": 1, "text": " "}]}]) == []


# --------------------------------------------------------------------------- #
# Through the real ChatRunner: three turns
# --------------------------------------------------------------------------- #

@needs_git
def test_chat_runner_card_has_both_repositories_then_comments_reach_the_model(services, tmp_path):
    from engine.agents.chat.runner import ChatTurnRequest
    from engine.coding.workspace.added_folders import add_folder

    main, lib = two_repos(tmp_path)
    runner, fake = offline_runner(services)

    async def select(*args, **kwargs):
        return [services.tools.get(n) for n in ("read_file", "write_file")]

    services.tool_selector.select = select
    comments = [{"path": "calc.py", "line": 2, "text": "keep the old name"},
                {"path": f"{lib}/util.py", "line": 1, "text": "make it 3"}]
    block = f"[Review comments]\n- calc.py:2: keep the old name\n- {lib}/util.py:1: make it 3"

    async def scenario():
        chat = services.conversations.create_conversation(model=MODEL)
        cid = chat["id"]
        services.conversations.update_conversation(cid, code_folder=str(main))
        add_folder(services, services.conversations.get_conversation(cid), str(lib), None)
        services.permissions.set_full_access(cid, True)

        def request(message, cards=()):
            return ChatTurnRequest(conversation_id=cid, message=message, model=MODEL, language="en",
                                   verification="off", cards=list(cards))

        fake.scripts = [tool_call("read_file", path="calc.py"), tool_call("read_file", path=str(lib / "util.py")),
                        tool_call("write_file", path="calc.py", content="def add(a, b):\n    return b + a\n"),
                        tool_call("write_file", path=str(lib / "util.py"), content="X = 2\n"),
                        {"message": {"content": "Changed both."}, "done": True}]
        first = await drain(runner.stream_turn(request("Change calc.py and the lib's util.py")))
        seen = len(fake.requests)
        fake.scripts = [{"message": {"content": "I will apply your comments."}, "done": True}]
        second = await drain(runner.stream_turn(request("See my comments", [{"kind": "review_comments",
                                                                              "comments": comments}])))
        turn_2 = fake.requests[seen:]
        seen = len(fake.requests)
        fake.scripts = [{"message": {"content": "Still here."}, "done": True}]
        third = await drain(runner.stream_turn(request("Anything else?")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return cid, first, second, third, turn_2, fake.requests[seen:]

    cid, first, second, third, turn_2, turn_3 = asyncio.run(scenario())
    assert first[-1]["type"] == "done" and second[-1]["type"] == "done" and third[-1]["type"] == "done"
    messages = services.conversations.list_messages(cid)
    reports = [a for m in messages if m["role"] == "assistant" for a in m.get("attachments") or []
               if a.get("kind") == "delivery_report"]
    assert len(reports) == 1
    repos = reports[0]["repos"]
    assert [(r["name"], r["branch"], r["files"]) for r in repos] == [("app", "main", ["calc.py"]),
                                                                     ("libfoo", "feature/x", ["util.py"])]
    assert "+    return b + a" in repos[0]["diff"] and "+X = 2" in repos[1]["diff"] and repos[1]["prefix"] == f"{lib}/"
    # Turn 2: the comments are on the user message (chips on reload) and the model reads the block
    user_2 = [m for m in messages if m["role"] == "user"][1]
    stored = [a for a in user_2["attachments"] if a.get("kind") == "review_comments"]
    assert len(stored) == 1 and stored[0]["comments"][1] == {"path": f"{lib}/util.py", "line": 1, "text": "make it 3"}
    sent = "\n".join(str(m.get("content")) for m in turn_2[0]["messages"] if m["role"] == "user")
    assert block in sent
    # Turn 3: a normal turn; the earlier message still carries the same block (stable history)
    assert turn_3 and block in "\n".join(str(m.get("content")) for m in turn_3[0]["messages"] if m["role"] == "user")
