"""
GRK-02: the tour of a change (engine/agents/review/tour.py, agent.delivery_tour). On a real git repository changed
like a turn changes it: the groups follow the import / call links and the file kinds, each group opens exactly its
hunks (the right file, the right line ranges, nothing of another group) and lists the tests covering it with what the
evidence says; base and head commit come from the reflog; a newer delivery of the same chat marks the earlier tour
superseded; with the setting off the report is exactly as before.
"""

from __future__ import annotations

import asyncio
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

from engine.agents.review import delivery, tour
from engine.agents.review.evidence_port import TestRun
from engine.coding.verification import impact
from engine.coding.workspace.repo_changes import repo_sections

ORIGINALS = {
    "pkg/__init__.py": "",
    "pkg/core.py": "def compute_total(items):\n    return sum(items)\n\n\ndef unused():\n    return 0\n",
    "pkg/api.py": "from pkg.core import compute_total\n\n\ndef handler(items):\n    return compute_total(items)\n",
    "web/app.js": "function renderTotal(value) {\n  return String(value);\n}\n",
    "web/view.js": "const title = 'Total';\n",
    "tests/test_core.py": "from pkg.core import compute_total\n\n\ndef test_total():\n    assert compute_total([1, 2]) == 3\n",
    "README.md": "# Demo\n",
    "settings.yaml": "debug: false\n",
}
CHANGED = {
    "pkg/core.py": "def compute_total(items, tax=0):\n    return sum(items) * (1 + tax)\n\n\ndef unused():\n    return 0\n",
    "pkg/api.py": "from pkg.core import compute_total\n\n\ndef handler(items):\n    return compute_total(items, tax=0.2)\n",
    "web/app.js": "function renderTotal(value) {\n  return `${value} EUR`;\n}\n",
    "web/view.js": "const title = 'Total';\nconst shown = renderTotal(3);\n",
    "README.md": "# Demo\n\nTotals now include the tax.\n",
    "settings.yaml": "debug: true\n",
}


def _git(root: Path, *args: str, when: int = 1_700_000_000) -> str:
    env = {**os.environ, "GIT_AUTHOR_DATE": f"@{when} +0000", "GIT_COMMITTER_DATE": f"@{when} +0000",
           "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@example.invalid"}
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, env=env, check=True).stdout


def _project(tmp_path: Path) -> tuple[Path, list[dict]]:
    root = tmp_path / "proj"
    for name, text in ORIGINALS.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    _git(root, "init", "-q")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "base")
    for name, text in CHANGED.items():
        (root / name).write_text(text)
    changes = [(root / name, ORIGINALS[name]) for name in CHANGED]
    return root, repo_sections(changes, root)


def _evidence(**fields):
    base = {"test_runs": [TestRun(ok=True, passed=1, after_last_edit=True, full_suite=True)], "test_selection": {},
            "static": {"problems": [{"tool": "ruff", "file": "pkg/api.py", "line": 5, "code": "E501", "message": "long"}]}}
    return SimpleNamespace(**{**base, **fields})


def _group_of(built: dict, path: str) -> dict:
    return next(group for group in built["groups"] if path in group["files"])


def test_hunks_are_parsed_with_their_line_ranges():
    diff = "--- a/x.py\n+++ b/x.py\n@@ -1,2 +1,3 @@\n a\n-b\n+c\n+d\n@@ -10 +11,2 @@\n z\n+y"
    files = tour.parse_diff(diff)
    assert [f["path"] for f in files] == ["x.py"]
    assert [(h["old"], h["new"]) for h in files[0]["hunks"]] == [([1, 2], [1, 3]), ([10, 1], [11, 2])]
    assert files[0]["hunks"][1]["lines"] == ["@@ -10 +11,2 @@", " z", "+y"]


def test_groups_follow_imports_calls_and_kinds(tmp_path):
    root, sections = _project(tmp_path)
    built = tour.build(sections, root, _evidence(), [], started=None)
    python = _group_of(built, "pkg/core.py")
    assert python["kind"] == "dependency" and python["files"] == ["pkg/core.py", "pkg/api.py"]   # imported first
    assert python["anchor"] == "pkg/core.py" and python["folder"] == "pkg"
    assert {"from": "pkg/api.py", "to": "pkg/core.py", "via": "import", "name": ""} in python["links"]
    web = _group_of(built, "web/view.js")
    assert web["kind"] == "dependency" and set(web["files"]) == {"web/app.js", "web/view.js"}
    assert web["links"] == [{"from": "web/view.js", "to": "web/app.js", "via": "call", "name": "renderTotal"}]
    docs, config = _group_of(built, "README.md"), _group_of(built, "settings.yaml")
    assert (docs["kind"], docs["file_kind"], config["file_kind"]) == ("files", "docs", "config")
    assert [g["id"] for g in built["groups"]] == [f"g{n}" for n in range(1, len(built["groups"]) + 1)]
    files = [name for group in built["groups"] for name in group["files"]]
    assert sorted(files) == sorted(CHANGED)                                   # every file once, in one group


def test_each_group_opens_exactly_its_own_diff(tmp_path):
    root, sections = _project(tmp_path)
    built = tour.build(sections, root, _evidence(), [], started=None)
    for group in built["groups"]:
        heads = [line[6:] for line in group["diff"].splitlines() if line.startswith("+++ b/")]
        assert heads == group["files"]                                         # its files, no other group's
        assert {hunk["file"] for hunk in group["hunks"]} == set(group["files"])
    python = _group_of(built, "pkg/api.py")
    api = next(h for h in python["hunks"] if h["file"] == "pkg/api.py")
    assert api["new"][0] <= 5 < api["new"][0] + api["new"][1] and api["symbol"] == "handler"
    assert (api["added"], api["removed"]) == (1, 1)
    assert "+    return compute_total(items, tax=0.2)" in python["diff"] and "EUR" not in python["diff"]


def test_tests_and_checks_follow_the_group(tmp_path):
    root, sections = _project(tmp_path)
    built = tour.build(sections, root, _evidence(), [], started=None)
    python = _group_of(built, "pkg/core.py")
    assert python["tests"] == [{"test": "tests/test_core.py", "reason": "named after pkg/core.py", "status": "passed"}]
    assert python["checks"][0]["kind"] == "static" and python["checks"][0]["file"] == "pkg/api.py"
    assert _group_of(built, "README.md")["tests"] == [] and _group_of(built, "README.md")["checks"] == []
    failing = _evidence(test_runs=[TestRun(ok=False, failed=1, after_last_edit=True, full_suite=True,
                                           failing=["tests/test_core.py::test_total"])])
    assert tour.build(sections, root, failing, [])["groups"][0]["tests"][0]["status"] == "failed"
    stale = _evidence(test_runs=[TestRun(ok=True, passed=1, after_last_edit=False, full_suite=True)])
    assert tour.test_status("tests/test_core.py", stale) == "stale"
    assert tour.test_status("tests/test_core.py", _evidence(test_runs=[])) == "not_run"
    targeted = _evidence(test_runs=[TestRun(ok=True, passed=1, after_last_edit=True, full_suite=False)],
                         test_selection={"tests/test_core.py": "imports pkg/core.py"})
    assert tour.test_status("tests/test_core.py", targeted) == "passed"
    assert tour.test_status("tests/test_other.py", targeted) == "not_run"


def test_tests_by_file_keeps_select_tests_whole(tmp_path):
    root, _ = _project(tmp_path)
    per_file = impact.tests_by_file(root, ["pkg/core.py", "pkg/api.py", "tests/test_core.py"])
    assert per_file["pkg/core.py"] == {"tests/test_core.py": "named after pkg/core.py"}
    assert per_file["pkg/api.py"] == {} and per_file["tests/test_core.py"] == {"tests/test_core.py": "changed test file"}
    selection = impact.select_tests(root, ["pkg/core.py"], framework="pytest")
    assert selection.files == ["tests/test_core.py"] and selection.reasons["tests/test_core.py"] == "named after pkg/core.py"


def test_base_and_head_commits_come_from_the_reflog(tmp_path):
    root, sections = _project(tmp_path)
    base = _git(root, "rev-parse", "HEAD").strip()
    _git(root, "commit", "-qam", "during the turn", when=1_700_000_100)
    head = _git(root, "rev-parse", "HEAD").strip()
    state = tour.commits(root, started=1_700_000_050)
    assert (state["base"], state["head"]) == (base, head) and state["tree"].startswith("git:")
    assert tour.commits(root, started=1_600_000_000)["base"] == ""           # older than every entry: unknown
    built = tour.build(repo_sections([(root / "README.md", ORIGINALS["README.md"])], root), root, None, [],
                       started=1_700_000_050)
    assert built["repos"][0]["base"] == base and built["repos"][0]["head"] == head


class Conversations:
    def __init__(self, messages):
        self.messages = messages
        self.saved = []

    def list_messages(self, conversation_id):
        return [{**m, "attachments": [dict(a, tour=dict(a["tour"])) if a.get("tour") else dict(a)
                                      for a in m["attachments"]]} for m in self.messages]

    def set_attachments(self, message_id, attachments):
        self.saved.append((message_id, attachments))
        next(m for m in self.messages if m["id"] == message_id)["attachments"] = attachments


def test_a_newer_delivery_supersedes_the_earlier_tour():
    old = {"id": "tour-old", "repos": [{"root": "/w/proj"}], "superseded_by": None}
    other = {"id": "tour-other", "repos": [{"root": "/w/elsewhere"}], "superseded_by": None}
    conversations = Conversations([
        {"id": "m1", "attachments": [{"kind": "delivery_report", "tour": old}]},
        {"id": "m2", "attachments": [{"kind": "delivery_report", "tour": other}, {"kind": "file"}]},
        {"id": "m3", "attachments": [{"kind": "delivery_report"}]}])
    services = SimpleNamespace(conversations=conversations)
    new = {"id": "tour-new", "created_at": "2026-12-15T10:00:00", "repos": [{"root": "/w/proj", "head": "abc123"}]}
    assert tour.supersede(services, "c1", new) == ["tour-old"]
    stored = conversations.messages[0]["attachments"][0]["tour"]
    assert stored["superseded_by"] == {"id": "tour-new", "head": "abc123", "at": "2026-12-15T10:00:00"}
    assert [m for m, _ in conversations.saved] == ["m1"]                       # the other repository's tour stays
    assert tour.supersede(services, "c1", {**new, "id": "tour-newer"}) == []   # already superseded: kept as it was


def _attach(tmp_path, monkeypatch, on: bool):
    root, sections = _project(tmp_path)
    report = {"files": [{"path": name} for name in CHANGED], "repos": sections}
    monkeypatch.setattr(delivery, "turn_repos", lambda services, context: sections)
    monkeypatch.setattr(delivery, "build_report", lambda *args, **kwargs: dict(report))
    attached = []

    async def attach(services, conversation_id, card, emit):
        attached.append(card)

    monkeypatch.setattr("engine.agents.review.coordinator.attach_card", attach)
    services = SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(delivery_tour=on)), checkpoints=None,
                               conversations=Conversations([]))
    loop = SimpleNamespace(turn_review=SimpleNamespace(evidence=_evidence(), findings=[], card={}))
    context = SimpleNamespace(project_root=str(root), conversation_id="c1")
    return asyncio.run(delivery.attach_delivery_report(services, loop, context, "add the tax", None)), attached


def test_the_setting_adds_the_tour_and_off_leaves_the_report_as_before(tmp_path, monkeypatch):
    result, attached = _attach(tmp_path / "on", monkeypatch, True)
    assert result["tour"]["groups"] and attached[0]["tour"]["supersedes"] == []
    assert result["tour"]["repos"][0]["head"] and result["tour"]["superseded_by"] is None
    result, _ = _attach(tmp_path / "off", monkeypatch, False)
    assert "tour" not in result
    assert tour.enabled(None) is False
