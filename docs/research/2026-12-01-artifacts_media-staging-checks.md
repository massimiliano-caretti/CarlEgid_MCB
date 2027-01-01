# ART-E..M and ART-N checked on a staging copy (2026-12-01)

Both TODO items said "live check in the owner's browser left". Nearly all of it is server behaviour or something a
headless browser can see, so it now runs as two slow tests against a throwaway copy of CarlEgid. What is truly left
for the owner is how the panel looks and how the voices sound (one guided-page line at the end).

## Method

- **The copy** (`tests/interface/staging_app.py`): the smoke app of T33 (`tests/interface/smoke_app.py`). It copies
  the export tree into a scratch folder with its own empty `data/`, uses the versioned `config/settings.yaml` with only
  the ports and Ollama's address changed, gives it an empty HOME, and starts the fake Ollama. The engine runs offline:
  the fresh-install guard refuses every connection except loopback. The live app (8780-8782), its data and its
  settings are never touched. With `CARLEGID_STAGING_DIR` and `CARLEGID_STAGING_LOCK` set, the copy runs on the
  staging ports 8783-8785 and holds the staging lock. Otherwise it runs on free scratch ports, never 8770-8789.
  - **This run used free scratch ports.** The staging lock was held for over an hour by a queue of 17 waiting jobs.
    The first job in the queue was itself waiting for the GPU lock, which had 18 waiting jobs. The throwaway copy uses
    no GPU and no model, so it is the same isolation the normal test suite gives (`test_new_features_smoke.py`).
- **The browser**: Playwright's headless Chromium 158. Each page fails the check on any console error, page
  exception, failed GET or 5xx. In the render check, every address outside this computer is refused and recorded,
  so the libraries must come from CarlEgid itself.
- **Accounts** (ART-N): the copy's first account is its owner. Four more local accounts are signed up through
  `/api/auth/register`: editor, commenter, viewer and an outsider who is never shared with.
- **Migration 17**: a copy of the live main database, made with a read-only open and the sqlite3 backup API. The live
  file is never written. On a further copy of it, step 17 is removed: its table and its five columns are dropped and
  `user_version` is set to 16. A row is then added the way a version-16 engine wrote one, and the engine's own
  `migrate()` runs twice.
- **Voices**: the engine's `TextToSpeech` (what the studio's speak job calls), with the Piper voice `paola` and the
  Kokoro voice `if_sara` of this computer, `CUDA_VISIBLE_DEVICES=""`. The Kokoro worker's device is "cpu" anyway, so
  no GPU was used and no GPU lock was needed. The text is split and joined the studio's way (`speech_audio`), and the
  check measures duration, RMS, waveform peaks and the MP3 conversion. The Chatterbox clone was skipped.

Commands (engine Python):

    pytest --run-slow tests/interface/test_artifacts_staging.py           # ART-E..M, about 2.5 min
    CARLEGID_TESTS_VOICES=1 pytest --run-slow tests/interface/test_artifacts_staging.py -k voice
    CARLEGID_MIGRATION_DB=<copy of data/chat_history.sqlite3> \
        pytest --run-slow tests/interface/test_artifact_collab_staging.py  # ART-N, about 1 min

Without `--run-slow` both files are skipped, so the default suite takes no longer.

## ART-E..M results (all green)

| Check | Result |
|---|---|
| 13 kinds published by the API, opened at `#/artifacts/<id>` | all show their content in the viewer's frame; 0 console errors, 0 failed requests, 0 outside requests |
| Frame origin | every frame is on the artifacts origin (`server.artifacts_port`) |
| Panel open to content shown (ms, machine load 46-59 on 20 threads) | page 491, design 767, svg 957, code 963, slides 977, voice 1018, document 1035, tracker 1043, dashboard 1091, whiteboard 1134, spreadsheet 1273, react 1373, mermaid 2090 |
| React compiled at publish | the version carries `_build/app.<hash>.js` and only the vendored libraries it imports (react, react-dom, react-is, lucide-react 0.577.0, recharts 3.10.1, lodash 4.18.1); no Babel in the page; a syntax error refuses the publish and names its line |
| Spreadsheet -> .xlsx -> import | text and the formula `=B2*C2` kept (5 001 B, 1.6 s) |
| Spreadsheet -> .ods (LibreOffice) -> import | formula kept and computed: `v = 7` (10 805 B, 4.5 s); .pdf 22 335 B |
| Document -> .docx / .odt / .rtf -> import | heading and bold text kept (6.7 / 8.7 / 6.2 KB, 3.7-4.9 s) |
| Deck -> .pptx / .odp -> import | both slide titles kept (29.9 KB in 0.7 s / 26.4 KB in 6.7 s) |
| Whiteboard -> .svg / .png / .json, the .json published again | same items; svg 1 179 B with the text, png 12 091 B. It has no office format by design |
| Home page | tabs All / Yours / Shared with you; **seven** tiles (Documents, Presentations, Spreadsheet, Design, Data, Whiteboard, Voice), none dimmed; each tab lists; "+" has 18 entries (every kind, From an example, Import a file, Ask CarlEgid in a chat, Open a shared link, Connect a connector, What is left in CarlEgid); the Documents tile makes a blank and opens it |
| Composer | "+" > Artifact lists Document, Spreadsheet, Presentation, Dashboard, Whiteboard, Page, React, Diagram, Voice; the chosen kind becomes a pill; the tools menu opens (Web search, Think harder, Documents only, ...) |
| Artifacts origin cache (bytes the frame downloads, DevTools Protocol) | first open of a React artifact 399 133 B (8 requests); the same one again **1 098 B** (7 of 8 from cache); another artifact with the same libraries **12 482 B** (6 from cache) |
| Voice studio, Piper `paola` | 2.5 s of audio, RMS 0.16, 110 KB WAV / 21 KB MP3; first text 3.5 s, a sentence once loaded 0.54 s |
| Voice studio, Kokoro `if_sara` (CPU) | 3.3 s of audio, RMS 0.13, 157 KB WAV / 24 KB MP3; first text 41.5 s, a sentence once loaded 29.3 s (load average ~50: other agents' jobs; a first run at the same load took 84.8 s) |

The 2026-11-15 cache figures (1 339 580 -> 1 078 B) counted the libraries uncompressed. Here they are counted as sent
(`encodedDataLength`), and the gain is the same: a second open costs 1 KB.

## ART-N results (all green)

- **Roles**: 44 route x account cases, all as designed. Viewer, commenter and editor read the record, files, source,
  html export and comments. Only commenter and editor write a comment (the viewer gets 403). Only the editor publishes
  and restores (viewer and commenter 403). Owner-only routes (members, share, link, folder, adding a member, delete)
  answer 404 to members, as docs/ARTIFACTS.md §3 says ("404 for anything of the owner's"). The outsider gets 404
  everywhere. A version records the editor who published it (`author_id`). The viewer sees the artifact in "Shared
  with you" with `is_owner: false`. The member list carries display names, never e-mails.
- **Removal**: a member's `frame_url` carries his own key (`<expiry>.<user id>.<signature>`). It opens the page (200).
  Once the owner removes him, the same address answers 404 at the next request, and so does the API.
- **Fixed-version link**: with the link fixed to version 1, a new version is published. The link still shows version
  1, `/v/2/` under the link's key answers 404, and the owner's own view shows version 2.
- **Save a copy**: a share-link visitor gets the link's fixed version (v1) as a new private artifact of his own. A
  viewer member gets the current version (v2). An account with neither the link nor a role gets 404.
- **"Shared with you" by link**: after opening the link, the outsider has the artifact in his list. When the owner
  rotates the link, it leaves the list.
- **Embedding**, with a second loopback site holding an `<iframe>` of the share link:
  - Off (the default): the engine's `frame-ancestors` names only the interface, and Chrome refuses the frame
    (`ERR_BLOCKED_BY_RESPONSE`: "violates ... frame-ancestors").
  - Embedding switched on with no site named: 400.
  - With that site named: the header names it and the page shows inside the frame.
  - An editor cannot change it (404). Switched off again, the frame is refused again.
  - **Finding**: the first attempt used a fake public site (`http://embedder.example`). Chrome refused the frame
    before CSP was even checked, because of Local Network Access: `net::ERR_BLOCKED_BY_LOCAL_NETWORK_ACCESS_CHECKS`,
    a public page framing a local address. So in real use, an embed from a public blog works only when CarlEgid is
    reached at a public address, or the visitor's browser allows local network access. This is now written in
    docs/ARTIFACTS.md §1.
- **Change highlight**, in the browser, as the owner:
  - An editor published v2 (one line changed, one added). Code view > Changes shows 2 `ins` lines and 1 `del` line
    with "+2 −1". The diff API gives the same numbers.
  - A v3 that reaches the open panel (`showLatest`, what a chat publish calls) shows the note "Updated to v3 · 6 lines
    changed · Compare with the previous" (1 line added, 5 removed).
  - No console error.
- **Folders**: moving three artifacts creates "Clients" (2) and "Drafts 2026" (1); the name "  Drafts/2026  " is
  cleaned. `?folder=Clients` filters, `?folder=` (not in a folder) leaves them out, and an empty folder name takes an
  artifact out and the empty folder disappears. Another account sees no folders of the owner and cannot move his
  artifact (404).
- **Migration 17 on a copy of the live database**: the copy was at version 33 and the live database has no artifacts
  yet, so one version-16 row was added. Steps 17 -> 33 ran again in 0.19 s. The table and the five columns came
  back, with defaults on the old row (folder '', embed 0, shared_version NULL). Every row was kept (1 artifact, 3
  conversations, 2 messages), `integrity_check` said ok, and a second run changed nothing (same schema).

## What was found and changed

- docs/ARTIFACTS.md: the home page has **seven** create tiles, not six (Voice was added). Two notes were added: the
  Local Network Access limit on embedding (§1) and the .xlsx of a sheet never opened in its page (§5). A sheet made
  through the API or by the model has no computed values yet, so its .xlsx carries the formulas without cached
  results. Excel and the page compute them; a reader that does not compute shows empty cells. .ods / .pdf go through
  LibreOffice, which computes them. This is not changed in code: computing them would need a server-side formula
  engine or a LibreOffice pass on every .xlsx export. To be decided if wanted.
- `tests/interface/smoke_app.py`: optional fixed ports (backward compatible), used by the staging copy.
- No product code changed: nothing failed.

## Left for the owner (one guided-page line)

- [ ] Open Artifacts, open each example, and listen to two voices in the voice studio. Tick if they look and sound
  right.
