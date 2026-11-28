"""
Engine services with chat spaces on (storage.chat_spaces; engine/storage/chat_spaces.py): the main person lives in her
own folder (so her chats are a file of their own beside the framework's) and the database is the router.
"""

from __future__ import annotations

import pytest

from engine.core import legacy_ids, persons

MAIN_FIRST, MAIN_LAST = "Ada", "Example"


def make_main_person(data_dir) -> None:
    persons.create(data_dir, persons.Person(id=legacy_ids.MAIN_ID, role="main", first_name=MAIN_FIRST,
                                            last_name=MAIN_LAST, born="2026-01-01", gender="feminine"))
    persons.configure(data_dir)


@pytest.fixture()
def spaced_settings(isolated_settings):
    make_main_person(isolated_settings.paths.data_dir)
    isolated_settings.storage.chat_spaces = True
    yield isolated_settings
    isolated_settings.storage.chat_spaces = False


@pytest.fixture()
def spaced_services(spaced_settings):
    from engine.app.container import build_services
    from tests.conftest import _offline_model_queries

    built = build_services(spaced_settings)
    _offline_model_queries(built.ollama)
    yield built
    built.database.close()
