"""
The turn-path warm-up (engine/app/turn_warm_up.py, performance.warm_turn_path; TODO_LIST L2.2): what the first chat turn
would load on the event loop is loaded at start-up, in a thread, and only for the features that run.
"""

from __future__ import annotations

import asyncio
import importlib.util
import threading
from types import SimpleNamespace

import pytest

from engine.app import turn_warm_up
from engine.core import i18n


def settings(profile: str = "full", warm: bool = True, disabled: tuple[str, ...] = ()) -> SimpleNamespace:
    return SimpleNamespace(performance=SimpleNamespace(warm_turn_path=warm),
                           features=SimpleNamespace(profile=profile, custom=[], disabled=list(disabled)))


def test_every_listed_module_still_exists():
    """A module renamed or removed leaves a stale name: refresh the lists with bench/latency/turn_modules.py."""
    names = turn_warm_up.CHAT_TURN_MODULES + turn_warm_up.CODING_TURN_MODULES + turn_warm_up.PROJECT_MODULES
    assert names and len(set(names)) == len(names)
    missing = [name for name in names if importlib.util.find_spec(name) is None]
    assert not missing, f"stale names, refresh with bench/latency/turn_modules.py: {missing}"
    assert not [name for name in names if name.startswith("engine.api.")]       # the routes: create_app's


def test_the_modules_follow_the_switch_the_profile_and_the_features():
    chat, coding = turn_warm_up.CHAT_TURN_MODULES, turn_warm_up.CODING_TURN_MODULES + turn_warm_up.PROJECT_MODULES
    assert turn_warm_up.modules_for(settings()) == chat + coding
    assert turn_warm_up.modules_for(settings(warm=False)) == ()
    assert turn_warm_up.modules_for(settings("minimal")) == ()                   # loads only what its turns ask for
    assert turn_warm_up.modules_for(settings(disabled=("coding",))) == chat     # no coding turn: none of its modules
    no_agents = turn_warm_up.modules_for(settings(disabled=("agents",)))
    assert no_agents and not [name for name in no_agents if name.startswith("engine.domains.")]
    coding_profile = turn_warm_up.modules_for(settings("coding"))               # coding has no agents feature
    assert set(coding) <= set(coding_profile) and not [n for n in coding_profile if n.startswith("engine.domains.")]


def test_a_module_that_fails_is_skipped(monkeypatch):
    imported = []

    def fake_import(name):
        if name == "engine.gone":
            raise ImportError(name)
        imported.append(name)

    monkeypatch.setattr(turn_warm_up.importlib, "import_module", fake_import)
    assert turn_warm_up.import_all(("engine.a", "engine.gone", "engine.b")) == 2 and imported == ["engine.a", "engine.b"]


def test_warm_loads_the_modules_the_catalogs_and_says_what_it_did(monkeypatch):
    asked = []
    monkeypatch.setattr(turn_warm_up, "import_all", lambda names: asked.append(names) or len(names))
    i18n._cues.cache_clear()
    done = turn_warm_up.warm(settings())
    assert asked == [turn_warm_up.modules_for(settings())]
    assert i18n._cues.cache_info().currsize == len(i18n.catalog_codes())        # the first answer reads none of them
    assert f"{len(asked[0])} modules, {len(i18n.catalog_codes())} catalogs" in done


def test_off_nothing_is_loaded(monkeypatch):
    monkeypatch.setattr(turn_warm_up, "import_all", lambda names: pytest.fail("imported with the switch off"))
    monkeypatch.setattr(i18n, "load_catalogs", lambda: pytest.fail("catalogs read with the switch off"))
    assert turn_warm_up.warm(settings(warm=False)) == ""


def test_load_catalogs_reads_every_catalog_once():
    i18n._cues.cache_clear()
    assert i18n.load_catalogs() == len(i18n.catalog_codes()) > 0
    hits = i18n._cues.cache_info().hits
    i18n.load_catalogs()
    assert i18n._cues.cache_info().hits == hits + len(i18n.catalog_codes())


def test_the_warm_up_keeps_only_the_cue_lists():
    """LANG-1: the cue lists of every catalog stay in memory, the whole catalogs only once a text is shown in them."""
    i18n._cues.cache_clear()
    i18n._catalog.cache_clear()
    i18n.load_catalogs()
    assert i18n._catalog.cache_info().currsize == 0
    cues = i18n._cues("it")
    assert cues and all("|" in key for key in cues) and len(cues) < len(i18n._read("it")) / 20
    assert i18n.cue_list("it", "Delete") == i18n._read("it").get("Delete")      # a one-phrase list: the whole catalog


def test_the_background_start_up_warms_the_turn_path_off_the_event_loop(services, monkeypatch):
    """Regression (L2.2): before, nothing loaded the turn path and the first turn imported it on the loop thread."""
    from engine.app import warm_up

    ran: list[int] = []
    monkeypatch.setattr(turn_warm_up, "warm", lambda current: ran.append(threading.get_ident()) or "")
    services.settings.performance.warm_turn_path = True

    async def start() -> int:
        await warm_up.background_startup(services)
        return threading.get_ident()

    loop_thread = asyncio.run(start())
    assert ran and ran[0] != loop_thread


def test_the_archive_of_the_first_message_is_ready_at_start_up(tmp_path):
    from engine.agents import virtual_context
    from engine.storage.database import Database

    services = SimpleNamespace(database=Database(tmp_path / "chat.db"), settings=SimpleNamespace())
    context = virtual_context.VirtualContext(services)
    if not context.config.enabled:
        pytest.skip("the virtual context is off by default")
    services.virtual_context = context
    virtual_context.prepare(services)
    services.database.transaction = lambda: pytest.fail("the tables were checked again by the first message")
    assert context.archive.number_of("c1", "k1") is None
    virtual_context.prepare(SimpleNamespace(database=None))                      # nothing to prepare: nothing happens
