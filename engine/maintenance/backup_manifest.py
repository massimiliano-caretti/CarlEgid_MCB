"""
What a backup holds: the versioned manifest of every persistent store under data/.

Every file or folder the engine writes at the top of the data folder is classified here, with its reason:
  include      the user's data: archived and restored
  credentials  keys, tokens, passwords: archived ONLY in an encrypted archive (settings.backup.encrypt), otherwise
               left out and said so (the archive's manifest.json, the log, the create result)
  exclude      rebuilt, re-downloaded or re-learned by itself, logs, caches, large media, the backups themselves:
               never archived, never touched by a restore

tests/unit/maintenance/test_backup_manifest.py scans the engine's sources for paths under the data folder and fails
when one is not classified here: a new store is never silently left out of the backups.

SQLite files are snapshotted with the SQLite backup API (sqlite3.Connection.backup, consistent even while another
connection writes through a WAL), never copied as files; they are restored the same way, into the file in use.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path

from engine.core import accounts_folder, legacy_ids

MANIFEST_VERSION = 2                     # 1 = the archives before the manifest (fixed list, no manifest.json)
MANIFEST_NAME = "manifest.json"
DATABASE_NAME = "chat_history.sqlite3"   # the engine's database: through Database.backup_to / restore_from
# The restore's journal and work folder in data/backups (engine/maintenance/restore_journal.py, loaded only to restore)
RESTORE_JOURNAL_NAME = "restore_journal.json"
RESTORE_WORK_NAME = ".restore_work"
SQLITE_HEADER = b"SQLite format 3\x00"
SQLITE_SIDECARS = ("-wal", "-shm", "-journal")   # parts of a live database: never archived on their own

INCLUDE, CREDENTIALS, EXCLUDE = "include", "credentials", "exclude"


@dataclass(frozen=True)
class Store:
    name: str                 # file or folder at the top of the data folder
    policy: str               # include | credentials | exclude
    reason: str
    skip: tuple[str, ...] = ()   # sub-folders of a folder store left out (large media), kept as they are on restore
    skip_any: tuple[str, ...] = ()   # folder names left out at any depth (regenerable), kept as they are on restore
    skip_suffixes: tuple[str, ...] = ()   # file types left out anywhere in the store (regenerable)
    # "section.name" of a setting in MB: a file of the store larger than it is not archived, only listed by its path
    # and size in the manifest (the store's entry, "too_large"), and a restore never removes it
    size_setting: str = ""


def _stores(policy: str, reason: str, *names: str) -> tuple[Store, ...]:
    return tuple(Store(name, policy, reason) for name in names)


# the large media and regenerable caches of a home's media folder (engine/storage/media_places.py), out of the backup
# as their folders of before were (cameras/archive, recordings, cache/)
LARGE_MEDIA = ("camera_archive", "meeting_recordings", "medimaging", "piper_aligned")

STORES: tuple[Store, ...] = (
    Store(DATABASE_NAME, INCLUDE, "chats, messages, accounts, tasks: the engine's database"),
    Store("memory", INCLUDE, "long-term memories and INSTRUCTIONS.md"),
    Store("memory_photos", INCLUDE, "the images of the photo memories"),
    Store("mcp_sandbox", INCLUDE, "the own folders of the local MCP connectors run in the sandbox (SR26-28): "
          "what they saved there, e.g. a memory or notes file"),
    Store("personality", INCLUDE, "the self (personality.sqlite3 by the SQLite backup API, its art and notes)"),
    Store(legacy_ids.FRIEND_ID, INCLUDE, "a legacy profile's friend folder, when one is left (its id: "
          "engine/core/legacy_ids.py): her mind (personality.sqlite3), log and talks"),
    Store(accounts_folder.NAME, INCLUDE, "the users' account folders and their media (engine/storage/"
          "media_accounts.py) and any legacy profile left from an earlier layout (engine/core/persons.py; read only "
          "with storage.legacy_persons on): kept as they are (the camera clips, meeting recordings, slice-viewer and "
          "Piper caches left out)", skip_any=LARGE_MEDIA),
    Store("CARLEGID_SYSTEM", INCLUDE, "CarlEgid's own chats with each user, one folder per user (storage.chat_spaces: "
                                      "the system's chat space, engine/core/persons.py system_conversations_file), "
                                      "and its media folder (engine/storage/media_home.py; the camera clips, "
                                      "meeting recordings, slice-viewer and Piper caches left out)",
          skip_any=LARGE_MEDIA),
    Store("voice_tempo.json", INCLUDE, "how fast the reading voice speaks, per user (the companion window's slider)"),
    Store("assistant_identity.json", INCLUDE, "the assistant's gender chosen by the owner (Settings)"),
    Store("assets3d_library", INCLUDE, "3D models, skies and textures the user chose to download for the 3D scenes, with "
          "their index (licence, author, source page: the credits of CC BY assets need it)"),
    Store("replay", INCLUDE, "Redo and compare (SG-4): each user's pinned cases, suite results and recent replay "
          "records (the personal regression suite keeps working after a restore)"),
    Store("lab", INCLUDE, "The evaluation lab (LAB-1): each user's release-gate reports, A/B verdicts and their "
          "pre-registrations (EV-9), idle-run log, dismissed offers, own scripted cases and the verified fixes of "
          "each project (LAB-4, repo_understanding/: what the localization learns from) (the metric's history keeps "
          "working after a restore)"),
    Store("rule_hooks.json", INCLUDE, "the learned rules the user made automatic checks (SG-5), each tied to its memory"),
    Store("mcp_web.json", INCLUDE, "MCP-W switched on or off by the owner"),
    Store("away", INCLUDE, "the chats whose user is away and the questions and actions held for his return (SG-9, "
          "engine/agents/away/desk.py): a few lines, his answers still to give"),
    Store("cloud_spend.json", INCLUDE, "what the coding turns' cloud step spent per day (PC-2.1): the daily budget "
          "reads it"),
    Store("engine_preferences.json", INCLUDE, "the engine chosen per model (Settings > Models: Auto, Ollama, "
          "llama.cpp, colibrì, vLLM)"),
    Store("technician", EXCLUDE, "DI26 Linux technician: per-chat cases (a case starts again from the checks) and the "
          "offline kits of .deb packages (large, downloaded again and verified against the apt index)"),
    Store("scene3d_objects", EXCLUDE, "OBJ-1: the meshes built from Blender code the model wrote for objects the library "
          "lacks, checked and cached; built again on the next request that needs them"),
    Store("scene3d_cache", EXCLUDE, "OBJ-1: the work files of those object builds (code, previews); rebuilt on demand"),
    Store("engines", EXCLUDE, "the colibrì / vLLM processes CarlEgid started (pids of this run) and their logs; "
          "RT-8's measured suspend / wake costs (native_suspend.json: re-measured by itself); RT-9's llama.cpp router "
          "preset and log (llamacpp_router/, written again from the catalogue), its measured slots and KV "
          "(adaptive_slots.json) and its option search per build, weights and GPU (param_tuning.json): measured "
          "again on this machine, today's options until then"),
    Store("engine_calibration.json", EXCLUDE, "the engines measured on this machine and the proposals made from them "
          "(engine/llm/engines/calibration_store.py): re-measured by itself; an accepted choice is in "
          "engine_preferences.json"),
    Store("drafter_gain.json", EXCLUDE, "the drafter rule's measures per model and kind of request, with and without "
          "the drafter (engine/llm/speeds/drafter_gain.py): re-measured by the calibration on this machine"),
    Store("setup_check.json", INCLUDE, "the Setup check's own state (EV-10, engine/maintenance/setup_check.py): skipped "
          "or not, and the settings it wrote that its reset takes back; a few lines"),
    Store("coding_model_proposal.json", INCLUDE, "the owner's answers to the coding model proposals of Settings > "
          "Models and engines (accepted / dismissed, engine/api/coding_model_proposal.py): a few lines"),
    Store("corrections", INCLUDE, "the registry of the persons' corrected errors (counts kept for ever, the last lines "
          "per kind): history that cannot be re-created"),
    Store("network_block.json", INCLUDE, "the users who blocked their Internet with the WEB button (kept after a restart)"),
    Store("football", INCLUDE, "the football agent: the match archive (re-downloadable, a few MB) and what its "
          "backtest measured (learned.json, not re-creatable without hours of computing)"),
    Store("socialscience", EXCLUDE, "the sentiment lexicon downloaded by scripts/install/install_sentiment_resources.sh "
          "(a public resource, downloaded again by the same script)"),
    Store("pyodide", EXCLUDE, "Pyodide for the Run button of code artifacts, downloaded by "
          "scripts/install/fetch_pyodide.py (a pinned public release, downloaded again by the same script)"),
    Store("connectors.json", INCLUDE, "the native connectors set in Settings > Connectors (their secrets are in secrets/)"),
    Store("desktop_chats.json", INCLUDE, "the owner's Desktop chip and mode per chat (DESK chat, "
          "engine/tools/desktop/chat_store.py): a few lines, kept across restarts"),
    Store("desktop_notes.json", INCLUDE, "the owner's desktop instructions, notes per program and (optional) habits "
          "(DESK-13, engine/tools/desktop/app_notes.py): the owner's own words, a few lines"),
    Store("desktop_agent", EXCLUDE, "DESK-02: the desktop sessions' claim and step journals (which session holds the "
          "desktop now, the steps of the last ones): only meaningful on this computer while it runs"),
    Store("games", EXCLUDE, "F070: the play-test reports and step logs of the games, written again by the next run"),
    Store("pgvector", EXCLUDE, "FEAT-22: the optional local PostgreSQL + pgvector server (its database files and the "
          "password generated with them): a copy of the local collections, copied again by "
          "scripts/dev/vector_store_copy.py; a new server and password are made at the next --start"),
    Store("auth", EXCLUDE, "the failed sign-ins of the last minutes (SEC-5): only a short-lived rate limit"),
    Store("sandbox", EXCLUDE, "the sandbox's seccomp filter and its bubblewrap launcher (SEC-3): written again at use"),
    Store("session_containers.json", EXCLUDE, "the coding sessions' containers running now (PC-3.1): read at the next "
          "start only to remove what this run left"),
    Store("agent_evals", INCLUDE, "the owner's evaluation sets of the custom agents and their results (MCP plan D)"),
    Store("skill_evals", INCLUDE, "the Skill Creator's workspaces: test runs, gradings, benchmarks, the owner's "
          "feedback and the description loop of each skill (SKC-2)"),
    Store("audit", INCLUDE, "the audit log's keyed hash chain (SEC-2): restored with the database it vouches for"),
    Store("openapi_connectors.json", INCLUDE, "the connectors imported from an OpenAPI specification (FEAT-5): the "
          "chosen operations, no secret"),
    Store("automations_git", INCLUDE, "the Git history of the automations (FEAT-7): who changed what and when, not "
          "re-creatable"),
    Store("workflow_trust.json", INCLUDE, "the owner's consent to the workflow files of cloned or downloaded projects"),
    Store("forge_bot.json", INCLUDE, "the @carlegid bot's cursors and drafts (each forge event answered once)"),
    Store("llm_wiki", INCLUDE, "the LLM Wiki's sources, pages, history and log (engine/assistant/llm_wiki): the "
          "owner's knowledge base, written by hand or by the model, not re-creatable"),
    Store("argus", INCLUDE, "Argus's saved analyses per user (engine/domains/humanities/argus/store.py): reports the "
          "users asked for, not re-creatable without the model run"),
    Store("live_checks", INCLUDE, "the owner's answers to the Live checks page (works / does not work / skip, a note, "
          "time and version: engine/maintenance/live_checks.py), small and not kept anywhere else"),
    Store("artifacts", INCLUDE, "the accounts' artifacts: every version's files (content-addressed blobs), the assets "
          "and the key that signs the owners' page addresses (engine/assistant/artifacts/store.py)"),
    Store("codicebook", INCLUDE, "the working folders of the CodiCEBook notebooks' machine kernels: the files their "
          "cells write and the whole text of a cut output (engine/assistant/artifacts/runtime/kernel.py), and each "
          "notebook's kernel settings (<id>.kernel.json: the folder it reads) and run records (<id>.runs.jsonl: "
          "what ran, with which files and versions, runtime/provenance.py) and its declared packages with the owner's "
          "approvals (<id>.environment/: runtime/kernel_env.py; the built venv is a cache, not kept); a file over "
          "interface.notebook_backup_max_mb (100 MB) is only listed in the manifest",
          size_setting="interface.notebook_backup_max_mb"),
    Store("v1_responses", INCLUDE, "the /v1/responses an API client asked to store (A63-04, engine/api/compat/"
          "responses_store.py): per account, with their own retention and quota"),
    Store("v1_batches", INCLUDE, "the /v1/batches of API clients and their finished results (A63-07, engine/api/"
          "compat/batch_store.py): per account, removed after their own retention"),
    Store("v1_events", EXCLUDE, "the outbox of the /v1 lifecycle webhooks not yet delivered (A63-07, engine/api/"
          "compat/event_outbox.py): a restored copy would send old events again"),
    Store("v1_python_sessions", EXCLUDE, "the working folders of the API's Python sessions (A63-10, engine/api/"
          "compat/python_session_store.py): temporary, removed after 20 minutes unused"),
    Store("vector_stores", INCLUDE, "the files API clients uploaded into their vector stores (FEAT-22b, engine/api/"
          "compat/vector_stores.py); their index is the usual one and is rebuilt from them"),
    Store("deep_review", INCLUDE, "the night's deep review results and which change each project had then (RG-7, "
          "engine/assistant/scheduler/deep_review.py): small, and costly to make again"),
    Store("artifact_policy.json", INCLUDE, "the owner's Settings > Artifacts choices (pages asking CarlEgid, pages "
          "reading connectors: ask per artifact or never; engine/assistant/artifacts/runtime/policy.py)"),
    Store("artifact_todo.json", INCLUDE, "which artifact is each account's \"What is left\" page (engine/assistant/"
          "artifacts/todo_page.py), so a refresh updates it instead of making another"),
    Store("agents_block.json", INCLUDE, "the accounts that blocked sub-agents with the red Agents button "
          "(engine/core/platform/agents_block.py)"),
    Store("runs_hold.json", INCLUDE, "the accounts whose automatic runs are held by \"Stop everything of mine\" "
          "until they resume (engine/core/platform/agents_block.py): a restore never restarts them"),
    Store("mcp_pins.json", INCLUDE, "the fingerprints of the MCP tools the owner approved (engine/integrations/"
          "mcp_pinning.py): without them every tool would count as new again"),
    Store("llamacpp_calibration.json", EXCLUDE, "the measured llama-server -t / -tb / -ub per machine and model "
          "(P3-17, engine/llm/backends/llamacpp/calibration/store.py): re-measured by itself on another machine"),
    *_stores(INCLUDE, "the user's own settings and libraries", "behavior_profiles.json", "personas.json",
             "output_styles.json", "saved_prompts.json", "context_overrides.json", "sandbox_network.json", "music_model.json",
             "online_consents.json", "project_trust.json", "llamacpp_models.json", "steering_models.json",
             "skills", "instruction_packs", "recipes"),
    Store("plugins", INCLUDE, "the installed Claude Code plugins and their record (what is enabled, the owner's "
                              "approvals); copies waiting for a confirmation are left out", skip=(".staging",)),
    Store("proposals", INCLUDE, "the files of the proposals (screenshots, drafts)"),
    Store("research_sites", INCLUDE, "each user's default allowed / blocked sites of a deep research (UNS-14)"),
    Store("imported", INCLUDE, "files restored by an earlier person restore that met a different file at their "
                               "place, named by their stored paths"),
    *_stores(EXCLUDE, "old copies kept by hand before a change, not live data", "chat_history.before_rename.sqlite3",
             "settings.local.yaml.before-trial-20261020"),
    *_stores(INCLUDE, "the user's lists and pending items", "proposals.json", "user_actions.json", "pick_up.json",
             "forge_watch.json", "editor_review", "knowledge_browsing"),
    *_stores(INCLUDE, "records of a domain agent (registers, logs, diaries, term bases)", "agriculture", "business",
             "cooking", "electronics", "fabrication", "fitness", "garmin", "health", "homeassistant", "music",
             "presence", "psychology", "society", "teaching", "translation", "travel", "vehicles"),
    Store("avatar_photo", INCLUDE, "CarlEgid's own animated photograph (the avatar app): the person's 3D heads (a few MB, "
          "built from her photos); its program folder (venv, xdg) is re-installable", skip=("venv", "xdg")),
    Store("cameras", INCLUDE, "the cameras the owner added (the clip archive is large media)", skip=("archive",)),
    *_stores(INCLUDE, "voices and voiceprints the user made (small, not re-creatable)", "voices", "voiceprints"),
    Store("media_studio", INCLUDE, "each account's Media studio chat ids (UNS-11): its results live in that chat"),
    Store("audio_separation", INCLUDE, "the accounts that were already shown the licence warning of the separation "
          "models (engine/tools/media/separation.py): without it the warning would only be shown once more"),
    Store("pronunciation.json", INCLUDE, "the voice's pronunciation dictionary, shared and per user (UNS-24)"),
    Store("appearance", INCLUDE, "each user's chosen look and own wallpaper picture (UNS-20)"),
    Store("model_hub", INCLUDE, "the Model Hub's download log and the owner's remote-code approvals (UNS-9, UNS-23)"),
    Store("model_arena", INCLUDE, "the owner's votes of the Model Arena (UNS-6): not re-creatable"),
    Store("speculation_speeds.json", EXCLUDE, "speculation acceptance and speed per turn kind (INF-6): measured again "
          "by the next turns"),
    Store("llamacpp_gpu_fit.json", EXCLUDE, "the GPU layer fit llama-server learned on this machine (per model and "
          "card): learned again by the next start"),
    Store("ollama_template_copies.json", INCLUDE, "which local Ollama copy carries each model's edited chat template "
          "(UNS-13): without it the copies would no longer be found"),
    Store("model_conversions", EXCLUDE, "the measured disk speed of earlier model conversions (UNS-27): "
          "measured again by the next conversion"),
    Store("settings_backups", INCLUDE, "earlier versions of settings.local.yaml written by the settings pages before "
          "each save (the llama.cpp switches): restore points"),
    Store("training", INCLUDE, "fine-tuning: exported data, adapters, plans, metrics (D114; checkpoints, merged models "
          "and GGUF files are regenerable)", skip_any=("checkpoints", "merged", "gguf"), skip_suffixes=(".gguf",)),
    # Credentials: only inside an encrypted archive
    Store("secrets", CREDENTIALS, "API keys, channel tokens, master keys"),
    Store("ssh", CREDENTIALS, "the remote workspace's known_hosts: the host keys the owner accepted"),
    Store("v1_compaction.key", CREDENTIALS, "the key that signs the /v1 compacted context items (A63-06)"),
    Store("mcp_servers.json", CREDENTIALS, "MCP server configuration: may hold tokens in env / client_secret"),
    Store("mcp_oauth_tokens.json", CREDENTIALS, "OAuth tokens of the connectors (sealed with a key in secrets/)"),
    Store("mcp_authorization.json", CREDENTIALS, "the OAuth grants of mcp-serve --http: clients, refresh and access "
          "tokens issued by CarlEgid (engine/integrations/mcp_authorization.py)"),
    Store("MCP_W", EXCLUDE, "MCP servers installed from the Internet (npm / PyPI packages, re-installed from the registry; "
          "their connector entries are in mcp_servers.json)"),
    Store("push", CREDENTIALS, "the VAPID private key of the push notifications"),
    Store("tls", CREDENTIALS, "the private key of the local HTTPS certificate (regenerated when missing)"),
    Store("authority", CREDENTIALS, "data/tls/authority: the local certificate authority's private key (a lost one means installing a new authority on every device)"),
    # Never archived
    Store("backups", EXCLUDE, "the backups themselves"),
    Store("environments", EXCLUDE, "container-task environments' setup logs and state, rebuilt by running the setup"),
    Store("forge_bot_worktrees", EXCLUDE, "worktrees of @carlegid bot tasks: recreated, the work lives in their branches"),
    Store("notify", EXCLUDE, "the empty working folder of agent.notify_command, nothing kept in it"),
    Store("agent_bridge", EXCLUDE, "the chat bridge's log of the messages sent to Claude Code / Codex (times, sizes, "
                                   "hashes, never the texts): it only feeds the hourly cap, a restored old one means nothing"),
    Store("coding_harnesses", EXCLUDE, "the config and state folders CarlEgid writes for OpenCode, pi and Hermes "
                                       "(engine/coding/harnesses/): rewritten at every run, no key kept in them"),
    *_stores(EXCLUDE, "caches and runtime state, rebuilt by themselves", "cache", "run", "mcp", "llamacpp_slots",
             "repo_index", "recipe_runs", "deletion_snapshots", "coding_evidence", "prompt_state"),
    Store("network_attempts.jsonl", EXCLUDE, "the WEB button's record of blocked network attempts: their previews are "
          "the user's own data and never leave this computer, not even in a backup (engine/core/platform/net_attempts.py)"),
    Store("location_last.json", EXCLUDE, "the last place found by the IP lookup, found again at the next start "
                                         "(a backup restored elsewhere would carry an old place)"),
    *_stores(EXCLUDE, "logs and traces", "logs", "traces", "comfyui.log", "llamacpp-server.log", "steering-worker.log",
             "llamacpp-reranker.log", "expert_calls.jsonl"),
    *_stores(EXCLUDE, "measurements re-learned automatically", "token_calibration.json", "context_calibration.json",
             "context_growth.json", "context_needs.json", "strategy_speeds.json", "stt_speed.json",
             "tool_call_stats.json", "tool_reliability.json", "harness_outcomes.json", "model_tasks.json",
             "edit_stats.json", "side_steps.json", "solution_costs.json"),
    *_stores(EXCLUDE, "benchmark, evaluation and test results", "bench", "eval", "test_runs", "verification",
             "ci", "results"),
    *_stores(EXCLUDE, "coding work areas (git worktrees, checkpoints, arena runs)", "checkpoints", "worktrees",
             "chat_worktrees", "arenas"),
    Store("TEMPORARY_CHAT", EXCLUDE, "the temporary chats' own folders: never kept, removed when each chat ends "
          "(engine/storage/temporary_chat); safe to empty by hand"),
    *_stores(EXCLUDE, "large user files and media, kept where they are (copy the folder itself)", "files",
             "workspace", "recordings", "trash", "team_channels"),
    *_stores(EXCLUDE, "downloaded models and reference data (downloaded again)", "models", "history", "steering",
             "secaudit", "biology", "knowledge_mail", "knowledge_connectors"),
)

BY_NAME: dict[str, Store] = {store.name: store for store in STORES}
# Stores renamed in the data folder: old name -> store. The old name is not archived (a link to the new folder, or the
# folder itself read under its old name: BackupManager._store_path follows accounts_folder.root), never listed as
# unclassified, and an archive that holds it restores it into the new store (renamed_stores)
RENAMED: dict[str, str] = {accounts_folder.LEGACY_NAME: accounts_folder.NAME}
# What the archives before the manifest held (and what settings.backup.all_stores = false still archives)
LEGACY_STORES: tuple[str, ...] = (DATABASE_NAME, "memory", "behavior_profiles.json", "personas.json",
                                  "output_styles.json", "saved_prompts.json")


def renamed_stores(extracted: Path, manifest: dict) -> dict:
    """An extracted archive with its stores of an old name (RENAMED) under their new one: the folder renamed inside
    the extraction, the manifest's entry too. When the archive holds both names the new one wins and the old one stays
    out (left as it is in the extraction: reported as skipped)."""
    entries = manifest.get("stores") if isinstance(manifest.get("stores"), list) else []
    names = {str(entry.get("name") or "") for entry in entries if isinstance(entry, dict)}
    for old, new in RENAMED.items():
        if old not in names or new in names or not (extracted / old).exists() or (extracted / new).exists():
            continue
        (extracted / old).rename(extracted / new)
        for entry in entries:
            if isinstance(entry, dict) and entry.get("name") == old:
                entry["name"] = new
    return manifest


def is_sqlite(path: Path) -> bool:
    try:
        with open(path, "rb") as handle:
            return handle.read(len(SQLITE_HEADER)) == SQLITE_HEADER
    except OSError:
        return False


def is_sidecar(path: Path) -> bool:
    return path.name.endswith(SQLITE_SIDECARS)


def snapshot_sqlite(source: Path, target: Path) -> None:
    """Consistent copy of a SQLite file through the backup API (read-only open: the source is never changed)."""
    try:
        connection = sqlite3.connect(f"{source.resolve().as_uri()}?mode=ro", uri=True)
    except sqlite3.OperationalError:
        connection = sqlite3.connect(source)
    try:
        destination = sqlite3.connect(target)
        try:
            connection.backup(destination)
        finally:
            destination.close()
    finally:
        connection.close()


def check_sqlite(path: Path) -> str:
    """'' when the snapshot passes the quick integrity check, otherwise what is wrong."""
    try:
        connection = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
        try:
            (result,) = connection.execute("PRAGMA quick_check").fetchone()
        finally:
            connection.close()
    except sqlite3.Error as exc:
        return str(exc)
    return "" if result == "ok" else str(result)


def restore_sqlite(snapshot: Path, target: Path) -> None:
    """Writes the snapshot into the target through the backup API: connections already open on it stay valid."""
    target.parent.mkdir(parents=True, exist_ok=True)
    source = sqlite3.connect(f"{snapshot.resolve().as_uri()}?mode=ro", uri=True)
    try:
        destination = sqlite3.connect(target)
        try:
            source.backup(destination)
        finally:
            destination.close()
    finally:
        source.close()
