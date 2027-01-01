"""
PC-7.3, the callable roles (engine/agents/roles): the role files, the contract code checks, run_role for the
coordinator (a fake run: no model), the facts of a role's own turn, and where the roles are found by name (the
library behind "@name" / --agent, delegate_task, list_agents, GET /api/agents). No GPU, no model, no download.
"""

from __future__ import annotations

import asyncio
import json
import subprocess
from pathlib import Path

import pytest

from engine.agents.custom.definition import SOURCE_ROLE, AgentDefinition
from engine.agents.custom.library import AgentLibrary
from engine.agents.projects.handoff import RoleResult, TaskBrief
from engine.agents.roles import contract, registry, runner, turn_facts
from engine.domains.framework.agent_files import AgentSpecError

ROLES = ("planner", "bug-reproducer", "patch-integrator", "tester", "reviewer", "frontend-qa", "performance-analyst",
         "release-reviewer")
EVIDENCE = [{"kind": "command", "text": "pytest -q: 3 passed"}]
PLAN = {"kind": "plan", "goal": "export", "modules": [{"name": "csv", "contract": "rows -> text", "files": ["csv.py"]}],
        "tasks": [{"id": "t2", "title": "ui", "files": ["ui.py"], "depends_on": ["t1"], "acceptance": ["button"]},
                  {"id": "t1", "title": "csv", "files": ["csv.py"], "depends_on": [], "acceptance": ["test"]}]}


def block(status: str = "done", artifacts=None, snapshot: str = "", evidence=None) -> str:
    data = {"status": status, "summary": "s", "artifacts": artifacts or [], "evidence": EVIDENCE if evidence is None
            else evidence, "checked_snapshot": snapshot}
    return f"report\n```handoff-result\n{json.dumps(data)}\n```"


# --------------------------------------------------------------------------- #
# The role files
# --------------------------------------------------------------------------- #

def test_every_role_loads_with_its_descriptor_contract_and_real_tools():
    from engine.agents.specialists.specialists import SPECIALISTS
    from engine.domains.framework.descriptor import for_role
    from engine.domains.framework.registry import domain_names
    from engine.tools.framework.registry import default_tools

    roles = registry.all_roles()
    assert tuple(roles) == ROLES == registry.names()
    tools = {tool.name for tool in default_tools()}
    for role in roles.values():
        assert role.definition.source == SOURCE_ROLE and role.definition.trusted
        assert set(role.definition.tools) <= tools, role.name
        assert "## Hand-off contract" in role.definition.instructions and role.artefact in contract.SCHEMAS
        assert for_role(role).missing_parts() == [], role.name
        assert role.definition.label and role.menu_entry()["description"] == role.summary
    assert not set(ROLES) & (set(SPECIALISTS) | domain_names())                      # never shadows a built-in
    assert roles["planner"].read_only and roles["reviewer"].read_only and not roles["tester"].read_only
    assert {name for name, role in roles.items() if role.binds_snapshot} == {"tester", "reviewer"}
    assert "checked_snapshot" in roles["tester"].definition.instructions


@pytest.mark.parametrize("change, error", [
    ("role:\n  label: X\n", "role.boundary"),
    ("colour: red\n", "colour"),
    ("role:\n  artefact: poem\n  boundary: b\n  inputs: i\n  produces: p\n  limits: l\n", "role.artefact"),
    ("role:\n  artefact: plan\n  boundary: b\n  inputs: i\n  produces: p\n  limits: l\n  binds_snapshot: 'yes'\n",
     "role.binds_snapshot"),
])
def test_a_malformed_role_file_is_refused_by_name(tmp_path: Path, change: str, error: str):
    path = tmp_path / "x.md"
    head = "---\nname: x\ndescription: Does x.\ntools: [read_file]\n"
    body = change if change.startswith("role:") else change + ("role:\n  artefact: plan\n  boundary: b\n  inputs: i\n"
                                                               "  produces: p\n  limits: l\n")
    path.write_text(head + body + "---\nWork.\n", encoding="utf-8")
    with pytest.raises(AgentSpecError, match=error.replace(".", r"\.")):
        registry.load_role(path)


def test_an_extra_file_in_the_folder_is_refused(tmp_path: Path):
    (tmp_path / "planner.md").write_text("x", encoding="utf-8")
    (tmp_path / "poet.md").write_text("x", encoding="utf-8")
    with pytest.raises(AgentSpecError, match="poet"):
        registry.all_roles.__wrapped__(tmp_path)


# --------------------------------------------------------------------------- #
# The contract
# --------------------------------------------------------------------------- #

def test_plan_order_follows_the_dependencies_and_refuses_cycles():
    assert contract.plan_order(PLAN) == ["t1", "t2"]
    with pytest.raises(ValueError, match="cycle"):
        contract.plan_order({"tasks": [{"id": "a", "depends_on": ["b"]}, {"id": "b", "depends_on": ["a"]}]})
    with pytest.raises(ValueError, match="unknown"):
        contract.plan_order({"tasks": [{"id": "a", "depends_on": ["z"]}]})


@pytest.mark.parametrize("artefact, accepted", [
    (PLAN, True),
    ({**PLAN, "tasks": [{"id": "t1", "files": [], "acceptance": ["x"]}]}, False),
    ({"kind": "plan", "tasks": []}, False),
])
def test_the_planners_plan_is_checked(artefact, accepted):
    result = contract.finish(registry.get("planner"), RoleResult.from_text(block(artifacts=[artefact])))
    assert (result.status == "done") is accepted
    if not accepted:
        assert result.status == "unclear" and any(b.startswith("check:") for b in result.blockers)


def test_artefacts_of_the_other_roles_are_checked():
    cases = {
        "bug-reproducer": ({"kind": "reproduction", "reproduced": True, "command": "pytest t.py", "first_result": "1 "
                            "failed"}, {"kind": "reproduction", "reproduced": False}),
        "frontend-qa": ({"kind": "frontend_qa", "paths": ["/"], "screenshots": {"after": "a.png"}},
                        {"kind": "frontend_qa", "paths": ["/"], "screenshots": {}}),
        "performance-analyst": ({"kind": "performance", "baseline": "a", "candidate": "b", "load": "v2 x4",
                                 "phases": {"inference": {}}, "uncertainty": "4 runs"},
                                {"kind": "performance", "baseline": "a", "candidate": "b", "load": "l", "phases": {}}),
        "release-reviewer": ({"kind": "release_verdict", "verdict": "conditional", "compatibility": "ok",
                              "migrations": "none", "package": "same", "notes": "ok", "rollback": "ok",
                              "conditions": ["notes"]}, {"kind": "release_verdict", "verdict": "go"}),
    }
    for name, (good, bad) in cases.items():
        role = registry.get(name)
        assert contract.finish(role, RoleResult.from_text(block(artifacts=[good]))).status == "done", name
        assert contract.finish(role, RoleResult.from_text(block(artifacts=[bad]))).status == "unclear", name
    missing = contract.finish(registry.get("tester"), RoleResult.from_text(block(snapshot="commit:a")), "commit:a")
    assert missing.status == "unclear" and "no test_verdict artefact" in missing.blockers[0]


def test_a_verdict_is_bound_to_the_snapshot_it_checked():
    tester = registry.get("tester")
    verdict = {"kind": "test_verdict", "verdict": "pass", "tests_run": 3, "failed": 0}
    ok = contract.finish(tester, RoleResult.from_text(block(artifacts=[verdict], snapshot="tree:abc")), "tree:abc")
    assert ok.status == "done" and ok.checked_snapshot == "tree:abc"
    moved = contract.finish(tester, RoleResult.from_text(block(artifacts=[verdict], snapshot="tree:abc")), "tree:def")
    assert moved.status == "unclear" and "the tree is now tree:def" in moved.blockers[-1]
    unbound = contract.finish(registry.get("reviewer"), RoleResult.from_text(block(artifacts=[
        {"kind": "review_verdict", "verdict": "approve", "findings": []}])), "tree:abc")
    assert unbound.status == "unclear" and "not bound to a snapshot" in unbound.blockers[-1]


def test_handoff_stays_compatible_and_reads_json_artefacts():
    old = {"task_id": "t", "project_id": "p", "role": "tester", "goal": "g"}
    brief = TaskBrief.from_dict(old)
    assert brief.inputs == {} and "Structured inputs" not in brief.render()
    brief.inputs = {"patches": [], "checks": ["pytest"]}
    assert "Structured inputs (read by code): checks, patches" in brief.render()
    assert TaskBrief.from_dict(brief.to_dict()) == brief
    result = RoleResult.from_dict({"status": "done", "artifacts": ["notes.md", PLAN], "evidence": EVIDENCE})
    assert result.artifacts[0] == "notes.md" and result.artifact_json("plan")["goal"] == "export"
    assert result.artifact_json("reproduction") is None


# --------------------------------------------------------------------------- #
# run_role (the coordinator's entry point), with a fake run
# --------------------------------------------------------------------------- #

class Context:
    def __init__(self, root: Path | None):
        self.project_root = root
        self.custom_agent_definition = None


def test_run_role_sends_the_brief_and_checks_the_answer(tmp_path: Path):
    seen = {}

    async def fake(name, task, context):
        seen.update(name=name, task=task, definition=context.custom_agent_definition)
        return block(artifacts=[{"kind": "test_verdict", "verdict": "pass"}], snapshot="tree:1")

    brief = TaskBrief("t1", "p1", "tester", "Test the parser", files=["tests/"])
    context = Context(tmp_path)
    result = asyncio.run(runner.run_role("tester", brief, context, run=fake, snapshot=lambda root: "tree:1"))
    assert result.status == "done" and result.checked_snapshot == "tree:1"
    assert seen["name"] == "tester" and seen["definition"] is registry.get("tester").definition
    assert "Test the parser" in seen["task"] and "Snapshot now: tree:1" in seen["task"]
    assert context.custom_agent_definition is None                                  # the caller's context is untouched
    with pytest.raises(KeyError):
        asyncio.run(runner.run_role("poet", brief, context, run=fake))


def test_run_role_the_tree_changed_after_the_verdict(tmp_path: Path):
    snapshots = iter(["tree:1", "tree:2"])

    async def fake(name, task, context):
        return block(artifacts=[{"kind": "review_verdict", "verdict": "approve"}], snapshot="tree:1")

    result = asyncio.run(runner.run_role("reviewer", TaskBrief("t", "p", "reviewer", "g"), Context(tmp_path),
                                         run=fake, snapshot=lambda root: next(snapshots)))
    assert result.status == "unclear"


def git(root: Path, *args: str) -> str:
    identity = ("-c", "user.name=T", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false")
    return subprocess.run(["git", *identity, *args], cwd=root, capture_output=True, text=True, check=True).stdout


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "p"
    (root / "src").mkdir(parents=True)
    (root / "src" / "a.py").write_text("a = 1\n", encoding="utf-8")
    git(root, "init", "-q")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "s")
    return root


DIFF = "--- a/src/a.py\n+++ b/src/a.py\n@@ -1 +1 @@\n-a = 1\n+a = 2\n"


def test_the_integrator_role_gets_the_codes_report_and_cannot_overrule_it(repo: Path):
    tasks = []

    async def fake(name, task, context):
        tasks.append(task)
        return block(artifacts=[{"kind": "integration", "status": "integrated", "explanation": "fine"}])

    patches = [{"name": "w1", "files": ["docs/"], "diff": DIFF}]                    # outside its files
    brief = TaskBrief("t", "p", "patch-integrator", "combine", inputs={"patches": patches, "run_checks": False})
    result = asyncio.run(runner.run_role("patch-integrator", brief, Context(repo), run=fake))
    assert "Integration: refused" in tasks[0] and "w1: src/a.py" in tasks[0]
    assert result.status == "unclear" and "check: the integration ended refused" in result.blockers
    assert (repo / "src" / "a.py").read_text() == "a = 1\n"
    brief.inputs["patches"][0]["files"] = ["src/"]
    result = asyncio.run(runner.run_role("patch-integrator", brief, Context(repo), run=fake))
    assert result.status == "done" and result.checked_snapshot.startswith("tree:")
    assert (repo / "src" / "a.py").read_text() == "a = 2\n"
    brief.inputs["patches"][0]["files"] = []
    asked = asyncio.run(runner.run_role("patch-integrator", brief, Context(repo), run=fake))
    assert asked.status == "blocked" and any("no assigned files" in b for b in asked.blockers)


# --------------------------------------------------------------------------- #
# A role's own turn
# --------------------------------------------------------------------------- #

def test_turn_facts_name_the_snapshot_and_dry_run_the_patches(repo: Path):
    tester = registry.get("tester").definition
    with_facts = turn_facts.with_turn_facts(tester, "@tester go", repo)
    assert "Snapshot now: commit:" in with_facts.instructions and tester.instructions in with_facts.instructions
    planner = registry.get("planner").definition
    assert turn_facts.with_turn_facts(planner, "@planner x", repo) is planner       # nothing to establish
    custom = AgentDefinition("tester", source="project")
    assert turn_facts.with_turn_facts(custom, "x", repo) is custom
    assert turn_facts.with_turn_facts(None, "", repo) is None
    integrator = registry.get("patch-integrator").definition
    message = "@patch-integrator go\n```patches\n" + json.dumps({"patches": [
        {"name": "w1", "files": ["src/"], "diff": DIFF}]}) + "\n```"
    facts = turn_facts.with_turn_facts(integrator, message, repo).instructions
    assert "Integration: integrated" in facts and "Applied in a temporary index only" in facts
    assert (repo / "src" / "a.py").read_text() == "a = 1\n"                         # nothing written
    bad = turn_facts.with_turn_facts(integrator, "```patches\n[{name: w, files: [x], patch_file: ../../etc}]\n```",
                                     repo).instructions
    assert "Integration: ask_user" in bad and "is not readable here" in bad


def test_turn_facts_read_a_branch(repo: Path):
    git(repo, "checkout", "-q", "-b", "work")
    (repo / "src" / "a.py").write_text("a = 3\n", encoding="utf-8")
    git(repo, "commit", "-q", "-am", "w")
    git(repo, "checkout", "-q", "-")
    patches, problems = turn_facts.patches_of("```patches\n{patches: [{name: w, files: [src/], branch: work}]}\n```",
                                              repo)
    assert problems == [] and "+a = 3" in patches[0].diff
    patches, problems = turn_facts.patches_of("```patches\n[{name: w, files: [src/], branch: --upload-pack=x}]\n```",
                                              repo)
    assert problems and patches[0].diff == ""


# --------------------------------------------------------------------------- #
# Found by name: library, delegation, list_agents
# --------------------------------------------------------------------------- #

def test_the_library_finds_a_role_by_name_and_the_users_agent_wins(tmp_path: Path):
    home = tmp_path / "home"
    library = AgentLibrary(None, home=lambda: home, plugins=lambda: [])
    assert library.get("@planner").source == SOURCE_ROLE and library.get("planner", include_files=False) is None
    assert all(d.source != SOURCE_ROLE for d in library.available(None))            # never in the delegation list
    (home / ".claude" / "agents").mkdir(parents=True)
    (home / ".claude" / "agents" / "tester.md").write_text("---\nname: tester\ndescription: mine\n---\nMine.\n",
                                                           encoding="utf-8")
    assert library.get("tester").source == "home"


def test_a_role_turn_has_its_own_prompt_section():
    from engine.agents.custom.turn import agent_prompt_section

    section = agent_prompt_section(registry.get("reviewer").definition)
    assert section.startswith('## Role "Reviewer" [built into CarlEgid]') and "Hand-off contract" in section


def test_delegate_task_and_list_agents_find_the_roles(services):
    from engine.agents.custom.turn import custom_specialist
    from engine.tools.orchestration.agent_list import ListAgentsTool
    from tests.unit.security.permissions.test_sandbox_and_impact import tool_context

    context = tool_context(services)
    spec, definition = custom_specialist("planner", context)
    assert definition.source == SOURCE_ROLE and spec.role_prompt.startswith('You are the role "planner"')
    assert "write_file" not in spec.tool_names and "read_file" in spec.tool_names     # read-only role
    text = asyncio.run(ListAgentsTool().run({}, context)).output
    assert "## Roles (8)" in text and 'delegate_task(agent="release-reviewer")' in text
    assert "@frontend-qa" in asyncio.run(ListAgentsTool().run({"kind": "roles"}, context)).output
    assert "Use it for / not for" in asyncio.run(ListAgentsTool().run({"describe": "planner"}, context)).output
    network = tool_context(services, user_id="lan-user")
    network.restricted = True
    assert custom_specialist("planner", network) is None
    assert "## Roles (0)" in asyncio.run(ListAgentsTool().run({}, network)).output
    services.settings.agent.custom_agents = False
    assert custom_specialist("planner", context) is None


# --------------------------------------------------------------------------- #
# Performance phases
# --------------------------------------------------------------------------- #

def test_phase_buckets_and_comparison():
    from engine.agents.roles import phases

    split = {"waiting_s": 2.0, "prefill_s": 1.0, "decode_s": 3.0, "model_unsplit_s": 0.5, "tools_s": 5.0,
             "by_tool": [{"name": "run_tests", "seconds": 4.0}, {"name": "read_file", "seconds": 1.0}],
             "permission_s": 1.0, "overhead_s": 0.5}
    assert phases.buckets(split) == {"gpu_wait": 2.0, "inference": 4.5, "tools": 1.0, "tests": 4.0, "other": 1.5}
    ledger = {"waiting_loading": 1.0, "prefill": 1.0, "generation": 2.0, "tests_review": 3.0, "compaction": 1.0}
    assert phases.buckets(ledger) == {"gpu_wait": 1.0, "inference": 3.0, "tools": 0.0, "tests": 3.0, "other": 1.0}
    slow = [{"generation": 10.0 + i} for i in range(6)]
    fast = [{"generation": 5.0 + i * 0.1} for i in range(6)]
    result = phases.compare(slow, fast)
    assert result["phases"]["inference"]["verdict"] == "candidate faster" and result["runs"] == [6, 6]
    assert result["phases"]["tools"]["verdict"] == "no clear difference"
    assert phases.compare(slow, fast) == result                                     # seeded
    assert "fewer than 2 runs" in phases.compare(slow[:1], fast)["uncertainty"]
