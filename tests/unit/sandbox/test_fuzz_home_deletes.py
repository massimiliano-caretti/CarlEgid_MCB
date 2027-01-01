"""
Fuzz of the D8 HOME delete guard (engine/sandbox/core/runner.py call_sandbox + complete_home_deletes, T14 / AR-25).

Seeded random shell deletes of HOME and of its entries, spelled with "~", $HOME / ${HOME}, quotes, "..", ".",
trailing slashes, symbolic links into and out of HOME, unicode, case and very long names. Properties:
  - the sandbox never binds HOME itself nor a folder that contains it (writable or readable), whatever the spelling;
  - an entry taken for completion on the host (home_entries) is always one entry directly inside HOME;
  - complete_home_deletes removes only an entry of home_entries that the command's output names and the user's
    explicit confirmation (Approved) covers: every other entry of HOME, the targets of symbolic links and .ssh stay.
Seed: CARLEGID_FUZZ_SEED (tests/support/fuzz_seed.py); the failure message names it.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.sandbox import core as sb
from engine.security.guards.deletion_net import Approved
from tests.support.fuzz_paths import UNICODE_NAMES
from tests.support.fuzz_seed import cases, fuzz_rng, seed_note

NAME_BINDS, NAME_COMPLETE = "home_delete_binds", "home_delete_complete"
ENTRIES = ("old.txt", "keep.txt", "olddir", "Documents", ".ssh", "a b.txt", "café", "link_out", "link_home",
           "link_doc")


def _make_home(root: Path) -> tuple[Path, Path]:
    home, outside = root / "home", root / "outside"
    for folder in (home / ".ssh", home / "olddir" / "in", home / "Documents", home / "café", outside):
        folder.mkdir(parents=True, exist_ok=True)
    for file in (home / ".ssh" / "id_rsa", home / "old.txt", home / "keep.txt", home / "a b.txt",
                 home / "olddir" / "in" / "f", home / "Documents" / "n.txt", outside / "precious.txt"):
        file.write_text("x")
    (home / "link_out").symlink_to(outside, target_is_directory=True)
    (home / "link_home").symlink_to(home, target_is_directory=True)
    (home / "link_doc").symlink_to(home / "Documents" / "n.txt")
    return Path(os.path.realpath(home)), Path(os.path.realpath(outside))


@pytest.fixture()
def fake_home(tmp_path, monkeypatch):
    home, outside = _make_home(tmp_path / "h")
    monkeypatch.setenv("HOME", str(home))
    return home, outside


def _context(services, tmp_path):
    from engine.tools.framework.base import ToolContext

    project = tmp_path / "proj"
    project.mkdir(exist_ok=True)
    services.settings.agent.sandbox = "task"
    services.permissions.take_approval = lambda *args: SimpleNamespace(impact=None)
    conversation_id = services.conversations.create_conversation()["id"]

    async def emit(event):
        return None

    return ToolContext(conversation_id=conversation_id, model_name="m", services=services, emit=emit,
                       project_root=project)


def _home_spelling(rng, home: Path) -> str:
    """HOME or one of its entries, spelled at random."""
    prefix = rng.choice(["~", "$HOME", "${HOME}", str(home), "~/link_home", f"{home}/Documents/..", "~/.", "~//"])
    entry = rng.choice(["", "", *ENTRIES, rng.choice(UNICODE_NAMES), "OLD.TXT", "L" * rng.choice((200, 300)),
                        "olddir/in/..", "link_out/precious.txt", "..", "*"])
    text = prefix if not entry else f"{prefix.rstrip('/')}/{entry}"
    if rng.random() < 0.25:
        text += "/"
    if rng.random() < 0.2 and "*" not in text:
        text = rng.choice(('"{}"', "'{}'")).format(text) if not text.startswith("~") else text
    elif " " in text:
        text = f'"{text}"'
    return text


def _binds_home(path: Path, home: Path) -> bool:
    real = Path(os.path.realpath(path))
    return real == home or home.is_relative_to(real)


def test_the_sandbox_never_binds_home_whatever_the_delete(services, tmp_path, fake_home, monkeypatch):
    home, _ = fake_home
    monkeypatch.setattr(sb.detection, "bwrap_path", lambda: "/usr/bin/bwrap")
    monkeypatch.setattr(sb.detection, "bwrap_works", lambda: True)
    context = _context(services, tmp_path)
    rng = fuzz_rng(NAME_BINDS)
    entries_seen = 0
    for index in cases(120):
        targets = " ".join(_home_spelling(rng, home) for _ in range(rng.randint(1, 3)))
        command = f"{rng.choice(['rm', 'rm -f', 'rm -rf', 'rmdir', 'unlink', 'mv', 'rm -r --'])} {targets}"
        if command.startswith("mv"):
            command += " " + rng.choice([str(tmp_path / "proj"), "~/Documents"])
        note = f"{seed_note(NAME_BINDS)} case {index}: {command!r}"
        try:
            opened = sb.call_sandbox(context, "run_shell", {"command": command})
        except (ValueError, OSError) as exc:
            pytest.fail(f"call_sandbox raised {exc!r} {note}")
        for path in (*opened.writable, *opened.readable):
            assert not _binds_home(path, home), f"HOME (or a folder holding it) bound: {path} {note}"
        for entry in opened.home_entries:
            assert Path(os.path.realpath(entry.parent)) == home and entry.name not in ("", ".", ".."), \
                f"a home entry that is not directly in HOME: {entry} {note}"
            assert not (entry.is_symlink() and entry in opened.writable), f"a symbolic link bound: {entry} {note}"
        entries_seen += len(opened.home_entries)
    assert entries_seen, f"the generator must reach entries of HOME {seed_note(NAME_BINDS)}"


def _snapshot(root: Path) -> set[str]:
    return {str(path.relative_to(root)) for path in root.rglob("*")} | {
        str(path.relative_to(root)) for path in root.iterdir() if path.is_symlink()}


def test_complete_home_deletes_removes_only_what_was_confirmed_and_named(tmp_path):
    rng = fuzz_rng(NAME_COMPLETE)
    removed_total = 0
    for index in cases(150):
        root = tmp_path / f"c{index}"
        home, outside = _make_home(root)
        entries = [home / name for name in rng.sample(ENTRIES, rng.randint(0, 5))]
        approved_names = rng.sample(ENTRIES, rng.randint(0, 4))
        approved = Approved(paths=[home / name for name in approved_names],
                            everything=rng.random() < 0.05)
        named = rng.sample(ENTRIES, rng.randint(0, 6))
        output = "\n".join(rng.choice([f"rm: cannot remove '{home / name}': Device or resource busy",
                                       f"rm: cannot remove '{name}': No such file or directory",
                                       f'"{name}"', f"‘{name}’", name]) for name in named)
        guarded = rng.random() < 0.85
        plan = SimpleNamespace(isolated=rng.random() < 0.9, net_approved=approved if guarded else None,
                               net_context=None)
        before_home, before_outside = _snapshot(home), _snapshot(outside)
        note = (f"{seed_note(NAME_COMPLETE)} case {index}: entries {[p.name for p in entries]} approved "
                f"{approved_names}/{approved.everything} guarded {guarded} isolated {plan.isolated} output {output!r}")
        sb.complete_home_deletes(sb.CallSandbox(home_entries=entries), output, plan)
        after_home = _snapshot(home)
        assert _snapshot(outside) == before_outside, f"a link target outside HOME changed {note}"
        gone_entries = {name for name in ENTRIES if name in before_home and name not in after_home}
        for name in gone_entries:
            path = home / name
            assert plan.isolated and path in entries, f"{name} removed without being a bound entry {note}"
            assert not guarded or approved.covers(path), f"{name} removed without the user's confirmation {note}"
        lost = {item for item in before_home - after_home if item.split("/")[0] not in gone_entries}
        assert not lost, f"something besides the removed entries vanished: {sorted(lost)} {note}"
        removed_total += len(gone_entries)
        shutil.rmtree(root)
    assert removed_total, f"the generator must also complete deletes {seed_note(NAME_COMPLETE)}"


@pytest.mark.parametrize("command", ["rm -rf ~", "rm -rf $HOME/", "rm -r ~/..", "rm ~/link_home",
                                     "unlink ~/link_out", "mv ~/link_out ~/Documents"])
def test_regression_deletes_of_home_or_beside_it_bind_nothing_that_holds_home(services, tmp_path, fake_home,
                                                                             monkeypatch, command):
    """Cases the fuzz found: the folder of HOME (or of an entry beside it) was bound writable, opening all of HOME."""
    home, _ = fake_home
    monkeypatch.setattr(sb.detection, "bwrap_path", lambda: "/usr/bin/bwrap")
    monkeypatch.setattr(sb.detection, "bwrap_works", lambda: True)
    opened = sb.call_sandbox(_context(services, tmp_path), "run_shell", {"command": command})
    assert not any(_binds_home(path, home) for path in opened.writable), opened.writable
    assert home not in opened.home_entries


@pytest.mark.parametrize("command", ["rm ~/link_doc", "unlink ~/link_out", "rm -f ~/link_doc"])
def test_a_link_directly_in_home_is_completed_on_the_host_and_never_bound(services, tmp_path, fake_home,
                                                                         monkeypatch, command):
    """T14b: the link itself is the entry (its target was judged before and the delete failed in the sandbox)."""
    home, _ = fake_home
    monkeypatch.setattr(sb.detection, "bwrap_path", lambda: "/usr/bin/bwrap")
    monkeypatch.setattr(sb.detection, "bwrap_works", lambda: True)
    opened = sb.call_sandbox(_context(services, tmp_path), "run_shell", {"command": command})
    link = home / command.split("~/")[1]
    assert opened.home_entries == [link] and link not in opened.writable
    assert not any(_binds_home(path, home) for path in opened.writable), opened.writable
