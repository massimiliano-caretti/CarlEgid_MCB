"""The Entity and the legacy profiles' folders (engine/core/persons.py). With storage.legacy_persons off (the default)
only the Entity, CarlEgid, in the data folder itself, whatever cards the folder holds; on (the rollback), one folder
holds everything of a profile and before the move the same names resolve to the legacy places; no module builds a
person's path by itself."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from engine.core import persons

ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture()
def legacy():
    persons.configure(Path("/nonexistent"), legacy=True)
    yield
    persons.configure(Path("/nonexistent"), legacy=False)


def _card(data_dir: Path, person_id: str = "", owner: str = "u1") -> Path:
    return persons.create(data_dir, persons.Person(person_id or persons.DEFAULT_MAIN, "main", "Someone", "Else",
                                                   "2026-10-11", "masculine", height_cm=190, human_age=40,
                                                   background=("a degree",), owner=owner), "user_u1")


def test_the_entity_is_carlegid_with_no_body_and_no_studies(tmp_path):
    _card(tmp_path)
    persons.configure(tmp_path, "u1", legacy=False)
    assert not persons.legacy()
    assert persons.name() == "CarlEgid" and persons.person() is persons.ENTITY
    assert persons.ENTITY.body == "" and persons.ENTITY.background == () and persons.ENTITY.voice == ""
    assert persons.known_names() == ("CarlEgid",) and persons.everyone() == [persons.ENTITY]
    assert persons.main_of(tmp_path, "u1") is None and persons.speaker_of(tmp_path, "u1") == persons.MAIN
    assert persons.person_dir(tmp_path, persons.MAIN) == tmp_path               # never the card's folder
    entity = persons.layout(persons.person_dir(tmp_path, persons.MAIN), persons.MAIN)
    assert entity.legacy and entity.memories_dir == tmp_path / "memory"
    assert entity.conversations_file == tmp_path / "chat_history.sqlite3"
    assert entity.gender_file == tmp_path / "assistant_identity.json"


def test_before_the_move_the_legacy_places(tmp_path):
    main = persons.layout(persons.person_dir(tmp_path, persons.MAIN), persons.MAIN)
    friend = persons.layout(persons.person_dir(tmp_path, persons.FRIEND), persons.FRIEND)
    assert main.legacy and main.mind_store == tmp_path / "personality" / "personality.sqlite3"
    assert main.memories_dir == tmp_path / "memory" and main.conversations_file == tmp_path / "chat_history.sqlite3"
    assert main.talks_with(persons.FRIEND) == tmp_path / "personality" / f"{persons.FRIEND}_talks.sqlite3"
    assert friend.mind_store == tmp_path / persons.FRIEND / "personality" / "personality.sqlite3"
    assert friend.talks_with(persons.MAIN) == tmp_path / persons.FRIEND / "talks.sqlite3"
    assert persons.identity(main.root, persons.MAIN).full_name == "CarlEgid"


def test_with_the_switch_on_a_created_person_holds_every_part_in_her_folder(tmp_path, legacy):
    folder = _card(tmp_path, "ref")
    assert folder == tmp_path / "Synthetic_Person" / "user_u1" / "Someone_Else_2026-10-11"
    assert persons.person_dir(tmp_path, "ref") == folder
    layout = persons.layout(folder, "ref")
    assert not layout.legacy
    parts = [layout.mind_store, layout.memories_dir, layout.conversations_file, layout.works_dir,
             layout.self_image_dir, layout.gender_file, layout.talks_with("other"), layout.records_dir,
             layout.devices_file, layout.logs_dir, layout.questionnaire_file]
    assert all(folder in path.parents for path in parts)
    persons.configure(tmp_path, "u1", legacy=True)
    assert persons.MAIN == "ref" and persons.name() == "Someone"
    assert "a man of 40, 190 cm tall" in persons.person().body
    assert persons.main_of(tmp_path, "u1").id == "ref" and "Someone" in persons.known_names()


def test_settings_of_her_friend_point_to_her_folder(tmp_path, legacy):
    from engine.core.settings.root import PathSettings
    folder = persons.create(tmp_path, persons.default(persons.FRIEND))
    paths = PathSettings(data_dir=tmp_path, person_id=persons.FRIEND, person_dir=folder)
    assert paths.person.mind_store == folder / "mind" / "personality.sqlite3"
    assert PathSettings(data_dir=tmp_path).memory_dir == tmp_path / "memory"           # the main person, legacy


def test_no_module_builds_a_persons_path_by_itself():
    """A person's parts are named only by persons.Layout: no `/ "personality" / "personality.sqlite3"` elsewhere."""
    pattern = re.compile(r'/\s*"personality"\s*/\s*"(?:personality\.sqlite3|gallery|self_image|\w+_talks\.sqlite3)"')
    found = [f"{path.relative_to(ROOT)}:{number}" for path in (ROOT / "engine").rglob("*.py")
             for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1) if pattern.search(line)]
    assert found == []
