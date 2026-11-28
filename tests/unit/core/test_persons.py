"""The synthetic persons' folders (engine/core/persons.py): one folder holds everything of a person; before the move the
same names resolve to the legacy places; no module builds a person's path by itself."""

from __future__ import annotations

import re
from pathlib import Path

from engine.core import persons

ROOT = Path(__file__).resolve().parents[3]


def test_before_the_move_the_legacy_places(tmp_path):
    main_profile = persons.layout(persons.person_dir(tmp_path, persons.MAIN), persons.MAIN)
    pen = persons.layout(persons.person_dir(tmp_path, persons.FRIEND), persons.FRIEND)
    assert main_profile.legacy and main_profile.mind_store == tmp_path / "personality" / "personality.sqlite3"
    assert main_profile.memories_dir == tmp_path / "memory" and main_profile.conversations_file == tmp_path / "chat_history.sqlite3"
    assert main_profile.talks_with(persons.FRIEND) == tmp_path / "personality" / "psecond_talks.sqlite3"
    assert pen.mind_store == tmp_path / "second_profile" / "personality" / "personality.sqlite3"
    assert pen.talks_with(persons.MAIN) == tmp_path / "second_profile" / "talks.sqlite3"
    assert persons.identity(main_profile.root, persons.MAIN).full_name == "MainProfile Test"


def test_a_created_person_holds_every_part_in_her_folder(tmp_path):
    folder = persons.create(tmp_path, persons.Person("main_profile", "main", "MainProfile", "Test", "2026-10-11", "feminine",
                                                     ("CarlEgid",)))
    assert folder == tmp_path / "Synthetic_Person" / "Pmain_Test_2026-10-11"
    assert persons.person_dir(tmp_path, "main_profile") == folder
    layout = persons.layout(folder, "main_profile")
    assert not layout.legacy
    parts = [layout.mind_store, layout.memories_dir, layout.conversations_file, layout.works_dir,
             layout.self_image_dir, layout.gender_file, layout.talks_with("second_profile"), layout.records_dir,
             layout.devices_file, layout.logs_dir, layout.questionnaire_file]
    assert all(folder in path.parents for path in parts)
    assert persons.identity(folder, "main_profile").formerly == ("CarlEgid",)
    persons.configure(tmp_path)
    assert persons.name() == "MainProfile"


def test_settings_of_her_friend_point_to_her_folder(tmp_path):
    from engine.core.settings.root import PathSettings
    folder = persons.create(tmp_path, persons.default("second_profile"))
    paths = PathSettings(data_dir=tmp_path, person_id="second_profile", person_dir=folder)
    assert paths.person.mind_store == folder / "mind" / "personality.sqlite3"
    assert PathSettings(data_dir=tmp_path).memory_dir == tmp_path / "memory"           # the main person, legacy


def test_no_module_builds_a_persons_path_by_itself():
    """A person's parts are named only by persons.Layout: no `/ "personality" / "personality.sqlite3"` elsewhere."""
    pattern = re.compile(r'/\s*"(?:personality"\s*/\s*"(?:personality\.sqlite3|gallery|self_image|psecond_talks)|'
                         r'second_profile"\s*/\s*"(?:personality|talks\.sqlite3))')
    found = [f"{path.relative_to(ROOT)}:{number}" for path in (ROOT / "engine").rglob("*.py")
             for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1) if pattern.search(line)]
    assert found == []


def test_a_new_installation_gets_both_folders_and_an_old_one_keeps_its_places(tmp_path):
    made = persons.ensure_fresh(tmp_path / "new")
    assert sorted(path.name.split("_")[0] for path in made) == ["MainProfile", "SecondProfile"]
    assert persons.ensure_fresh(tmp_path / "new") == []                       # once
    old = tmp_path / "old"
    (old / "personality").mkdir(parents=True)
    assert persons.ensure_fresh(old) == [] and not (old / "Synthetic_Person").exists()
