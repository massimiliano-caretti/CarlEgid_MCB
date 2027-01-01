"""
A change of several files is written whole or not at all (engine/coding/strategies/arena_write.py): an error puts the
files already written back, an engine that stopped in the middle is put right at its next start, and a file somebody
edited meanwhile is never touched.
"""

from __future__ import annotations

import pytest

from engine.coding.strategies import arena, arena_write
from engine.coding.strategies.arena import AttemptResult, arena_store
from engine.coding.workspace.worktrees import FileChange, text_hash

BEFORE = {"a.py": "a = 1\n", "b.py": "b = 1\r\n", "gone.py": "x\n"}
AFTER = {"a.py": "a = 2\n", "b.py": "b = 2\r\n", "gone.py": None, "sub/new.py": "n = 1\n"}


@pytest.fixture()
def ready(services, tmp_path):
    root = tmp_path / "code"
    root.mkdir()
    for name, text in BEFORE.items():
        (root / name).write_bytes(text.encode())
    chat = services.conversations.create_conversation(model=None, title="t", user_id=None)["id"]
    store = arena_store(services)
    record = store.create(chat, root, "task", kind="team")
    attempt = AttemptResult(1, status="done")
    attempt.set_changes([FileChange(name, BEFORE.get(name), after, text_hash(BEFORE.get(name)))
                         for name, after in AFTER.items()], [])
    record.attempts, record.status = [attempt], arena.STATUS_READY
    store.save(record)
    return store, record, root


def state(root):
    return {path.relative_to(root).as_posix(): path.read_bytes().decode() for path in root.rglob("*") if path.is_file()}


def stops_at(monkeypatch, number, error):
    """The write of file `number` fails."""
    real, count = arena_write._put, []

    def put(target, data):
        count.append(target)
        if len(count) == number:
            raise error
        return real(target, data)
    monkeypatch.setattr(arena_write, "_put", put)


@pytest.mark.parametrize("number", [1, 2, 3, 4])
def test_an_error_in_the_middle_leaves_the_folder_as_it_was(services, ready, monkeypatch, number):
    store, record, root = ready
    with monkeypatch.context() as patched:
        stops_at(patched, number, OSError("No space left on device"))
        with pytest.raises(arena.ArenaError, match="nothing was applied.*No space left"):
            store.apply(services, record, 1)
    assert state(root) == BEFORE
    kept = store.get(record.id)
    assert kept.status == arena.STATUS_READY and kept.applying is None
    assert sorted(store.apply(services, kept, 1)) == sorted(AFTER), "it can be applied once the cause is gone"
    assert state(root) == {name: text for name, text in AFTER.items() if text is not None}


def half_written(services, store, record, root, monkeypatch, number):
    """What an engine killed at file `number` leaves: nothing in its process runs after it."""
    class Killed(BaseException):
        pass
    with monkeypatch.context() as patched:
        stops_at(patched, number, Killed())
        patched.setattr(arena_write, "_read", lambda path: b"(the process is gone: nothing is put back)")
        saves = []
        patched.setattr(store, "save", lambda rec: saves.append(1) or (len(saves) == 1 and type(store).save(store, rec)))
        with pytest.raises(Killed):
            store.apply(services, record, 1)
    return store.get(record.id)


@pytest.mark.parametrize("number", [2, 3, 4])
def test_a_write_cut_by_a_stop_is_put_right_at_the_next_start(services, ready, monkeypatch, number):
    store, record, root = ready
    left = half_written(services, store, record, root, monkeypatch, number)
    assert left.applying and state(root) != BEFORE, "the case is not the one meant"
    assert store.recover_interrupted(services.checkpoints) == 1
    assert state(root) == BEFORE
    kept = store.get(record.id)
    assert kept.applying is None and kept.status == arena.STATUS_READY and "interrupted" in kept.message
    assert store.recover_interrupted(services.checkpoints) == 0
    assert sorted(store.apply(services, kept, 1)) == sorted(AFTER)


def test_the_next_apply_puts_it_right_too(services, ready, monkeypatch):
    store, record, root = ready
    left = half_written(services, store, record, root, monkeypatch, 3)
    assert sorted(store.apply(services, left, 1)) == sorted(AFTER)
    assert state(root) == {name: text for name, text in AFTER.items() if text is not None}


def test_a_file_edited_after_the_stop_is_never_touched(services, ready, monkeypatch):
    store, record, root = ready
    left = half_written(services, store, record, root, monkeypatch, 3)
    (root / "a.py").write_text("a = 'mine'\n")
    store.recover_interrupted(services.checkpoints)
    assert (root / "a.py").read_text() == "a = 'mine'\n" and (root / "b.py").read_bytes() == b"b = 1\r\n"
    assert "a.py" in store.get(left.id).message
    with pytest.raises(arena.ArenaError, match="a.py"):
        store.apply(services, store.get(left.id), 1)


def test_a_write_in_progress_here_is_not_an_interrupted_one(services, ready, monkeypatch):
    store, record, root = ready
    seen = []
    real = arena_write._put
    monkeypatch.setattr(arena_write, "_put", lambda target, data: (
        real(target, data), seen.append(store.recover_interrupted(services.checkpoints))))
    store.apply(services, record, 1)
    assert seen == [0] * len(AFTER) and store.get(record.id).status == arena.STATUS_APPLIED
