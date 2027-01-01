"""
Review guidelines from the instruction files (engine/agents/review/checks.py load_guidelines):

  - the "## Review guidelines" section of the NEAREST CarlEgid.md / AGENTS.md of every changed file (CarlEgid.md
    before AGENTS.md in one folder; a file without the section is skipped on the way up), capped like the checks;
  - the CarlEgid.md knowledge section and front matter are never read as guidelines;
  - no section anywhere, agent.review_guidelines off, or a cloned project the user has not allowed: nothing, and the
    reviewer's task is byte-identical;
  - the coordinator of a coding turn, the on-demand review and the review panel pass them to the reviewer.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.agents.review import checks as rc
from engine.agents.review.reviewer import REVIEW_TOOLS, IndependentReviewer, ReviewInputs, review_task
from tests.unit.coding.verification.test_coding import GOOD_JSON, FakeSession, factory_for, needs_git, repo_with_commits, run

ROOT_MD = """# Project

Some notes.

## Review guidelines

- Every public function of `api/` validates its input.
- Do not flag the vendored folder.

### Details
Money is always in cents.

## Other section
not a guideline
"""
SUB_AGENTS = "# Sub\n\n## Review guidelines\nThe parser never raises on bad input: it returns None.\n"


def settings(on=True):
    return SimpleNamespace(agent=SimpleNamespace(review_guidelines=on, review_checks=True,
                                                 project_local_tools="ask_downloaded"),
                           paths=SimpleNamespace(data_dir="/nonexistent-carlegid-data"))


def own_project(monkeypatch):
    from engine.coding.workspace import project_trust
    monkeypatch.setattr(project_trust, "foreign_reason", lambda root: "")


def layout(root):
    (root / "pkg" / "parser").mkdir(parents=True)
    (root / "pkg" / "plain").mkdir(parents=True)
    (root / "CarlEgid.md").write_text(ROOT_MD, encoding="utf-8")
    (root / "pkg" / "parser" / "AGENTS.md").write_text(SUB_AGENTS, encoding="utf-8")
    (root / "pkg" / "plain" / "AGENTS.md").write_text("# no guidelines here\n", encoding="utf-8")


def test_section_extraction_and_changed_paths():
    text = rc.guidelines_text(ROOT_MD)
    assert text.startswith("- Every public function") and "Money is always in cents." in text   # subheading kept
    assert "not a guideline" not in text
    assert rc.guidelines_text("# x\n## Review Guidelines ##\nA\n# Top\nB") == "A"
    assert rc.guidelines_text("# nothing\n") == ""
    diff = ("--- a/pkg/x.py\n+++ b/pkg/x.py\n@@ -1 +1 @@\n-a\n+b\n"
            "diff --git a/gone.py b/gone.py\n--- a/gone.py\n+++ /dev/null\n@@ -1 +0,0 @@\n-x\n"
            "--- /dev/null\n+++ b/new.py\n@@ -0,0 +1 @@\n+++ not a header\n")
    assert rc.changed_paths(diff) == ["pkg/x.py", "gone.py", "new.py"]


def test_nearest_file_per_changed_file(tmp_path, monkeypatch):
    own_project(monkeypatch)
    layout(tmp_path)
    found = rc.load_guidelines(tmp_path, ["pkg/parser/read.py", "pkg/plain/x.py", "main.py"], settings())
    assert [g.path for g in found] == ["pkg/parser/AGENTS.md", "CarlEgid.md"]          # nearest (deepest) first
    assert found[0].files == ("pkg/parser/read.py",)
    assert found[1].files == ("pkg/plain/x.py", "main.py")       # plain/AGENTS.md has no section: up to the root
    assert "returns None" in found[0].text
    # CarlEgid.md before AGENTS.md in the same folder
    (tmp_path / "pkg" / "parser" / "CarlEgid.md").write_text("## Review guidelines\nG first\n", encoding="utf-8")
    assert rc.load_guidelines(tmp_path, ["pkg/parser/read.py"], settings())[0].path == "pkg/parser/CarlEgid.md"


def test_knowledge_section_front_matter_caps_and_section(tmp_path, monkeypatch):
    own_project(monkeypatch)
    from engine.coding.knowledge.base import CARLEGID_SECTION

    (tmp_path / "CarlEgid.md").write_text(f"---\ntitle: x\n---\n{CARLEGID_SECTION}\n### Review guidelines\nhidden\n"
                                          "## Next\n", encoding="utf-8")
    assert rc.load_guidelines(tmp_path, ["a.py"], settings()) == []
    (tmp_path / "AGENTS.md").write_text("## Review guidelines\n" + "x" * (rc.MAX_CHECK_CHARS + 500), encoding="utf-8")
    [long] = rc.load_guidelines(tmp_path, ["a.py"], settings())
    assert long.text.endswith("[... guidelines cut]") and len(long.text) < rc.MAX_CHECK_CHARS + 40
    many = [rc.ReviewGuideline(path=f"d{i}/AGENTS.md", text="y" * 1900, files=("a.py",)) for i in range(5)]
    section = rc.guidelines_section(many)
    assert section.startswith("## Project review guidelines [from the instruction files")
    assert "more guideline files left out" in section and len(section) <= rc.MAX_SECTION_CHARS + 200
    listed = rc.guidelines_section([rc.ReviewGuideline("AGENTS.md", "t", tuple(f"f{i}.py" for i in range(9)))])
    assert "(applies to: f0.py, f1.py, f2.py, f3.py, f4.py, f5.py and 3 more)" in listed


def test_off_none_or_cloned_means_nothing(tmp_path, monkeypatch):
    from engine.coding.workspace import project_trust

    layout(tmp_path)
    own_project(monkeypatch)
    assert rc.load_guidelines(tmp_path, ["main.py"], settings(on=False)) == []
    assert rc.load_guidelines(tmp_path, [], settings()) == []
    assert rc.load_guidelines(None, ["main.py"], settings()) == []
    assert rc.load_guidelines(tmp_path, ["../outside.py"], settings()) == []
    # a cloned repository: left out unless the user allowed the project
    monkeypatch.setattr(project_trust, "foreign_reason", lambda root: "cloned repository (first commit by x)")
    allowed = {"value": None}
    monkeypatch.setattr(project_trust, "store_for", lambda s=None: SimpleNamespace(get=lambda root: allowed["value"]))
    assert rc.load_guidelines(tmp_path, ["main.py"], settings()) == []
    allowed["value"] = True
    assert [g.path for g in rc.load_guidelines(tmp_path, ["main.py"], settings())] == ["CarlEgid.md"]


def test_task_is_byte_identical_without_guidelines():
    before = review_task(ReviewInputs("fix it", "--- a/x\n+++ b/x\n"))
    assert review_task(ReviewInputs("fix it", "--- a/x\n+++ b/x\n", guidelines=[])) == before
    with_them = review_task(ReviewInputs("fix it", "--- a/x\n+++ b/x\n",
                                         guidelines=[rc.ReviewGuideline("AGENTS.md", "Check X", ("x",))]))
    assert "## Project review guidelines" in with_them and "<<<GUIDELINES\nCheck X\n<<<END OF GUIDELINES>>>" in with_them
    assert with_them.endswith("Review these changes now. Final answer: ONLY the JSON object.")
    assert "## Project review guidelines" not in before


@needs_git
def test_on_demand_review_and_panel_use_the_guidelines(services, tmp_path):
    from engine.coding.strategies.review_on_demand import review_working_tree
    from engine.coding.strategies.review_panel import review_panel

    root = tmp_path / "repo"
    repo_with_commits(root, [{"calc.py": "def div(a, b):\n    return a / b\n"}])
    (root / "calc.py").write_text("def div(a, b):\n    # changed\n    return a / b\n", encoding="utf-8")
    session = FakeSession([GOOD_JSON] * 8)
    run(review_working_tree(services, None, str(root), None, session_factory=factory_for(session)))
    assert "## Project review guidelines" not in session.tasks[-1]                  # none in the project: as before
    (root / "AGENTS.md").write_text("## Review guidelines\nDivisions check for zero.\n", encoding="utf-8")
    run(review_working_tree(services, None, str(root), None, session_factory=factory_for(session)))
    assert "Divisions check for zero." in session.tasks[-1] and "(applies to: calc.py" in session.tasks[-1]

    seen = []

    def panel_factory(context, tools=REVIEW_TOOLS):
        async def factory(steps):
            return session
        return factory

    count = len(session.tasks)
    run(review_panel(services, None, str(root), None, reviewers=["correctness"], session_factory=panel_factory))
    seen = session.tasks[count:]
    assert seen and "Divisions check for zero." in seen[0]


def test_coordinator_passes_the_guidelines(tmp_path, monkeypatch):
    from engine.agents.review import coordinator

    own_project(monkeypatch)
    (tmp_path / "AGENTS.md").write_text("## Review guidelines\nAlways close files.\n", encoding="utf-8")
    captured = {}

    def fake_factory(context, tools=REVIEW_TOOLS):
        async def factory(steps):
            raise RuntimeError("stop here")
        return factory

    original_review = IndependentReviewer.review

    async def review(self, inputs, steps):
        captured["guidelines"] = [(g.path, g.files) for g in inputs.guidelines]
        return await original_review(self, inputs, steps)

    monkeypatch.setattr(coordinator, "default_session_factory", fake_factory)
    monkeypatch.setattr(IndependentReviewer, "review", review)
    monkeypatch.setattr(coordinator.levels, "plan_review", lambda *a, **k: SimpleNamespace(run=True, steps=8, reason=""))

    async def nothing(*args, **kwargs):
        return []

    async def none(*args, **kwargs):
        return None

    loop = SimpleNamespace(closed_by_system=True, requirements=None, produced_files=[])
    context = SimpleNamespace(project_root=tmp_path, services=SimpleNamespace(settings=settings()), conversation_id="c")
    monkeypatch.setattr(coordinator, "collect_evidence", lambda *a, **k: None)
    monkeypatch.setattr(coordinator, "_verification_findings", lambda evidence: [])
    monkeypatch.setattr(coordinator, "plan_text", lambda *a: "")
    for name in ("_command_checks", "_check_findings", "check_turn_requirements"):
        monkeypatch.setattr(coordinator, name, nothing)
    monkeypatch.setattr(coordinator, "_ripple_report", none)
    asyncio.run(coordinator.review_coding_turn(loop, context, user_text="fix", final_text="done", model_name="m",
                                               level="standard", emit=none, verify=nothing,
                                               diff_fn=lambda c: "--- a/io.py\n+++ b/io.py\n@@ -1 +1 @@\n-a\n+b\n"))
    assert captured == {"guidelines": [("AGENTS.md", ("io.py",))]}


def test_settings_default():
    from engine.core.settings import AgentSettings

    assert AgentSettings().review_guidelines is True
