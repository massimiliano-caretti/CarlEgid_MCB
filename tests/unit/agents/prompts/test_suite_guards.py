"""
Guards of the test suite itself (tests/conftest.py):
  - frozen_clock / freeze_wall_clock: the minute-resolution time in the model's text is frozen everywhere it is
    read (per-turn note, history stamps, stored timestamps) and restored afterwards, also in modules imported late;
  - the live-commentary rate limiter (a module global) is fresh for every test, so one test's frame never turns the
    next test's first frame into a 429;
  - settings read without isolated_settings (and during the collection) never point at the real data/ folder, the
    "~/..." settings and the terminal client's configuration and history never at the real home;
  - the owner's own CARLEGID_CONFIG in the shell that runs the tests is always ignored;
  - the tests marked slow are skipped by default and run with --run-slow.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

# "conftest", the module pytest loaded: "tests.conftest" would be a second copy (its own session caches)
from tests.conftest import FROZEN_NOW, PROJECT_ROOT, SESSION_DIR, database_template, freeze_wall_clock


def test_frozen_clock_reaches_every_reader_of_the_wall_clock(frozen_clock):
    from engine.agents.prompts import prompts
    from engine.core import ids
    from engine.core.awareness import time_awareness

    assert frozen_clock == FROZEN_NOW
    assert time_awareness.local_now() == FROZEN_NOW
    assert prompts.local_now() == FROZEN_NOW                          # imported by name: patched in place too
    assert ids.utc_now_iso() == "2026-10-04T10:30:00+00:00"
    assert "Sunday 4 October 2026" in prompts.specialist_dynamic_note("")


def test_freeze_wall_clock_restores_the_real_functions_even_in_modules_imported_inside():
    from engine.agents.prompts import prompts
    from engine.core import ids
    from engine.core.awareness import time_awareness

    real_now, real_iso = time_awareness.local_now, ids.utc_now_iso
    late = "engine.core.time_awareness_late_importer_probe"
    with freeze_wall_clock():
        module = type(sys)(late)
        module.local_now = time_awareness.local_now                 # what "from ... import local_now" binds now
        sys.modules[late] = module
        assert module.local_now() == FROZEN_NOW
    try:
        assert time_awareness.local_now is real_now and ids.utc_now_iso is real_iso
        assert prompts.local_now is real_now
        assert module.local_now is real_now
    finally:
        sys.modules.pop(late, None)


def test_every_test_gets_a_fresh_commentary_limiter_part_one():
    import engine.api.routes.devices.camera_mode as routes_camera

    assert routes_camera._commentary_limiter.retry_after("guest:127.0.0.1:camera", 3600) == 0
    assert routes_camera._commentary_limiter.retry_after("guest:127.0.0.1:camera", 3600) > 0


def test_every_test_gets_a_fresh_commentary_limiter_part_two():
    import engine.api.routes.devices.camera_mode as routes_camera

    # The frame of the previous test (one hour interval) is forgotten
    assert routes_camera._commentary_limiter.retry_after("guest:127.0.0.1:camera", 3600) == 0


def test_settings_read_without_isolated_settings_never_point_at_the_real_data_folder():
    from engine.core import settings as settings_module

    settings_module.get_settings.cache_clear()
    try:
        data_dir = settings_module.get_settings().paths.data_dir.resolve()
    finally:
        settings_module.get_settings.cache_clear()
    real = (PROJECT_ROOT / "data").resolve()
    assert data_dir != real and real not in data_dir.parents


def test_isolated_settings_use_the_test_own_folder(isolated_settings, tmp_path):
    assert isolated_settings.paths.data_dir == tmp_path / "data"
    # The "~/..." settings live in a fake home of the test: the owner's real instruction file is never read
    assert Path(isolated_settings.memory.user_instructions_file) == tmp_path / "home" / ".carlegid" / "CarlEgid.md"
    assert Path(isolated_settings.bioinformatics.data_dir).is_relative_to(tmp_path / "home")
    text = (tmp_path / "settings.yaml").read_text(encoding="utf-8")
    assert "~/" not in text and str(Path.home()) + "/" not in text.replace(str(tmp_path), "")


def test_the_database_template_is_a_complete_empty_database(services):
    database_file = services.settings.paths.database_file
    assert database_template() is None or database_file.read_bytes()[:16] == b"SQLite format 3\x00"
    assert services.database.query("SELECT COUNT(*) FROM conversations")[0][0] == 0
    created = services.conversations.create_conversation()
    assert services.conversations.get_conversation(created["id"])["id"] == created["id"]


def test_the_terminal_client_never_uses_the_real_configuration_or_history(monkeypatch):
    monkeypatch.syspath_prepend(str(PROJECT_ROOT / "integrations" / "cli"))
    from carlegid_cli import app, client

    home = Path.home().resolve()
    for path in (client.CLI_CONFIG, app.HISTORY_FILE):
        assert home not in path.resolve().parents or path.resolve().is_relative_to(Path("/tmp")), path
    client.save_cli_config({"last_conversation": "c-guard"})
    assert client.load_cli_config() == {"last_conversation": "c-guard"}


def test_the_session_configuration_is_the_isolated_one():
    assert os.environ["CARLEGID_CONFIG"] == str(SESSION_DIR / "settings.yaml")


@pytest.mark.slow
def test_a_slow_marked_test_only_runs_when_asked():
    assert os.environ.get("CARLEGID_SLOW_PROBE") == "1"


def test_the_owners_carlegid_config_is_ignored_and_slow_tests_skipped(tmp_path):
    """A pytest run from a shell with the owner's CARLEGID_CONFIG: the session still uses its isolated settings, the
    slow test is skipped by default and runs with --run-slow."""
    owner = tmp_path / "owner_settings.yaml"
    owner.write_text("paths:\n  data_dir: /nonexistent/owner-data\n", encoding="utf-8")
    env = {**os.environ, "CARLEGID_CONFIG": str(owner), "CARLEGID_SLOW_PROBE": "1"}
    env.pop("CARLEGID_TESTS_SLOW", None)
    base = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-rs", __file__,
            "-k", "session_configuration_is_the_isolated_one or slow_marked_test_only_runs"]
    default = subprocess.run(base, cwd=PROJECT_ROOT, env=env, capture_output=True, text=True, timeout=300)
    assert default.returncode == 0 and "1 passed, 1 skipped" in default.stdout, default.stdout[-2000:]
    asked = subprocess.run(base + ["--run-slow"], cwd=PROJECT_ROOT, env=env, capture_output=True, text=True,
                           timeout=300)
    assert asked.returncode == 0 and "2 passed" in asked.stdout, asked.stdout[-2000:]
