# 2026-12-01 — chat_memory: files in channels, collections per group, wiki rebuild and MCP check

TODO_LIST items 53 (FEAT-18), 54 (FEAT-19) and 83 (LW1). What was built, how it was checked, the numbers, and
what is left. Everything below ran on a copy: unit tests in temporary folders, live checks on a staging copy of
CarlEgid (own data copied from the live folder, ports 8783-8785, engine only, stopped after each run, under the
staging lock). The live CarlEgid and its data were not touched.

## FEAT-18: files in a team channel

Built: `engine/assistant/team_channels.py` (save_files / post(files=) / file_of / discard_files), the routes
`POST /api/team-channels/{id}/messages/files` (multipart: 1-5 files of at most 25 MB, text and thread optional) and
`GET /api/team-channels/{id}/files/{file_id}` (members only; `?inline=1` for an image, audio or video; an active
document served in the files route's sandbox), main migration step 34 `team_channel_files` (a new table only: the
previous version reads its channels as before). The files live in `<data>/team_channels/<channel id>/` under the
file store's safe names (`FileStore.save_unregistered`), never as chat files (so `/api/files/<id>`, the Gallery and
the chats' folders never show them); the backup manifest classifies the folder like `files` (large user files,
kept in place). The page's own composer (never the chat bar) has "Attach", chips with ×, and the size and count
limits; a message shows its files, an image also as a preview. CarlEgid's answer to a mention sees the attached
files' names.

Unit test (`tests/unit/assistant/test_team_channels.py::test_files_in_a_channel_for_its_members_only`): member
upload with text and without text in a thread, a `../../evil.sh` name kept safe in the channel's folder, listing and
thread with their files, download (attachment / inline), non-member 403 on read and on upload (checked before any
byte is read), 6 files refused (400), a file over the cap 413, a missing thread 404 and nothing left on disk, the
archived channel refuses a file but keeps its files readable, deleting the channel removes its folder.

Staging check (a scripted HTTP client, run 1, 06:16): 20 of 20 for FEAT-18 and FEAT-19.

| Check on staging | Result |
|---|---|
| member posts 2 files (5 MB + 9 B) in one message | pass, 365 ms (engine under a load average of ~70) |
| owner replies in the thread with a file; the thread shows 3 files to the member | pass |
| member downloads the 5 MB file, bytes identical | pass, 70 ms |
| non-member: messages 403, file 403, upload 403 | pass |
| the files are in the staging data's channel folder | pass |
| archived: upload 400, files still readable | pass |
| channel deleted: its folder is gone | pass |

Left for the owner (his real browser, the guided page): "Open More > General > Channels, create a channel with one
member, post a message, reply in a thread, mention @CarlEgid, and attach a file (an image shows its preview)".

## FEAT-19: collections per group

Built: the group kind `collection` (`engine/security/auth/user_groups.py`: `collection_allowed`, `collection_gate`).
The rule, the same as for models and tool groups: a group that lists no collection limits nothing; an account in
several groups gets the union; the owner is never limited. What it limits: the collections OTHER accounts shared
with this one (the owner's share check still applies first); the account's own documents and collections are never
limited (the Groups panel can only offer shared collections, so limiting one's own would only take them away).
Where: in the knowledge index itself (`CollectionsMixin.collection_gate`, wired by services), so `list_collections`
(discovery: the collection menu, the API, the tool listing) and `collection_for_user` (run time: the chat's search
scope, `collection_source_ids`, the inspector, the whole-document reading) follow it with one check. A chat that
had selected a collection its groups no longer allow searches the account's own documents, never the sharer's. Also
fixed: `search_documents` in a chat that searches a collection someone shared accepted, by name, any OTHER
collection of the sharing account, never shared (now refused like a missing one, and the error lists only the
collections this account may use). Settings > Users and network > Groups lists the shared collections ("name
(owner)") to tick; i18n in all 10 languages.

Unit tests (`tests/unit/security/test_user_groups.py`): two groups ("Readers" lists one collection, "Everyone"
lists none, then one other), two shared collections and a private one: listing and opening follow the union, the
account's own collection stays, an account whose groups list none keeps every share, the owner is never limited,
the chat's search scope falls back to the account's own documents, the panel lists the shared collections; the
search_documents name check.

| Check on staging | Result |
|---|---|
| no group: the member lists both shared collections | pass |
| a group lists A: the member lists only A | pass |
| a group lists nothing: another member keeps A and B | pass |
| Settings > Groups offers the shared collections | pass |
| union of two groups (A, then B added in the other group): A and B | pass |
| the other member, now in a group listing B: only B | pass |

The check costs a dictionary read per shared collection (the groups' limits are cached per change, as for the
tools: 2,000 checks under 0.2 s in the existing test).

## LW1: rebuild from the sources, live MCP check, A/B

(a) Rebuild: `engine/assistant/llm_wiki/rebuild.py`, `wiki_add` kind `rebuild` (method in docs/LLM_WIKI.md section
5b). Deterministic tests with a fake model in `tests/unit/assistant/llm_wiki/test_rebuild.py` and
`test_wiki_tools.py`. The wiki stays OFF by default.

Bench (`python scripts/bench/llm_wiki_bench.py --pages 2000`, before = HEAD 3015f4cae, after = this branch,
interleaved, two runs each, the machine under a load average of 70-77 from other jobs):

| Measure | before 1 | before 2 | after 1 | after 2 |
|---|---|---|---|---|
| full check (ms) | 1199 | 901 | 645 | 1241 |
| search p50 (ms) | 3.6 | 6.2 | 5.1 | 10.2 |
| one new page (ms) | 12.9 | 23.7 | 13.7 | 28.0 |
| cold load (ms) | 1346 | 862 | 1112 | 1120 |
| the wiki's share of a rebuild (ms) | - | - | 45.5 | 45.8 |

The spread between two runs of the same code is larger than any before/after difference: no measurable regression
(the off path is unchanged; the check reads one more dictionary key per page). The rebuild's prompt for a bench
page: 3,713 characters.

(b) Live MCP client check, on staging with `llm_wiki.enabled: true` and `integrations.mcp_serve.allow_modifying:
[wiki_add]`: a scripted stdio client started `carlegid mcp-serve` (the CLI of this branch) and called initialize,
tools/list, wiki_add (a source, then a page citing it), wiki_search, wiki_read, wiki_check and a rebuild of a
missing page. Run 3 (06:20): 10 of 10.

| Call | Result | ms |
|---|---|---|
| initialize | ok | 389 |
| tools/list | wiki_add, wiki_read, wiki_search, wiki_check offered | - |
| wiki_add source | kept, version 1 | 930 (the session's first call: the CLI creates the session's chat) |
| wiki_add page | revision 1, written by the model the client named | 20 |
| wiki_search / wiki_read / wiki_check | found / record with model and source / 1 page, 1 source, 1 gap, 1 orphan | 16 / 33 / 14 |
| wiki_add rebuild of a missing page | refused with the reason, no model called | 21 |

Found on the way (not a wiki problem, runs 1-2): `carlegid mcp-serve` started from a folder inside a hidden folder
(here a worktree under `.claude/`) answers the first tool call with the JSON-RPC error "Hidden folders
(configuration, keys) cannot be opened as a project", because the session's chat takes the client's folder as its
code folder. Started from a plain folder, everything passes. Worth a clearer message in the CLI (a separate item).

(c) A/B with the chat model: `scripts/bench/llm_wiki_ab.py` (qwen3.5:4b, installed; 10 repository documents, each
written from its source, rewritten twice from its own text only, then rebuilt from the source; 40 model calls,
measured on the texts: the source's numbers kept and numbers invented; under 30 minutes). It was queued under the
GPU lock and did not get the GPU during this session (about 30 GPU jobs were queued ahead of it). The exact command,
to run when the GPU is free:

    flock /home/user/.claude_tmp/claude-1000/-home-user-PYTHON-CODE-CarlEgid-MCB/36088901-bacb-4f29-860c-cd1a41101e65/scratchpad/gpu.lock \
      timeout 1900 ~/miniforge3/envs/chatbot_llm/bin/python scripts/bench/llm_wiki_ab.py \
      --model qwen3.5:4b --docs 10 --rewrites 2 --max-minutes 28 --out /tmp/llm_wiki_ab.json

It waits while a chat runs on the live CarlEgid and stops at the time limit with what it measured.

(d) The synthetic persons' readings as sources: dropped (CarlEgid has no synthetic persons); the mentions of
synthetic persons in the wiki's texts were removed.
