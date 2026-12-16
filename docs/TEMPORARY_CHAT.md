# Temporary chat

When the temporary chat is on, nothing is saved anywhere, and neither CarlEgid nor the person keeps any memory of it
(the owner, 2026-11-24). Everything the chat makes lives in `data/TEMPORARY_CHAT/<chat id>/`; when the chat ends
(deleted, left in the browser, or untouched for `server.temporary_chat_hours`, 24 by default) its folder and every row
naming it are removed. `data/TEMPORARY_CHAT/` holds nothing else: emptying it by hand, with CarlEgid stopped or no
temporary chat open, loses only the temporary chats.

Code: `engine/storage/temporary_chat/` (layout, registry, guards, manifest, removal), `engine/core/temporary_scope.py`,
`engine/core/temporary_log_filter.py`, `engine/tools/framework/temporary_refusal.py`,
`engine/integrations/comfyui/temporary_run.py`. The checkup's exam `memory.temporary_chat_leaves_nothing` (active)
runs a temporary chat that makes a picture and music on the running engine, deletes it and passes only when nothing
is left in ComfyUI's folders, the data folder, the logs or the engine's own check (its drill module went with the
synthetic-person checkup code in G:001.0626).

## CANC: deleting it at once

While the open chat is temporary, a **CANC** button with the temporary-chat icon sits next to the temporary-chat
toggle. One click, with no confirmation, deletes the chat through the same end as above (its messages, every row
naming it or its runs in every chat space and in the framework file, full-text entries, its folder with every image,
song, video, document, attachment, workspace and temporary file), plus every path its manifest names outside its
folder, wherever it is (see "The manifest" below). Then a verification searches every store (all chat spaces, the
framework file, every other SQLite file of the data folder except `backups/`) and the data folder for the chat id and
its run ids; anything found, and any path that could not be removed, is reported in the toast instead of a success. The view then opens a fresh, empty
temporary chat (the temporary mode stays on; the toggle leaves it).

A backup taken while a temporary chat is open leaves it out: every SQLite copy written into the archive loses the rows of every temporary chat (and of its runs) before it is archived, through the same removal as CANC, then is vacuumed (engine/maintenance/backup_scrub.py; the manifest counts them in `temporary_chats_left_out`). The live files are never touched by a backup. Archives made before G:001.0727 may still hold such rows: backups are never changed after they are written.

## The manifest

Everything a temporary chat makes belongs inside `data/TEMPORARY_CHAT/<chat>/`. What a service makes elsewhere from
its own process is written in the chat's manifest, `<chat>/.carlegid/outside.txt`, one entry per line
(`engine/storage/temporary_chat/manifest.py`): `made` (a file, link or folder its turn created outside its folder, seen
by the write guard) or `tree` (a folder made for one ComfyUI run alone, named `carlegid_tmp_` + 32 hex digits). The
chat's own turn cannot write or remove `.carlegid/` (the write guard refuses it; its sandboxed programs get only
`tmp/` and the workspace), so nothing it runs can add a path for its end to remove.

The CANC button, the delete route, closing the page, the expiry sweep and `temporary_cleanup` remove the chat folder
plus exactly the manifest's paths: a `made` file or link is removed, a `made` folder only when empty, a `tree` whole.
Refused, and reported: a path inside another temporary chat's folder, a path holding the data folder, the home folder
or the root, a `tree` whose name is not a run's token or that is a link. A path that cannot be removed now stays in the
manifest; the chat folder then keeps only `.carlegid/` and the next sweep tries again before removing it. A chat made
before this version kept a bare `manifest.txt` in its folder: those paths are still removed only inside the data
folder.

## ComfyUI (every tool that generates through it)

`generate_image` (references included), `edit_image` (edits and upscale), `generate_video`, `extend_video`, the video
soundtrack, `generate_music`, the Media studio and the painted edit of the interface all run through
`run_comfy_workflow` (`engine/tools/media/generation.py`). Since 2026-11-25 every run, temporary or not, works this
way (`engine/integrations/comfyui/run_folders.py`); in a temporary chat:

1. before anything is uploaded or queued, one token folder per run is written in the manifest for ComfyUI's
   `output/`, `temp/` and `input/` (the folders as ComfyUI computes them from its command line, `GET /system_stats`:
   `engine/integrations/comfyui/folders.py`);
2. every `filename_prefix` of the workflow gets the token folder in front, and uploads go to `input/<token>/`;
3. after the download into the chat's folder, the prompt's files (its history's outputs, a preview in `temp/`
   included), the three token folders and the prompt in ComfyUI's queue and history are removed;
4. what could not be removed is said in the tool's result (the model tells the person) and stays in the manifest.

A ComfyUI on another computer has no folders here: a temporary chat does not generate there (the tool says why). An
ordinary chat's run uses the same run folders, written down in CarlEgid's ledger (`data/run/comfyui_leftovers.txt`,
`engine/integrations/comfyui/leftovers.py`) instead of a manifest: what it could not remove is logged and swept again
by the next run and by the checkup; its files go to the chat's folder in the media folder of its person or of CarlEgid
(`engine/storage/media_home.py`). On a ComfyUI of another computer an ordinary run still generates, its prompt is
forgotten through the API and its copies stay there.

## What happens during a temporary turn

| What | How |
|---|---|
| files, uploads, working folder, restore points, prompt state, deletion snapshots | resolved into the chat's folder (`chat_folder`) |
| Python's temporary files (`tempfile.*`) | the chat's `tmp/` |
| programs started by the turn (every `subprocess.Popen`, `os.posix_spawn`) | `TMPDIR`, `TEMP`, `TMP` and the cache / settings variables below point into the chat's `tmp/` |
| sandboxed programs | the chat's `tmp/` is bound writable; the user's real caches are not bound |
| threads (`threading.Thread`, `run_in_executor`, thread pools) | they run in the turn's context, so every rule here applies to them; a thread works for the chat only until the task (or thread) that started it ends, and a pool task only while it runs: a long-lived thread started lazily in a turn is ordinary again afterwards, a pool's worker threads are never bound |
| services started on first use (an MCP server's session and its idle watch, the web search worker, ComfyUI, llama-server, the voice workers, the steering worker, a language server for a folder outside the chat) | started outside the chat (`temporary_scope.outside`): they serve every later chat, so they get the process's own folders; what they make for the chat is handled per service below |
| ComfyUI | its run's files in token folders recorded up front, removed after the download with the uploads, previews and the prompt's history (above) |
| llama-server | a temporary turn never saves its slot to `data/llamacpp_slots` (the file would hold its prompt): its restart reads the prompt again |
| MCP tools | only a tool its server declares read-only (`readOnlyHint`) is offered: a server writes from its own process, where nothing can be followed or removed |
| the container sandbox and environment setup | their cache folders are inside the chat's `tmp/` instead of `~/.cache/carlegid/` |
| caches the routes fill for its files (a 3D home's GLB, a MIDI rendering, a photo preview) and the long-document notes | inside the chat's `tmp/` instead of `data/cache/` |
| the medical image viewer | not opened (its voxel cache is in `data/cache`); the tool's own result is unchanged |
| record mode | refused (409): a recording is kept beyond the chat |
| a tool called from outside a turn (the painted edit, the Media studio) | runs in the chat's scope like its turns (`invoke_tool`) |
| AppliCE (the Showcase) | the fallbacks after the turn (an AppliCE made from the answer, a change of the open one) do not run |
| the prompt dump (`CARLEGID_DUMP_PROMPTS`) | skipped |
| the open project (and its `/add-dir` folders) | changed as in any chat, even inside the system temp folder (a project there is allowed; a file the turn creates there is in the manifest); a project inside the data folder stays refused |
| a coding turn's verification | its work folder is the chat's `tmp/verification`; the project's measured history is read, never saved |
| the audit log | the rows of its tool calls are kept while it lives and removed with it; they are not chained (`audit/chain.jsonl`), and the doctor's chain check leaves them out |
| any other file write in the data folder or the system temp folder | refused (PermissionError) |
| SQLite writes outside the chat's own tables (memories, calendar, contacts, skills, sessions, meta...) | inside a tool: refused (`TemporaryChatRefused`, the table named in the log), the tool says so; the turn's own bookkeeping (a memory's use counter, a session's last-seen time): skipped, the turn goes on; connections opened during the turn get a write authorizer |
| tools that keep data beyond the chat (calendar, contacts, reminders, scheduled tasks, memories, skills, AppliCE, project memory, packages, servers) | not offered, and refused with a reason the model tells the person |
| the self, the friends, memories, traces, telemetry, tool statistics, usage, notifications | not reached / not written |
| log lines | metadata only: arguments that are not a short token are replaced by their length, exceptions by their type; the chat's id never appears (the work prefix becomes `[temporary chat]`, an argument naming it `<temporary chat>`) |

Exporting a temporary chat (Markdown, JSON, HTML, JSONL, PDF: `engine/api/chat_export.py`) gives it only as the
browser's download, built in memory and sent with `Cache-Control: no-store`; nothing is stored on the computer. The
PDF's working files (the page, the headless browser's throw-away profile, LibreOffice's or pandoc's sources) are made
inside `temporary_chat.turn`, so they go to the chat's own `tmp/` and leave with it; when that folder is not
available the PDF is refused (409) and the other formats still work.

A chat cannot be switched between temporary and ordinary after it is created (the store refuses it): its files would
be in the wrong place.

To remove every temporary chat by hand, with CarlEgid stopped (dry run first, `--write` to remove):

    python -m engine.maintenance.temporary_cleanup [--write]

## Program variables

`TMPDIR`, `TEMP`, `TMP`, `XDG_CACHE_HOME`, `XDG_CONFIG_HOME`, `XDG_DATA_HOME`, `XDG_STATE_HOME`, `MPLCONFIGDIR`,
`HF_HOME`, `TRANSFORMERS_CACHE`, `TORCH_HOME`, `TEXMFVAR`, `TEXMFCACHE`, `PIP_CACHE_DIR`, `UV_CACHE_DIR`,
`NPM_CONFIG_CACHE`, `NUMBA_CACHE_DIR`, `PYTHONPYCACHEPREFIX`.

Consequences: a program run in a temporary chat does not see the user's own settings under `~/.config` (for example
git's `~/.config/git/config`; `~/.gitconfig` is still read), and a model library downloads again into the chat's
folder what it would otherwise find in `~/.cache/huggingface`.

## What cannot be isolated

- Programs that ignore these variables and write to fixed places in the home folder: for example `~/.gitconfig` and
  `~/.ssh/known_hosts` (git, ssh), `~/.wget-hsts`, `~/.python_history`, `~/.lesshst`, `~/.local/share/recently-used.xbel`
  (desktop programs opened with open_path), Chromium / Firefox profiles of a browser started outside CarlEgid's own
  browser folder, LibreOffice's `~/.config/libreoffice` when it is started with an explicit `-env:UserInstallation`.
  Inside the task sandbox the home folder is a temporary file system, so such writes vanish with the run.
- Programs started through a daemon (a Docker or Podman container backend, systemd services, the Ollama and ComfyUI
  servers): they run with their own environment and folders; the container backend also mounts its cache folder.
- The services above, started on first use by a temporary turn, keep what they keep for any chat in their own
  process (an MCP server's own caches): the turn's tools that use them stay under every rule here. ComfyUI's
  optional assets database (`--enable-assets`, off by default) and its `previews/` folder are not cleaned; ComfyUI's
  own log (`data/comfyui.log`) is written by its process, without the chat's id (a validation error may echo an
  input).
- The voice workers (Kokoro, the cloned voice) write each spoken sentence to a temporary folder and remove it at once:
  inside a temporary turn that folder is the chat's `tmp/`, for the interface's `/synthesize` it is the system's.
- A desktop program opened with `open_path` that was already running records the file in its own recent list.
- Asyncio tasks started by the turn keep its scope for their whole life (the turn's after-turn work stays the
  chat's): a service started lazily as a bare task, outside the list above, runs gated until it ends.
- `os.system` and `os.exec*` (no hook can change their environment); the engine does not use them for turn work.
- Work handed to another process that was already running (a persistent Python or Julia kernel started by an ordinary
  chat): its environment is the one it started with.
- SQLite's write-ahead log may keep the bytes of removed rows until its next checkpoint.
