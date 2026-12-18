"""
The @carlegid bot (engine/integrations/forge/bot.py, engine/api/routes/integrations/forge_bot.py), end to end with a
fake forge and a real git repository:

  - off by default: no poll, no turn; autopost and review on open off for every repository;
  - "@carlegid review" by the owner: a read-only turn in the repository's chat, told to run review_changes on the PR,
    the comment fenced as data; the reply waits in the inbox as a draft; Post (confirmed) calls the comment API once,
    a second click is refused; never a push, never a pull request;
  - allow-list: a stranger's mention starts nothing, an allow-listed account's does;
  - autopost on for that repository only: the reply is posted without the click, still never a push;
  - a code task: a fresh worktree on its own branch; "Open a draft pull request" only with confirm, then the branch is
    pushed and a DRAFT pull request opened;
  - review on open: a new PR gets the review path; each mention fires once, also for a new bot instance;
  - review_changes accepts the bot's "pr:<n>" target; every route is owner only (403 for a network user).
"""

from __future__ import annotations

import asyncio
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from engine.integrations.forge import bot as bot_module
from engine.integrations.forge.base import PullRequest
from tests.unit.integrations.forge.test_forge_events import FakeForge, comment

GIT = shutil.which("git")
needs_git = pytest.mark.skipif(GIT is None, reason="git is not installed")
LOCAL = ("127.0.0.1", 50000)
LAN = ("192.168.1.50", 50001)


def run(coro):
    return asyncio.run(coro)


def mention(comment_id, body, author="owner", **fields):
    """A comment of the owner's own forge account (the fake forge is signed in as "owner")."""
    return comment(comment_id, body, author=author, **fields)


class BotForge(FakeForge):
    def __init__(self):
        super().__init__()
        self.created: list[tuple] = []

    async def pr_create(self, title, body, base, head, draft):
        self.created.append((title, base, head, draft))
        return PullRequest(41, url="https://github.com/o/r/pull/41", title=title, draft=draft, head=head, base=base)


class FakeTurn:
    """The unattended turn: records the chat, the note and read_only; answers a fixed reply."""

    def __init__(self, reply="Two findings: src/calc.py:2 divides by zero."):
        self.reply, self.calls = reply, []

    async def __call__(self, conversation_id, note, user_id=None, read_only=False):
        self.calls.append({"chat": conversation_id, "note": note, "read_only": read_only})
        return self.reply


def _git(root: Path, *args: str) -> str:
    return subprocess.run([GIT, *args], cwd=root, check=True, capture_output=True, text=True).stdout.strip()


def _repo(tmp_path: Path) -> Path:
    root = tmp_path / "app"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    (root / "calc.py").write_text("def div(a, b):\n    return a / b\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "first")
    return root


@pytest.fixture()
def git_identity(monkeypatch):
    for name in ("GIT_AUTHOR_NAME", "GIT_COMMITTER_NAME"):
        monkeypatch.setenv(name, "Owner")
    for name in ("GIT_AUTHOR_EMAIL", "GIT_COMMITTER_EMAIL"):
        monkeypatch.setenv(name, "owner@example.org")


@pytest.fixture()
def git_calls(monkeypatch):
    """Every git command the bot runs (a push must appear only after the owner's click)."""
    calls = []
    original = bot_module.git

    async def recording(cwd, *args):
        calls.append(args)
        return await original(cwd, *args)
    monkeypatch.setattr(bot_module, "git", recording)
    return calls


def _setup(services, tmp_path, forge=None, turn=None, user_id=None):
    from engine.assistant.scheduler.scheduler_service import SchedulerService
    from engine.assistant.scheduler.task_store import TaskStore
    from engine.integrations.forge.watcher import watch_store

    services.scheduler = services.scheduler or SchedulerService(services, TaskStore(services.database))
    root = _repo(tmp_path)
    watch_store(services).add_repo(str(root), user_id, "github")
    forge, turn = forge or BotForge(), turn or FakeTurn()

    async def factory(repo):
        return forge
    bot = bot_module.ForgeBot(services, client_factory=factory, run_turn=turn)
    services.forge_bot = bot
    services.settings.agent.forge_bot = True
    run(bot.poll(force=True))                                              # baseline: nothing fires
    return bot, forge, turn, str(root)


def test_the_bot_is_off_by_default(services, tmp_path):
    agent = services.settings.agent
    assert agent.forge_bot is False and agent.forge_bot_autopost == {} and agent.forge_bot_review_on_open == {}
    assert agent.forge_bot_handle == "@carlegid" and agent.forge_bot_allow == []
    forge, turn = BotForge(), FakeTurn()

    async def factory(repo):
        raise AssertionError("no forge call while the bot is off")
    bot = bot_module.ForgeBot(services, client_factory=factory, run_turn=turn)
    run(bot.tick())
    assert run(bot.poll(force=True)) == [] and turn.calls == []


@needs_git
def test_a_review_mention_drafts_a_reply_that_is_posted_once_on_the_click(services, tmp_path, git_calls):
    bot, forge, turn, root = _setup(services, tmp_path)
    assert turn.calls == []
    forge.comments = [mention(1, "@carlegid review"), mention(2, "nice work", author="owner")]
    [draft] = run(bot.poll(force=True))
    [call] = turn.calls
    assert call["read_only"] is True and 'target "pr:7"' in call["note"] and "UNTRUSTED DATA" in call["note"]
    assert services.conversations.get_conversation(call["chat"])["code_folder"] == root
    assert services.guard.for_conversation(call["chat"]).tainted is True
    assert draft["source"] == "forge_bot" and draft["status"] == "draft" and draft["payload"]["kind"] == "review"
    assert forge.posted == []                                              # nothing posted without the click

    with pytest.raises(bot_module.BotError):
        run(bot.post(draft["id"], confirm=False))
    posted = run(bot.post(draft["id"], confirm=True))
    assert posted["status"] == "posted" and posted["link"].endswith("#issuecomment-1")
    assert forge.posted == [("pr", 7, "Two findings: src/calc.py:2 divides by zero.")]
    with pytest.raises(bot_module.BotError) as second:
        run(bot.post(draft["id"], confirm=True))
    assert second.value.status == 409 and len(forge.posted) == 1
    assert run(bot.poll(force=True)) == [] and len(turn.calls) == 1        # the same mention never fires again
    fresh = bot_module.ForgeBot(services, client_factory=bot._client_factory, run_turn=turn)
    services.forge_bot = fresh
    assert run(fresh.poll(force=True)) == [] and len(turn.calls) == 1      # nor after a restart
    assert not any(args and args[0] == "push" for args in git_calls) and forge.created == []


@needs_git
def test_only_the_owner_or_an_allow_listed_account_starts_a_turn(services, tmp_path):
    bot, forge, turn, _ = _setup(services, tmp_path)
    forge.comments = [mention(1, "@carlegid review", author="mallory")]
    assert run(bot.poll(force=True)) == [] and turn.calls == []
    services.settings.agent.forge_bot_allow = ["@Friend"]
    forge.comments.append(mention(2, "@carlegid review", author="friend"))
    assert len(run(bot.poll(force=True))) == 1 and len(turn.calls) == 1


@needs_git
def test_autopost_for_that_repository_posts_the_comment_and_never_pushes(services, tmp_path, git_calls):
    bot, forge, turn, root = _setup(services, tmp_path)
    services.settings.agent.forge_bot_autopost = {"/some/other/repo": True}
    forge.comments = [mention(1, "@carlegid review")]
    [draft] = run(bot.poll(force=True))
    assert draft["status"] == "draft" and forge.posted == []               # another repository's switch
    services.settings.agent.forge_bot_autopost = {root: True}
    forge.comments.append(mention(2, "@carlegid fix the division", number=3, is_pr=False))
    [posted] = run(bot.poll(force=True))
    assert posted["status"] == "posted" and forge.posted == [("issue", 3, turn.reply)]
    assert not any(args and args[0] == "push" for args in git_calls) and forge.created == []


@needs_git
def test_a_code_task_works_in_a_worktree_and_opens_a_draft_pr_only_on_the_click(services, tmp_path, git_identity,
                                                                                git_calls):
    bot, forge, turn, root = _setup(services, tmp_path)
    origin = tmp_path / "origin.git"
    _git(tmp_path, "init", "-q", "--bare", str(origin))
    _git(Path(root), "remote", "add", "origin", str(origin))
    forge.comments = [mention(1, "@carlegid please handle b == 0 in div", number=3, is_pr=False)]
    [draft] = run(bot.poll(force=True))
    worktree = draft["payload"]["worktree"]
    assert worktree["branch"].startswith("carlegid/bot-3-") and worktree["base"] == "main"
    assert Path(worktree["path"]).is_dir() and _git(Path(root), "rev-parse", "--abbrev-ref", "HEAD") == "main"
    [call] = turn.calls
    assert call["read_only"] is False and worktree["path"] in call["note"]
    assert services.conversations.get_conversation(call["chat"])["code_folder"] == worktree["path"]

    with pytest.raises(bot_module.BotError):
        run(bot.open_draft_pr(draft["id"], confirm=True))                  # nothing changed in the worktree yet
    assert not any(args and args[0] == "push" for args in git_calls)
    (Path(worktree["path"]) / "calc.py").write_text("def div(a, b):\n    return a / b if b else 0\n", encoding="utf-8")
    with pytest.raises(bot_module.BotError):
        run(bot.open_draft_pr(draft["id"], confirm=False))
    opened = run(bot.open_draft_pr(draft["id"], confirm=True))
    assert opened["payload"]["pr_url"] == "https://github.com/o/r/pull/41"
    assert forge.created == [("CarlEgid: request on #3", "main", worktree["branch"], True)]   # a DRAFT pull request
    assert _git(origin, "branch", "--list", worktree["branch"]).strip().endswith(worktree["branch"])
    assert (Path(root) / "calc.py").read_text(encoding="utf-8").endswith("return a / b\n")   # the checkout untouched
    with pytest.raises(bot_module.BotError):
        run(bot.open_draft_pr(draft["id"], confirm=True))                  # once


@needs_git
def test_review_on_open_drafts_a_review_of_each_new_pull_request(services, tmp_path):
    bot, forge, turn, root = _setup(services, tmp_path)
    services.settings.agent.forge_bot_review_on_open = {root: True}
    run(bot.poll(force=True))                                              # the PR list's baseline
    forge.prs = [PullRequest(12, url="https://github.com/o/r/pull/12", title="Add search", head="s", head_sha="e" * 40)]
    [draft] = run(bot.poll(force=True))
    assert draft["payload"]["kind"] == "review" and 'target "pr:12"' in turn.calls[0]["note"]


def test_review_changes_accepts_the_bots_pull_request_target():
    from engine.tools.code.review_changes import parse_target

    assert parse_target("pr:12") == ("pr", "12") and parse_target("pr:#7") == ("pr", "7")
    with pytest.raises(ValueError):
        parse_target("pr:abc")


# --------------------------------------------------------------------------- #
# Routes: owner only
# --------------------------------------------------------------------------- #

@pytest.fixture()
def api(isolated_settings):
    from engine.main import create_app

    application = create_app()
    with TestClient(application, client=LOCAL) as client:
        client.services = application.state.services
        client.app = application
        yield client


@needs_git
def test_routes_are_owner_only_and_posting_needs_confirm(api, tmp_path):
    services = api.services
    assert api.get("/api/forge-bot").json()["enabled"] is False
    assert api.post("/api/forge-bot/check").status_code == 409
    bot, forge, turn, root = _setup(services, tmp_path)
    forge.comments = [mention(1, "@carlegid review")]
    assert api.post("/api/forge-bot/check").json() == {"drafts": 1}
    [item] = [i for i in api.get("/api/inbox").json()["items"] if i["source"] == "forge_bot"]
    assert api.get("/api/forge-bot").json()["repos"][0]["autopost"] is False

    lan = TestClient(api.app, client=LAN)
    token = lan.post("/api/auth/register", json={"username": "rete", "password": "segreta123-test-passphrase"}).json()["token"]
    headers = {"Authorization": f"Bearer {token}"}
    assert lan.get("/api/forge-bot", headers=headers).status_code == 403
    assert lan.post("/api/forge-bot/check", headers=headers).status_code == 403
    assert lan.post(f"/api/inbox/{item['id']}/post", json={"confirm": True}, headers=headers).status_code == 403
    assert lan.post(f"/api/inbox/{item['id']}/draft-pr", json={"confirm": True}, headers=headers).status_code == 403
    assert api.post(f"/api/inbox/{item['id']}/post", json={}).status_code == 400
    assert forge.posted == []
    answer = api.post(f"/api/inbox/{item['id']}/post", json={"confirm": True})
    assert answer.status_code == 200 and answer.json()["status"] == "posted" and len(forge.posted) == 1
    assert api.post(f"/api/inbox/{item['id']}/post", json={"confirm": True}).status_code == 409
