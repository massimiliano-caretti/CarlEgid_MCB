"""
Learning from the user's own edits (engine/coding/knowledge/user_edit_learning.py, agent.learn_from_user_edits):

  - the store: what CarlEgid wrote at the end of a turn (its line ranges against the restore point), a file untouched
    stays remembered, an unreadable / binary / unchanged file is not kept;
  - the start of the next turn: lines of CarlEgid's rewritten -> a rewrite (excerpt, note, reported once); lines only
    added around them -> no rewrite, the ranges follow; lines CarlEgid did not write -> nothing; the original back ->
    nothing; an undone restore point named again by the request -> an undo, not named -> nothing; other projects
    untouched;
  - the side call: one call for every file, NONE / an error -> no proposal; the Decisions and Incidents proposals are
    confirm-only (the knowledge file is not written);
  - the whole turn (TestClient, scripted model, a fake side call): off = nothing stored, no note; on = turn 2 gets the
    note and a Decisions proposal follows.
"""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from engine.coding.knowledge import user_edit_learning as uel
from engine.core.settings.agent_coding import CodingReviewSettings
from tests.support.reliability_chat import MODEL, call_chunk, final_chunk, offline

WRITTEN = "def load(path):\n    try:\n        return open(path).read()\n    except OSError:\n        return None\n"
ORIGINAL = "def load(path):\n    pass\n"
USER = ("def load(path):\n    if not Path(path).exists():\n        return None\n    return open(path).read()\n")
REVERTS: list[dict] = []


def remember(folder: Path, project: Path, path: Path, original: str | None, written: str, checkpoint=1,
             request="Make load return None on a missing file", now="2026-12-01T10:00:00") -> None:
    path.write_text(written, encoding="utf-8")
    uel.remember_written(folder, project, [(path, None if original is None else original.encode())], checkpoint,
                         request, now=now)


@pytest.fixture()
def setup(tmp_path):
    project, folder = tmp_path / "project", tmp_path / "checkpoints" / "chat"
    project.mkdir()
    path = project / "loader.py"
    remember(folder, project, path, ORIGINAL, WRITTEN)
    return project, folder, path


def stored(folder: Path) -> dict:
    return json.loads((folder / uel.STORE_FILE).read_text(encoding="utf-8"))["files"]


# --------------------------------------------------------------------------- #
# Store and observation
# --------------------------------------------------------------------------- #

def test_the_setting_is_off_by_default():
    assert CodingReviewSettings().learn_from_user_edits is False


def test_written_ranges_are_the_lines_carlegid_added_or_changed():
    assert uel.written_ranges(None, "a\nb\n") == [[0, 2]]
    assert uel.written_ranges(ORIGINAL, WRITTEN) == [[1, 5]]
    assert uel.written_ranges("a\nb\n", "a\nb\n") == []


def test_bounded_opcodes_rebuild_the_new_text_like_difflib():
    import difflib
    import random

    rng = random.Random(7)
    for _ in range(300):
        old = [rng.choice("abcde") for _ in range(rng.randint(0, 30))]
        new = [line if rng.random() < 0.7 else rng.choice("abcdef") for line in old] + \
            [rng.choice("xyz") for _ in range(rng.randint(0, 3))]
        codes = uel.opcodes(old, new)
        rebuilt = []
        for tag, i1, i2, j1, j2 in codes:
            assert tag != "equal" or old[i1:i2] == new[j1:j2]
            rebuilt += new[j1:j2]
        assert rebuilt == new and (codes[-1][2] if codes else 0) == len(old)
        reference = difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes()
        assert sum(i2 - i1 for tag, i1, i2, *_ in codes if tag == "equal") >= \
            sum(i2 - i1 for tag, i1, i2, *_ in reference if tag == "equal")     # never fewer lines kept than the reference
    old = [f"line {i}" for i in range(uel.MAX_DIFF_LINES + 10)]
    new = ["first"] + [line + "!" if i % 2 else line for i, line in enumerate(old[1:-1])] + ["last"]
    assert uel.opcodes(old, new) == [("replace", 0, len(old), 0, len(new))]          # too long: one block


def test_untouched_file_stays_remembered(setup):
    project, folder, path = setup
    entry = stored(folder)[str(path.resolve())]
    assert entry["ranges"] == [[1, 5]] and entry["checkpoint"] == 1 and entry["request"].startswith("Make load")
    assert not uel.observe(folder, project, REVERTS, "add a cache")
    assert str(path.resolve()) in stored(folder)


def test_rewritten_lines_give_a_rewrite_reported_once(setup):
    project, folder, path = setup
    path.write_text(USER, encoding="utf-8")
    observation = uel.observe(folder, project, REVERTS, "add a cache")
    [rewrite] = observation.rewrites
    assert rewrite.rel == "loader.py" and rewrite.lines == 3      # try, its return, except (return None stays)
    assert "-         return open(path).read()" in rewrite.excerpt and "+     if not Path(path).exists():" in rewrite.excerpt
    assert observation.note().startswith("Since your last turn the user rewrote lines you had written in loader.py")
    assert stored(folder) == {}
    assert not uel.observe(folder, project, REVERTS, "add a cache")                  # reported once


def test_lines_added_around_carlegids_follow_them(setup):
    project, folder, path = setup
    path.write_text("from pathlib import Path\n\n\n" + WRITTEN + "\n\ndef save(path):\n    pass\n", encoding="utf-8")
    assert not uel.observe(folder, project, REVERTS, "x")
    assert stored(folder)[str(path.resolve())]["ranges"] == [[4, 8]]              # shifted by the three lines on top
    path.write_text("from pathlib import Path\n\n\n" + USER + "\n\ndef save(path):\n    pass\n", encoding="utf-8")
    assert [item.lines for item in uel.observe(folder, project, REVERTS, "x").rewrites] == [3]


def test_lines_carlegid_did_not_write_teach_nothing(setup):
    project, folder, path = setup
    renamed = WRITTEN.replace("def load(path):", "def load_text(path):")       # line 1 was there before the turn
    path.write_text(renamed, encoding="utf-8")
    assert not uel.observe(folder, project, REVERTS, "x")
    entry = stored(folder)[str(path.resolve())]                           # still followed, on the new text
    assert entry["ranges"] == [[1, 5]] and entry["text"] == renamed


def test_original_back_or_file_deleted_teaches_nothing(setup, tmp_path):
    project, folder, path = setup
    path.write_text(ORIGINAL, encoding="utf-8")
    assert not uel.observe(folder, project, REVERTS, "x") and stored(folder) == {}
    remember(folder, project, path, ORIGINAL, WRITTEN)
    path.unlink()
    assert not uel.observe(folder, project, REVERTS, "x") and stored(folder) == {}


def test_undone_change_named_again_is_an_undo(setup):
    project, folder, path = setup
    path.write_text(ORIGINAL, encoding="utf-8")                            # what the undo did
    reverts = [{"number": 1, "created_at": "2026-12-01T09:59:00", "reverted_at": "2026-12-01T10:05:00"}]
    observation = uel.observe(folder, project, reverts, "loader.py: return None when the file is missing, again")
    assert [(item.rel, item.request) for item in observation.undone] == [
        ("loader.py", "Make load return None on a missing file")]
    assert not observation.rewrites and "The user undid your previous change to loader.py" in observation.note()
    remember(folder, project, path, ORIGINAL, WRITTEN)
    path.write_text(ORIGINAL, encoding="utf-8")
    assert not uel.observe(folder, project, reverts, "something else entirely") and stored(folder) == {}


def test_an_older_revert_of_a_reused_point_number_is_not_an_undo(setup):
    project, folder, path = setup
    reverts = [{"number": 1, "reverted_at": "2026-12-01T09:00:00"}]                # before the entry was written
    assert not uel.observe(folder, project, reverts, "loader.py again")


def test_other_projects_binary_and_large_files_are_left_alone(setup, tmp_path):
    project, folder, path = setup
    other = tmp_path / "other"
    other.mkdir()
    path.write_text(USER, encoding="utf-8")
    assert not uel.observe(folder, other, REVERTS, "x")
    assert str(path.resolve()) in stored(folder)
    blob, big = project / "image.bin", project / "big.py"
    blob.write_bytes(b"\0\1\2")
    big.write_text("x = 1\n" * 40_000, encoding="utf-8")
    assert uel.remember_written(folder, project, [(blob, None), (big, None)], 2, "x") == 0


def test_a_later_restore_point_of_the_file_is_carlegids_own_change(setup):
    project, folder, path = setup
    path.write_text(USER, encoding="utf-8")         # e.g. a stopped turn of CarlEgid's rewrote it (point 2)
    points = [{"id": 2, "files": [str(path.resolve())]}, {"id": 1, "files": [str(path.resolve())]}]
    assert not uel.observe(folder, project, REVERTS, "x", points)
    entry = stored(folder)[str(path.resolve())]                           # followed: the lines it still has
    assert entry["text"] == USER and entry["ranges"] == [[2, 3]] and entry["checkpoint"] == 1    # return None
    other = [{"id": 2, "files": [str((project / "other.py").resolve())]}]
    path.write_text(USER.replace("return None", "return ''"), encoding="utf-8")
    assert [item.lines for item in uel.observe(folder, project, REVERTS, "x", other).rewrites] == [1]


def test_changes_made_by_commands_in_a_turn_are_followed_not_reported(setup):
    project, folder, path = setup
    formatted = WRITTEN.replace("    except OSError:\n", "    except (OSError):\n")   # a formatter run as a command
    path.write_text(formatted, encoding="utf-8")
    assert uel.follow_own_changes(folder, project, set()) == 1
    entry = stored(folder)[str(path.resolve())]
    assert entry["text"] == formatted and entry["ranges"] == [[1, 3], [4, 5]]
    assert not uel.observe(folder, project, REVERTS, "x")
    path.write_text("x = 1\n", encoding="utf-8")                         # the edit tools' file: left to remember
    assert uel.follow_own_changes(folder, project, {str(path.resolve())}) == 0
    assert stored(folder)[str(path.resolve())]["text"] == formatted
    path.write_text(ORIGINAL, encoding="utf-8")                          # back to the original: forgotten
    assert uel.follow_own_changes(folder, project, set()) == 1 and stored(folder) == {}


def test_a_file_edited_again_keeps_carlegids_earlier_lines(setup):
    project, folder, path = setup
    again = WRITTEN + "\n\ndef save(path, text):\n    open(path, 'w').write(text)\n"
    remember(folder, project, path, WRITTEN, again, checkpoint=2, now="2026-12-01T10:10:00")
    entry = stored(folder)[str(path.resolve())]
    assert entry["checkpoint"] == 2 and entry["ranges"] == [[1, 9]]            # turn 1 lines 1-4, turn 2 lines 5-8
    path.write_text(again.replace(WRITTEN, USER), encoding="utf-8")       # the user rewrites the first turn's lines
    assert [item.lines for item in uel.observe(folder, project, REVERTS, "x").rewrites] == [3]


def test_names_file():
    assert uel.names_file("fix src/app/loader.py please", "src/app/loader.py")
    assert uel.names_file("in Loader.py the bug is back", "src/loader.py")
    assert not uel.names_file("the loader.pyc file", "loader.py")
    assert not uel.names_file("the loader module", "loader.py")


# --------------------------------------------------------------------------- #
# Side call and proposals
# --------------------------------------------------------------------------- #

def test_summary_parsing():
    assert uel.parse_summary("NONE") is None and uel.parse_summary("  none.") is None and uel.parse_summary("") is None
    assert uel.parse_summary('"Prefer guard clauses."') == "Prefer guard clauses."
    assert len(uel.parse_summary("x" * 1000)) == uel.MAX_SUMMARY_CHARS


def test_style_proposal_is_one_side_call_and_confirm_only(services, setup):
    project, folder, path = setup
    path.write_text(USER, encoding="utf-8")
    observation = uel.observe(folder, project, REVERTS, "x")
    prompts = []

    async def ask(prompt):
        prompts.append(prompt)
        return "Prefer an explicit existence check to try/except for expected cases."

    proposal = asyncio.run(uel.propose_style(services, project, observation, ask, None, None))
    assert len(prompts) == 1 and "File loader.py:" in prompts[0] and "+     if not Path(path).exists():" in prompts[0]
    assert proposal["section"] == "Decisions" and proposal["entry"] is True
    assert "from the user's own edit of loader.py: Prefer an explicit existence check" in proposal["text"]
    assert not (project / ".carlegid").exists()                         # nothing written without the confirmation

    async def none(prompt):
        return "NONE"

    async def broken(prompt):
        raise RuntimeError("model gone")

    assert asyncio.run(uel.propose_style(services, project, observation, none, None, None)) is None
    assert asyncio.run(uel.propose_style(services, project, observation, broken, None, None)) is None


def test_undo_proposal_is_an_incident(services, setup):
    project, folder, path = setup
    observation = uel.Observation(undone=[uel.Undone(str(path), "loader.py", "Make load return None")])
    proposal = asyncio.run(uel.propose_undone(services, project, observation, "loader.py: try again", None, None))
    assert proposal["section"] == "Incidents"
    assert "the user undid CarlEgid's change to loader.py (made for \"Make load return None\")" in proposal["text"]
    assert asyncio.run(uel.propose_undone(services, project, uel.Observation(), "x", None, None)) is None


# --------------------------------------------------------------------------- #
# The whole turn
# --------------------------------------------------------------------------- #

def _turn(api, chat, text):
    response = api.post("/api/chat", json={"conversation_id": chat, "message": text, "model": MODEL, "effort": "fast",
                                           "language": "en", "verification": "off"})
    assert response.status_code == 200, response.text
    events = [json.loads(line[5:]) for line in response.text.splitlines() if line.startswith("data:")]
    assert events[-1]["type"] == "done" and not [e for e in events if e["type"] == "error"], events


def _run_two_turns(isolated_settings, tmp_path, on: bool):
    from engine.main import create_app

    project = tmp_path / ("on" if on else "off")
    project.mkdir()
    (project / "loader.py").write_text(ORIGINAL, encoding="utf-8")
    application = create_app()
    with TestClient(application, client=("127.0.0.1", 50000)) as api:
        services = application.state.services
        services.settings.agent.learn_from_user_edits = on
        chat = services.conversations.create_conversation(model=MODEL)["id"]
        services.conversations.update_conversation(chat, code_folder=str(project))
        tools = [services.tools.get(name) for name in ("read_file", "write_file")]
        scripted = offline(services, [
            [call_chunk("read_file", {"path": "loader.py"})],
            [call_chunk("write_file", {"path": "loader.py", "content": WRITTEN})],
            [final_chunk("load returns None on a missing file.")],
            [final_chunk("Noted.")],
        ], tools)
        side_prompts = []

        async def side_call(model, messages, **kwargs):
            side_prompts.append(messages[-1]["content"])
            return {"content": "Prefer an explicit existence check to try/except."}

        services.ollama.chat = side_call
        _turn(api, chat, "Make load in loader.py return None when the file is missing")
        (project / "loader.py").write_text(USER, encoding="utf-8")       # the user rewrites CarlEgid's lines
        _turn(api, chat, "Now add a cache to load in loader.py")
        from engine.memory.proposals import KIND_KNOWLEDGE, PENDING, proposal_store

        deadline = time.monotonic() + 10
        found: list[dict] = []
        while on and not found and time.monotonic() < deadline:          # the side call runs in the background
            found = [p for p in proposal_store(services).list(None, PENDING, KIND_KNOWLEDGE)
                     if "own edit" in str(p.get("text"))]
            time.sleep(0.05)
        store = services.checkpoints.chat_folder(chat) / uel.STORE_FILE
        prompt = "\n".join(str(m.get("content")) for m in scripted.calls[-1])
        return prompt, store, found, side_prompts


def test_whole_turn_off_stores_nothing(isolated_settings, tmp_path):
    prompt, store, found, side_prompts = _run_two_turns(isolated_settings, tmp_path, on=False)
    assert not store.exists() and "rewrote lines you had written" not in prompt
    assert [p for p in side_prompts if "rewrote them by hand" in p] == []


def test_whole_turn_on_gives_the_note_and_a_proposal(isolated_settings, tmp_path):
    prompt, store, found, side_prompts = _run_two_turns(isolated_settings, tmp_path, on=True)
    assert "the user rewrote lines you had written in loader.py" in prompt
    assert len([p for p in side_prompts if "rewrote them by hand" in p]) == 1
    [proposal] = found
    assert proposal["section"] == "Decisions" and "Prefer an explicit existence check" in proposal["text"]
    assert store.exists()                     # turn 2 wrote nothing: the rewritten entry was reported and dropped
    assert json.loads(store.read_text(encoding="utf-8"))["files"] == {}
