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


@functools.lru_cache(maxsize=1)
def _isolated_config_template() -> tuple[str, tuple[tuple[str, str], ...]]:
    """
    The real settings (versioned defaults with this machine's local overlay, as the engine reads them) with no MCP
    connectors and the versioned defaults where this machine's overlay would change a result, as YAML text where each
    folder of this machine is a placeholder: the data folder, and every "~/..." path (the owner's instruction file
    ~/.carlegid/CarlEgid.md, models, voices, offline catalogues) moved into a fake home of the test, so no result
    depends on, and no test reads or writes, the real home. Parsed and dumped once per session (it is large).
    Returns (text, ((placeholder, path relative to the test folder), ...)).
    """
    from engine.core import settings as settings_module

    config = settings_module.load_raw_config(PROJECT_ROOT / "config" / "settings.yaml")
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

    # before the fake home: an overlay's own MIDI programs would leave placeholders that are written nowhere
    config["midi"] = {**config.get("midi", {}), "soundfont": "", "fluidsynth": ""}   # the built-in synth (versioned default)
    # the owner's town and local papers (settings.local.yaml, D83) are personal: tests see the versioned defaults
    config["society"] = {**config.get("society", {}), "local_area": "", "region": "", "province": "", "local_sources": []}
    # the llama-server binary and opted-in models of this computer: tests see the versioned defaults (backend off)
    config["llamacpp"] = {**config.get("llamacpp", {}), "binary": "", "models": [], "local_models": {}}
    # The interpreters of this computer's environments (settings.local.yaml: agent / ComfyUI Python): the versioned
    # defaults. A "~/..." interpreter would otherwise be moved into the fake home, where it does not exist, and every
    # test that runs Python code (run_tests, scripts, verification) would fail on the owner's machine only
    versioned = yaml.safe_load((PROJECT_ROOT / "config" / "settings.yaml").read_text(encoding="utf-8")) or {}
    for section, keys in (("agent", ("python_executable", "pip_executable")), ("comfyui", ("python_executable",))):
        for key in keys:
            default = (versioned.get(section) or {}).get(key)
            if default is not None and isinstance(config.get(section), dict):
                config[section][key] = default
    # the chat and coding models this computer chose (settings.local.yaml): the versioned ones, which the route and
    # page tests name (Settings > Models and engines: the coding row is router.agent_model)
    if isinstance(config.get("router"), dict):
        for key in ("fast_model", "agent_model", "conversation_model"):
            if key in (versioned.get("router") or {}):
                config["router"][key] = versioned["router"][key]
            else:
                config["router"].pop(key, None)
    # the owner's chats that talk to each other (settings.local.yaml, 2026-11-06): the versioned defaults (off), or the
    # tests of a message stored in an idle chat would see it start a turn
    if isinstance(config.get("server"), dict):
        for key in ("chat_messaging_tools", "chat_messaging_wake", "chat_messaging_max_hops"):
            if key in (versioned.get("server") or {}):
                config["server"][key] = versioned["server"][key]
    # the interface switches this computer turned on (settings.local.yaml: CodiCEBook running, Julia and R, widgets,
    # 2026-12-15): the versioned defaults, so the tests of "off by default" and of each switch see the shipped values
    if isinstance(config.get("interface"), dict):
        for key, default in (versioned.get("interface") or {}).items():
            if key.startswith("notebook") and key in config["interface"]:
                config["interface"][key] = default
    # Network sign-up needs the owner's invite code by default (server.registration_invites, G:001.0622). The route
    # tests make their network accounts with a plain sign-up to check who may do what, so they run with invites off;
    # the invite rules have their own tests (tests/unit/api/test_invite_routes.py), which turn them on
    config["server"] = {**(config.get("server") or {}), "registration_invites": False}
    # the domain agents ship OFF (owner, 2026-11-28: kept to be improved later): the tests keep checking their code
    if isinstance(config.get("agent"), dict):
        config["agent"]["domain_agents"] = True
    # the owner's offline Wikipedia (settings.local.yaml): the versioned default (not set up), as on any other machine
    if isinstance(config.get("history"), dict):
        config["history"]["zim_path"] = (versioned.get("history") or {}).get("zim_path", "")
    # video analysis (settings.local.yaml, 2026-10-27): the versioned defaults
    config["video"] = versioned.get("video") or {}
    # 3D scenes (settings.local.yaml, 2026-12-17: on for the owner): the versioned defaults (off), or a test that
    # expects the refusal while off renders with the real Blender on the GPU of the owner's chat
    config["scene3d"] = versioned.get("scene3d") or {}
    # this computer's extra engines (Strata on 8797, remote endpoints) and the engine selector (settings.local.yaml,
    # 2026-12-09): the versioned defaults, or the route tests on the owner's machine reach a port the suite does not
    # open (the network guard fails them) and see choices no other machine has
    config["remote_models"] = versioned.get("remote_models") or {}
    config["engines"] = versioned.get("engines") or {}
    # the retired sections of the legacy profiles (friend, its older name, personality): none in the tests, whatever
    # this machine's settings.local.yaml still holds
    from engine.core.legacy_ids import FRIEND_SECTION

    for section in (FRIEND_SECTION, "friend", "personality"):
        config.pop(section, None)
    config.setdefault("ollama", {})["cold_drops_past_notes"] = (versioned.get("ollama") or {}).get("cold_drops_past_notes", False)
    # every-turn drop of past notes (2026-11-05, on in the versioned settings): off in tests, whose prompts and prefix
    # checks are written for the window's block policy; tests/unit/llm/context/test_cold_notes.py covers it
    config["ollama"]["latest_note_only"] = False
    # the mandatory account (2026-11-06, on in the versioned settings): off in tests written for the guest owner;
    # tests/interface/test_account_required.py covers it
    config.setdefault("server", {})["account_required"] = False
    # the local owner proof (SEC-16b, on with lan_access in this computer's overlay): off in tests written for the
    # owner at this computer; tests/unit/security/auth/test_local_owner_proof.py sets each mode itself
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
    config["agent"]["trajectory_labels"] = False             # the versioned default, whatever this machine's overlay says
    # the owner's Agent Gate choice and how CarlEgid speaks of itself (assistant_identity.py): tests see the defaults
    for key in ("gate_auto_delegate", "gate_auto_certainty", "assistant_gender", "personal_identity",
                "present_world_rule", "own_actions_rule", "conversation_continuity", "conversation_continuity_minutes",
                "trim_repeat_greeting", "gender_agreement_fix", "recover_args_only_calls", "plain_conversation",
                "answer_language_check", "enable_named_tools", "trace_sample_every", "work_question_first",
                "side_step_learning", "addressee_fix", "present_world_check", "present_world_check_model",
                "finish_when_green"):
        config["agent"][key] = (versioned.get("agent") or {}).get(key)
    # what the memory extractor and the memories section do with the assistant's own words (2026-10-15): the defaults
    for key in ("skip_self_statements", "self_statement_rule", "labelled_types", "names_rule", "strip_names"):
        config.setdefault("memory", {})[key] = (versioned.get("memory") or {}).get(key)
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


# Slow tests (marker "slow", registered in pytest.ini): minutes each (benchmark replays, real toolchains). The default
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


def run_slow(config) -> bool:
    return (bool(config.getoption("--run-slow")) or os.environ.get("CARLEGID_TESTS_SLOW", "") == "1"
            or "slow" in str(config.getoption("-m") or ""))


def pytest_collection_modifyitems(config, items):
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
    """The process-wide state a test may set, restored after every test: the Entity's binding (persons.configure: the
    storage.legacy_persons switch, the ids, the legacy cards a test of the switch read), the turn's speaker, and the
    last place found (location_awareness._LATEST): the delegation golden changed with test order."""
    from engine.core import persons
    from engine.core.awareness import location_awareness

    names, people, place = dict(persons._NAMES), dict(persons._PEOPLE), list(location_awareness._LATEST)
    bound = (persons.MAIN, persons.FRIEND, persons._LEGACY)
    # the turn's speaker set by a sync test outside a copied context stays in the main thread's context for every
    # later test (G:001.0483)
    speaker = persons._SPEAKER.get()
    yield
    persons._NAMES.clear()
    persons._NAMES.update(names)
    persons._PEOPLE.clear()
    persons._PEOPLE.update(people)
    persons.MAIN, persons.FRIEND, persons._LEGACY = bound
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
