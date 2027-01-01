"""
`carlegid batch` (integrations/cli/carlegid_cli/batch.py, batch_tasks.py) on a fake engine client: no HTTP, no
model, no git (the engine's side is tested in tests/unit/integrations/forge/test_batch_items.py and the routes').

  - the tasks: one prompt per line, JSONL, JSON, YAML, stdin, --issue; a wrong entry named before anything runs;
  - each item: a new chat on the project, a worktree on its own carlegid/batch- branch from the last commit, ONE
    headless turn with the flags of `carlegid run`, one commit; a pull request only with --open-prs and only for an
    item that is done with a commit;
  - permissions: nobody answers here, so a request is DENIED (the item ends "denied", exit 2) unless --yes; a
    destructive action is refused even with --yes;
  - the queue: never more than the engine measured, --jobs lowers it; another item waits while the RAM has no room;
  - Ctrl+C: queued items do not start, running turns are stopped, the summary lists every item and worktree;
  - the batch reported for `carlegid monitor`, and its BATCH line there.
"""

from __future__ import annotations

import io
import json
import sys
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "integrations" / "cli"))

from carlegid_cli import batch, batch_tasks  # noqa: E402
from carlegid_cli.app import main  # noqa: E402
from carlegid_cli.client import EngineError  # noqa: E402
from carlegid_cli.monitor_view import UNICODE  # noqa: E402
from tests.clients.test_cli_monitor import full_snapshot, text  # noqa: E402

COMMIT = {"branch": "", "base": "abc", "commit": "def", "commits": 1, "file_count": 2, "insertions": 5,
          "deletions": 1, "files": [{"path": "calc.py", "insertions": 4, "deletions": 1}],
          "tests": {"status": "passed", "runs": [{"command": "pytest", "ok": True}]}}


class FakeEngine:
    """The routes `carlegid batch` calls, from memory; thread-safe; `turn` scripts each item's events."""

    def __init__(self, jobs=2, ram_fits=10, turn=None, commit=None):
        self.lock = threading.Lock()
        self.calls: list[tuple[str, str, object]] = []
        self.capacity = {"model": "qwen3.5:9b", "model_slots": 1, "jobs": jobs, "ram_fits": ram_fits,
                         "limited_by": ["model"], "ram": {"available_mb": 50865}, "vram": {"free_mb": 1859},
                         "turn_slots": {"max": 3, "running": 0, "free": 3}, "session_container": False}
        self.turn = turn or (lambda body: [{"type": "token", "text": "Fixed."},
                                           {"type": "message_end", "message": {"content": "Fixed calc.py."}},
                                           {"type": "done"}])
        self.commit = commit or COMMIT
        self.created = 0
        self.active = 0
        self.most_active = 0
        self.decisions: list[str] = []
        self.reports: list[dict] = []

    def record(self, method, path, body=None):
        with self.lock:
            self.calls.append((method, path, body))

    def create_conversation(self, model=None, project_id=None):
        with self.lock:
            self.created += 1
            return {"id": f"chat-{self.created}"}

    def set_code_folder(self, conversation_id, folder):
        self.record("PATCH", f"/api/conversations/{conversation_id}", {"code_folder": folder})
        return {}

    def get(self, path):
        self.record("GET", path)
        if path.startswith("/api/coding-batches/capacity"):
            return dict(self.capacity)
        raise EngineError(404, path)

    def post(self, path, body=None):
        self.record("POST", path, body)
        if path.endswith("/worktree"):
            chat = path.split("/")[3]
            return {"active": True, "branch": body["branch"], "path": f"/data/chat_worktrees/{chat}/1/tree"}
        if path.endswith("/issue"):
            return {"number": body["number"], "title": "Sum is wrong", "url": "u",
                    "message": f"Resolve issue #{body['number']} <<<fenced>>>"}
        if path.endswith("/commit"):
            return {**self.commit, "branch": "b"}
        if path.endswith("/pull-request"):
            return {"url": f"https://example.org/pull/{len(self.posted('/pull-request'))}", "number": 1}
        if path.endswith("/stop"):
            return {"stopped": True}
        raise EngineError(404, path)

    def request(self, method, path, body=None, timeout=None):
        self.record(method, path, body)
        if method == "PUT":
            with self.lock:
                self.reports.append(body)
            return {}
        raise EngineError(404, path)

    def stop(self, conversation_id):
        self.record("POST", f"/api/chat/{conversation_id}/stop")
        return True

    def resolve_permission(self, request_id, decision):
        with self.lock:
            self.decisions.append(decision)

    def stream_chat(self, body, path="/api/chat"):
        self.record("POST", path, body)
        with self.lock:
            self.active += 1
            self.most_active = max(self.most_active, self.active)
        try:
            yield from self.turn(body)
        finally:
            with self.lock:
                self.active -= 1

    def posted(self, suffix):
        return [body for method, path, body in self.calls if method == "POST" and path.endswith(suffix)]


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(batch, "TICK_S", 0.005)
    monkeypatch.setattr(batch, "ROOM_EVERY_S", 0.0)


def run_batch(engine, tmp_path, *argv, stdin=""):
    (tmp_path / ".git").mkdir(exist_ok=True)
    out, err = io.StringIO(), io.StringIO()
    code = batch.cmd_batch(engine, parse("batch", "--project", str(tmp_path), *argv), out, err, io.StringIO(stdin))
    return code, out.getvalue(), err.getvalue()


def parse(*argv):
    from carlegid_cli.arguments import build_parser

    return build_parser().parse_args(list(argv))


def tasks_file(tmp_path, name, text):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return str(path)


# --------------------------------------------------------------------------- #
# The tasks
# --------------------------------------------------------------------------- #

def test_every_task_format_and_the_issues():
    lines = batch_tasks.parse("# a comment\nFix the sum\n\nAdd a test for div\n", "tasks.txt")
    assert [t.prompt for t in lines] == ["Fix the sum", "Add a test for div"] and lines[0].title == "Fix the sum"
    jsonl = batch_tasks.parse('"Fix it"\n{"prompt": "Speed up", "title": "Perf"}\n{"issue": "#12"}\n', "t.jsonl")
    assert [(t.prompt, t.title, t.issue) for t in jsonl] == [("Fix it", "Fix it", None), ("Speed up", "Perf", None),
                                                             ("", "", 12)]
    assert [t.prompt for t in batch_tasks.parse('{"tasks": ["a", {"prompt": "b"}]}', "t.json")] == ["a", "b"]
    assert [t.issue for t in batch_tasks.parse("- issue: 3\n- prompt: x\n", "t.yaml")] == [3, None]
    assert [t.prompt for t in batch_tasks.parse('["from", "stdin"]', "stdin")] == ["from", "stdin"]
    loaded = batch_tasks.load(None, ["12,14", "#14 15"], io.StringIO())
    assert [t.issue for t in loaded] == [12, 14, 15]


@pytest.mark.parametrize("text, name, wrong", [
    ('{"prompt": ""}\n', "t.jsonl", "t.jsonl line 1: empty prompt"),
    ("{not json\n", "t.jsonl", "t.jsonl line 1: not valid JSON"),
    ('[{"issue": "x"}]', "t.json", "issue must be a number"),
    ("a: 1\n", "t.yaml", "expected a list of tasks"),
    ("[1]", "t.json", "a task is a prompt"),
])
def test_a_wrong_entry_is_named(text, name, wrong):
    with pytest.raises(ValueError, match=wrong):
        batch_tasks.parse(text, name)


def test_usage_errors_run_nothing(tmp_path):
    engine = FakeEngine()
    assert run_batch(engine, tmp_path)[0] == 2 and engine.calls == []
    code, _, err = run_batch(engine, tmp_path, "--issue", "abc")
    assert code == 2 and "not an issue number: abc" in err
    code, _, err = run_batch(engine, tmp_path, "--issue", "1", "--jobs", "0")
    assert code == 2 and "--jobs must be at least 1" in err
    out, err = io.StringIO(), io.StringIO()
    args = parse("batch", "--project", str(tmp_path / "nogit"), "--issue", "1")
    (tmp_path / "nogit").mkdir()
    assert batch.cmd_batch(engine, args, out, err, io.StringIO()) == 2 and "not a git repository" in err.getvalue()
    assert engine.calls == []


# --------------------------------------------------------------------------- #
# The items
# --------------------------------------------------------------------------- #

def test_each_item_gets_its_chat_worktree_turn_and_commit_and_no_pull_request(tmp_path):
    engine = FakeEngine()
    file = tasks_file(tmp_path, "tasks.txt", "Fix the sum\nAdd a test\n")
    code, out, err = run_batch(engine, tmp_path, file, "--json", "--model", "qwen3.5:9b",
                               "--allowed-tools", "Bash(pytest:*)", "--max-turns", "30")
    assert code == 0, err
    summary = json.loads(out)
    assert summary["counts"] == {"done": 2} and summary["jobs"] == 2 and summary["open_prs"] is False
    first = summary["items"][0]
    assert first["branch"].startswith(f"carlegid/batch-{summary['id']}-1-fix-the-sum")
    assert {item["worktree"] for item in summary["items"]} == {f"/data/chat_worktrees/chat-{n}/1/tree" for n in (1, 2)}
    assert first["file_count"] == 2 and first["tests"]["status"] == "passed" and first["result"] == "Fixed calc.py."
    starts = engine.posted("/worktree")
    assert all(body["from_head"] is True and body["branch"].startswith("carlegid/batch-") for body in starts)
    turns = engine.posted("/api/chat")
    assert len(turns) == 2 and all(t["computer_access"] is True and t["max_steps"] == 30 for t in turns)
    assert turns[0]["permission_rules"] == {"allow": ["Bash(pytest:*)"], "deny": []}
    assert "full_access" not in turns[0] and engine.posted("/pull-request") == []
    assert [body["message"] for body in engine.posted("/commit")] == ["Fix the sum", "Add a test"]
    assert "local branches only" in err and "2 at once" in err


def test_open_prs_opens_one_draft_for_each_done_item_with_a_commit(tmp_path):
    engine = FakeEngine()
    code, out, _ = run_batch(engine, tmp_path, "--issue", "12", "--open-prs")
    assert code == 0
    pull = engine.posted("/pull-request")
    assert pull == [{"confirm": True, "title": "#12 Sum is wrong", "summary": "Fixed calc.py.", "issue": 12}]
    assert engine.posted("/api/chat")[0]["message"] == "Resolve issue #12 <<<fenced>>>"
    assert "https://example.org/pull/1" in out
    nothing = FakeEngine(commit={**COMMIT, "commits": 0, "commit": "", "file_count": 0})
    run_batch(nothing, tmp_path, "--issue", "12", "--open-prs")
    assert nothing.posted("/pull-request") == []


def permission_turn(body):
    yield {"type": "permission_request", "request_id": "r1", "tool": "bash", "summary": "run git push"}
    yield {"type": "message_end", "message": {"content": "Could not push."}}
    yield {"type": "done"}


def test_a_permission_nobody_allowed_is_denied_and_the_item_says_so(tmp_path):
    engine = FakeEngine(turn=permission_turn)
    code, out, err = run_batch(engine, tmp_path, "--issue", "1", "--json")
    assert code == 2 and engine.decisions == ["deny"]
    item = json.loads(out)["items"][0]
    assert item["state"] == "denied" and item["exit_code"] == 2 and engine.posted("/commit")        # still committed
    yes = FakeEngine(turn=permission_turn)
    code, _, err = run_batch(yes, tmp_path, "--issue", "1", "--yes", "--open-prs")
    assert code == 0 and yes.decisions == ["allow_once"] and "--yes approves every permission" in err

    def destructive(body):
        yield {"type": "permission_request", "request_id": "r2", "summary": "rm -rf build",
               "destructive": {"items": [{"title": "Delete 40 files"}]}}
        yield {"type": "done"}

    refused = FakeEngine(turn=destructive)
    assert run_batch(refused, tmp_path, "--issue", "1", "--yes")[0] == 2 and refused.decisions == ["deny"]


def test_a_failed_item_never_stops_the_others(tmp_path):
    def turn(body):
        if body["conversation_id"] == "chat-1":
            yield {"type": "error", "text": "model crashed"}
        yield {"type": "done"}

    engine = FakeEngine(turn=turn, jobs=1)
    code, out, _ = run_batch(engine, tmp_path, "--issue", "1,2", "--json")
    states = [item["state"] for item in json.loads(out)["items"]]
    assert code == 1 and states == ["failed", "done"] and engine.posted("/pull-request") == []


# --------------------------------------------------------------------------- #
# The queue
# --------------------------------------------------------------------------- #

def slow_turn(body):
    time.sleep(0.05)
    yield {"type": "done"}


def test_never_more_than_measured_and_jobs_only_lowers_it(tmp_path):
    engine = FakeEngine(jobs=2, turn=slow_turn)
    run_batch(engine, tmp_path, "--issue", "1,2,3,4,5")
    assert engine.most_active == 2
    one = FakeEngine(jobs=2, turn=slow_turn)
    run_batch(one, tmp_path, "--issue", "1,2,3", "--jobs", "1")
    assert one.most_active == 1
    capped = FakeEngine(jobs=2, turn=slow_turn)
    run_batch(capped, tmp_path, "--issue", "1,2,3", "--jobs", "8", "--session-ram-mb", "4096")
    assert capped.most_active <= 2
    assert "session_ram_mb=4096" in next(path for method, path, _ in capped.calls if "capacity" in path)


def test_no_room_in_the_ram_keeps_the_next_item_waiting(tmp_path):
    engine = FakeEngine(jobs=3, ram_fits=0, turn=slow_turn)
    code, _, _ = run_batch(engine, tmp_path, "--issue", "1,2,3")
    assert code == 0 and engine.most_active == 1                       # one at a time: the RAM measured full


# --------------------------------------------------------------------------- #
# Ctrl+C and the monitor
# --------------------------------------------------------------------------- #

def test_ctrl_c_stops_the_running_turns_and_lists_every_item(tmp_path, monkeypatch):
    release = threading.Event()

    def blocking(body):
        yield {"type": "token", "text": "working"}
        release.wait(5)
        yield {"type": "done"}

    engine = FakeEngine(jobs=1, turn=blocking)
    original_stop = engine.stop

    def stop(conversation_id):
        release.set()                                                   # the engine stops the turn
        return original_stop(conversation_id)

    engine.stop = stop
    real_sleep, pressed = time.sleep, []

    def sleep(seconds):
        if engine.active and not pressed:                              # Ctrl+C once the first turn runs
            pressed.append(True)
            raise KeyboardInterrupt
        real_sleep(seconds)

    monkeypatch.setattr(batch.time, "sleep", sleep)
    code, out, err = run_batch(engine, tmp_path, "--issue", "1,2,3", "--json")
    items = json.loads(out)["items"]
    assert code == 1 and [item["state"] for item in items] == ["stopped", "not_started", "not_started"]
    assert items[0]["worktree"] and items[0]["branch"] and engine.posted("/commit") == []
    assert ("POST", "/api/chat/chat-1/stop", None) in engine.calls and "stopping:" in err
    assert engine.created == 1 and engine.reports[-1]["finished"] is True


def test_the_batch_is_reported_for_the_monitor_and_shown_there(tmp_path):
    def reported_running(body):                                      # ends once the monitor saw it running
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not any(
                r["items"][0]["state"] == "running" for r in list(engine.reports)):
            time.sleep(0.005)
        yield {"type": "done"}

    engine = FakeEngine(turn=reported_running)
    code, out, _ = run_batch(engine, tmp_path, "--issue", "1")
    assert code == 0 and "The worktrees are kept" in out and "/worktree discard" in out
    states = [report["items"][0]["state"] for report in engine.reports]
    assert states[-1] == "done" and "running" in states and engine.reports[-1]["finished"] is True
    batches = [{"id": "20261210-101500-ab12", "state": "running", "jobs": 2, "total": 5,
                "counts": {"done": 2, "running": 2, "failed": 1},
                "items": [{"n": 3, "state": "running", "branch": "carlegid/batch-x-3-fix"}]}]
    screen = text(full_snapshot(batches=batches))
    line = next(row for row in screen.splitlines() if row.startswith("BATCH"))
    assert "20261210-101500-ab12" in line and "3/5 ended" in line and "2 at once" in line and "1 failed" in line
    assert "#3 running carlegid/batch-x-3-fix" in screen
    assert "BATCH" not in text(full_snapshot()) and UNICODE


def test_the_command_line_reaches_the_batch(tmp_path, monkeypatch):
    seen = {}
    monkeypatch.setattr(batch, "cmd_batch", lambda client, args, out, err, stdin: seen.setdefault("args", args) and 0)
    assert main(["batch", "--issue", "3", "--engine", "http://127.0.0.1:9"], stdout=io.StringIO(),
                stderr=io.StringIO()) == 0
    assert seen["args"].issues == ["3"] and seen["args"].open_prs is False
