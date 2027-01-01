"""
Shared configuration of the tests.

The real data in data/ is never touched: the tests that ask for isolated_settings (or services) get their own
temporary data folder (separate database, files, memory); every other test, and the collection itself (a module-level
check such as has_program() already reads the settings), runs with the session's isolated configuration below.
"""

from __future__ import annotations

import atexit
import contextlib
import functools
import gc
import json
import os
import shutil
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import pytest
import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))
from tests.support import network_guard, response_contract_guard  # noqa: E402  (the project folder is on the path)
# Repository indexes built by the tests (engine/coding/repo_index) go to a temporary folder, never to data/
if "CARLEGID_REPO_INDEX_DIR" not in os.environ:
    os.environ["CARLEGID_REPO_INDEX_DIR"] = tempfile.mkdtemp(prefix="carlegid-repo-index-")
    atexit.register(shutil.rmtree, os.environ["CARLEGID_REPO_INDEX_DIR"], True)
# Optional programs and SoundFonts are not auto-detected (a carlegid_tools conda environment, the SoundFont folders):
# the results never depend on what this machine has installed; tests of the detection turn it back on
os.environ.setdefault("CARLEGID_PROGRAM_AUTODETECT", "0")
# The long benches' live-chat guard (scripts/bench/live_chat_guard.py) never asks the owner's running CarlEgid
os.environ.setdefault("CARLEGID_LIVE_ENGINE", "off")


PLACEHOLDER = "CARLEGID_TESTS_FOLDER_PLACEHOLDER_"
# TEST-PORT-1: no local overlay is ever read by the suite, neither this machine's config/settings.local.yaml nor one a
# shell names in CARLEGID_LOCAL_CONFIG. Every configuration the tests load (the session's, each test's, the scripts a
# test starts in a subprocess) sees the versioned settings.yaml only, so the results are the same on every machine. A
# test of the overlay itself sets its own CARLEGID_LOCAL_CONFIG (or removes it) with monkeypatch
_NO_OVERLAY_DIR = Path(tempfile.mkdtemp(prefix="carlegid-tests-no-overlay-"))
atexit.register(shutil.rmtree, _NO_OVERLAY_DIR, True)
NO_LOCAL_OVERLAY = _NO_OVERLAY_DIR / "no-local-overlay.yaml"      # never written: a missing file
os.environ["CARLEGID_LOCAL_CONFIG"] = str(NO_LOCAL_OVERLAY)


@functools.lru_cache(maxsize=1)
def _isolated_config_template() -> tuple[str, tuple[tuple[str, str], ...]]:
    """
    The versioned settings (config/settings.yaml alone: no local overlay, TEST-PORT-1) with no MCP connectors and the
    few values the tests need (offline engines, no warm-up, the guest owner), as YAML text where each folder is a
    placeholder: the data folder, and every "~/..." path (the instruction file ~/.carlegid/CarlEgid.md, models,
    voices, offline catalogues) moved into a fake home of the test, so no result depends on, and no test reads or
    writes, the real home. Parsed and dumped once per session (it is large).
    Returns (text, ((placeholder, path relative to the test folder), ...)).
    """
    from engine.core import settings as settings_module

    previous = os.environ.get("CARLEGID_LOCAL_CONFIG")
    os.environ["CARLEGID_LOCAL_CONFIG"] = str(NO_LOCAL_OVERLAY)       # whatever a test or the shell set meanwhile
    try:
        config = settings_module.load_raw_config(PROJECT_ROOT / "config" / "settings.yaml")
    finally:
        if previous is None:
            os.environ.pop("CARLEGID_LOCAL_CONFIG", None)
        else:
            os.environ["CARLEGID_LOCAL_CONFIG"] = previous
    folders: list[tuple[str, str]] = []

    def placeholder(relative: str) -> str:
        folders.append((f"{PLACEHOLDER}{len(folders)}", relative))
        return folders[-1][0]

    def fake_home(value):
        if isinstance(value, dict):
            return {key: fake_home(item) for key, item in value.items()}
        if isinstance(value, list):
            return [fake_home(item) for item in value]
        if isinstance(value, str) and (value == "~" or value.startswith("~/")):
            return placeholder("home" + value[1:])
        return value

    # Network sign-up needs the owner's invite code by default (server.registration_invites, G:001.0622). The route
    # tests make their network accounts with a plain sign-up to check who may do what, so they run with invites off;
    # the invite rules have their own tests (tests/unit/api/test_invite_routes.py), which turn them on
    config["server"] = {**(config.get("server") or {}), "registration_invites": False}
    # the domain agents: the tests keep checking their code, whatever the shipped switch says
    if isinstance(config.get("agent"), dict):
        config["agent"]["domain_agents"] = True
    # every-turn drop of past notes (2026-11-05, on in the versioned settings): off in tests, whose prompts and prefix
    # checks are written for the window's block policy; tests/unit/llm/context/test_cold_notes.py covers it
    config.setdefault("ollama", {})["latest_note_only"] = False
    # the mandatory account (2026-11-06, on in the versioned settings): off in tests written for the guest owner;
    # tests/interface/test_account_required.py covers it
    config["server"]["account_required"] = False
    # the local owner proof (SEC-16b): off in tests written for the owner at this computer;
    # tests/unit/security/auth/test_local_owner_proof.py sets each mode itself
    config["server"]["local_owner_proof"] = "off"
    config = fake_home(config)
    config["paths"]["data_dir"] = placeholder("data")
    config["mcp_servers"] = {}
    config.setdefault("residency", {})["warm_up_default_model"] = False   # tests never load a model in Ollama
    # No turn-path warm-up (engine/app/turn_warm_up.py): a start-up of a test engine never imports a few hundred
    # modules in a thread while the test runs (tests/unit/app/test_turn_warm_up.py turns it on)
    config.setdefault("performance", {})["warm_turn_path"] = False
    # No heap freeze at the end of a start-up (engine/app/warm_up.py, gc.freeze): a session starts hundreds of test
    # engines in one process, and each freeze moved the running test's engine into the permanent generation, never
    # collected after the test (15-25 MB each; on 2026-12-14 the suite reached 48 GB and the kernel killed it)
    config["performance"]["gc_freeze"] = False
    # Offline for real (tests/support/network_guard.py): Ollama is a loopback port where nothing listens (every call
    # meets "Ollama stopped" at once, whatever runs on this machine) and the location is never looked up online
    config.setdefault("ollama", {})["base_url"] = network_guard.stopped_ollama_url()
    config.setdefault("comfyui", {})["base_url"] = network_guard.refused_url()      # ComfyUI stopped too
    # MCP-W off (engine/integrations/mcp_web.py): web_search uses the ddgs path the tests mock, no Parallel try; the
    # MCP-W tests turn it on in their own settings
    config.setdefault("integrations", {}).setdefault("mcp_web", {})["enabled"] = False
    config.setdefault("location", {})["lookup"] = "off"
    config.setdefault("agent", {})["apply_model"] = "off"    # a failed edit never asks a real apply model (fast_apply)
    text = yaml.safe_dump(config)
    # Each placeholder is a whole plain scalar, written once (the longest first, so _1 never matches inside _10)
    assert all(text.count(f" {name}\n") == 1 for name, _ in folders)
    return text, tuple(sorted(folders, key=lambda pair: -len(pair[0])))


def write_isolated_config(folder: Path) -> Path:
    """The isolated settings with every folder inside `folder`; returns the path of the written settings.yaml."""
    text, folders = _isolated_config_template()
    for name, relative in folders:
        # A JSON string is a valid YAML double-quoted scalar: any folder name survives (spaces, colons, '#')
        text = text.replace(f" {name}\n", f" {json.dumps(str(folder / relative))}\n")
    config_file = folder / "settings.yaml"
    config_file.write_text(text, encoding="utf-8")
    return config_file


# The session default: a test that reads get_settings() without isolated_settings (or a module-level check during the
# collection) never creates or writes anything in the real data/ folder. ALWAYS, even when the shell that runs the
# tests has its own CARLEGID_CONFIG (the owner's settings): the results never depend on it and the tests never write
# where it points
SESSION_DIR = Path(tempfile.mkdtemp(prefix="carlegid-tests-"))
atexit.register(shutil.rmtree, SESSION_DIR, True)
os.environ["CARLEGID_CONFIG"] = str(write_isolated_config(SESSION_DIR))
# The key that seals the secrets at rest (engine/core/platform/secret_seal.py): the session's own, never the owner's
os.environ["CARLEGID_SECRETS_KEY_FILE"] = str(SESSION_DIR / "secrets.key")
# The terminal client (integrations/cli) keeps its configuration (session token, last chat) and its input history in
# the home folder: in the tests, files of the session (read when its modules are first imported)
_CLI_DIR = Path(tempfile.mkdtemp(prefix="carlegid-tests-cli-"))
atexit.register(shutil.rmtree, _CLI_DIR, True)
os.environ["CARLEGID_CLI_CONFIG"] = str(_CLI_DIR / "cli.json")
os.environ["CARLEGID_HISTORY"] = str(_CLI_DIR / "history")


# Slow tests (marker "slow", registered in .pytest.ini): minutes each (benchmark replays, real toolchains). The default
# run skips them; --run-slow, CARLEGID_TESTS_SLOW=1 or a -m expression that names "slow" runs them.
def pytest_addoption(parser):
    parser.addoption("--run-slow", action="store_true", default=False, help="also run the tests marked slow")
    parser.addoption("--run-network", action="store_true", default=False,
                     help="also run the tests marked network (the network guard is off for them)")


def pytest_configure(config):
    """
    The network guard (tests/support/network_guard.py) for the whole session: no test reaches the network or
    Ollama; loopback only to the ports the tests open. The response-contract guard
    (tests/support/response_contract_guard.py): a typed route answers what it would answer without its model.
    """
    if not config.pluginmanager.has_plugin("tests.support.network_guard"):
        config.pluginmanager.register(network_guard, "tests.support.network_guard")
    if not config.pluginmanager.has_plugin("tests.support.response_contract_guard"):
        config.pluginmanager.register(response_contract_guard, "tests.support.response_contract_guard")
    _short_basetemp(config)


def _short_basetemp(config):
    """
    The tests' temporary folders (tmp_path) under a short /tmp folder when the session's temporary folder is longer
    (a TMPDIR deep inside another folder): the paths of the test projects appear in the prompts of the agent-loop
    tests, which run with an 8k context, and in Unix socket paths (about 108 bytes at most), so a long TMPDIR changed
    their outcome. Never when --basetemp is given; a new folder of this session, removed at the end.
    """
    if config.option.basetemp or os.name != "posix" or getattr(config, "workerinput", None) is not None:
        return
    short = Path("/tmp")
    if Path(tempfile.gettempdir()) == short or not short.is_dir() or not os.access(short, os.W_OK):
        return
    config.option.basetemp = tempfile.mkdtemp(prefix="carlegid-pytest-", dir=short)
    atexit.register(shutil.rmtree, config.option.basetemp, True)


def pytest_runtest_teardown(item, nextitem):
    """
    A heap frozen during the test (a test engine built with settings of its own, gc_freeze on) is thawed after it:
    what the freeze moved into the permanent generation is collectable again, so no test keeps its engine alive.
    """
    if gc.get_freeze_count():
        gc.unfreeze()
    keeper = getattr(sys.modules.get("engine.core.perf.loop_lag"), "IDLE_HEAP", None)
    if keeper is not None and keeper.enabled:        # switched on by that start-up's freeze (PERF-14): off again
        keeper.configure(False)
    # the session's overlay stays a missing file: a test that wrote a local value there (a settings route without
    # isolated_settings) would change every later test's settings
    if NO_LOCAL_OVERLAY.exists():
        NO_LOCAL_OVERLAY.unlink()
        pytest.fail(f"{item.nodeid} wrote the session's local overlay {NO_LOCAL_OVERLAY}: use isolated_settings",
                    pytrace=False)


def run_slow(config) -> bool:
    return (bool(config.getoption("--run-slow")) or os.environ.get("CARLEGID_TESTS_SLOW", "") == "1"
            or "slow" in str(config.getoption("-m") or ""))


def pytest_ignore_collect(collection_path, config):
    """A foreign folder below the tests (engine/core/foreign_dirs.py: an extension's manifest or a repository of its
    own) is never collected; the whole run is bounded by .pytest.ini's testpaths (tests/), so a foreign folder beside
    the code (the container add-on's instance) is never reached either."""
    from engine.core.foreign_dirs import foreign

    if collection_path != config.rootpath and collection_path.is_dir() and foreign(collection_path):
        return True
    return None


def pytest_collection_modifyitems(config, items):
    # A core test (marker "core") says so in the JUnit report (a "core" property): scripts/ci/verify.py fails the
    # suite stage when one of them skips, whatever the reason. A slow or network test is opt-in by design: never core
    for item in items:
        if item.get_closest_marker("core") is not None and not any(
                item.get_closest_marker(name) is not None for name in ("slow", "network")):
            item.user_properties.append(("core", "1"))
    if run_slow(config):
        return
    skip = pytest.mark.skip(reason="slow test: run with --run-slow (or -m slow, CARLEGID_TESTS_SLOW=1)")
    for item in items:
        if item.get_closest_marker("slow") is not None:
            item.add_marker(skip)


@functools.lru_cache(maxsize=1)
def database_template() -> Path | None:
    """
    An empty database with the whole schema (tables, migrations, full-text indexes), built once per session: each
    test copies it instead of creating its schema again (about a second per test, mostly fsync). Building it with
    build_services keeps it exactly what a new installation creates. CARLEGID_TESTS_DB_TEMPLATE=0 turns it off.
    """
    if os.environ.get("CARLEGID_TESTS_DB_TEMPLATE", "1") == "0":
        return None
    from engine.core import settings as settings_module
    from engine.app.container import build_services

    folder = Path(tempfile.mkdtemp(prefix="carlegid-tests-db-"))
    atexit.register(shutil.rmtree, folder, True)
    settings = settings_module._build_settings(settings_module.load_raw_config(write_isolated_config(folder)))
    settings.ensure_directories()
    built = build_services(settings)
    built.database.close()                     # the last connection: the write-ahead log is folded into the file
    template = settings.paths.database_file
    if any(template.with_name(template.name + suffix).exists() for suffix in ("-wal", "-journal")):
        return None                            # never copy half a database
    return template


@pytest.fixture()
def isolated_settings(tmp_path, monkeypatch):
    """Real settings, but with the data in a temporary folder of this test and without MCP connectors."""
    from engine.core import settings as settings_module

    monkeypatch.setenv("CARLEGID_CONFIG", str(write_isolated_config(tmp_path)))
    # the test's own overlay, next to its settings (missing until a route of the test writes a value there)
    monkeypatch.setenv("CARLEGID_LOCAL_CONFIG", str(tmp_path / "settings.local.yaml"))
    # PCC-25: the other apps' model folders of this computer are not listed in tests (a test sets its own)
    monkeypatch.setenv("MODELSCOPE_CACHE", str(tmp_path / "no-modelscope-cache"))
    monkeypatch.setenv("CARLEGID_LMSTUDIO_MODELS", str(tmp_path / "no-lmstudio-models"))
    settings_module.get_settings.cache_clear()
    settings = settings_module.get_settings()
    template = database_template()
    if template is not None and not settings.paths.database_file.exists():
        shutil.copyfile(template, settings.paths.database_file)
    yield settings
    settings_module.get_settings.cache_clear()


@pytest.fixture()
def services(isolated_settings):
    from engine.app.container import build_services

    built = build_services(isolated_settings)
    _offline_model_queries(built.ollama)
    yield built
    built.database.close()


def _offline_model_queries(client) -> None:
    """
    The residency policy and the memory planner ask Ollama which models are loaded (/api/ps), and the model registry
    asks which are installed (/api/tags, e.g. the router's `services.models.list_models()` in a turn's preparation): in
    tests they get "none" instead of reaching the real server (results independent of what this machine has installed
    or loaded, the suite passes with Ollama stopped, and no connection left pending when a test's event loop ends:
    "coroutine connect_tcp... was never awaited"). Tests that need models replace the client, the registry or these
    methods themselves.
    """
    async def nothing_loaded(*args, **kwargs):
        return []

    client.loaded_models = nothing_loaded
    client.list_running = nothing_loaded
    client.list_models = nothing_loaded


@pytest.fixture(autouse=True)
def _fresh_commentary_limiter(monkeypatch):
    """
    The live-commentary rate limiter of /api/camera/frame is a module global keyed by user (or client address): every
    test gets a fresh one, otherwise a commentary frame sent by one test turns the next test's first frame into a 429
    whenever the two run less than camera_commentary_min_interval_s apart.
    """
    routes_camera = sys.modules.get("engine.api.routes.devices.camera_mode")
    if routes_camera is not None:
        from engine.storage.camera_frames import CommentaryRateLimiter

        monkeypatch.setattr(routes_camera, "_commentary_limiter", CommentaryRateLimiter())


FROZEN_NOW = datetime(2026, 10, 4, 10, 30, tzinfo=timezone.utc)


@contextlib.contextmanager
def freeze_wall_clock(moment: datetime = FROZEN_NOW):
    """
    Wall-clock time frozen at `moment` for the text sent to the model. The per-turn "Now: ..." note and the
    "[Sun 04/10/2026 10:30]" stamps of the history have minute resolution, so two runs compared byte for byte differ
    whenever they straddle a minute boundary (more likely on a loaded machine, where each run takes longer).
    Patches local_now and utc_now_iso in their home modules and in every loaded engine module that imported them
    by name. A module first imported inside the block binds the frozen function: the exit gives it the real one.
    """
    from engine.core import ids
    from engine.core.awareness import time_awareness

    replacements = [
        (time_awareness.local_now, lambda: moment.astimezone()),
        (ids.utc_now_iso, lambda: moment.astimezone(timezone.utc).isoformat(timespec="seconds")),
    ]

    def swap(pairs) -> None:
        for name, module in list(sys.modules.items()):
            if module is None or not (name == "engine" or name.startswith("engine.")):
                continue
            for attribute, value in list(vars(module).items()):
                for current, new in pairs:
                    if value is current:
                        setattr(module, attribute, new)

    swap(replacements)
    try:
        yield moment
    finally:
        swap([(frozen, original) for original, frozen in replacements])


@pytest.fixture()
def frozen_clock():
    """The wall clock frozen at FROZEN_NOW for the whole test (freeze_wall_clock)."""
    with freeze_wall_clock() as moment:
        yield moment


@pytest.fixture()
def python_sigint():
    """
    Python's own Ctrl+C handler (KeyboardInterrupt) for the test. A suite started as a background job (`pytest ... &`,
    the parallel shards) inherits SIGINT ignored: os.kill(SIGINT) and _thread.interrupt_main() then do nothing and a
    handler restored afterwards is SIG_IGN, so the Ctrl+C tests failed only in the sharded runs.
    """
    import signal

    previous = signal.signal(signal.SIGINT, signal.default_int_handler)
    try:
        yield
    finally:
        signal.signal(signal.SIGINT, previous)


# CARLEGID_TEST_PERSON_SPLIT=1: every Database of the suite keeps the person's tables in a second, attached file
# (engine/storage/person_split.py), so the whole suite runs on the split layout of 2026-11-05 as well; a test that
# inspects the single file of before on purpose is marked @pytest.mark.single_file_db
@pytest.fixture(autouse=True)
def _person_split_database(request, monkeypatch):
    if os.environ.get("CARLEGID_TEST_PERSON_SPLIT") != "1" or request.node.get_closest_marker("single_file_db"):
        yield
        return
    from engine.storage import database as _database

    plain = _database.Database.__init__

    def split(self, db_file, person_file=None, **options):
        plain(self, db_file, person_file or Path(db_file).with_name(Path(db_file).stem + ".person.sqlite3"), **options)

    monkeypatch.setattr(_database.Database, "__init__", split)
    yield


@pytest.fixture(autouse=True)
def _entity_as_it_was():
    """The process-wide state a test may set, restored after every test: the turn's mark (persons.speak_as) and the
    last place found (location_awareness._LATEST): the delegation golden changed with test order."""
    from engine.core import persons
    from engine.core.awareness import location_awareness

    place = list(location_awareness._LATEST)
    # the turn's mark set by a sync test outside a copied context stays in the main thread's context for every
    # later test (G:001.0483)
    speaker = persons._SPEAKER.get()
    yield
    persons._SPEAKER.set(speaker)
    location_awareness._LATEST[:] = place          # the place a location test found never reaches a later prompt


@pytest.fixture(autouse=True)
def _web_memories_empty():
    """The pages and page answers fetch_webpage keeps for 15 minutes (engine/tools/web/page_fetch.py, page_reader.py)
    are process-wide: emptied after every test, so a page one test's fake server sent never answers another test."""
    yield
    for name in ("engine.tools.web.page_fetch", "engine.tools.web.page_reader"):
        module = sys.modules.get(name)                     # never imported here: nothing kept
        if module is not None:
            module.reset()


@pytest.fixture(autouse=True)
def _grammars_of_the_real_home(request):
    """
    The tree-sitter grammars found on this machine are kept for 5 minutes, and the pack looks for them in the home
    folder: found by a test with a made-up home (none there), they were missing for the tests after it too, while the
    worker processes of the index had them (test_scan_pool.py red after test_langpacks_packs.py, 2026-12-31).
    """
    name = "engine.coding.analysis.tree_sitter_grammars"
    before = getattr(sys.modules.get(name), "_detected", None)
    yield
    grammars = sys.modules.get(name)
    if grammars is not None and grammars._detected is not before and "monkeypatch" in request.fixturenames:
        grammars.reset()


_LAZY_FACADES: list = []
_LAZY_SEEN = [0]


@pytest.fixture(autouse=True)
def _lazy_facades_stay_lazy():
    """
    A façade that serves names lazily (a module-level _PATCHED table read by its __getattr__, e.g. engine.sandbox.core
    plan_for / run_sandboxed) is lazy again at the start of every test: a monkeypatch of such a name on the façade, once
    undone, leaves the REAL function pinned in its globals, so a later test's patch of the defining module no longer
    takes effect (full suite of 14 November: 31 failures after one such test). Cleaned before the test, not after:
    the monkeypatch fixture is torn down after this one.
    """
    if len(sys.modules) != _LAZY_SEEN[0]:                  # new modules imported: look for façades again
        _LAZY_SEEN[0] = len(sys.modules)
        _LAZY_FACADES[:] = [module for name, module in list(sys.modules.items())
                            if name.startswith("engine.") and isinstance(getattr(module, "__dict__", {}).get("_PATCHED"), dict)]
    for module in _LAZY_FACADES:
        names = module.__dict__
        for name in module._PATCHED:
            names.pop(name, None)
    yield


# The checkout's own data folder: no test ever creates it, nor its sandbox/ folder (where the seccomp launcher of
# engine/sandbox/core/seccomp.py lands when the settings a sandbox reads are the versioned ones: seen once in a full
# run, 2026-12-19). Where the folder already exists (a checkout with a live CarlEgid) this guard says nothing.
_REAL_DATA = (PROJECT_ROOT / "data", PROJECT_ROOT / "data" / "sandbox")


@pytest.fixture(autouse=True)
def _real_data_folder_untouched(request):
    before = [path.exists() for path in _REAL_DATA]
    yield
    created = [path for path, existed in zip(_REAL_DATA, before) if not existed and path.exists()]
    if created:
        pytest.fail(f"{request.node.nodeid} created {created[0]}: a test never writes the real data folder (its "
                    "settings must be the session's or isolated_settings, never config/settings.yaml)", pytrace=False)
