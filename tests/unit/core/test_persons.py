"""The Entity and the profile folders an earlier layout left (engine/core/persons.py): only the Entity, CarlEgid, in
the data folder itself, whatever cards the folder holds; a left folder is found and read, never written; no module
builds a profile's path by itself."""

from __future__ import annotations

import re
from pathlib import Path

from engine.core import persons
from tests.support.legacy_cards import write_card

ROOT = Path(__file__).resolve().parents[3]


def _card(data_dir: Path, person_id: str = "ref", owner: str = "u1") -> Path:
    return write_card(data_dir, persons.Person(person_id, "main", "Someone", "Else", "2026-10-11", "masculine",
                                               owner=owner), "user_u1")


def test_the_entity_is_carlegid_whatever_cards_the_folder_holds(tmp_path):
    _card(tmp_path, persons.MAIN)
    assert persons.name() == "CarlEgid" and persons.ENTITY.full_name == "CarlEgid"
    assert persons.known_names() == ("CarlEgid",) and persons.everyone() == [persons.ENTITY]
    assert persons.person_dir(tmp_path, persons.MAIN) == tmp_path               # never the card's folder
    entity = persons.layout(persons.person_dir(tmp_path, persons.MAIN), persons.MAIN)
    assert entity.legacy and entity.memories_dir == tmp_path / "memory"
    assert entity.conversations_file == tmp_path / "chat_history.sqlite3"
    assert persons.identity(entity.root, persons.MAIN) == persons.ENTITY


def test_a_left_profile_folder_is_found_and_read(tmp_path):
    folder = _card(tmp_path)
    assert folder == tmp_path / "accounts" / "user_u1" / "Someone_Else_2026-10-11"
    assert persons.folders(tmp_path) == {"ref": folder}
    card = persons.identity(folder, "ref")
    assert (card.full_name, card.owner, card.gender) == ("Someone Else", "u1", "masculine")
    layout = persons.layout(folder, "ref")
    assert not layout.legacy and layout.identity_file == folder / "person.json"
    assert layout.conversations_file == folder / "conversations" / "conversations.sqlite3"
    assert layout.memories_dir == folder / "memories"
    assert persons.person_dir(tmp_path, "ref") == tmp_path / "ref"              # nothing redirected to it


def test_a_profile_of_before_the_accounts_level_is_found_too(tmp_path):
    folder = write_card(tmp_path, persons.Person("old", "main", "Old", "One", "2026-10-01"))
    assert persons.folders(tmp_path) == {"old": folder} and folder.parent == tmp_path / "accounts"


def test_settings_point_to_the_data_folder_or_the_configured_one(tmp_path):
    from engine.core.settings.root import PathSettings

    assert PathSettings(data_dir=tmp_path).memory_dir == tmp_path / "memory"
    assert PathSettings(data_dir=tmp_path).conversations_file == tmp_path / "chat_history.sqlite3"
    folder = _card(tmp_path)
    paths = PathSettings(data_dir=tmp_path, person_dir=folder)
    assert paths.conversations_file == folder / "conversations" / "conversations.sqlite3"


def test_no_module_builds_a_persons_path_by_itself():
    """A profile's parts are named only by persons.Layout: no `/ "personality" / "personality.sqlite3"` elsewhere."""
    pattern = re.compile(r'/\s*"personality"\s*/\s*"(?:personality\.sqlite3|gallery|self_image|\w+_talks\.sqlite3)"')
    found = [f"{path.relative_to(ROOT)}:{number}" for path in (ROOT / "engine").rglob("*.py")
             for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1) if pattern.search(line)]
    assert found == []
