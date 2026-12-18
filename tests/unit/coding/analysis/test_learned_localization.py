"""
LAB-4 (EV26-07): repository understanding learned from the user's own projects.

  - a record only for a verified fix (accepted by code); amended / reopened later = not verified, unknown = still
    verified; the right files and symbols, the turn's ranking, constraints / decisions / checks linked to them;
  - the records survive a rename (git mv, a plain move), a branch change and local edits;
  - recall@k on the held-out (unseen) fixes with n, None (unknown) with none; the fit learns on development only;
  - per user and per project, never across;
  - lab.learned_localization off: the ranking byte-identical; on: the learned weights used (only when the project's
    held-out fixes say so);
  - a coding turn through the real ChatRunner records its verified fix.
"""

from __future__ import annotations

import asyncio
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.coding.analysis.localization import fix_records as fr, learned as lr
from engine.coding.analysis.localization.ranking import ProjectFacts, rank_files

PRICING_BUGGY = ("def apply_discount(price, rate):\n    return price - price * rate - price * rate\n\n\n"
                 "def round_price(price):\n    return round(price, 2)\n")
PRICING_FIXED = ("def apply_discount(price, rate):\n    return price - price * rate\n\n\n"
                 "def round_price(price):\n    return round(price, 2)\n")
CART = "from app.pricing import apply_discount\n\n\ndef total(items, rate):\n    return sum(apply_discount(p, rate) for p in items)\n"
REQUEST = "Fix apply_discount in app/pricing.py: the discount is applied twice. Do not change app/cart.py"
FAKE_GIT = {"GIT_AUTHOR_NAME": "Fixture", "GIT_AUTHOR_EMAIL": "fixture@example.invalid",
            "GIT_COMMITTER_NAME": "Fixture", "GIT_COMMITTER_EMAIL": "fixture@example.invalid"}


@pytest.fixture(autouse=True)
def fresh():
    from engine.agents.runs import solution_cost

    fr._keys.clear()
    solution_cost.forget_stores()
    yield
    fr._keys.clear()
    solution_cost.forget_stores()


def git(root: Path, *args: str) -> str:
    import os

    done = subprocess.run(["git", "-C", str(root), "-c", "init.defaultBranch=main", "-c", "commit.gpgsign=false", *args],
                          capture_output=True, text=True, env={**os.environ, **FAKE_GIT}, check=True)
    return done.stdout


def project(tmp_path: Path, name: str = "shop", repo: bool = True) -> Path:
    root = tmp_path / name
    (root / "app").mkdir(parents=True)
    (root / "tests").mkdir()
    (root / "app" / "__init__.py").write_text("")
    (root / "app" / "pricing.py").write_text(PRICING_BUGGY)
    (root / "app" / "cart.py").write_text(CART)
    (root / "tests" / "test_pricing.py").write_text("from app.pricing import apply_discount\n\n\n"
                                                     "def test_discount():\n    assert apply_discount(100, 0.1) == 90\n")
    (root / "README.md").write_text(f"# {name}\n")                  # each fixture project its own first commit
    if repo:
        git(root, "init", "-q")
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "first")
    return root


def services_for(tmp_path: Path, learned: bool = False):
    settings = SimpleNamespace(paths=SimpleNamespace(data_dir=str(tmp_path / "data")),
                               lab=SimpleNamespace(learned_localization=learned))
    return SimpleNamespace(settings=settings, conversations=None)


class Session:
    def __init__(self, originals):
        self._originals = originals

    def originals(self):
        return self._originals


def fixed_turn(root: Path, user: str | None = "u1", request: str = REQUEST):
    """A loop after the fix of apply_discount: its localization, its change and its original contents."""
    original = (root / "app" / "pricing.py").read_text()
    localization = rank_files(root, request, ProjectFacts(root, None))
    (root / "app" / "pricing.py").write_text(original.replace("- price * rate - price * rate", "- price * rate"))
    context = SimpleNamespace(project_root=str(root), conversation_id=None, user_id=user)
    return SimpleNamespace(_ctx=context, modified_files=[root / "app" / "pricing.py"], localization=localization,
                           verification=Session({(root / "app" / "pricing.py").resolve(): original}))


def recorder(events=()):
    return SimpleNamespace(store=SimpleNamespace(events=lambda run_id: list(events)))


def record(services, root, run_id="run-1", outcome="accepted", user="u1", messages=(), events=()):
    loop = fixed_turn(root, user)
    if messages:
        services.conversations = SimpleNamespace(list_messages=lambda cid: list(messages))
        loop._ctx.conversation_id = "chat-1"
    return fr.record_turn(services, user, loop, {"run_id": run_id, "outcome": outcome, "at": 1000.0, "kind": "bug"},
                          recorder(events))


def stored(services, root, user="u1") -> dict:
    return fr.load(fr.file_for(services.settings.paths.data_dir, user, root))


# --------------------------------------------------------------------------- #
# Records: verified fixes only, what they hold
# --------------------------------------------------------------------------- #

def test_only_a_verified_fix_is_recorded_with_its_files_symbols_ranking_and_links(tmp_path):
    root, services = project(tmp_path), services_for(tmp_path)
    for outcome in ("failed", "no_change", "interrupted"):
        assert record(services, root, f"run-{outcome}", outcome) is None
    assert not fr.file_for(services.settings.paths.data_dir, "u1", root).exists()
    (root / "app" / "pricing.py").write_text(PRICING_BUGGY)
    messages = [{"role": "user", "content": REQUEST},
                {"role": "assistant", "content": "Root cause: apply_discount in app/pricing.py subtracts the rate twice."}]
    events = [{"kind": "test", "ok": False, "failing": ["tests/test_pricing.py::test_discount"]}]
    found = record(services, root, messages=messages, events=events)
    assert found["verified"] is True and found["set"] in ("development", "unseen") and found["symbols_known"] is True
    assert found["files"] == [{"path": "app/pricing.py", "present": True,
                               "symbols": [{"name": "apply_discount", "line": 1, "present": True}]}]
    ranking = found["ranking"]
    assert ranking["shown"][0] == "app/pricing.py" and ranking["learned"] is False
    first = next(c for c in ranking["candidates"] if c["path"] == "app/pricing.py")
    assert first["s"]["path_mention"] == 10.0 and "definition" in first["s"]
    assert next(c for c in ranking["candidates"] if c["path"] == "app/cart.py")["f"] == 0.2     # protected
    kinds = {(link["kind"], link["what"]): link for link in found["links"]}
    assert kinds[("constraint", "protected")]["files"] == ["app/cart.py"]
    assert kinds[("decision", "cause")]["symbols"] == [{"path": "app/pricing.py", "name": "apply_discount"}]
    assert kinds[("check", "test")]["text"] == "tests/test_pricing.py::test_discount"
    data = stored(services, root)
    assert data["project"]["kind"] == "git" and data["state"]["revision"] and len(data["records"]) == 1


def test_a_created_or_test_file_is_not_a_right_file_and_unknown_originals_keep_the_files(tmp_path):
    root, services = project(tmp_path), services_for(tmp_path)
    loop = fixed_turn(root)
    (root / "app" / "new_rules.py").write_text("def rule():\n    return 1\n")
    loop.modified_files += [root / "app" / "new_rules.py", root / "tests" / "test_pricing.py"]
    loop.verification = Session({**loop.verification.originals(), (root / "app" / "new_rules.py").resolve(): None})
    found = fr.record_turn(services, "u1", loop, {"run_id": "r", "outcome": "accepted"}, recorder())
    assert [f["path"] for f in found["files"]] == ["app/pricing.py"]
    loop.verification = None                                          # no restore point: files, symbols unknown
    found = fr.record_turn(services, "u1", loop, {"run_id": "r2", "outcome": "accepted"}, recorder())
    assert found["symbols_known"] is False and found["files"][0]["symbols"] == []


def test_amended_or_reopened_fixes_stop_counting_and_unknown_stays_verified(tmp_path):
    root, services = project(tmp_path), services_for(tmp_path)
    for run_id in ("a", "b", "c", "d"):
        (root / "app" / "pricing.py").write_text(PRICING_BUGGY)
        record(services, root, run_id)
    data = stored(services, root)
    ledger = [{"run_id": "a", "outcome": "failed", "amended": "regenerated"},
              {"run_id": "b", "outcome": "accepted", "after_delivery": {"outcome": "reopened"}},
              {"run_id": "c", "outcome": "accepted"},                             # unknown after delivery
              {"run_id": "d", "outcome": "accepted", "after_delivery": {"outcome": "accepted"}}]
    assert fr.join_ledger(data, ledger) is True
    marks = {r["id"]: (r["verified"], r.get("why", "")) for r in data["records"]}
    assert marks == {"a": (False, "amended: regenerated"), "b": (False, "reopened"), "c": (True, ""), "d": (True, "")}
    assert fr.join_ledger(data, [{"run_id": "a", "outcome": "accepted"}]) is False     # final: never verified again


# --------------------------------------------------------------------------- #
# Rename, branch change, local edits
# --------------------------------------------------------------------------- #

def paths_now(services, root):
    data = stored(services, root)
    assert fr.refresh(data, root) in (True, False)
    fr.save(fr.file_for(services.settings.paths.data_dir, "u1", root), data)
    item = data["records"][0]["files"][0]
    return item["path"], item["present"], item["symbols"][0]


def test_the_records_survive_a_rename_a_branch_change_and_local_edits(tmp_path):
    root, services = project(tmp_path), services_for(tmp_path)
    record(services, root)
    git(root, "commit", "-qam", "the fix")
    key = fr.project_key(root)
    git(root, "mv", "app/pricing.py", "app/prices.py")                          # staged rename
    assert paths_now(services, root)[:2] == ("app/prices.py", True)
    git(root, "commit", "-qm", "rename")
    assert paths_now(services, root)[:2] == ("app/prices.py", True)
    text = (root / "app" / "prices.py").read_text()
    (root / "app" / "prices.py").write_text("# a comment\n# another\n" + text)  # a local edit moves the symbol
    path, present, symbol = paths_now(services, root)
    assert (path, present, symbol["present"], symbol["line"]) == ("app/prices.py", True, True, 3)
    git(root, "commit", "-qam", "comments")
    first = git(root, "rev-list", "--max-parents=0", "HEAD").strip()
    git(root, "checkout", "-q", "-b", "old", first)                             # a branch without the rename
    path, present, symbol = paths_now(services, root)
    assert (path, present, symbol["present"], symbol["line"]) == ("app/pricing.py", True, True, 1)
    git(root, "checkout", "-q", "main")
    assert paths_now(services, root)[:2] == ("app/prices.py", True)
    git(root, "checkout", "-q", "-b", "gone", first)
    git(root, "rm", "-q", "app/pricing.py")
    git(root, "commit", "-qm", "removed")
    assert paths_now(services, root)[:2] == ("app/prices.py", False)           # kept, absent on this branch
    git(root, "checkout", "-q", "main")
    assert paths_now(services, root)[:2] == ("app/prices.py", True)            # found again
    assert fr.project_key(root) == key and len(stored(services, root)["records"]) == 1


def test_a_plain_move_git_was_not_told_about_is_followed_by_content(tmp_path):
    root, services = project(tmp_path), services_for(tmp_path)
    record(services, root)
    git(root, "commit", "-qam", "the fix")
    (root / "app" / "pricing.py").rename(root / "app" / "price_rules.py")
    assert paths_now(services, root)[:2] == ("app/price_rules.py", True)


def test_without_git_the_records_stay_and_follow_presence(tmp_path):
    root, services = project(tmp_path, repo=False), services_for(tmp_path)
    record(services, root)
    assert stored(services, root)["project"]["kind"] == "folder"
    (root / "app" / "pricing.py").write_text("# edited\n" + (root / "app" / "pricing.py").read_text())
    path, present, symbol = paths_now(services, root)
    assert (path, present, symbol["line"]) == ("app/pricing.py", True, 2)


# --------------------------------------------------------------------------- #
# recall@k on the held-out fixes, the fit
# --------------------------------------------------------------------------- #

def synthetic(index: int, held: bool, right: str = "app/core.py") -> dict:
    """A fix whose right file the index's callers point at, while a path mention points elsewhere."""
    return {"id": f"r{index}", "at": float(index), "set": "unseen" if held else "development", "verified": True,
            "symbols_known": True,
            "files": [{"path": right, "present": True, "symbols": [{"name": "run", "line": 1, "present": True}]}],
            "ranking": {"shown": ["app/named.py", "app/core.py"],
                        "candidates": [{"path": "app/named.py", "s": {"path_mention": 10.0}},
                                       {"path": "app/core.py", "s": {"index_caller": 6.0}},
                                       {"path": "app/other.py", "s": {"index_caller": 1.0}}],
                        "symbols": [{"path": right, "name": "run"}]}}


def test_recall_at_k_is_measured_on_the_held_out_fixes_with_n_and_unknown_is_none():
    empty = lr.measure([])
    assert empty["held_out"]["n"] == 0 and empty["held_out"]["baseline"] == {"@1": None, "@3": None, "@5": None}
    assert empty["held_out"]["learned"] is None and empty["use"] is False and "too few" in empty["why"]
    records = [synthetic(i, held=i % 3 == 0) for i in range(1, 13)]
    result = lr.measure(records)
    assert (result["development"], result["held_out"]["n"]) == (8, 4)
    assert result["held_out"]["shown"] == {"@1": 0.0, "@3": 1.0, "@5": 1.0}
    assert result["held_out"]["baseline"]["@1"] == 0.0
    assert result["held_out"]["learned"]["@1"] == 1.0 and result["use"] is True and "better at @1" in result["why"]
    assert result["symbols"] == {"n": 4, "recall": {"@1": 1.0, "@3": 1.0, "@5": 1.0}}
    assert result["weights"]["index_caller"] > result["weights"]["path_mention"]


def test_the_fit_never_reads_a_held_out_fix_and_not_verified_fixes_do_not_count():
    development = [synthetic(i, held=False) for i in range(1, 9)]
    held = [synthetic(i, held=True, right="app/named.py") for i in range(9, 13)]       # held out: the other way round
    weights = lr.fit(development, development + held)
    assert lr.fit(development, development) == weights
    result = lr.measure(development + held)
    assert result["use"] is False and result["why"].startswith("worse")               # their own held-out fixes decide
    unverified = [{**r, "verified": False} for r in development]
    assert lr.measure(unverified + held)["development"] == 0


def test_history_counts_earlier_development_fixes_only():
    records = [synthetic(1, False), synthetic(2, False), synthetic(3, True), {**synthetic(4, False), "verified": False}]
    assert lr.history_before(records) == {"app/core.py": 2}
    assert lr.history_before(records, at=2.0) == {"app/core.py": 1}


# --------------------------------------------------------------------------- #
# Isolation: per user, per project
# --------------------------------------------------------------------------- #

def test_records_are_per_user_and_per_project(tmp_path):
    services = services_for(tmp_path)
    shop, other = project(tmp_path, "shop"), project(tmp_path, "other")
    record(services, shop, "a", user="u1")
    (shop / "app" / "pricing.py").write_text(PRICING_BUGGY)
    record(services, shop, "b", user="u2")
    record(services, other, "c", user="u1")
    data_dir = services.settings.paths.data_dir
    assert [r["id"] for r in stored(services, shop, "u1")["records"]] == ["a"]
    assert [r["id"] for r in stored(services, shop, "u2")["records"]] == ["b"]
    assert [r["id"] for r in stored(services, other, "u1")["records"]] == ["c"]
    assert fr.file_for(data_dir, "u1", shop) != fr.file_for(data_dir, "u1", other)
    assert fr.file_for(data_dir, "u1", shop).parent.parent.name == "u1"
    assert fr.project_key(shop) != fr.project_key(other)
    assert [p["project"]["key"] for p in lr.report(data_dir, "u2")] == [fr.project_key(shop)[0]]
    assert lr.report(data_dir, "nobody") == []


# --------------------------------------------------------------------------- #
# The switch: off byte-identical, on = learned weights used
# --------------------------------------------------------------------------- #

CORE_REQUEST = "start() in app/named.py fails on a job"


def core_project(tmp_path):
    root = project(tmp_path)
    (root / "app" / "core.py").write_text("def run(job):\n    return job.go()\n")
    (root / "app" / "named.py").write_text("from app.core import run\n\n\ndef start(job):\n    return run(job)\n")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "core")
    return root


def seed_records(services, root, user="u1"):
    """Twelve verified fixes (8 development, 4 held out) whose ranking had app/named.py first while app/core.py was the
    right file: the signals as the ranking records them for this project."""
    signals = rank_files(root, CORE_REQUEST, ProjectFacts(root, None)).signals
    assert next(iter(signals)) == "app/named.py" and "app/core.py" in signals
    path = fr.file_for(services.settings.paths.data_dir, user, root)
    data = fr.load(path)
    data["records"] = [{**synthetic(i, held=i % 3 == 0), "ranking": {
        "shown": list(signals), "candidates": [{"path": p, "s": s} for p, s in signals.items()], "symbols": []}}
        for i in range(1, 13)]
    fr.save(path, data)


def localized(root, learned=None):
    from engine.coding.analysis.localization import localize

    result = asyncio.run(localize(root, CORE_REQUEST, learned=learned, facts=ProjectFacts(root, None)))
    return result.to_dict() | {"elapsed_s": 0}, result.note(), {k: v for k, v in result.card().items() if k != "id"}


def test_switch_off_the_ranking_is_byte_identical_and_on_it_uses_the_learned_weights(tmp_path):
    root = core_project(tmp_path)
    before = json.dumps(localized(root), sort_keys=True)
    services = services_for(tmp_path)
    seed_records(services, root)
    assert json.dumps(localized(root), sort_keys=True) == before                     # records there, nothing learned used
    assert json.loads(before)[0]["files"][0]["path"] == "app/named.py"
    learned = lr.for_turn(services, "u1", root)
    assert learned is not None and learned.history == {"app/core.py": 8}           # the 8 development fixes
    shown = localized(root, learned)
    assert "learned" in shown[0]["sources"] and shown[0]["files"][0]["path"] == "app/core.py"
    assert any("earlier verified fix" in reason for reason in shown[0]["files"][0]["reasons"])
    measured = stored(services, root)["fitted"]["measure"]
    assert measured["use"] is True and measured["held_out"]["n"] == 4
    assert measured["held_out"]["baseline"]["@1"] == 0.0 and measured["held_out"]["learned"]["@1"] == 1.0
    assert lr.for_turn(services, "u2", root) is None                    # another user: nothing of u1's
    assert lr.for_turn(services, "u1", project(tmp_path, "elsewhere")) is None


def test_the_turn_asks_for_learned_weights_only_with_the_switch_on(tmp_path, monkeypatch):
    from engine.coding.analysis.localization import turn

    root = core_project(tmp_path)
    asked = []
    monkeypatch.setattr(lr, "for_turn", lambda services, user, folder: asked.append((user, folder)) or None)

    async def fake_localize(folder, request, **options):
        asked.append(("localize", options.get("learned")))
        from engine.coding.analysis.localization.model import Localization
        return Localization(request=request)

    monkeypatch.setattr(turn, "localize", fake_localize)
    for switch in (False, True):
        services = services_for(tmp_path, learned=switch)
        services.settings.agent = SimpleNamespace(localization=True, localization_model_picks=False,
                                                  localization_max_s=5, localization_spectrum=False)

        async def status(*a, **k):
            return None

        context = SimpleNamespace(project_root=str(root), conversation_id="c", user_id="u7", status=status,
                                  plan_mode=False, effort="normal", computer_access=False)
        loop = SimpleNamespace(localization=None, _services=services, _ctx=context, _config=SimpleNamespace(
            coding=True, stream_to_user=True, model=SimpleNamespace(has_tools=False)), add_note=lambda n: None)
        asyncio.run(turn.prepare_turn(loop, "Fix the bug in app/named.py: start() fails", model_picks=False, spec=False))
    assert [a for a in asked if a[0] != "localize"] == [("u7", root)]


# --------------------------------------------------------------------------- #
# Through the real ChatRunner: the verified fix of a coding turn is recorded
# --------------------------------------------------------------------------- #

def test_a_coding_turn_through_the_chat_runner_records_its_verified_fix(services, tmp_path):
    from engine.agents.runs import solution_cost as sc
    from tests.unit.agents.runs.test_delivery_outcome import play

    services.settings.agent.initial_analysis_min_words = 0        # the turn prepares its context: the localization
    services.settings.agent.localization_model_picks = False
    runner, conversation, (first, unrelated, regenerated, again) = play(services, tmp_path)
    entries = {row["run_id"]: row for row in sc.store_for(services).entries()}
    project_root = tmp_path / "proj"
    data = fr.load(fr.file_for(services.settings.paths.data_dir, None, project_root))
    ids = [r["id"] for r in data["records"]]
    accepted = {run for run, row in entries.items() if row["outcome"] == sc.ACCEPTED or row.get("amended")}
    assert ids and set(ids) <= accepted                                 # accepted when recorded (one amended since)
    first_record = next(r for r in data["records"] if r["id"] == first)
    assert first_record["files"][0]["path"] == "calc.py" and first_record["verified"] is True
    assert first_record["files"][0]["symbols"][0]["name"] == "average" and first_record["symbols_known"] is True
    ranking = first_record["ranking"]
    assert ranking["shown"] == ["calc.py"] and ranking["learned"] is False and ranking["candidates"][0]["s"]
    assert ranking["symbols"] == [{"path": "calc.py", "name": "average"}]
    assert {"kind": "check", "what": "test", "text": "tests/test_calc.py::test_empty", "files": ["calc.py"],
            "symbols": []} in first_record["links"]
    assert fr.join_ledger(data, sc.store_for(services).entries()) is True          # reopened later (EV-7)
    assert next(r for r in data["records"] if r["id"] == first)["verified"] is False
    assert data["project"]["kind"] == "folder" and conversation["id"]


def test_the_ab_arms_read_a_copy_of_the_users_fix_records(tmp_path):
    from tests.support.script_folders import add_script_folders

    add_script_folders("eval")
    import lab_ab as script

    root, services = project(tmp_path), services_for(tmp_path)
    record(services, root, user="u1")
    target = tmp_path / "arm-data"
    script._copy_fix_records(Path(services.settings.paths.data_dir), target, "u1")
    copied = fr.file_for(target, "u1", root)
    assert copied.is_file() and fr.load(copied)["records"][0]["id"] == "run-1"
    script._copy_fix_records(Path(services.settings.paths.data_dir), tmp_path / "other-arm", "u2")    # none: nothing
    assert not (tmp_path / "other-arm").exists()


def test_a_commit_that_is_gone_leaves_the_paths_as_they_are(tmp_path):
    root, services = project(tmp_path), services_for(tmp_path)
    record(services, root)
    data = stored(services, root)
    data["state"] = {"revision": "0" * 40, "tree": "gone", "origins": {"app/pricing.py": "app/elsewhere.py"}}
    assert fr.refresh(data, root) is True
    assert data["records"][0]["files"][0]["path"] == "app/pricing.py" and data["state"]["revision"] != "0" * 40
