"""
`carlegid update` with CarlEgid running (integrations/cli/carlegid_cli/update_engine.py): the engine's own update is
asked and followed to its end through the restart, its refusals and its way back are told, and None (update the folder
directly) only when the engine cannot be asked. A fake client: no engine, no network.
"""

from __future__ import annotations

import io
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "integrations" / "cli"))
from carlegid_cli import update_engine  # noqa: E402
from carlegid_cli.client import EngineError  # noqa: E402


class Client:
    """check: the check's answer; states: the update's states in order (an exception is raised)."""

    def __init__(self, check=None, states=(), apply=None):
        self.check = {"head": "aaa", "remote_head": "bbb", "can_update": True, **(check or {})}
        self.states, self.applied, self.error = list(states), [], apply

    def post(self, path, body=None):
        if isinstance(self.error, EngineError) and path.endswith("/check"):
            raise self.error
        return self.check

    def request(self, method, path, body=None, timeout=None):
        if isinstance(self.error, Exception):
            raise self.error
        self.applied.append(body)
        return {"state": "waiting", "waiting_for": ["a chat turn is running (c1)"], "backup": "backup-1.zip"}

    def get(self, path):
        state = self.states.pop(0)
        if isinstance(state, Exception):
            raise state
        return {"apply": state}


def _hand_over(client, clock=None):
    out, err = io.StringIO(), io.StringIO()
    ticks = iter(range(10 ** 6))
    code = update_engine.hand_over(client, "aaa", "bbb", out, err, sleep=lambda _s: None,
                                   clock=clock or (lambda: next(ticks)))
    return code, out.getvalue(), err.getvalue()


def test_the_engine_updates_itself_and_is_followed_through_its_restart():
    gone = EngineError(0, "not reachable")
    client = Client(states=[{"state": "stopping"}, gone, gone, {"state": "starting"},
                            {"state": "done", "running_version": "G:001.0002"}])
    code, out, err = _hand_over(client)
    assert code == 0 and not err and client.applied == [{"target": "bbb"}]
    assert "Backup: backup-1.zip" in out and "a chat turn is running (c1)" in out
    assert "CarlEgid G:001.0002 is running" in out


def test_an_undone_update_says_why():
    undone = {"state": "rolled_back", "error": {"text": "The update was undone (the new version did not start)"}}
    code, _, err = _hand_over(Client(states=[undone]))
    assert code == 1 and "rolled_back" in err and "was undone" in err


@pytest.mark.parametrize("client", [
    Client(check={"can_update": False, "blockers": [{"text": "a changed file"}]}),
    Client(apply=EngineError(409, "The safety backup before the update failed: disk full"))])
def test_a_refusal_of_the_engine_is_final(client):
    if client.error is not None:
        client.post = lambda path, body=None: client.check
    code, _, err = _hand_over(client)
    assert code == 1 and "not updated" in err and ("a changed file" in err or "disk full" in err)


@pytest.mark.parametrize("client", [
    Client(check={"head": "another"}), Client(check={"remote_head": "another"}),
    Client(apply=EngineError(0, "not reachable")), Client(apply=EngineError(401, "sign in"))])
def test_an_engine_that_cannot_be_asked_leaves_the_folder_to_the_command(client):
    code, out, err = _hand_over(client)
    assert code is None and not err and "directly" in out and not client.applied


def test_an_engine_that_never_comes_back_is_not_waited_for_ever():
    ticks = iter(range(0, 10 ** 7, 400))
    code, _, err = _hand_over(Client(states=[EngineError(0, "gone")] * 9), clock=lambda: next(ticks))
    assert code == 1 and "has not answered" in err
