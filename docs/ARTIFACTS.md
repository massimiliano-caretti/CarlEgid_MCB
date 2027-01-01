# AppliCE and the Showcase ("Vetrina") — design

## Names the user sees (2026-12-14)

The owner renamed the feature for the user: one object is an **AppliCE**, short for "Applicazione di CarlEgid" (a
proper name written always and only "AppliCE", with capital A, C and E, the same in the singular and the plural and in
every language, never adapted or transliterated: Italian feminine un'AppliCE, l'AppliCE, le AppliCE; English
an AppliCE, the AppliCE, two AppliCE; never another spelling or a plural ending; where the grammar needs a case
ending or a particle, it follows the unchanged name: Hungarian after a hyphen, AppliCE-t, Korean as usual, AppliCE를)
and the place that lists them is the
**Showcase** (Italian "Vetrina"; fr Vitrine, de Schaufenster, es Escaparate, pt Vitrine, nl Etalage, sv Skyltfönster,
pl Gablota, cs Výloha, ro Vitrina, hu Kirakat, ru Витрина, uk Вітрина, el Βιτρίνα, zh 橱窗, ja ショーケース,
ko 쇼케이스). The static kinds keep their own name: a document is a Document, a mermaid diagram a Diagram, code is
Code, an SVG an SVG image. One helper picks the noun from the kind: interface/js/components/artifact_noun.js
(nounGroup, nounOf, kindText, titleOf) in the interface, engine/assistant/artifacts/naming.py (noun_group, made_line,
updated_line, reply_wording) in the engine; where no kind is known the text says AppliCE.

Only the words shown to the user changed. The code, this document's technical parts, the API paths (/api/artifacts,
/a/<id>/), the JSON fields, the settings keys (interface.artifact_*), the database tables, the tool names
(artifact_publish, artifact_read, artifact_list...), CSS classes and data attributes still say "artifact", and so
does the text below wherever it names them.

The owner's request (2026-11-15): CarlEgid gets an **Artifacts** section with every function an artifact system offers:
pages the assistant (or the user) makes once and then keeps, opens, updates, shares and uses, outside any single chat.
Written from scratch with CarlEgid's own names (rule "original, not copied"); it reuses what CarlEgid has (the canvas
versions idea, the sandboxed HTML preview of engine/api/routes/files/files.py, shared_links / share_dialog.js, the
canonical tool model, typed routes, the 8 i18n catalogs).

## 1. What an artifact is

A self-contained page with an id, a title, a one-line description, a short icon word, an owner (user id), a kind and
its files:

  kind       page (HTML) · document (Markdown rendered as a styled page) · slides (a deck) · dashboard (data + charts)
             · design (a free canvas of shapes) · tracker (a long numbered list to filter) · quiz (questions and
             flashcards) · infographic (a one-page visual of numbers) · conceptmap (an idea tree) · timeline (events
             on a time axis) · form (fields and live results) · board (a kanban) · projectmap (the modules of a
             code folder) · audiosummary (a spoken summary) · explainer (an animated explanation) · notebook
             ("CodiCEBook", a Jupyter notebook) — the kinds of §5; "page" is the default
  files      the entry file (index.html, or index.md for a document) plus supporting files (CSS, JS, JSON data,
             images, fonts) served next to it under relative paths
  versions   every publish is a new immutable version (number, time, author: "assistant" | "user" | "page", a short
             label); the current one is the newest; any version can be viewed, compared (text diff of the entry
             file) and restored (a restore is itself a new version)
  visibility private (default: only its owner) · shared (a link that CarlEgid serves to whoever has it: another
             account of this CarlEgid or a LAN device; never the Internet unless the owner's remote access is on)
  pinned     per user, shown first in the gallery and in the sidebar
  capabilities  declared by the artifact at publish (§4); none = a plain static page

Storage (main database, framework tables, not person tables: an artifact belongs to an account):
  artifacts(id, user_id, title, description, icon, kind, visibility, share_token, current_version, created_at,
            updated_at, conversation_id NULL, capabilities JSON)
  artifact_versions(artifact_id, version, created_at, author, label, manifest JSON {path: {sha256, size, type}})
  artifact_pins(user_id, artifact_id, pinned_at)
  files content-addressed on disk: <data_dir>/artifacts/<id>/blobs/<sha256> (a version only lists hashes, so an
  unchanged file costs nothing); limits: 16 MB per page and per text file, 15 MB per binary, 255 files per publish,
  511 files / 256 MB per version (named constants)
  migration step 14 of the main store (engine/storage/main_migrations.py), backup manifest entry "artifacts" INCLUDE.

Sharing and collaboration (migration step 17, members.py, collab.py):
  artifact_members(artifact_id, user_id, role, added_by, added_at)   accounts of this CarlEgid it is shared with:
            viewer (opens it, its versions, source, diff, export; saves a copy), commenter (+ comments), editor
            (+ publishes versions from the panel, the page's own Save and a restore; never its declarations, folder,
            sharing or deletion: the owner's). A member opens the page by HIS key (store.view_key(record, member=id):
            '<expiry>.<user id>.<signature>', checked against the table at every request, so a removed member is out
            at once) and it is served in the opaque sandbox like a share link. A viewer's comment calls answer 403.
  artifacts.shared_version   the version the share link shows (NULL = always the latest): /a/<id>/@<token>/ serves
            it and no other version (/v/<n>/ of another: 404)
  artifacts.embed, embed_origins   OFF by default; on only WITH named sites (the owner, 2026-11-16: never any site),
            the artifacts origin's share-link page (still opaque) gets frame-ancestors the interface + those sites; the
            last site removed turns it off, step 19 turned off the embeds saved without sites; the owner's key and
            members' keys never change. Chrome also refuses a page of a PUBLIC site framing a share link at a LOCAL
            address (Local Network Access: net::ERR_BLOCKED_BY_LOCAL_NETWORK_ACCESS_CHECKS, measured 2026-12-01), so
            an embed works from a site of the same network, or when CarlEgid is reached at a public address
  artifact_grants   (step 19) the capabilities an account always allows an artifact's page (runtime/grants.py)
  artifacts.folder   one optional folder name (artifact_publish `folder`, PUT .../folder, the page's folder chips)
  artifact_versions.author_id   the account that published a version ("another account" in the history)
  "Save a copy" (POST .../copy {title, key?}): the version the caller sees (by role, or by the share link's key: the
  fixed version then) as a new private artifact of his, version 1 by "user", label = title ("Copy of ..."); the
  declarations and the files of the asset store that version names come along (pictures, audio: their addresses
  rewritten to the copy's own, so deleting the original takes nothing from it); the owner's permissions, the database,
  comments and the asset store's other files (another version's, a form's received uploads) do not.

Each artifact's own chat (migration step 18, chats.py): artifact_chats(artifact_id, user_id, conversation_id,
  created_at), one conversation per artifact and account (owner or member), made at the first message of its chat pane
  (§7) and left out of the sidebar's list; deleting the artifact drops the row (ON DELETE CASCADE) and the chat shows
  up in the sidebar again.
  GET /api/artifacts/{id}/chat -> {artifact_id, chat_id | null}; POST -> {artifact_id, chat_id, created}
  (routes/files/artifact_chat.py).

Saves at the same time (assistant/artifacts/merge.py; on, it fixes a data loss): every save path says which version
it started from (`base_version`): PUT /api/artifacts/{id}, the model's artifact_publish, and a page's own Save
(window.carlegid.publish, e.g. an office editor's Ctrl+S; the interface adds the version the page was loaded with,
interface/js/components/artifact_conflict.js). When someone saved in between, the two are merged line by line
against the version both started from:
  - changes on different lines: both are kept, and the new version says "merged with version N" (`merged_with` in the
    answer; the page is loaded again so it shows the merged text, and the model's tool result says so);
  - changes on the same lines (or touching ones): nothing is saved and the answer is 409 with the overlapping lines
    {message, current_version, base_version, conflicts [{path, lines}]}. The page's Save then asks "Someone else
    changed this artifact": Keep mine (saved again with force), Take theirs (the page reloads the current version),
    View both (their text against yours, line by line) or Cancel (nothing saved, the page keeps its changes);
  - a binary file changed on both sides, or a file removed on one side and changed on the other, is a conflict too.
A caller without base_version saves as before (the newest version wins) and the engine logs it. A save that loses a
race with another save is merged again, at most three times.

## 2. Serving (security first)

  GET /a/<id>/            the current version's entry file; /a/<id>/v/<n>/ a given version; /a/<id>/<path> its files
  Served with a strict CSP: scripts and styles only inline, from the artifact's own files, or from an allowlist of
  CDNs (cdnjs.cloudflare.com, cdn.jsdelivr.net/npm, unpkg.com) — and only when interface.html_preview_network is on;
  no fetch / XHR to anywhere except the page's own runtime bridge (§4); framed by the interface in a sandboxed
  iframe (allow-scripts, never allow-same-origin with the interface's origin: the page gets an opaque origin).
  Markdown documents are rendered server side into a styled HTML page (light / dark).
  A private artifact answers 404 to anyone but its owner; a shared one checks its share token.
  As built (ART-A, engine/assistant/artifacts/serving.py): the key sits in the address, /a/<id>/@<key>/[v/<n>/]<path>,
  so the page's relative files carry it; the key is the share token (while shared) or the owner's signed key (bound to
  the artifact and its owner, 12 h; `view_url` = `frame_url` of the record). The owner's session (or ?view=<key>) is
  sent on to that form; the session token never stays in a page address. Assets: /a/<id>/@<key>/_assets/<asset id>
  (a source keeps the plain /a/<id>/_assets/<asset id>: the page puts its own key in when it shows the file and takes
  it out of what it saves, kinds/assets/asset_address.js).
  Reserved first path segments of a file: `v`, `_assets`, `_app`, `@...`. The CSP header carries `sandbox allow-scripts
  allow-popups allow-modals allow-downloads`, so a page opened in its own tab has an opaque origin too — except the
  owner's own page on the artifacts origin, below.

  The artifacts origin (owner's decision, 2026-11-15).
  Measured: Chrome gives an opaque-origin document a throw-away HTTP cache partition, so every open of a React
  dashboard downloaded its libraries again (~1.34 MB) despite `immutable`; a script fetched by the opaque page from
  another, real origin is not cached either (probe: same 1.0 MB at each open), so only a real origin for the page
  helps. As built:
  - `server.artifacts_port` (default 8782, 0 = off: everything as before) is a second socket of the ENGINE process
    (engine/app/listeners.py): no process more for the launchers (Linux, macOS, Windows unchanged), the same TLS
    certificate (it names hosts, not ports), the same network gate and Host check (DNS rebinding). A request is
    told apart by the socket it reached (the ASGI scope's server port), which no client can forge — not by a header.
  - On that socket (engine/api/artifacts_origin.py) only GET / HEAD of `/a/...` answer; any other path, method or a
    WebSocket is 404. No credential is accepted: Cookie, Authorization, X-CarlEgid-* and `?token=` are dropped, a
    Set-Cookie never leaves. A page there opens by the key in its address only — the bare `/a/<id>/` is 404 even
    from this computer (otherwise a page could open a sibling artifact in a same-origin popup and read it).
  - The owner's page (his signed view key) is served there WITHOUT the CSP `sandbox`: it is already another origin
    than the interface (another port), so it reaches neither the interface's DOM, its storage nor the session token;
    `frame-ancestors` names the interface at the same host name only; `default-src 'none'`, `connect-src 'none'`,
    `frame-src 'none'`, `worker-src 'none'`, `form-action 'none'` stay. A share link (another account's page) keeps the
    opaque sandbox there too, and so do the shipped examples.
  - The interface (runtime-config `artifacts_url`) frames a page of that origin with `sandbox="allow-scripts
    allow-same-origin allow-popups allow-modals allow-downloads allow-forms"` — allow-same-origin keeps the ARTIFACTS
    origin, never the interface's (artifacts_api.js frameSandbox gives it only to a frame on that origin). Gallery
    miniatures, examples and a share link's frame stay opaque (`allow-scripts`): many pages of the one origin side
    by side in one window could otherwise script each other through `parent.frames`. Only the one open viewer
    frame has the real origin. The bridge (artifact_bridge.js frameOrigin / acceptable) answers a frame on the
    artifacts origin only from EXACTLY that origin (an opaque frame: "null"), from its own frame window, with its
    nonce; its answers go to that origin, never "*". The page adopts the nonce also at a hash change (it may have
    loaded before the viewer added it, which is the usual case on the artifacts origin); the calls and the notices it
    made before (an error thrown while it loaded) go out then.
  - One address per library and per hour: such a page loads the vendored libraries from `/a/_vendor/<file>`
    (public, sha256-pinned code, no key, `immutable`: one copy in the browser for every artifact; the opaque pages
    and the exports keep their own relative `_vendor/` copy), and the owner's key's expiry is rounded up to the hour
    (store.view_key: valid 12-13 h), so every open within the hour asks for the same addresses. The same address
    serves KaTeX's fonts (a CodiCEBook's style names them), the file a page fetches by its data-editor attribute (the
    CodiCEBook's and the code kind's CodeMirror) and every kind's shared page code (kinds/kind_code.py: its scripts,
    labels in every language and style sheet as `_vendor/carlegid-<kind>.<sha>.js / .css`, its editor and on-demand
    tools as `_vendor/carlegid-<kind>-<part>.<sha>.js`, the same bytes for every page of the kind; a kind with
    variants, the quiz's or the form's, has one file per variant; only the current CarlEgid's are served there, an
    older page loads its own copy): a second artifact of a kind, or a new version of one, downloads its own page and
    data only. The files are still part of each version (the page works offline and from an opaque frame, which
    loads them as its relative copies), a standalone .html export inlines them (kind_code.inline_files), and the
    live-page visual diff inlines the style sheet (live_pages.entry_html). Measured (2026-12-22, staging copy,
    headless Chrome in the viewer): a second CodiCEBook 380 573 -> 19 298 bytes on the wire, a second sheet
    124 496 -> 11 939; the spreadsheet example's page 436 160 -> 21 755 bytes, the CodiCEBook's 761 071 -> 39 498;
    the React settings panel 835 985 -> 245 435 bytes in all (lucide-react 592 740 -> 2 192). A second artifact of
    the other kinds: code 188 586 -> 13 596, slides 103 533 -> 15 377, dashboard 82 443 -> 16 368, form 80 364 ->
    12 690, quiz 65 999 -> 13 003, document 63 569 -> 18 043, timeline 62 587 -> 13 385, design 56 881 -> 15 208,
    explainer 54 840 -> 13 490, conceptmap 49 979 -> 11 823, infographic 49 281 -> 12 797, board 47 042 ->
    10 457, whiteboard 46 950 -> 12 366, tracker 42 476 -> 12 657, projectmap 39 335 -> 11 351, audiosummary
    29 761 -> 13 263, svg 22 599 -> 15 274, mermaid 19 462 -> 9 934, react 20 125 -> 16 132; the first open of a
    kind costs 2-4 KB more (headers of the separate files). The labels of all 17 languages are about 45 % of the
    shared code (gzipped); they are not split per language: the page knows its language only once it runs, so a
    split would add a request in series (or guess from Accept-Language), and the shared file is downloaded once per
    CarlEgid version.
  - The Run panel's runner (/a/_run/) and the local Pyodide (/a/_pyodide/<version>/) are public code served there
    too, without a key, each under its own policy (§7 "Run").
  - Old links keep working: a browser navigation (Sec-Fetch-Mode: navigate) to `/a/...` at the engine's or the
    interface's address is sent on (307) to the artifacts origin, with the owner's key when he came by his session;
    the interface's own fetch of a file and clients without Sec-Fetch headers are served there as before, sandboxed.
  - Storage (isolation.py, the page's very first script): all artifacts share one origin, so localStorage,
    IndexedDB and the host's cookies would be shared between them. localStorage / sessionStorage become an in-memory
    store of the page load, indexedDB / caches throw a SecurityError (as on the opaque origin before), document.cookie
    is "" and ignores writes, a BroadcastChannel is private to the page load. No honest page ever writes to the
    origin's real storage, so there is nothing of one artifact for another to read. The persistent per-artifact store
    is the runtime `storage` capability (§4), kept by the engine.
  - Installed as an app (RG-11, engine/assistant/artifacts/install_app.py; `interface.applice_install`, off by
    default; only on this origin): "…" > Install as an app opens /a/<id>/@<key>/_app/, CarlEgid's own install page
    (its own policy: manifest-src and worker-src for its two files, frame-ancestors 'none', no inline script), with
    the AppliCE's manifest (scope = start_url = /a/<id>/@<key>/) and its service worker (app_shell/worker.js,
    Service-Worker-Allowed: that address; its own policy lets it reach that address and /a/_vendor/ only). The
    AppliCE's pages are served exactly as before (sandbox, policy, isolation script); the worker answers them with the
    bytes and headers the engine sent, keeps one cache per AppliCE and key (named without the key) holding only that
    AppliCE's files and the public libraries, network first; a saved copy shown while CarlEgid cannot be reached gets
    a banner with its date. The key: GET /api/artifacts/{id}/app gives the owner (or a member) a key of the same kind
    valid 90 days; a share link is used as it is. A shared page keeps its opaque sandbox, and a sandboxed document's
    own files do not pass through a worker: offline only its page opens (the install page says so). `_app` is a
    reserved first segment of a file's path.

  Measured (2026-11-15, headless Chrome, a React dashboard with recharts + lucide-react framed by the interface,
  scratchpad measure_artifact_cache.py; median of 7): an open again 1 339 580 -> 1 078 bytes, chart drawn 128 -> 82 ms
  on this computer; another artifact with the same libraries 1 364 010 -> 28 633 bytes; the first open unchanged.

  Threat model of the artifacts origin (an artifact's code is untrusted: written by the model, possibly steered by
  a prompt injection, or by another account):
  | Threat | Before (opaque) | Now | Boundary |
  | --- | --- | --- | --- |
  | Page reads the interface (DOM, token in its localStorage, API with the session) | blocked | blocked | different origin (port); no credential accepted on the artifacts socket; connect-src 'none' |
  | Page calls the engine API | blocked | blocked | connect-src 'none'; the artifacts socket answers /a/ only; no session there |
  | Page frames itself into another site (clickjacking) | frame-ancestors this host | frame-ancestors = the interface origin only | CSP |
  | Page A reads page B (DOM, key, bridge nonce) | blocked (each opaque) | blocked: only one real-origin frame per window (miniatures opaque); B's address needs B's key; bare /a/ 404 | interface + engine rule |
  | Another account's shared page | opaque | opaque (sandbox kept) | CSP sandbox by key type |
  | Page A reads data page B stored in localStorage / IndexedDB | no storage at all | honest pages store nothing in the origin (in-memory shim) | isolation.py — defence in depth |
  | A hostile page reaches the origin's raw storage (a fresh about:blank realm: measured, it works) | n/a | possible, but it finds only what other hostile pages put there | residual, documented |
  | Page reads non-HttpOnly cookies of OTHER services on the same host (any port) through such a raw realm | blocked | possible for the owner's own pages (never for shared ones) | residual; `server.artifacts_port: 0` returns to the opaque sandbox |
  | Exfiltration by navigating its own frame / a popup to an outside address | possible | possible (unchanged: navigation is not covered by CSP) | only what the page already knows |
  | Messages forged to the interface's bridge | origin "null" + frame + nonce | exact artifacts origin + frame + nonce | artifact_bridge.js |
  | Session token in a page address | never | never (the key in the path; `?token=` dropped there) | engine |
  Phones in single-address mode load the artifacts origin at its own port with the same certificate: with CarlEgid's
  local authority installed nothing more is asked; with a self-signed certificate (tls_local_authority: false) a
  browser that keeps exceptions per host and port (Firefox) asks once more for the new port.

## 3. API (typed routes, engine/api/contracts/artifacts.py)

  GET    /api/artifacts                       ?scope=mine|shared|all&kind=&q=&pinned=&conversation_id=  the gallery
                                              list (conversation_id: only the artifacts that chat created)
  POST   /api/artifacts                       create {title, description, icon, kind, files[{path, content|base64,
                                              type}], capabilities}  -> the artifact with its url; no files: the
                                              kind's empty artifact (§5)
  POST   /api/artifacts/import                multipart file (+ kind?, title?, conversation_id?): an office file made
                                              into a new spreadsheet / document / slides / dashboard (§5)
  GET    /api/artifacts/{id}                  the record + versions list
  PUT    /api/artifacts/{id}                  publish a new version {files (added / replaced; null removes), label,
                                              title?, description?, base_version?, force?}; based on an older
                                              version it is merged with the saves made since, or refused with 409 on
                                              overlapping lines unless force (§1 "Saves at the same time")
  POST   /api/artifacts/{id}/fix              {error, where?, attempt}: the one-click Fix of a page's error (§7);
                                              editor or owner -> {ok, attempt, max_attempts, version?, changed?,
                                              message?}
  POST   /api/artifacts/{id}/restore          {version}
  GET    /api/artifacts/{id}/versions/{n}/diff?against=m
  POST   /api/artifacts/{id}/pin | /unpin
  POST   /api/artifacts/{id}/share            {visibility} -> share url (rotating the token revokes the old link)
  DELETE /api/artifacts/{id}                  permanent, after the interface's confirmation; files removed
  GET    /api/artifacts/{id}/files            the files of the current (or ?version=) version
  GET    /api/artifacts/{id}/source           ?path=&version=: one file's text as stored (the kind's source by
                                              default; no bridge script, no rendering): the panel's Code view and Copy
  POST   /api/artifacts/{id}/assets           upload an image / video / PDF / font to the artifact's asset store
  GET    /api/artifacts/folders               the caller's folders {name, count}   (routes/files/artifact_collab.py)
  GET    /api/artifacts/{id}/members?find=    {members, candidates, found} (owner only; display names, never
                                               e-mails): candidates = the accounts he already knows (shared with
                                               before, who shared with him, project members, who commented), found =
                                               the accounts named EXACTLY by find (name or username, case aside)
  GET    /api/artifact-grants                 the caller's always-allowed capabilities; DELETE .../{id}/{capability}
  PUT    /api/artifacts/{id}/members/{user}   {role}; DELETE revokes
  PUT    /api/artifacts/{id}/link             {shared_version?, embed?, embed_origins?}
  PUT    /api/artifacts/{id}/folder           {folder}
  POST   /api/artifacts/{id}/copy             {title?, key?}: Save a copy
  POST   /api/artifact-todo                   {language?}: the owner's "What is left" list (owner only, §5 tracker;
                                              routes/files/artifact_todo.py) -> {artifact, changed, created, items}
  GET    /api/artifacts/{id}/live             Server-Sent Events: "hello" {version}, then "version" {version, author}
                                              at every new version and "gone" when it is deleted or no longer shared
                                              (routes/files/artifact_live.py; 404 with interface.artifact_live_push off)
  GET    /api/artifacts/{id}/versions/{n}/page?against=m   the version's page as served and whether a viewer showing
                                              version m may change it in place (live_pages.py)
  GET    /api/artifacts/{id}/versions/{n}/visual-diff?against=m   the two pages with the changed blocks marked
                                              (visual_diff.py)
  A member gets GET {id} / files / source / diff / export (role viewer+), PUT / restore / assets (editor), 403 below
  his role, 404 for anything of the owner's; DELETE /api/artifacts/shared/{id} also leaves a membership. The live
  routes follow the same rule (viewer+).
  Comments, the database and the runtime: §4.

## 4. Runtime capabilities (what a page can do beyond static HTML)

Declared per artifact (capabilities JSON); the interface injects a small bridge `window.carlegid` into the sandboxed
page and answers its postMessage calls through the engine — never direct network:
  storage    per-viewer key-value (kept per user and artifact on the server, so it survives devices)
  db         a shared document database of the artifact: collections of JSON documents; get / set / update / delete /
             list / query (simple field filters); every viewer with access reads and writes it; the assistant reads and
             writes it through the artifact_data tool (§6); size and row limits
  viewer     who is viewing: {user_id, display name, is_owner} (never an email)
  ask        the page may ask CarlEgid a question (one model call, no tools, the owner's model routing, rate-limited,
             off unless declared AND allowed by the owner at first use)
  files      the viewer may add a file (kept in the artifact's asset store) or the page may hand the viewer a file to
             save (download)
  comments   threads on the artifact (and optionally on an element anchor): create / reply / resolve; a comment can be
             addressed to the assistant, which then gets a notification to answer it; when the person who writes
             it may edit the artifact (its owner or an editor) and it is addressed to CarlEgid (the box under the
             comment, or "@CarlEgid" in the text), CarlEgid answers in the thread and, when the comment asks for a
             change, makes it as a new version (targeted find-and-replace edits, the same as Fix), the reply naming
             that version ("Changed in version N", Show) or why it could not be made (§8, comment answers)
  connectors the page reads live data through CarlEgid's connectors it names ({"connectors": ["todoist"]}):
             carlegid.connectors.call(name, operation, args). READS only (a write is refused whatever the connector's
             writes say), each connector off until the owner allows it for this artifact (artifact_permissions
             "connector:<name>"; viewers other than the owner only with "connector:<name>:shared", off by default),
             the connector on in CarlEgid, arguments checked, rate-limited, the answer marked untrusted and cut at
             200 000 characters (runtime/connectors.py). "Connect a connector" on the artifacts page attaches one.
  chat_files the page reads a file uploaded to the chat that made the artifact (carlegid.files.list / read), read-only,
             at most 10 MB, the artifact's owner only unless declared {"chat_files": {"viewers": true}}; a file of
             another chat is never found
  speech     text to speech with CarlEgid's own voices (runtime/speech.py, routes engine/api/routes/files/
             artifact_speech.py): carlegid.speech.voices() (Piper voices on disk, every Kokoro voice in the local
             Hugging Face cache, the owner's saved voices for the owner only), speak({text, voice, speed, pitch,
             exaggeration, cfg, language, format, engine}) -> a queued job (one synthesis at a time in the engine; the page
             polls job(id): place in the queue, sentences done) whose audio goes to the asset store with its duration
             and waveform peaks; preview(voice, engine) (its own sentence, kept in memory, a data: address); record() (the
             interface records from its microphone in a dialog: the frame keeps its sandbox), clone({name, sample,
             consent: true, engine}) and deleteVoice(name) (OWNER ONLY; consent required; the sample checked: audio type and
             signature, 5-60 s, not silent; saved as the save_voice tool saves one, data/voices/<user>/<name>.wav +
             .json with consent_declared_at; a deleted voice goes to .trash/<time>/; Chatterbox's audio watermark is
             always on). A saved voice speaks with "qwen3tts" (Qwen3-TTS 0.6B Base, the default for a new voice),
             "chatterbox" (the voices saved before), "whisperspeech" or "whisperspeech_medium" (WhisperSpeech small /
             medium, experimental, best for English), each in its own environment and offered only when it and its
             models are on this computer: voices() gives clone_engines [{id, available, reason, best_for, default,
             experimental}] and each saved voice its engines / speaks_with; when another engine fails Chatterbox
             reads and the job's result carries a notice),
             share(allowed) (the owner: viewers of the shared link may generate, "speech:shared", off by
             default, never with his saved voices), download(asset, wav|mp3) (saved by the interface). Limits: 50 000
             characters for the owner of CarlEgid, server.network_tts_max_chars for anybody else; per viewer and
             artifact 12 a minute / 200 an hour; at most 8 jobs waiting (2 per viewer). Offline, nothing installed
  kernel     a CodiCEBook's Python cells run on this machine (2026-12-15, phase 2 of docs/plans/PLAN_NOTEBOOK.md; the
             notebook kind declares it): carlegid.kernel.state() / open({code, language}) / run(cellId, code) /
             interrupt() / close(holder) / ack(runs) / graph(cells) / save(file, name) / complete(code, pos) / network(open) /
             folder(choose) / runs(run?) / redo(run) / switch(on, language) / on(listener). OFF unless
             interface.notebook_kernel; then only the OWNER, and only for a notebook whose own "Run cells" switch he
             turned on (2026-12-15, runtime/kernel_switch.py, notebook_switch.js): a switch in the header of every
             CodiCEBook, OFF by default for every notebook, new or old. It is the per-notebook permission record
             (artifact_permissions "kernel": "allowed" = on; "denied" or none = off; no migration, the previous version
             reads it the same way). Switching it on IS his consent for that notebook (his click in the header: the
             interface checks the browser's user activation, and only a call with no click behind it gets his dialog
             first); switching it off is never asked. Off, nothing runs and nothing is loaded: no kernel process
             (Python, Julia, R), no Pyodide worker, no widget comms; Run, Run all and the run keys are disabled with a
             hint pointing at the switch, the page asks the engine only kernel.state (which then imports nothing of
             the kernel host), and every path that runs a cell refuses with the reason: the routes, a widget's
             message, the browser kernel's start and its records, MCP's notebook_run. Switched off while a kernel or
             the browser worker runs: it is shut down at once (the memory freed; the page says the variables are
             lost), its run recorder and its "write the unseen results" hook detached first, so nothing new is
             recorded or written in. On, everything is as before: the kernel starts only on the first Run. The
             global settings stay the master switches: with interface.notebook_kernel off and no browser kernel, or
             the notebook's language off (interface.notebook_julia_r), the switch is drawn disabled with the reason,
             which names the setting. Anybody else gets {can_run: false, reason} and the page shows no control. Nothing
             runs on open, ever: only the owner's click or key runs a cell. Routes engine/api/routes/files/
             artifact_kernel.py under /api/artifacts/{id}/runtime: GET kernel, PUT permissions/kernel (the switch), POST
             kernel/open | exec | interrupt | close | ack | graph | complete, PUT permissions/kernel-network and
             kernel/folder, GET kernel/events (a long poll, at most 20 s; after=-1 or a page too far behind gets a
             resync with every run kept), kernel/output?file= (the whole text of a cut output) and kernel/runs?run=
             (the run records), POST kernel/redo (what "redo this" would run; it runs nothing). The kernel (engine/tools/code/notebook_kernel.py): ipykernel through jupyter_client,
             both in the AGENT's environment (agent.python_executable; the engine never imports them): the engine starts
             engine/sandbox/helpers/notebook_kernel.py there, which starts the kernel as its child over ipc sockets
             and relays the protocol as JSON lines. Helper and kernel run under python_session's sandbox plan
             (plan_for, purpose "script"): network off, no secret environment variables, HOME hidden, the
             environment read-only, the memory limit (interface.notebook_kernel_memory_mb, a cgroup on this
             machine), the notebook's own working folder data/codicebook/<artifact id>/ the only writable one and
             the cells' working directory (a saved CSV or model goes there; backed up). A cell the destructive-action
             guard flags runs only after the owner confirms it in the interface's dialog (the page cannot send the
             confirmation). Limits: a cell over interface.notebook_kernel_cell_minutes is interrupted (closed 15 s
             later if it does not stop); a kernel idle interface.notebook_kernel_idle_minutes closes by itself (only
             runs count, not an open page); the budget interface.notebook_kernel_budget (1 on this 8 GB machine): a
             further notebook is refused with the name of the one holding it, and the owner may close that one from
             the refused page; at most 240 runs a minute and 6 starts a minute per notebook. A page closed while a
             cell runs (decided 2026-12-15): nothing stops; the kernel and its queue go on, each run's outputs are
             kept in the engine until a page of the notebook writes them in and saves (ack), and a kernel holding
             results nobody has seen waits 24 h for the owner instead of its idle timeout; stopping the engine ends
             every kernel. Since 2026-12-15 (NB-12) such results are not only kept: once no page has followed the
             kernel for 45 s, the engine writes them into notebook.ipynb itself (runtime/kernel_results.py, the same
             bytes the page would write for those cells) as a new version by the author "kernel" ("a run on this
             machine"), labelled "Results of a run on this machine, <time>"; the cell's metadata.codicebook gets
             written_by "engine", finished_at and the run's id, and the page says "Ran on this machine [n] at <time>,
             written in by CarlEgid while no page was open". The run's id in the cell is what makes it once only: a
             page finding its run already there only acknowledges it, and the engine skips a run a page wrote. A run
             whose cell changed or disappeared is dropped (logged), never written over other code; the previous
             version stays restorable. A kernel shut down with no page following writes its unseen results first. Completion (NB-9):
             complete(code, pos) sends Jupyter's complete_request through the same helper, only for the owner, only
             while this notebook's kernel is alive and idle (never starts one; a busy kernel answers nothing at once),
             at most 8 pending and 3 s, 600 a minute; matches capped at 200. Network (NB-10): closed; the owner opens
             it for ONE notebook (artifact_permissions "kernel:network", asked in the interface's dialog, a page cannot
             open it alone), plan_for then gives the kernel network with the reason "approved by the owner for this
             CodiCEBook" (engine/tools/code/notebook_sandbox.py), and a kernel started before keeps none; closing it
             shuts down a kernel that has it. Read-only folder (NB-11): the owner types a path in the interface's
             dialog (the page never sends one); kernel_access.py refuses a relative or missing path, a hidden or
             secret-looking one (files.py's rule), the home itself, / and system folders (grants.too_broad),
             CarlEgid's data folder and anything inside or holding it; it is kept in data/codicebook/<id>.kernel.json
             (beside the writable folder, never inside it), checked again at every start, and bound read-only at the
             same path (plan_for's readable); inside it hidden and secret-looking entries are masked (a file by
             /dev/null, a folder by an empty read-only tmpfs), and a folder of more than 200 000 entries is refused.
             Without bubblewrap the folder is refused, never opened unmasked. Output: streams capped at 200 000 characters per run at the source (the rest, whole, in
             the folder's codicebook_outputs/, saved from the page by "Save the whole output", the cut said), an
             output over interface.notebook_output_mb (1 MB) moves its parts of 64 KB or more (except text/plain) to
             the artifact's assets (metadata.codicebook.assets: the page draws them from their address; the .ipynb and
             .html exports carry them inside again), a part the asset store refuses (HTML, SVG, a full store) to a file
             of codicebook_outputs/ the page names, smaller ones stay base64 in the file; an output too large to send (48 MB) stays a file in the folder and the page says so.
  (run)      no capability to declare (2026-12-16): a code AppliCE's own Run (§5 code). carlegid.run.state() {on,
             python, seconds, memory_mb}, start(language, code, run) (python | javascript), stop(), on(listener) for
             the events {run, type: status | stdout | stderr | result | image | done | error | stopped | missing |
             limit}. Answered by the interface alone (artifact_page_run.js, never the engine): only for a code
             AppliCE (RuntimeInfo.kind), only right after a click in the page (navigator.userActivation), with Run's
             switch and limits (interface.artifact_run*), in the Run panel's opaque runner beside the page.
Every capability call is checked server side against the declaration and the viewer's access. The owner's global
choice (Settings > AppliCE, /api/artifact-policy, runtime/policy.py, <data_dir>/artifact_policy.json): pages that
ask CarlEgid and pages that read connectors are each "Ask me for each AppliCE" (the default, as before) or "Never"
(refused everywhere by the engine and at once by the bridge; the per-artifact decisions are kept). A viewer who is
not the owner is warned once per artifact before his first write to its shared db ("what you write here is visible
to the owner and to the others"; refusing writes nothing). The bridge also takes a
"selection" notice from the page (text the viewer asked about, at most 2000 characters): carlegid.selection(text,
anchor) from a page's own editor, or the small "Ask CarlEgid" button the bridge shows over a selection in the text
kinds (page, document, code, slides, react). That button opens a small menu of quick actions: Improve, Explain,
Shorten, Translate, Ask... (the "selection" notice carries `action`); the message box gets a short instruction and
the quote, and the message carries `artifact_action` (the turn note asks for an `edits` publish for improve /
shorten, an answer in the chat for explain / translate).
Without a capability (2026-12-16): carlegid.export(format) gives the page the engine's export of the version it
shows (docx, pdf, xlsx, pptx..., what the kind exports), through the interface's bridge and the viewer's own export
route (GET /api/artifacts/{id}/export: the same role check, formats and limits as the viewer's Download menu, the AI
mark on a picture or a video), and the INTERFACE saves the file (the frame's sandbox may start no download); the page
gets {name, size, type}. carlegid.exportFormats() lists the formats, and is refused where the viewer may not export
(a share link's reader) or the page was opened alone, so a page offers these items only when it is answered.
Pages written for a chat assistant work unchanged: `window.claude.complete(prompt)` is carlegid.ask (when ask is
declared) and `window.fs.readFile(name, {encoding})` is carlegid.files.read (when chat_files is declared).

## 5. Kinds / templates

The in-page editors of the quiz, timeline, tracker, code, form and dashboard (2026-12-16) and of the mermaid kind
(2026-12-22) share kinds/edit_kit.py and assets/edit_core.js: an Edit button, an editing bar (Undo, Redo, the status,
the unsaved dot, Save, Done), Save and Ctrl+S, an autosave 20 s after the last change (a kind's hold() keeps it
waiting: a diagram that does not draw), the draft kept per viewer (the storage capability) and offered back on
the next visit, the newer-version notice, the publish through the bridge; without the bridge Save downloads the source
file and says so. The page carries only a hidden marker and a few lines (assets/edit_boot.js): the editor's code and
its data are two files of the version (_vendor/carlegid-<kind>-edit.<hash>.js, _build/<kind>-data.<hash>.js) fetched only for
the owner or an editor (carlegid.capabilities), so a reader's page loads nothing more; the exports carry neither.
The form's editor files also carry the Responses tab of a form that collects responses (assets/form_responses.js), so
a respondent's page never loads it.

  document   Markdown with headings, tables, code, math; rendered as a styled, printable page with an editor in the
             page ("Edit": rich text over contenteditable, toolbar for styles, lists, checklist, quote, code, link,
             table, image from the artifact's files, undo / redo, word count; Save writes Markdown back, assets/
             md_convert.js); headings 1-6; Google Docs' keys (Ctrl+Alt+0..6 text / headings, Ctrl+Shift+7 / 8 / 9
             numbered / bulleted / checklist, Alt+Shift+5 strikethrough, Ctrl+K link, named in the tooltips); Markdown
             typed at a line's start ("# ", "- ", "1. ", "> ", "[ ] ", "[x] ", "```") becomes its block; a list or a
             heading made from a line keeps the caret where it was; the Checklist button turns the line into an item;
             find and replace (Ctrl+F / Ctrl+H: a count of the matches, match case,
             whole word, replace one or all, Replace all undone in one step); a table menu (rows above / below,
             columns left / right, delete, a column's alignment; the Table button in a table, the small button over
             it or a right click); Insert: a horizontal line, a page break (\pagebreak, a new page when printed),
             a table of contents ([TOC], the headings, kept up to date while editing), a footnote ([^1] and its
             "[^1]: note" line, listed at the end); highlight (==text==); pictures from this computer (a button, a
             paste or a drop: the asset store when `files` is declared, which new documents do, else a data: picture
             in the document, at most 1600 px / 2 MB) and a picture's description (a click on it); pasted HTML keeps
             its headings, lists, bold / italic / underline / strike, links, code, quotes and tables, and nothing
             else (no script, style or attribute; a picture from elsewhere comes in as a link and is never fetched;
             Ctrl+Shift+V pastes plain text); a Download menu in the page (.md, .html, print / save as PDF, and Word .docx /
             PDF .pdf made by the engine from the saved version through carlegid.export, offered only when the
             bridge lists them: not in an exported page nor a page opened alone; unsaved changes are saved
             first; what a download says shows in a small note at the bottom, in view mode too). Text
             colour, highlight colour (nine presets, Automatic / No colour, a custom colour) and a paragraph's or
             heading's alignment (left / centre / right / justify, Ctrl+Shift+L / E / R / J or Alt+Shift+L / E /
             R / J, both in the buttons' tooltips) are a closed HTML
             subset in the Markdown (kinds/doc_markup.py = assets/doc_markup.js, compared in node):
             <span style="color: #..; background-color: #.."> and <div align="center|right|justify"> around the
             blocks, lowercase #rrggbb only; any other tag, attribute or CSS property is stripped or stays text.
             Dark theme: a preset shows its own dark variant, any other colour is mixed toward white (text) or
             black (highlight) in 5% steps until it reads at 4.5:1, carried as --tc-dark / --hl-dark on the span.
             The sanitizer (doc_markup.js), Save's converter (md_convert.js) and the colour menus and alignment
             tools (doc_format.js / .css) are _vendor/carlegid-document-format.<sha>.js, loaded at the first Edit; Save and
             the .md download wait for it ("Saving…" / "Preparing the file…") and refuse rather than write without
             it: a reader's page carries none of them (182.4 kB, 182.5 kB before colours).
             Export .md (the subset kept) / .html / .pdf, .docx / .odt / .rtf through LibreOffice (real run colour,
             shading and paragraph alignment; a .docx read back keeps them)
  slides     a deck from a Markdown or JSON outline (kinds/slides_model.py), seven layouts (title, title and content,
             two columns, image and text, section, quote, big number), five themes of CarlEgid's own (warm, dark,
             minimal, bold, academic) and an accent colour, per slide alignment and text size, speaker notes. The page
             is an editor: a thumbnail strip (drag or Alt+arrows to reorder, add with a layout, duplicate, delete),
             click-to-edit regions with a small toolbar (bold, italic, lists, alignment, text size), images (the
             artifact's files, or one from this computer: the asset store when `files` is declared, else a data:
             picture inside the deck, at most 1600 px / 4 MB), undo / redo; Save writes slides.md back (slides.json
             for a JSON deck; assets/slides_model.js mirrors the Python writer, tested in node). Text taller than its
             slide gets smaller type, as "shrink text on overflow" does (assets/slides_fit.js: --sl-fit 0.5-1 on the
             section, measured on a copy at a fixed width, carried by the thumbnails, the presentation, print and the
             pdf / png / html exports; the .pptx writes the smaller size, slides_pptx_build._fitted: each paragraph
             broken into lines word by word at its letters' own widths, kinds/font_metrics.py, a table of Liberation
             Sans / Noto Serif advance widths that stand in a little wide for Calibri / Georgia, written by
             scripts/dev/font_metrics.py; lines of 1.22 em, the list indent, the largest size to 0.1 pt that fits;
             checked by reopening the file with python-pptx and laying it out again with Pillow, test_slides_pptx_
             fit.py; its text boxes shrink on overflow, normAutofit, when edited in an office program). Presenting:
             arrows, space, PageUp/Down, Home/End, 1-9 (two digits in a deck of 10+), F full screen, N notes,
             P presenter view, Esc, swipe; the presenter view (current, next, notes, timer with pause / reset,
             clock) opens in a second
             window, a blob: page that only exchanges postMessage with the deck (each side accepts the other window
             only: a sandboxed page cannot reach into a window it opens), else split in the page. Exports .pptx
             (python-pptx when installed: layouts on the title placeholder + text boxes, theme colours and fonts,
             bullet levels, pictures, notes), .pdf (print), .odp (LibreOffice), .png (a .zip, one 1600 x 900 picture
             per slide through a headless Chrome / Chromium, no network), .html (the deck with the presentation, its
             pictures inside), .md, .json. slides.md comment lines (never shown): <!-- layout: quote; align: center;
             size: 1 -->, <!-- theme: dark; accent: #2a78d6 -->, <!-- column --> between two columns.
             A slide's own background (<!-- background: #1f3a5f -->, "background" in slides.json: its text turns
             light or dark by WCAG luminance) and a text box's own colour and size (<!-- style: title color=#b91c1c
             size=2, body size=-1 -->, "styles": {region: {color, size}}; #hex only, size -2..3 = 80%..152%), set
             from the toolbar's "Colours and size" popover (colour presets, sizes, the background, "Theme
             background"); drawn in the page, the pdf / png / html exports and the .pptx (the slide's fill, the
             runs' colour and size; .odp through it). The slide sorter (under the strip): every slide in a grid,
             dragged with a mouse (a finger from its grip), arrows to choose, Alt+arrows to move, Enter or a second
             click opens it. Presenting, L (or the bar's button) turns on a laser pointer: a red dot follows the
             mouse or the finger, and a click on the slide points instead of going on.
             Motion, as Google Slides (kinds/slides_motion.py): a slide's transition (<!-- transition: fade -->:
             none, fade, slide, zoom) and its builds (<!-- build: title appear, body fly each -->: the text boxes
             that come in one click at a time, in that order, appear / fade / fly in from the bottom, "each" a
             paragraph or list item at a time; build=fade on a chart's or a shape's line: it comes in after the text
             boxes; "transition" / "build" in slides.json). Set from the toolbar's "Transitions and animations"
             popover (owner or editor only, in the editor's lazily loaded file: a slide's transition, "Apply to all
             slides", the effect of the text box, chart or shape last clicked, one paragraph at a time, the order with
             a text box moved up or down, Preview; each change one undo step; the strip marks a slide that moves).
             Presenting, a key, a click or a swipe brings the next step, back takes the last one away, a slide reached
             going back shows whole; the transition runs the new slide over the old one (0.5 s); prefers-reduced-
             motion keeps the steps and drops every movement. The deck, print, pdf and png show every slide whole.
             The .pptx carries them as PowerPoint's own: <p:transition> (fade, push, zoom) and entrance animations in
             <p:timing> (presets appear 1, fade 10, fly in 2 from the bottom; a paragraph each with build="p"; a
             chart as one graphic), checked by reopening the XML and by LibreOffice's own reading of it. The reader's
             page pays 1.7 kB compressed for playing it (the popover is 3 kB in the editor's file).
             Charts and free shapes on a slide (kinds/slides_objects.py reads them, slides_draw.py draws them):
             a chart is a fenced block, ```chart column x=10 y=26 w=80 h=64 title="Sales"``` (column, bar, line,
             pie, donut; x / y / w / h in % of the slide) holding its data as CSV (first row: the series' names,
             first column: the categories; a Markdown table is read too), at most 30 rows and 6 series; a column or
             bar chart may be stacked (stacked=normal: the series one on the other, positives up from 0, negatives
             down; stacked=percent: each category to 100%, the ticks in %, a tooltip with the share) and a column,
             bar or line chart has its own axis titles (x_title under the horizontal axis, y_title turned beside the
             vertical one; one line, at most 80 characters); a shape is a comment line,
             <!-- shape: rounded x=10 y=60 w=20 h=10 fill=accent stroke=none rot=15 text="Go" --> (rect,
             rounded, ellipse, line, arrow; a line runs from (x, y) to (x+w, y+h); rot turns a box shape clockwise
             about its middle, 0-359.9 degrees, never a line; paints accent, ink, muted, surface, none, a colour
             name or #hex; %25 %22 %3E %0A inside quotes); "objects": [{"chart" | "shape", x, y, w, h, title,
             stacked, x_title, y_title, data | fill, stroke, rot, text}] in slides.json; at most 40 per slide. Drawn as inline
             SVG in the theme's colours (the accent, then --sl-c2..6, each 3:1 or more on its background, the dark
             set on a dark theme or a dark slide colour), a chart readable by a screen reader (role img, its data in
             aria-label, a tooltip per mark), the same in the page, the presentation and the pdf / png / html
             exports; the .pptx has native PowerPoint charts (clustered, stacked or 100% stacked column / bar, line
             with markers, pie, doughnut: editable data, theme colours, the axis titles as the chart's own), auto
             shapes with their text and their rotation, and connectors with an arrow head (.odp through it). The editor's tools load after the page for the owner or an editor only
             (edit_kit.py without its core: _vendor/carlegid-slides-edit.<sha>.js = slides_objects.js, the same markup as
             slides_draw.py tested in node, slides_chart_grid.js, slides_objects_edit.js): the toolbar's Insert
             button (a chart or a shape), select by click or Tab, drag to move, eight handles to resize (two ends
             for a line; a turned shape resizes along its own sides, its far side kept), a round handle above a box
             shape turns it (Shift: steps of 15 degrees), ] and [ turn it by 15 degrees, } and { by 1, arrows nudge
             1 px (Shift 10 px), Alt+arrows resize, Delete removes, Enter opens the panel at the right (a chart's
             type, title, stacking for a column or bar chart, axis titles, and data grid: add / delete rows and
             series, a block pasted from a spreadsheet; a shape's kind, fill and outline presets, text, rotation;
             Duplicate, Bring to front, Send to back),
             each change one step of the undo. A reader's page keeps the engine's drawing and loads none of it.
  dashboard  ("Data") data files (CSV / JSON) + chart specs rendered by CarlEgid's own chart component (bar, stacked
             bar, line, area, scatter with a trend line, pie, table, KPI tiles; "agg" groups rows by x: sum avg count
             min max last); every chart drawn again in the page at its real width (labels keep their size on a wide
             window), whole numbers without ".0"; filters (a date range, a category) applied to every chart with
             that column; data from the artifact's db (a collection, live) or from a CONNECTOR QUERY: "sources"
             [{id, connector, operation, args, path}] (the `connectors` capability, reads only, the owner allows each
             connector per artifact; the kind declares connectors + db itself, kinds.declared / Kind.needs), the
             last answer kept in the db (collection _dashboard_cache, written by the owner) so the page opens with
             it and then refreshes; each chart's Source (file, collection or connector query) on demand, "Updated at
             hh:mm", Refresh and an auto-refresh choice (off by default, remembered in the browser when it can);
             under the charts every data file as a table to sort and filter. "colors" (on a chart, or on the
             dashboard for every chart without its own; also "colours" / "palette") gives the series' colours: used
             only when they pass the chart checks (readable charts, below) on BOTH the light and the dark card, else
             the theme's checked --s1..--s8 draw the chart and a small note under it says the colours were replaced
             (the reasons in its tooltip). A bar / line / area chart of more than 8 value columns keeps 7 and sums
             the rest into "Other"; a scatter's 8th colour is "Other" for the series past the 7th
             Edited in the page (assets/dashboard_edit.js, below): the data files as grids (write a cell, Enter or the
             arrows to the row below, add / rename / delete rows and columns, paste cells copied from a spreadsheet: tab
             separated, they fill the grid from the cell), the charts and KPIs (type, title, data file, x, the value
             columns, how rows are combined, stacked, trend line, unit, full width: added, moved, duplicated, deleted),
             the filters; the charts are drawn again as you type and a renamed column is renamed in the charts and
             filters. While editing, every chart has a row of type buttons under its title (bar, line, area, pie,
             table; the editor only, keyboard reachable): a click changes the type in place, one undo step. Saved as dashboard.json plus only the data files that changed, each in its own format (CSV or a
             JSON list). "sources" and the charts on a connector or a collection keep their data: only their layout is
             edited, and the panel says so. The blank (blanks.py, untouched) opens on its first cell.
             Cross-filtering: a click (or Enter / Space on the focused mark) on a bar, a slice or a point filters
             the other charts and the data tables by its category (the chart it came from keeps its rows and shows
             the chosen mark); a chip "Filtered by column: value" says it, and its button, a second click or Clear
             filters takes it away. Axis titles per chart: "x_title" / "y_title" in dashboard.json (bar, line, area,
             scatter), in the engine's SVG, the page and the editor's chart card. Every card has a Download menu
             (the "⋯" button; arrows, Escape): the chart as PNG (its title and legend inside, the page's colours)
             and the data behind it as CSV (RFC 4180 quoting, CRLF, a UTF-8 BOM, a formula-like cell prefixed with
             '); a KPI or a table offers the CSV only. The code that makes them (assets/dashboard_card_save.js and
             image_export.js) loads on the first use from _vendor/carlegid-dashboard-save.<sha>.js (edit_kit.on_demand); the
             html export carries it inside.
  spreadsheet  sheet.json ({sheets: [{name, cells: {"A1": {v | f, fmt, dec, b, i, u, align, c, bg, wrap, bd, note}},
             colWidths, freeze, freezeCols, merges, hiddenRows, hiddenCols, rowHeights, cf, validation, charts,
             filter}], active}; kinds/sheet_model.py + sheet_extras.py) or a .csv, edited in the page: a grid of
             CarlEgid's own that draws only the cells in sight (rows and columns; frozen rows / columns any number,
             held by position: sticky), sheet tabs, selection, keyboard, formula bar (a formula written by pointing:
             after "=", an operator, "(" or "," a click on a cell puts its reference, a drag its range, a second
             click replaces it), copy / paste of ranges as TSV,
             undo / redo (a cell edit keeps only its cells), insert / delete / hide rows and columns, column widths,
             number formats (dates and times in the browser's locale through Intl), bold / italic / underline, text
             and fill colour, borders, wrap (the row grows), merged cells, notes (a corner mark, read by hovering),
             conditional formats (greater / less / between / equal / text contains / top-bottom N / colour scale / data
             bar; the Conditional formatting panel: six fill-and-text presets of 7:1 and more, three colour scales and
             four bar colours or one's own, drawn live while written and dropped when the panel closes, each rule
             listed with a sample, edited in place or deleted; the ink of a filled cell chosen by contrast, 4.5:1 at
             least in both themes), validation (a dropdown list from items or a range, strict or not; a check box), a
             filter view per column, find & replace, sort, autofill, charts from a range (column / bar / line / pie /
             area / scatter, "type": "barh" for horizontal bars, CarlEgid's own SVG drawn again when their cells
             change, floating at a cell; Insert chart takes the selection, or the table around one cell; a panel picks
             the type among thumbnails (arrow keys), the series by their headers, a title written from them until one
             types it, stacking, with a live preview; legends wrap, a pie's legend gives each slice's share, axis
             labels thin out when they would overlap; a chart is focusable (Tab): arrows move it by a cell,
             Shift+arrows resize it, Enter edits, Delete removes, and the mouse drags and resizes it), sum / average /
             count of the selection, named ranges (book "names" {Name: "Sheet1!$A$1:$B$5"}: a new name typed in the
             name box names the selection, a known one goes to it, a panel lists / adds / deletes them; formulas read
             them, inserted and deleted rows / columns move them, the .xlsx keeps them as defined names), freeze panes
             (the toolbar's Freeze menu as Google Sheets' View > Freeze: no / 1 / 2 rows or up to the selected row,
             no / 1 / 2 columns or up to the selected column, menu items with arrow keys; two bars at the grid's corner
             dragged down / right to freeze, back to the corner to unfreeze; the cell menu freezes up to the cell), a
             pivot table (rows by one column, optionally across a second, Sum / Count / Average of a third, with
             totals) written as values to a new sheet; on a phone (under 600 px) the toolbar keeps undo / redo, bold,
             italic, filter, find and Save in one row and the other tools in its "More" menu. The conditional
             formatting panel and the chart panel (assets/sheet_cf.js, sheet_chart_panel.js, sheet_tools.css, their
             labels) load on their first use from _vendor/carlegid-spreadsheet-tools.<sha>.js (edit_kit.on_demand,
             named by main.sheet's data-tools; pointing at their buttons starts the download), so a sheet that is only
             read does not get them; the html export carries them inside (measured 2026-12-22: the shared script
             419 203 bytes, gzip 110 641, was 408 466 / 108 089 before charts, formats and freeze grew; the tools
             43 582, gzip 13 533, on first use only; the page's own HTML ~20 KB as before). Printed from the browser
             the sheet drops its toolbar, keeps the fills and bars, and keeps a chart whole on its page. Its own
             formula engine
             (assets/formula*.js, a parser without eval: + - * / ^ & comparisons,
             array constants {1,2;3,4}, operators element by element over ranges, A1 / $A$1 / A1:B5 / Sheet2!A1,
             ~200 function names: math and statistics, the *IFS family, text, logic and information, lookup
             (VLOOKUP HLOOKUP XLOOKUP XMATCH INDEX MATCH OFFSET INDIRECT...), dynamic arrays that spill into the
             cells right and below (UNIQUE SORT SORTBY FILTER SEQUENCE TRANSPOSE TAKE DROP VSTACK HSTACK..., #SPILL!
             when blocked), dates, finance (PMT FV PV NPV IRR RATE NPER IPMT PPMT...); the Italian names too
             (SOMMA, SE, CERCA.VERT, CONTA.SE... from assets/formula_names.json, ";" between arguments); a
             dependency graph that recomputes only what reads an edited cell (formula_graph.js); #REF! #DIV/0!
             #VALUE! #NAME? #N/A #NUM! #CIRC! #SPILL! #CALC!); a formula keeps its last computed value (v, an array
             its size sp and values sa) for the exports; export .xlsx (openpyxl: formulas in Excel's English names
             with the _xlfn prefixes, a spilled array as an array formula, styles, merges, notes as comments, frozen
             panes, hidden rows / columns, conditional formats, validation, charts (kinds/sheet_xlsx_charts.py: real
             Excel charts in the page's colours, horizontal bars, stacked, the chosen series only, legend below,
             axes shown), the filter, a print layout (fitted to the paper's width, landscape when wide, one page when
             a little more than one, a page break before a chart that a break would cut, frozen rows / columns
             repeated on every page); read back the same way), .ods (LibreOffice from that .xlsx; the frozen panes
             that LibreOffice without a window drops are written back into settings.xml, kinds/sheet_ods.py) / .pdf
             (LibreOffice from that .xlsx), .csv (the active sheet), .json, .html. A sheet never
             opened in its page (made through the API or by the model) has no computed values yet: its .xlsx carries
             the formulas only (Excel and the page compute them on opening; a reader that does not compute shows
             them empty), while .ods / .pdf get them from LibreOffice (checked on staging, 2026-12-01)
  whiteboard ("Lavagna") board.json: an endless canvas drawn on in the page (pan / zoom, two-finger pinch, pen,
             rectangle, ellipse, line, arrow, sticky notes, text, pictures, eraser, select / move / resize, several at
             once (Shift+click, a drag on empty space), arrows nudge the selection (Shift: 10 px, a run of presses is
             one undo step), the Style panel's stroke and fill swatches (translucent fills that read on the light and
             the dark canvas), stroke widths, copy / cut / paste / duplicate (Ctrl+C / X / V / D and buttons; the
             system clipboard carries {"type": "carlegid/whiteboard", "items"} to another whiteboard, the page keeps
             its own copy where the frame has no clipboard), an arrow or a line drawn from / to a shape stays attached
             ("from" / "to") and follows it, undo / redo, zoom to fit (Shift+1) and to 100% (Shift+0, the zoom
             level), a shortcuts panel (? key)). Pictures are picked (the Picture button, I), pasted or dropped: kept
             in the asset store (files.add, the kind declares `files`), else carried in board.json as a data: PNG /
             JPEG / GIF / WebP (at most 1600 px and 1.5 MB); nothing else is drawn (image_refs.py). A drag redraws
             only what moves (1,000 items: about 0.1 ms per pointer move for one item, 0.9 ms for all, was 22-28 ms).
             A sticky note's text wraps to the note's width when drawn (board_text.note_lines = board_draw.js
             noteLines; the words are stored as typed) and the note grows to it after editing; board.txt gives a long
             note smaller letters, then more height. A rectangle or an ellipse has its own label, as in Excalidraw
             (2026-12-22: "text" and "size" on the shape): a double-click inside the shape (even with no fill) or
             Enter on the selected shape opens an editor centred on it; the label is drawn centred, wrapped to the
             room inside (an ellipse: its inscribed rectangle; board_text.label_lines = board_draw.js labelLines), in
             the ink (the theme's in the page), moves and is wrapped again with its shape, makes a shorter shape
             taller (its arrows follow), is one undo step, and is drawn by the svg / png / pdf exports; board.txt's
             "box:" / "circle:" lines give the shape its label (smaller letters down to 15, then a taller shape), the
             turn note's view reads it and a rename changes it (a board made before keeps its text items inside).
             Arrange, as in Excalidraw (assets/board_arrange.js; the toolbar's Arrange panel, keyboard reachable, and
             keys): align left / centre / right / top / middle / bottom (Ctrl+Shift+arrows) and distribute
             horizontally / vertically (equal gaps, the outer two stay) a selection, a group moving as one; group
             (Ctrl+G: "group" on each item, a group of one dropped; a click on one item selects its group and a drag
             moves it whole; a copy or a duplicate is a group of its own) and ungroup (Ctrl+Shift+G); bring forward /
             send backward one step (Ctrl+] / Ctrl+[) and to the front / the back (Ctrl+Shift+] / [). Each is one undo
             step and the arrows attached to what moved follow it; the .svg export keeps a group's items in one
             <g data-group> (a drawing program keeps them together). Writing on the board is assets/board_write.js.
             Export .svg (made from board.json, pictures carried inside), .png (CarlEgid's rasterizer), .pdf (the
             drawing printed at its size), .json, .html (pictures carried inside)
The office kinds (document, spreadsheet, whiteboard, slides) share assets/office.js: Save (and Ctrl+S) publishes a
new version through window.carlegid.publish (a downloaded file outside CarlEgid), a dot shows unsaved changes, a
selection (text, a range of cells, shapes) offers "Ask CarlEgid" (the "selection" notice: {text <= 2000 chars, a
range as "Sheet!A1:B2\n" + its TSV, anchor {selector, offset}}), and the interface's {carlegid: 1, event:
"version", version} message reloads a page without unsaved changes or asks "Reload / Keep my changes". Their labels
come translated in the page (kinds/page_text.py: the #carlegid-texts island from the interface catalogs; every kind's
ride in its shared kind code, kinds/kind_code.py, which writes the same island before its scripts run).
LibreOffice is used only through CarlEgid's sandboxed path (kinds/office.py -> engine/formats/common/programs.py:
no network, macros disabled, a throw-away profile, time and output limits) and never installed by CarlEgid.

Simple sources (CarlEgid's local model, e.g. a 9B model through Ollama, gets them right; the artifact_publish tool
names one per kind): the kinds accept what a small model writes and convert it themselves, repairing rather than
refusing (kinds/lenient.py: a whole file in ``` fences, // and /* */ comments, trailing commas, smart quotes):
  spreadsheet  sheet.csv (or CSV written as the content, a Markdown table, sheets/<Name>.csv for several sheets):
               , ; tab or | separators, decimal commas (1.234,56), € and %, dates (2026-03-01, 01/03/2026), a
               header row (bold, frozen), cells starting with = are formulas (=IF(A1>3,"x","y") stays whole in a
               comma file); JSON shapes too (a bare sheet, a list of rows or of records). Folded into sheet.json
               (the simple file is removed from the version; given again later, it replaces the book)
  document     Markdown (a fenced document is unwrapped)
  slides       Markdown, a slide per "# " title or "---" (only "## " titles also split); slides.json repaired
  dashboard    a CSV plus lines "chart: line x=month y=revenue,cost title=..." (types also in Italian: barre,
               linee, aree, impilate, torta, tabella, punti, kpi; options agg, source, trend, unit, wide), "source:
               tasks connector=todoist operation=list_tasks filter=today" and "filter: date column=due" in
               dashboard.txt, as the content, or at the top of the CSV; nothing but a CSV gets a bar chart; columns
               matched ignoring case; a missing data file is the only CSV
  voice        script.txt / the content: the text to read, first line "voice: sara" (a bare voice name or id)
  whiteboard   board.txt / the content: "title: ...", "note: ...", "note pink: ...", "box: ...", "circle: ...",
               "text: ...", "arrow: A -> B" (by text or #n; a name never listed gets a note), "line: A -- B",
               "- item" (a note), "## Section" (a new row); laid out on a grid by kinds/board_text.py
  tracker      tracker.md / the content: "# Title", a paragraph (the summary), "## Part", "### Phase", "#### Section",
               "*a note*", one item per line "1. text" / "- text" / "- [ ] text" / "- [x] text", a mark (⬜ ⚠️ ❓ 🚫 ✅)
               or "[word]" for the status, "ID — text" for an id (only a code: UNS-1, I213 A2, PI12 / PI13); a line
               under an item continues it. Kept as tracker.md (the source later `edits` change); a valid tracker.json
               wins over it. The bare string items and the short keys n / s / t / sec of a JSON list are read too
When a source cannot be used the kind answers at most 3 short problems naming the file and line
("sheet.json line 4 column 12: Expecting ',' delimiter").

Empty artifacts: POST /api/artifacts with a kind and no files makes the kind's blank (kinds.blank(name, title): an
empty document, deck, sheet, board, canvas, dashboard, component, diagram, image, snippet or page).
Office files: POST /api/artifacts/import (multipart file, kind?, title?, conversation_id?) makes a new artifact
(importing.py): .xlsx .xlsm .ods .xls .numbers .csv .tsv -> spreadsheet (or dashboard with kind=dashboard);
.docx .odt .rtf .doc .pages .wpd .md .txt -> document (pictures kept as images/imageN.*); .pptx .odp .ppt .key ->
slides (titles, bullets, tables, notes). Formats Python cannot read go through LibreOffice first.
  voice      ("Voce", a text-to-speech studio) voice.json ({text, voice, settings, history}) or script.txt (the
             text, with optional first lines "voice: sara", "speed: 1.1", "language: it", "format: mp3"; Italian
             keys too); the page: a large editor with a character counter, a voice panel (search, language / engine
             / gender filters, a preview button each), speed / pitch (Piper, Kokoro) or expressiveness / guidance
             (saved voices) with Reset, Generate with progress, a player with the waveform (play, seek, download wav
             / mp3), the history (play, download, reuse settings, delete), "My voices" (clone from a recording or a
             file with the consent box; delete). An artifact of the kind always declares `speech`
             (Kind.capabilities, merged on create and publish); exports .txt, .json, .html, and .wav / .mp3: the
             newest generation's audio (the history's first entry), which the service hands from the asset store to
             the export (rendering.export_assets), converted with ffmpeg when it was made in the other format.
             The page names no person: the engines' voices (Kokoro "if_..." codes, Piper speakers) are shown as
             "Italian · female 1" (language, gender, a number within them in engine then id order;
             assets/voice_labels.js), a voice no longer installed by what its id tells ("Italian · Female"); the ids
             stay in voice.json and the settings only. A voice the owner saved keeps the name he gave it. The
             preview sentences (runtime/speech_voices.PREVIEWS) say no name either. Each generation keeps its
             paragraphs' [start, end] seconds (the engine measures them while it joins the pieces); when only the
             paragraph the cursor is in changed since the newest generation, "Regenerate this paragraph"
             (assets/voice_paragraph.js) sends that paragraph alone with the newest audio's id, spans and index
             (with that audio's voice and settings), and runtime/speech.py says it through the same queue and
             splices it into a copy of that audio (speech_audio.splice: the 16-bit audio cut as bytes, so the rest
             stays exactly as it was), a new history entry with the whole text. The pause buttons and the
             pronunciation list's editor (assets/voice_words.js, voice_words.css and their labels) are only for who
             can generate: _vendor/carlegid-voice-words.<sha>.js (edit_kit.on_demand), loaded by voice.js once the bridge
             says can_speak; a listener's page does not carry them (195.8 kB against 219.0 kB with them inline)
  design     a free canvas of shapes, text and pictures, edited by the user in the page (office.js: Save, Ctrl+S, the
             newer-version notice), saved as a new version. Several elements are selected with Shift+click or a drag
             on empty space; aligned (left, centre, right, top, middle, bottom: to the selection, or to the canvas
             for one element), distributed, grouped (Ctrl+G; "group" in design.json: a group is selected, moved and
             aligned as one) and ungrouped (Ctrl+Shift+G), duplicated (Ctrl+D), every step undoable. The Inspect
             panel (beside the canvas, below it on a phone, the toolbar's Inspect button) shows and edits the
             position, size, colours (hex, the token a value comes from), stroke, corner radius, font, size, weight
             and opacity ("opacity" 0-1), the canvas's size and background when nothing is selected, and the CSS of
             the selection with Copy CSS. Zoom (Ctrl+wheel or a trackpad pinch, two fingers, + - 0, Shift+0 for 100%)
             and pan (the wheel, Space+drag, the middle button) change only the view (the SVG's viewBox,
             design_view.js); a print shows the whole canvas. Pictures from a file (Picture), pasted or dropped: the
             asset store (files.add; the kind declares `files`), else a data: picture in design.json
             (image_refs.py). Design tokens in design.json ("tokens": colors, fonts, spacing,
             radii, sizes) that shapes name ("fill": "{colors.primary}", "radius": "{radii.md}"), kept as references
             on save; a design with "role": "system" is a design system (a token sheet edited in place) that other
             designs and decks import with "system": "<artifact id>": the core reads it at publish for the artifact's
             owner (design_systems.py: his own, or one shared with him that he opened with its current link, never
             another account's private one) and keeps a snapshot _system/tokens.json in the version (exports and
             restores look the same); a deck takes the system's accent and fonts. Export .json .svg .html .png .pdf
             .zip (design.json, design.svg, index.html, tokens.json); the svg, png, pdf, html and zip carry the
             pictures inside
  react      one component file (App.jsx / App.tsx, default export) mounted with the vendored React 18; it may import
             react, react-dom, lucide-react, recharts, lodash (and lodash/<fn>), papaparse, xlsx, d3 (and d3-*),
             mathjs, three (and its OrbitControls: three/addons/controls/OrbitControls.js or
             three/examples/jsm/controls/OrbitControls), chart.js (and chart.js/auto), framer-motion (and
             motion/react, the same code), clsx, tailwind-merge, class-variance-authority, date-fns,
             react-day-picker (and react-day-picker/style.css), sonner, embla-carousel-react, cmdk, react-hook-form,
             vaul, input-otp, react-resizable-panels, all vendored, a version shipping only those it imports (of
             lucide-react only the icons imported by name: kinds/react_icons.py cuts them verbatim from the vendored
             bundle into _build/lucide.<sha>.js, a few KB instead of 579; any other use ships the whole bundle); a
             misspelt named import is refused with the near names, zod and @hookform/resolvers with what to write
             instead (FormField's rules). The libraries of 2026-12-16 were downloaded once from the npm registry
             (sha512-checked, licenses MIT, Apache-2.0 and 0BSD, kinds/vendor/VENDOR.md); those without a browser
             build are bundled by scripts/dev/vendor_react_libs/build.py with the vendored Babel (nothing of the
             packages runs) and minified by esbuild, a build tool kept outside the repository and never shipped
             (three.js 1 136 725 -> 817 852 bytes, 224 -> 199 KB compressed; date-fns 326 -> 209 KB; the eight
             bundles 1.89 -> 1.31 MB, 351 -> 307 KB compressed). Measured (2026-12-16, headless Chrome, offline,
             median of 7 cold loads, first frame of the component): React alone 27 ms, recharts 81 ms, three.js
             59 ms (a WebGL cube with OrbitControls), Chart.js 48 ms; minifying changed no first frame beyond the
             noise of a busy machine (21 loads each, alternated: three.js 62 / 63 ms, the calendar 92 / 89 ms), it
             shortens the download. Compiled once at publish with the vendored Babel in Node.js (sandboxed, no
             network; a syntax error refuses the publish with its line), else by Babel in the page when Node.js is
             missing. Tailwind-style class names get their CSS written at publish (no Tailwind download). The
             libraries and the compiled file are served as immutable (a second open loads them from the browser's
             cache), the page itself with an ETag. Errors shown in the page; export .jsx, .html (standalone,
             libraries inlined)
             UI components (react_ui.py, kinds/ui/): `import { Button } from "@/components/ui/button"` and
             `import { cn } from "@/lib/utils"` work as models write them for other assistants. The import paths,
             export names and props mirror shadcn/ui (accordion, alert, alert-dialog, avatar, badge, button,
             calendar, card, carousel, chart, checkbox, collapsible, command, dialog, drawer, dropdown-menu, form,
             input, input-otp, label, popover, progress, radio-group, resizable, scroll-area, select, separator,
             sheet, skeleton, slider, sonner, switch, table, tabs, textarea, toggle, tooltip); the code is
             CarlEgid's own, written from scratch in plain JavaScript (React.createElement: nothing compiled, nothing
             downloaded, no shadcn/ui or Radix source), under the project's licence. Nine build on a vendored library, as shadcn/ui's do: the calendar on
             react-day-picker (month and weekday names, day labels and the first day of the week from the browser's
             Intl in the page's language), the toaster (Toaster, toast) on sonner, the carousel on
             embla-carousel-react, the command menu (and CommandDialog) on cmdk, the chart (ChartContainer with its
             config colours as var(--color-<key>), light and dark, ChartTooltipContent, ChartLegendContent) on
             recharts, the form (Form, FormField, FormItem, FormLabel, FormControl with the control's id,
             aria-invalid and aria-describedby, FormDescription, FormMessage: a rule without a message says Required
             or Invalid in the page's language) on react-hook-form, the drawer on vaul (a Radix dialog: focus in and
             back, Escape, drag to close; the other components' popups opened in it are placed inside it, keep the
             focus, and Escape closes them first), the one-time code field (InputOTP, its slots and separator) on
             input-otp, the resizable panels (a number is a percentage as in shadcn/ui's examples, the handle a
             separator named in the page's language, moved with the arrows) on react-resizable-panels; a page
             importing one ships that library too. `cn` from "@/lib/utils" is clsx + tailwind-merge as in shadcn/ui
             (cn("px-2", "px-4") gives "px-4"): a page importing it ships both (about 33 KB, 10 KB compressed). A
             version ships only the components its component imports (and the ones they build on) as one
             _build/ui.<sha>.js and their CSS in the page; a page that imports none is unchanged byte for byte. An
             unknown component is refused with the near names, a missing export too (CardBody: CardContent).
             Accessible by construction: the WAI-ARIA roles and states, one Tab stop per group with the arrows
             inside (tabs, radio group, menu, select, accordion), Escape closes the top-most popup, a dialog keeps
             focus inside, makes the rest of the page inert and gives focus back to what opened it, a visible focus
             ring, light and dark from the page's theme (pinned light on a light-only Tailwind page). The visible
             labels (the dialog's Close, the carousel's Previous / Next slide, the calendar's Previous / Next
             month, the toaster's Notifications, the command dialog's Search) are translated through the page's
             #carlegid-texts island. Tests drive them with the keyboard in Chrome (test_react_ui_page.py; the
             library-based ones and one page per library, offline with every outside request blocked,
             test_react_libs_page.py)
  mermaid    diagram.mmd drawn by the vendored Mermaid (securityLevel strict), light / dark, an SVG button in the page;
             export .mmd, .html, .svg (through a headless Chrome / Chromium when installed, else the reason).
             The owner or an editor edits the source as in Mermaid Live (2026-12-22, assets/mermaid_edit.js on the
             edit kit): "Edit source" (top-left; the zoom and download buttons keep the top-right) opens diagram.mmd
             in CodeMirror (the code kind's bundle, a file of the version fetched only then: line numbers, Mermaid's
             keywords / arrows / labels / comments coloured, its own undo / redo, search) beside the drawing (below it
             on a phone), drawn again 250 ms after the typing stops with the readable first view kept (assets/
             mermaid.js CarlEgidMermaid.draw; a later drawing replaces one still on its way). Code Mermaid cannot read
             keeps the last good drawing, dimmed, and says why in plain words ("Line 5 stops before it is complete",
             "a bracket opened here is not closed", "“x” is not expected here", the first line naming no diagram),
             its line marked in red, Mermaid's own message under a disclosure; Done and the autosave wait for a
             diagram that draws, Save publishes what is written. A reader's page carries only the boot.
  svg        image.svg shown after sanitising (the engine's SVG sanitiser plus a strict inline pass: SVG
             elements only, no foreignObject, no handler, no external address) in a viewer that never touches the
             drawing: fitted at first (a drawing with its own width and height never blown up), zoom with the
             buttons, + and -, Ctrl+wheel or a pinch at the pointer, 0 fits, 1 or the level button shows 100%,
             a double-click switches between the two; pan with a drag (mouse, pen, one finger), the wheel or the
             arrow keys (Shift: further); the background behind the drawing's own area a transparent
             checkerboard (default), white or dark; its size in px (width / height in px, pt, pc, mm, cm or in,
             else the viewBox, else the browser's own). Printing shows the drawing alone. Export the sanitised
             .svg, .html, .png (headless browser, else CarlEgid's built-in rasterizer), .mp4 (its animation, see
             "Animation" below; the drawing alone, without the viewer)
  code       one source file snippet.<ext> of any language, line numbers (never copied) and highlighting; export the
             file as written (source) and .html
             In the page a click on a line number marks it and links to it (#L10; Shift for a range, #L10-L14). Edited
             in the page (assets/code_edit.js) with the CodeMirror 6 bundle the CodiCEBook already ships (a file of the
             version, fetched only by the editor): line numbers, its own undo / redo, search (Ctrl+F), line wrapping,
             highlighting (the bundle's grammars for Python, shell, Julia and R, a small tokenizer for the others), a
             language picker and the file name; the language names the file and the old file is removed at the save.
             Run and Preview (2026-12-16, every viewer, in the viewer's own browser, nothing before a press; their code,
             assets/code_run.js with its labels, is _vendor/carlegid-code-run.<sha>.js, loaded at the first press, inline in the
             html export). Preview (HTML with its CSS / JS, SVG, Markdown, CSS on a small sample): a srcdoc iframe,
             sandbox="allow-scripts" for HTML and SVG and sandbox="" (no script) for Markdown and CSS, never
             allow-same-origin; its own CSP (default-src 'none' plus inline script / style, pictures from data: /
             blob:) on top of the page's, which it inherits (connect-src 'none', frame-src 'none'): it reaches neither
             the page nor the network, and a navigation away is refused. Beside the code on a wide screen, below it on
             a phone; in the editor it follows the typing (300 ms after the last key). Run (Python and JavaScript):
             the page asks the bridge (carlegid.run, §4), the interface runs the code in the Run panel's opaque runner
             (§7 "Run", interface/js/components/artifact_page_run.js: only for a code AppliCE, only right after a
             click in the page, by the browser's user activation, with the Run panel's limits and switch) and sends
             the output back, written under the code as text and pictures (Stop ends the worker). Without the bridge
             (an export, the page alone) or without the local Pyodide the button says so and runs nothing; other
             programming languages get a note ("Only Python and JavaScript run in the page") and no button.
  tracker    ("Lista", kinds/tracker.py + tracker_text.py; 2026-12-01) a long numbered list as a page to scan and
             filter: a to-do list, a release board, a reading list, hundreds of lines. tracker.json {title, summary,
             source, items [{number, status, id, text, part, phase, section}], notes [{at: a heading, "" = the top,
             text}], legend [{key, label, color}]} or tracker.md (Markdown, below). The page is drawn by the kind and
             escaped (works without its script): title and one-line summary, a big total, one stacked bar per part
             split by status, status chips with their counts that filter (several at once), a search over the text,
             the id and the number (the number exactly) with highlights, a sticky index of parts and phases with live
             counts on a wide window (folded under a "Contents" button under 900 px), the list with hanging numbers,
             status tags and `code` inline; light / dark from the shared tokens; works at 400 px. Statuses: open (to
             do) · verify (to verify) · waiting (waiting for you) · hold (on hold) · done, or any short word with its
             own label and colour (ink, green, blue, grey, orange, amber, pink, violet, red, teal or #hex, checked);
             the default labels come translated in the page (page_text.py island), the given ones as written. The
             script (assets/tracker.js) never makes markup from text: highlights are DOM nodes. Exports .html, .json
             (the cleaned data), .md (Markdown that reads back to the same items), .csv (one row per item).
             The owner's "What is left in CarlEgid" (todo_page.py): TODO_LIST.md read as scripts/dev/todo_renumber.py
             numbers it (the `## N.` parts only, phases ###, sections ####, italic notes, items ⬜ ⚠️ ❓ 🚫; a ✅ line
             is left out) and published as ONE tracker artifact per account (its id in <data_dir>/artifact_todo.json,
             backed up), a new version (label "TODO_LIST.md") only when the list changed, made again if deleted; the
             items stay as written, only the title and the summary follow the interface language. Artifacts page,
             + > What is left in CarlEgid (owner only) -> POST /api/artifact-todo, then the page opens.
             scripts/dev/todo_artifact.py builds the same data and page offline (--out DIR) and --check compares the
             items with todo_renumber.py's.
             Edited in the page (assets/tracker_edit.js): tick an item, give it a status, an id and a text, add one
             (Enter), delete it (Backspace when empty, or its button), move it (the arrows, Alt+Up / Alt+Down); rename,
             move or add a section. Item numbers are kept (a new item takes the next free one). Saved in the form it
             came in: tracker.md (read back the same by tracker_text.parse, which is unchanged) or tracker.json with its
             legend; a text that Markdown would misread is saved as tracker.json.
  quiz       ("Quiz", kinds/quiz.py + quiz_text.py; 2026-12-13) questions to answer and flashcards to flip, one at a
             time. quiz.md is the simple source: '# Title', a paragraph under it as the summary, then one step per
             '## ' heading. A question lists its choices as '- [ ] wrong' and '- [x] right' (more than one [x] means
             "choose all that apply") and may explain the answer in '> ...' lines. A heading with plain text under it
             is a flashcard (the heading is the front, the text the back), and a line '- front :: back' is a card too.
             quiz.json {title, summary, items [{type: "question", text, choices, answer: [indices], explain} | {type:
             "card", front, back}]} is read forgivingly ("questions" / "cards" lists, "q", "options", an answer given
             as the choice's text, a letter or an index, choices marked {"correct": true}); at most 9 choices, so the
             keys 1-9 always reach them. The page is drawn by the kind and escaped; without its script every step is
             listed with the answer folded under "Show the answer". With the script (assets/quiz.js) it shows one
             step at a time on a card, with a progress bar and "Question 3 of 10". Keys: 1-9 choose, Enter checks and
             goes on, Space flips a card, then 1 (not yet) or 2 (I knew it) grades it, the arrows move back and
             forth, Home / End jump. A checked question marks the right and the wrong choices and shows the
             explanation. At the end: the score as "7 of 10" and a ring, the missed steps as a list to jump to,
             "Review your mistakes" (only those again) and "Start again". The progress is kept per viewer in the
             artifact's own storage (the kind declares the "storage" capability, §4), so it survives a reload and
             another device; a progress saved for other questions (the steps' hash differs) is not applied. Outside
             CarlEgid (an exported .html) it is kept in memory only. The labels come translated (page_text.py).
             Light and dark, reduced motion respected, readable at 400 px. Exports .html, .json, .md.
             Two more step types (2026-12-16): a short answer ('= accepted answer' lines under the question, several
             allowed; the player compares without case, accents, punctuation or extra spaces) and true or false (a
             question with the choices True and False). Edited in the page (assets/quiz_edit.js): questions with one or
             several right answers, true or false, short answers and flashcards added, written, reordered, duplicated
             and deleted, with the explanation and a live preview; saved as quiz.md (quiz.json when a text would be
             misread as Markdown).
             Matching, ordering, shuffle and time limits (2026-12-16, AP-3): a matching is '- left -> right' lines
             (or →) under the question, at least two; the player drags the answers onto the items or chooses them in
             each item's list (an answer goes to one item only). An ordering is '1. first' lines in the right order;
             the player gets them shuffled (never in the right order) and drags them (on touch by the grip), uses
             their ↑ ↓ buttons or Alt + Up / Down. Both score all-or-nothing and show the explanation. Header lines
             under the summary: 'shuffle: questions | answers | both' (a new seeded order at every attempt, kept with
             the progress; window.carlegidQuizSeed fixes it in tests; two choices keep their order), 'time: 10m'
             (the whole quiz) and 'time: 20s each' (every question); a question's own 'time: 45s' line wins. A timed
             quiz opens on a Start gate (the time cannot be paused); the countdown sits by the progress with a fuse,
             a polite live region says the time left at the start, 5 m, 1 m, 30 s and 10 s; the deadlines are kept
             with the progress, so a reload does not stop them. At zero the question is locked and counted as
             unanswered ("Time is up"); the whole quiz's goes to the results. quiz.json: {type: "match", text,
             pairs: [[left, right]]}, {type: "order", text, order: [...]}, "shuffle", "time" and "each" in seconds,
             an item's "time". assets/quiz_text.js writes quiz.md exactly as quiz_text.py (compared by a test). The
             reader page carries assets/quiz_parts.js/.css and quiz_timer.js/.css, and their labels, only when the
             quiz has a matching or an ordering, or a time limit: a quiz without them stays as light as before.
  infographic ("Infographic", kinds/infographic.py + infographic_text.py; 2026-12-13) a single-page visual built
             from numbers and short texts. infographic.md is the simple source: '# Title', a subtitle line, then
             one line per piece, grouped into a block while the same type follows: 'stat: 72% | label | note' (a
             big number), 'bar: Italy | 42' (a bar chart; 'unit: %' before it sets its unit), 'share: Mobile | 61'
             (a 100% bar with a legend of the percentages), 'pie: Mobile | 61' / 'donut: Mobile | 61' (a pie or a
             ring chart beside the legend; the donut shows its largest part's share in the middle), 'point: 2020 |
             42' ('line:' too; a line chart, values may be below zero, round axis ticks, a wide drawing and a narrow
             one for phones), 'icons: 7 | 10 | label | drop' (a pictogram: 7 of 10 icons lit, '7/10' and '7 of 10'
             too, a fraction lights part of an icon; icons person, drop, leaf, house, car, heart, star, circle;
             kinds/infographic_charts.py draws these four as inline SVG with role="img" and an aria-label that
             says the values), 'step: Plan | text' (a numbered timeline, in a row when
             it has five steps or fewer), 'fact: ...' (a list of facts), 'quote: words | who', '## Heading' (the title
             of the next block; plain lines under it are text), 'source: ...' (the footer), 'accent: green' (blue,
             green, orange, violet, pink, teal, red, amber or #hex; a #hex that fails the chart checks in either
             theme is replaced by blue with a small note). infographic.json {title, subtitle,
             accent, source, blocks [{type, title, unit, items | text, by}]} is read forgivingly. The page has no
             script: a header on the accent colour, the blocks as cards that rise in one after the other (none with
             reduced motion or in print), bars scaled to the largest value; light and dark from the shared tokens.
             Exports .html, .png (the whole page, below), png-square (1080 x 1080, the blocks in two columns) and
             png-story (1080 x 1920) for social posts (page_media.page_png_framed: the page zoomed down until it
             fits and centred on its background), .pdf, .mp4 (its entrance as a video), .json, .md. The page is not
             edited in place: the owner changes it from the chat (an editor would need the page's first script).
             A share block keeps 7 parts and "Other" (never a repeated colour). The header's white text sits on
             the accent darkened by 30-55% black (>= 4.5:1 on every theme accent in both modes, measured).
             The four kinds below (2026-12-14) share assets/applice_kit.js (labels translated in the page, the
             viewer's language for numbers and dates, reduced motion, one save at a time, announcements for screen
             readers); each has a lenient one-line-per-element source the local model writes reliably, read by a
             *_text.py module that is tested with sloppy input (bullets, extra spaces, missing parts, Italian words).
             Readable first view (2026-12-22): the concept map, project map, whiteboard, design and mermaid kinds
             open through one rule, assets/readable_view.js: the whole drawing when its main text (the size most
             characters are set in) is then >= 13 CSS px on screen, else the text at a readable size (at most the
             natural one, unless only the width needs more), the whole width when it fits that way, else the part
             around the start (the root idea, the first file, Mermaid's first node, the top-left corner); "Zoom to
             fit" still shows every part, however small (tests/unit/.../test_readable_first_view_page.py).
  conceptmap ("Mappa concettuale", kinds/conceptmap.py + conceptmap_text.py + conceptmap_layout.py) an idea tree.
             conceptmap.md: '# Topic', then '- branch' lines nested by indentation ('*', numbers, no bullet, '##'
             headings forgiven; 'layout: radial | tree' optional). The layout is computed in Python and, the same to
             the decimal, in assets/conceptmap_layout.js: radial (leaf-weighted angles, rings pushed out until no two
             boxes overlap) for a wide shallow tree, else left to right (subtree extents); colours by branch. The page
             is an SVG drawn by the kind (it reads without the script) plus an outline list; with the script: fold
             and unfold (a "+3" badge on a folded node), zoom and pan with wheel, drag, pinch and keys (+ - 0,
             arrows), fit to screen, radial / tree switch; nodes are a roving-tabindex ARIA tree (arrows, Home / End,
             Enter or Space folds). Exports .html, .svg and .png (colours written out, no CSS variables), .md, .json.
             An idea may end with '{colour: red}' (blue orange teal yellow pink green purple red, or 1-8: the theme's
             series): it and its sub-ideas take that colour. Every viewer finds ideas (the search box or Ctrl+F: the
             matches are marked, their folded branches open, Enter / Shift+Enter go from one to the next and bring
             it to the middle) and downloads the whole map, every branch open, as SVG or PNG from the page
             (assets/conceptmap_tools.js, image_export.js), or as text: a Markdown outline ('# Topic', '- idea' lines
             two spaces deeper per level, no colours or layout: it reads back as the same tree, and a notes app or a
             mind-mapping program opens it as one) or plain text (one idea a line, a tab deeper per level). The owner and an editor (the bridge's capabilities role)
             edit it in the page (assets/conceptmap_edit.js with office.js: _vendor/carlegid-conceptmap-edit.<sha>.js,
             named by <script type="text/plain" id="cm-edit-code" data-code>, in an export its text, loaded and run
             only for them, so a reader's page fetches none of it): Tab adds a sub-idea, Enter an idea beside, F2 or a double click renames in place, Delete removes,
             Alt+arrows move an idea among its siblings or a level up / down, a drag drops it into another idea (its
             middle) or before / after it (its top / bottom edge), a colour row paints it; undo / redo (Ctrl+Z,
             Ctrl+Y or Ctrl+Shift+Z, 100 steps); a click on the selected idea folds it. Save (Ctrl+S, the button,
             and by itself 20 s after the last change) publishes conceptmap.md through the bridge, written as
             conceptmap_text.to_markdown writes it (the page's tree and parse() of what it saved are the same,
             tested in Chrome); limits as the parser's (400 ideas, 7 levels).
  timeline   ("Cronologia", kinds/timeline.py + timeline_text.py + timeline_dates.py) events and periods.
             timeline.md: '# Title', a subtitle line, then 'date | title | text' or 'from–to | title | text' lines,
             '## Category' headings and '#tag' words. Dates as people write them (timeline_dates.when): years, BCE in
             many languages (44 BC, 44 a.C., -44), months and days (1969-07-20, 20/07/1969, 20 luglio 1969),
             'c. 1500', centuries (XV secolo), decades, ranges (1914–1918, 1914-18). The page is a vertical list drawn
             by the kind (a phone, no script); on a wide window assets/timeline.js draws an axis (timeline_axis.js):
             long empty stretches folded with a break mark, ticks from a month up, cards above in at most three rows
             that never overlap, periods as bars below; scroll and drag, zoom (buttons, Ctrl + wheel, pinch, + / -),
             arrows from event to event with a detail panel; chips filter by category and tag. Exports .html, .md,
             .json, .csv.
             Edited in the page (assets/timeline_edit.js): events added, written, duplicated and deleted in a panel
             beside the timeline, which is drawn again as you type; the date or period is checked as it is typed by
             assets/timeline_dates.js (the same reading as timeline_dates.py, compared by a test); a click on an event
             of the view opens it in the panel. Saved as timeline.md.
             Pictures, links, Story and image exports (2026-12-16, AP-3): under an event line, '![alt text](picture)'
             gives it a picture (an asset of the artifact, /a/<id>/_assets/<name>, or a small data: PNG / JPEG / GIF /
             WebP) and '<https://...>' a link; both show in the event's detail (the link as its host name, in a new
             tab). The editor adds the picture from a file (files.add to the asset store, a data: picture when there
             is none) and asks for its alt text, required before saving. "Story" (assets/timeline.js) steps through
             the events one at a time, the event large with its picture and text, the axis following: buttons, the
             arrows, PageUp / PageDown, Home / End, a swipe on touch, Escape returns; on a phone it is a full-screen
             dialog that keeps the focus inside. Exports .png (light) and -dark.png (the whole axis: page_media.page_png
             widens the window until nothing scrolls sideways) and .pdf (Chrome's print, A4 landscape, an event never
             split between pages); the pictures are taken into the exported files.
  form       ("Modulo / calcolatrice", kinds/form.py + form_text.py + form_formula.py) fields and live results, or a
             form that collects responses (below).
             form.md: '# Title', 'field: name | label | number|text|select(a, b)|slider(min, max, step)|date|check |
             default | hint' and 'out: label | formula | number|integer|euro|percent|date|text' lines ('field:' /
             'out:' may be left out, 'Label = formula' is a result, Italian words read, a select option may be
             'Label=value'). A result is named by its label (Monthly payment: monthly_payment) and may use other
             results. Formulas: + - * / ^, 5%, comparisons, and / or / not, min max sum avg round floor ceil pow sqrt
             abs ln log exp mod today, if(test, a, b); before publishing form_formula.check reads them with the same
             grammar as the page and validate reports unknown names (with the nearest one), syntax errors and loops;
             repair() writes '×' '÷' ';' and labels as the grammar wants. In the page assets/form_eval.js reads each
             formula into a tree once (no eval, no Function, names read only from the fields and results) and
             assets/form.js computes on every change, writing currency, percent (the value with %) and dates (days
             since 1970, what a date field gives) in the viewer's language; numbers typed as 3,5 or 3.5. Values are
             kept per viewer in the storage capability (key "form": {sig, values}; other fields, other sig, not
             applied). Two columns with the results in view; on a phone the first result stays in a bar at the
             bottom. Exports .html, .md, .json.
             Edited in the page (assets/form_edit.js): fields (number, text, choice list, slider, date, checkbox) and
             results added, written, reordered, duplicated and deleted beside the live form, which computes as you
             type; each formula is checked as it is typed by assets/form_eval.js (a formula it cannot read, a name that
             is neither a field nor a result, a result that depends on itself: Done waits until it is right), a name is
             inserted from a list, a renamed field is renamed in every formula. Saved as form.md.
             A form that collects responses (AP-2; kinds/form_collect.py, form_answers.py, runtime/form_responses.py,
             assets form_collect.js/.css, form_responses.js/.css, form_edit_collect.js): a form with fields and no
             'out:' line, or with 'mode: collect' ('mode: calculator' keeps a form without results a calculator; a
             calculator page is byte-identical to before and loads none of these files). More field types: long (text
             area), email, radio(a, b) (single choice), multi(a, b) (multiple choice), rating (rating(10) for 1-10,
             stars up to 5), file(pdf, png, 5) (accepted extensions, MB, at most 10); text/long/email(min, max) are
             lengths; a '*' after the type makes it required ('email*', 'radio*(a, b)'); a last '| pattern: ...' part
             is a regular expression the whole answer must match (checked in the page only: the engine never runs an
             author's regex). Settings lines: 'message: <thanks>', 'limit: <max responses>' (at most 5000), 'another:
             no' (no "Submit another response"). The page: one column, the label above its control, a bar that fills
             as answers come, a dropdown that never preselects, ratings as radio groups (arrows move), the error
             written under its field (aria-invalid, aria-describedby) when it is left and on Submit, which puts the
             focus on the first wrong answer and says how many; nothing is kept before Submit (no draft per viewer);
             then a confirmation with the author's message and "Submit another response". Submit goes through
             window.carlegid.form.submit (multipart POST /api/artifacts/{id}/runtime/form/responses): the engine reads
             form.md again and checks every answer (types, required, choices, lengths, 500 / 5000 characters for short
             / long text, numbers and their bounds, dates, files by extension, size and magic bytes: pdf, images,
             audio, video, what the asset store takes), refuses past the limit (409), more than 5 responses a minute
             from one viewer (429) and uploads over 25 MB (413), then stores the files in the asset store and the
             response in the AppliCE db, collection "form_responses", one document per response {answers,
             submitted_at, account, name, by}. Only the owner and the editors read or delete them (GET / DELETE
             .../runtime/form/responses, the delete also removes its files); the generic db routes refuse the
             collection to anyone else, so a reader never receives another person's answers. The owner and editors get
             two tabs over the page (loaded with the editor's files): Form and Responses (the count, a summary per
             question: bars per choice with their share, a rating's average and spread, a number's average and range,
             the latest texts; a table newest first with file links and Delete asked twice in place; Download CSV).
             The Download menu offers the .csv to them only (service.export, "<title>-responses.csv"): UTF-8 with a
             BOM, every cell quoted as needed, a cell starting with = + - @ given a leading '. The in-page editor adds
             the new types, Required, length, scale, accepted files, size and pattern per field, and the mode,
             message, limit and "another" settings; its live view checks answers but sends nothing. A collecting form
             makes no Telegram widget.
  board      ("Bacheca", kinds/kanban.py + kanban_text.py; entry kanban.md, assets kanban*.js / kanban.css: the
             whiteboard keeps board.*) a kanban. kanban.md: '# Title', '## Column' headings, '- card #tag @date'
             lines; no columns gives To do / In progress / Done ('- [x]' cards to Done); 'columns: A, B, C' names
             empty ones. The page is drawn by the kind (a readable board without the script); assets/kanban.js
             redraws it from the state, kanban_drag.js drags a card with the mouse (from anywhere) or a finger / pen
             (from its grip), with a landing line and sideways scrolling; keys on a card: arrows move between cards,
             Space picks it up (arrows move it, Space drops, Escape puts it back, every step announced), Enter edits,
             Delete removes (Undo in a note); '+ Add a card' adds with the same '#tag @date' syntax. The state is
             shared by every viewer in the artifact's db (the "db" capability): collection "board", document "state",
             {columns: [{id, title, cards: [{id, text, tags, due}]}], sig, gone}; source cards have ids "s" + a hash
             of their text, page cards "u" + random; a write names the version it read (a refused one reads the board
             again), and the page reads it again every 5 s while in view. When a new version of the source is
             published (sig differs) the page merges by card id: source cards no longer there go, new ones come, the
             rest stay where the viewers put them, cards deleted on the page ("gone") do not come back; a state
             with no sig (written by artifact_data) is shown as it is, so CarlEgid can write its live plan there
             later. Exports .html, .md, .json, .csv.
             Card details (assets/kanban_card.js): a click on a card (or O on it) opens a dialog with its text,
             labels, due date, a description in Markdown (shown rendered, safe: text nodes only, http(s)/mailto
             links), a checklist with its progress ("1 of 2 items done", "✓ 1/2" on the card), comments with their
             time, Archive and Delete; every change is written to the db state at once. A filter bar over the board
             (text in the card, description and labels; a label; late, due within 3 days or no date; "/" focuses
             it) hides the cards that do not match. Archived cards leave the board ("Archived (n)" lists them to
             restore; Undo in the note). A column's ⋯ menu sets a WIP limit: the count reads open/limit and turns
             red with a sign when passed. In the state a card may carry desc, checklist [{text, done}], comments
             [{text, at}] and archived, a column wip; kanban.md keeps the description ('  > text') and checklist
             ('  - [ ] item') as indented lines under the card, archived cards and comments stay in the state;
             .json has everything, .csv adds description, checklist, comments and archived columns.
             The three kinds below (2026-12-14, wave 2) are completed by CODE before publishing, never by the model:
             artifact_publish runs engine/tools/artifacts/kind_steps.py after the faithful-news step (news_check.py)
             and before the files are stored (a kind stays pure: it never reads a folder or speaks). A step that
             refuses stops the publish and tells the model why ("... Nothing was published.").
  projectmap ("Mappa del progetto", kinds/projectmap.py + projectmap_text.py, assets projectmap*.js / .css) the
             modules of a code folder on this computer, their imports and entry points. projectmap.md: '# Title',
             'folder: <path>' (~/code/app; 'cartella:' and a bare path line too), optional 'exclude: tests, docs'.
             The step (project_scan.py + project_imports.py) reads the files itself: Python imports with ast (a
             line-by-line fallback for a broken file), then JavaScript / TypeScript imports by patterns (comments
             stripped; relative paths, index files, .js -> .ts, the @/ and ~/ aliases), the packages and the
             standard library apart; entry points from scripts (__main__, shebang), pyproject / setup console scripts,
             package.json main / module / bin / exports, index.html scripts. It skips .git, node_modules, virtual
             environments (pyvenv.cfg too), build outputs and hidden folders, follows the file tools' rules (only the
             owner's chats with computer access, never a remote workspace, a hidden or secret-looking root, a deny /
             ask path rule; secret-looking files and files under a deny / ask rule left out), caps at 1500 files, 25 s
             and 400 KB a file, and writes projectmap.json with what was left out and why. Each file read keeps its
             first lines (at most 12 lines of 160 characters, 200,000 characters in the whole map) with the secret
             scanner's high-confidence secrets (keys, tokens, passwords) replaced by '[REDACTED secret]'; never for an
             env file or a file with NUL bytes. The page draws columns by
             imports (assets/projectmap_layout.js: back edges of a cycle dashed, long columns split), folders folded
             on a large project, zoom and pan (wheel, drag, pinch, keys), search, a details panel (path, size, lines,
             its first lines, imports, importers, packages) that is a bottom sheet on a phone, and an outline without
             the script. The download button saves the whole map as drawn (open folders open) as an SVG or a PNG
             picture in the theme on screen (assets/projectmap_export.js + image_export.js). The page never reads the
             disk again: its foot says to ask CarlEgid in the chat to update the map. Exports .html, .md, .json, .csv.
  audiosummary ("Riassunto audio", kinds/audiosummary.py + audiosummary_text.py, assets audiosummary.js / .css) a
             spoken summary of a document, a chat or sources. audiosummary.md: '# Title', 'source: ...' lines,
             'language: it' optional, '## Chapter' headings, paragraphs (links, bold and bullets forgiven). ONE
             narrator: speaker labels of a dialogue ('Host:', 'Speaker 2:') are removed, never invented hosts. The
             step (audio_speak.py) speaks every sentence with CarlEgid's own text-to-speech (a Piper voice of the
             script's language, else the default one; never a saved or cloned voice) under the engine's one
             synthesis lock (runtime/speech.py), joins them with pauses (longer after a paragraph and a chapter),
             makes summary.mp3 (ffmpeg, 48 kb/s mono) or summary.wav, and ALWAYS writes the AI-generated mark into it
             (engine/storage/ai_mark.py, the file is kept and may be shared): no mark, no publish. audiosummary.json
             keeps the start and end of each sentence, the waveform and the script's signature. In a turn about
             news the script was already held to the headlines read in the chat (faithful_news); with no headline
             read the summary is refused. The page always shows an "AI-generated voice" notice; it plays with a
             waveform to seek on (chapter ticks, keys), ten seconds back / forward, speed (kept for the next visit),
             chapters, a transcript whose current sentence is lit and followed (a click plays from a sentence), the
             media keys; it says when the text changed after the audio was made. At most 6000 characters (about
             seven minutes). Exports .html, .md, .txt, .json, .mp3 / .wav (the stored file, marked), .vtt (WebVTT
             subtitles, one cue a sentence from audiosummary.json; only when the audio reads this script; the page's
             CC button saves the same file). Speed 0.75x-2x. Each viewer goes on where he stopped: the kind declares
             the storage capability (never asked: CarlEgid's own kind) and the page keeps {sig, at} under
             "audiosummary-position" while playing (every 5 s), on pause and when the page is left (the browser's
             own storage when it is opened alone); the next visit seeks there and says so, with "Start from the
             beginning"; a finished summary, or a position kept for another script, starts from the beginning.
  explainer  ("Spiegazione animata", kinds/explainer.py + explainer_text.py, assets explainer.js / .css) a concept
             explained step by step, diagrams only (never a picture, a person or a scene). explainer.md: '# Title',
             a subtitle, 'box: | circle: | diamond: | store: Name | note' shapes (Italian, French, Spanish and
             German words too), 'layout: flow | row | circle', then one step per line: 'A -> B [label] | caption'
             ('A -> B -> C', '<-', '<->', '--', ':' for '|'), 'A, B | caption', '| caption' or a plain line. The
             layout is computed in Python (columns by the arrows, a row, a circle for a loop) for a wide frame and a
             narrow one shown on a phone. The page plays the steps: shapes appear and light up, arrows draw
             themselves and a dot runs along them, the caption is announced; play / pause, previous / next, start
             again, a slider, speed, the list of steps, keys; nothing moves with reduced motion; without the script
             the whole diagram and the steps are shown. In a turn about news or real events (factual_requests
             .about_news on the request, or the title and subtitle) the step refuses: an animation of a real event
             would show what nobody saw. Exports .html, .md, .json, .svg (every step shown, its own styles), .mp4
             (page_media.page_mp4 records the page's recording mode, 1280 x 720 at 12 frames a second: no controls
             nor step list, the diagram and its caption large, every step played by itself after a 0.8 s glimpse,
             each 2.4-5.5 s by its caption's words and arrows, the end held 2 s, the whole at most 50 s with every
             step shortened together, never below 1.2 s; the page's timers run on the frame clock and each
             animation from the frame it starts in, so the video is the same on a slow computer; needs Chrome and
             ffmpeg, never installed by CarlEgid).
             Proactive: none of the three is proposed by itself (interface.artifact_proactive_more_kinds keeps the
             four kinds of wave 1): a project map needs a folder, an audio summary a request to listen, an
             animation a concept the user asked to see moving.
  notebook   ("CodiCEBook", always that spelling, in every language; kinds/notebook.py, the format in
             engine/formats/ipynb.py, assets notebook_model.js, notebook_render.js, notebook.js, notebook_life.js,
             notebook.css, notebook_kernel.js; 2026-12-14 phase 1: it runs nothing; 2026-12-15 phase 2: the owner
             runs its Python cells on this machine, the `kernel` capability of §4, OFF by default) a Jupyter notebook kept as a plain
             notebook.ipynb (nbformat 4, Python, Julia or R by its kernelspec), the one source of truth: Jupyter reads
             it and writes it back, and saved untouched it is the same bytes. The format is read without nbformat:
             ipynb.split keeps each cell's exact text, so the page writes back only the cells that changed, each in
             Jupyter's own layout (indent 1, sorted keys, the final newline; the same bytes as Python's writer for an
             edited cell); 41 of 41 public notebooks on the build computer round-trip byte for byte. A malformed
             notebook is refused with its reason naming the cell (nbformat 3: "open and save it once in Jupyter to
             convert it"), never half-loaded; at most 12 MB (MAX_NOTEBOOK_BYTES). The page: the kernel's name always
             in view with "Not running" and "This CodiCEBook runs nothing"; the code highlighted (IPython magics
             '%', '%%', '!' and '?' as magics), the Markdown rendered by marked and sanitised by DOMPurify, its
             mathematics by KaTeX (all three pinned in kinds/vendor, copied from the interface's own copies, the
             KaTeX fonts too); the stored outputs (text with its ANSI colours, long ones folded, images, HTML
             without its scripts, tables, LaTeX, JSON; a widget or a JavaScript output says it needs a running
             kernel) each under "STORED [n]", and above them the notice that they are what the file holds, never
             run or checked by CarlEgid, plus a second line when the stored counts are out of order; an output whose
             code changed after it was stored is marked. Editing (the owner and an editor; the others read and
             comment): a click or Enter edits a cell, Esc leaves it, Shift+Enter goes on, A / B add a cell, D D deletes
             it (Undo), M / Y switch code and text, a cell's tools move it. Whole cells, as in Jupyter's command mode
             (notebook_cells.js, notebook_find.js): Shift+J / K or Shift+click select a range; C / X / V copy, cut and
             paste cells (Shift+V above; the copies keep their outputs, with new ids), Shift+M merges (a merged code
             cell loses its stored outputs), Ctrl+Shift+- splits the edited cell at the cursor, Z undoes the last of
             these (each also has Undo in its note; undone cells get their exact text back); O / Shift+O hide a cell's
             output / code (written as Jupyter's metadata.jupyter.outputs_hidden / source_hidden by who edits, on
             screen only for a reader), L shows line numbers (kept in the browser), H lists every key (also "All keys"
             under the notebook), F or Ctrl+F finds in every cell's text with a match count, case option, Replace and
             Replace all (one Undo); each cell's ⋯ button offers the same on a touch screen. One editor moved between cells, never one
             per cell: CodeMirror 6 (kinds/vendor/codemirror-6.44.2.min.js, BUILT from pinned npm packages by
             scripts/dev/vendor_codemirror/build.sh, reproducible to the byte, VENDOR.md), fetched after the first paint
             and only by who may edit; Python by its real grammar with IPython's magics coloured as magics, a
             %%bash cell as shell, Julia and R by their modes; completion from the language's words and the words of
             the notebook, never in a string or a comment; while the owner's kernel of this notebook runs and is idle, the
             kernel's own completion too (Jupyter's complete_request, §4 kernel), a reply older than the cursor dropped. Save (Ctrl+S, the button, by itself 20 s after the last change) publishes a new version
             labelled "Edited in the page"; the unsaved cells are kept per viewer in the storage capability and
             offered back after a crash (only on the version they were made on); a newer version is announced.
             Comments are threads on a cell (anchor [data-cell="<id>"], "Cell N"), drawn under it. A long notebook
             draws its first 24 cells at once and the rest in the background (200 cells: first paint 36-56 ms, all
             cells 160-215 ms in Chrome). Capabilities: comments, storage, viewer (no consent: CarlEgid's own kind).
             Created blank (an empty Python notebook; Julia and R offered while it has no code), from the Vetrina,
             or by importing a .ipynb (Import a file, up to 12 MB), or by the assistant (artifact_publish, content =
             the notebook's JSON). Exports .ipynb (the file as it is), a "# %%" script (.py / .jl / .r, the format
             editors and Jupytext read) and .html (one file, the mathematics as MathML). interface.notebook: false
             turns the kind off (not in GET /api/artifacts/kinds, refused when created by the API or the tool).
             Running (phase 2, notebook_kernel.js; §4 kernel for the engine's side): for the owner, with the switch
             on, the header gains Run all / Stop / Restart / Shut down (Restart and Shut down ask a second click:
             the variables are lost) and the kernel's state is always there in words, never a tooltip: "Python
             3.12 · This machine · Idle | Running | Starting… | <why it closed>", with the disclaimer "Runs on this
             machine only when you click Run ... A computed value is not a measurement", the limits, the memory in
             use and the working folder. Each code cell gets a run button (Stop while it runs or waits) and "Run all
             above"; keys: Shift+Enter runs and goes on, Ctrl+Enter runs, Ctrl+Shift+Enter runs every cell down to
             the selected one, I I interrupts (the variables stay), 0 0 restarts. Output streams into the cell as
             the kernel produces it (one redraw per frame; measured live in Chrome: a stream event on screen 10-11
             ms after it reaches the page, the first line of a printing loop 0.21 s after the click, a first run 0.8 s
             after "Allow" with the kernel's start, Stop of an endless cell 0.25 s with its variables kept, 5 000
             table rows and a 2.3 MB printout: longest task 93-98 ms), under "Running · n s", then "Ran [n] · s · this machine" / "Error [n] ..." (the traceback whole,
             never rephrased) / "Not run: an earlier cell failed or was stopped" (stop on error) / "Stopped by the
             time limit" / "Not finished: the kernel stopped". A finished run is written into notebook.ipynb: its
             outputs, its execution count, metadata.codicebook {kernel: "machine", session, cut} on the cell and
             metadata.codicebook.kernel {where, name, implementation, language_version, ipykernel, session} on the
             notebook; then the usual save. Honesty about state (reactive awareness, never re-execution): the engine
             reads each cell's names with Python's ast (magics stripped, a %% cell opaque) and records, for each run,
             the earlier run of the same kernel that last defined each name it read (provenance, below); a cell is
             marked "Depends on cell N, which changed after this ran" (its outputs fade) or "... which ran again
             after this ran" from that recorded graph against the code as it is now, also after a reload, or "Read the
             file F, which changed after this ran" when a file its newest run read is no longer that file (hashed
             again only if its size or times changed, 64 MB per look at most: what is not looked at is not said); a
             result from a kernel since restarted says "Ran on the owner's machine [n], in an earlier kernel
             session". Nothing is ever run by the page on open, on a mark or on a resync. The header's "What this CodiCEBook may reach"
             (notebook_access.js) shows the network (on / off) and the read-only folder, each a button for the owner,
             with "Applies when the kernel restarts" and a second click when the running kernel would be shut down;
             the disclaimer under the header says when the network is OPEN and which folder is read. A result the
             engine wrote while no page was open reads "Ran on this machine [n] at <time>, written in by CarlEgid
             while no page was open".
             Julia and R (phase 3, NB-3; tools/code/notebook_languages.py; interface.notebook_julia_r, OFF): the
             notebook's kernelspec / language picks the kernel, run by the same host, helper and protocol as Python,
             under the same rules (the notebook's Run cells switch, never started on open, the same sandbox with
             the network closed unless the notebook's network permission opens it, the same memory and time limits,
             no secrets in the environment, the destructive-action check of security/guards/destructive_julia_r.py,
             Stop, Restart, idle reaping, one kernel at a time). Julia is IJulia started as `julia --project=<the
             kernel project> -e "import IJulia; IJulia.run_kernel()"` (interface.notebook_julia, _julia_project; the
             depot read-only, a private writable depot first, Pkg offline); R is IRkernel started as `R -e
             "IRkernel::main()"` with the library of interface.notebook_r_library (interface.notebook_r). The
             launch command is built by CarlEgid, never read from a user kernelspec. A missing Julia, R, IJulia or
             IRkernel refuses the kernel naming what is missing and how to install it. The header shows the engine
             ("Julia 1.12.6 · IJulia 1.34.5", "R 4.5.2 · IRkernel 1.3.2"); the run record keeps the language, its
             version and the kernel package. Stop is an interrupt that keeps the variables; a Julia loop that never
             allocates (inside a function) does not see it, so after 3 s the page says so and Restart or the time
             limit ends it. Python-only: the names graph and the files a cell opens (not noted for Julia and R).
             The assistant (phase 5, notebook_assist.js; interface.notebook_assistant, OFF): for the owner, with the
             kernel switch on. Ctrl+Space shows three headed groups: the notebook's words, "In the kernel's memory now"
             (green, reported by the kernel) and "Suggested by the model: invented, not checked" (violet, dashed,
             marked "not checked"; lib/completion.js of the VS Code extension over the bridge method assist.complete
             onto POST /api/editor/complete). The model is asked only on Ctrl+Space, never while typing, and the two
             are never under one heading. A cell's sparkle menu puts explain / refactor / tests / bugs / "fix this
             error" (with the cell's error) into the chat's message box: nothing is sent and nothing changes the
             notebook until the user sends it.
             Provenance (phase 6, NB-6; runtime/provenance.py writes, provenance_view.py reads, notebook_provenance.js
             shows; with the kernel switch, nothing more to turn on): every run of the machine kernel (the page's and
             an MCP client's alike) gets a record, made by the engine without the researcher doing anything: the
             code's hashes, started / finished / seconds, count, status (ok, error, interrupted, dead), the error's
             name, the kernel (session, IPython, ipykernel, Python), the backend (sandbox, network, GPU, read-only
             folder), the files the cell opened through Python (an audit hook in the kernel, sys.addaudithook "open",
             taken after each cell through the execute request's user_expressions, so no extra round trip; a library
             reading in C is not seen and a failed cell's files are "not known") hashed by the engine by descriptor,
             never through a link, only inside the notebook's folder and its read-only folder (256 MB per file, 1 GB
             per run), the outputs' hashes (the same for the kernel's run and the .ipynb the page wrote), the names
             it defined and read and the runs it depended on. The environment (Python, platform, GPUs, every package
             of the agent's environment by its dist-info name: nothing imported) is kept once per kernel and
             referenced. Stored beside the working folder, never inside it: data/codicebook/<id>.runs.jsonl,
             interface.notebook_run_records per notebook (200; 0 = none), 8 MB, 48 KB per record. A code cell's
             "Where this came from" shows the run, the files with their hashes, the kernel, the environment and
             whether the saved outputs still hash as the run produced them; outputs no run recorded say "Stored in
             the file: ... CarlEgid has not run or checked them". "Run what depends on this" (the cells reading what
             it defines, by the code now and by the records) and "Redo this" (the known subgraph of a run, the
             environment then and now with what differs named, the input files hashed again: same, changed since,
             missing) first say what would run and about how long; only "Run them" runs, through the kernel's usual
             run. The header says when the environment installed now differs from the last recorded run's. Julia and R
             names are not followed (Pluto's ExpressionExplorer is not installed): their records have no names graph. notebook_runs (MCP) returns
             the records.
             Packages (phase 4, NB-4; runtime/kernel_env.py, notebook_packages.js; interface.notebook_environments,
             OFF): the notebook DECLARES its Python packages in its own metadata (codicebook_environment.requirements:
             a name, extras and versions; a URL, a path or an option is refused), so somebody else's notebook says
             what it needs and what this machine lacks when it opens. The owner approves that list once in the
             interface's own dialog (recorded in data/codicebook/<id>.environment/approvals.json: who, when, which
             packages, what was missing); CarlEgid then builds the notebook's own environment once with
             engine/sandbox/environments (base host, the setup key hashing the list: a changed list is a new key,
             built once and cached in ~/.cache/carlegid/environments/, the older keys' folders removed): a venv over
             the agent's interpreter (--system-site-packages, so what CarlEgid's environment has is read, not
             downloaded again) into which pip installs the list, in the task sandbox whose only writable place is that
             cache, with the `registries` network policy for the build's process only. The kernel then starts with
             the venv's interpreter, the cache read-only, offline again. CarlEgid's own environment is NEVER
             installed into: refused in code before anything runs when the target would lie in a protected
             environment, pip run only from the venv with --require-virtualenv, PIP_USER=0, PYTHONNOUSERSITE=1, and
             the agent's environment bound read-only in the build and in the kernel. A cell's `!pip install` /
             `%pip install` (and conda, mamba, uv, a subprocess pip) is never run, switch on or off: the engine
             refuses it naming the packages, and the panel offers to declare them. A declared but unbuilt environment
             refuses the kernel, saying what is missing; a build shuts down a kernel running in another environment.
             The run record carries the environment's key, its list and its venv's packages, so "Redo this" names a
             different environment. Julia's Project.toml / Manifest.toml and R's renv.lock / DESCRIPTION are watched
             by engine/sandbox/core/dependency_watch.py (their packages are not installed by CarlEgid).
             The browser kernel (phase 7, NB-7, interface.notebook_browser_kernel, OFF; runtime/browser_kernel.py,
             notebook_browser.js, interface/js/components/artifact_browser_kernel.js): the same Python cells run in
             the viewer's own browser, on the Run panel's runner (§7) in cell mode: one warm Pyodide worker keeps the
             variables from cell to cell, with the same streamed output, rich MIME (display(), _repr_*_, matplotlib
             figures as PNG) and execution counts as the machine kernel. Nothing runs on this computer, so it asks no
             dialog, but it follows the notebook's Run cells switch (off: no worker is made, for any viewer; switched
             off: the worker ends) and runs only on a click, never by itself. The header always names the
             kernel in force: "This computer" (Python, Julia or R with its kernel package) or "In the browser
             (Pyodide)", Python only (a switch when both are possible, only
             while no kernel runs). Only the packages of the local Pyodide copy load (named in the header; nothing is
             downloaded); an import of anything else says "not available in the browser kernel", % and ! lines say
             they do not run there. Limits are the Run panel's (artifact_run_seconds, artifact_run_memory_mb): over
             the time the cell stops and the variables are kept; over the memory, or Stop, the worker ends and the
             variables are lost. The owner's browser runs are recorded like the machine kernel's (POST
             kernel/browser-run, the same data/codicebook/<id>.runs.jsonl, backend "browser", the environment
             "Pyodide <version> (WebAssembly, in the browser)", files not known) and "Where this came from" says so.
             Widgets (phase 8, NB-8, interface.notebook_widgets, OFF; engine/tools/code/notebook_comms.py,
             runtime/kernel_widgets.py, notebook_widgets.js, notebook_widget_controls.js): a Python kernel's
             ipywidgets reach the owner's page over the Jupyter comms (comm_open, comm_msg, comm_close), relayed by
             the helper and kept by the engine, and are drawn by the page's own controls on the project's tokens,
             light and dark: IntSlider / FloatSlider / FloatLogSlider / SelectionSlider, IntText / FloatText (and
             their bounded forms), Text, Password, Textarea, Checkbox, ToggleButton(s), Dropdown, RadioButtons,
             Select, Button, Label, HTML (DOMPurify), Int/FloatProgress, Image, HBox / VBox / Box / GridBox and
             Output, so `interact` and tqdm's notebook bars work. An Output widget captures, as Jupyter's front end
             does, the outputs of the request it names (never the cell's); a callback's print with no Output widget
             shows under the control that triggered it. The page's messages (POST .../kernel/comm) reach only an
             open widget the kernel opened (target jupyter.widget), with a widget's methods (update, custom,
             request_state), 256 KB at most, for the owner of the running kernel, throttled to one per 50 ms per
             control. A widget whose JavaScript the page does not have (plotly's FigureWidget, ipyleaflet, bqplot)
             names its library and says it cannot be shown, never an empty rectangle. The models the outputs show
             are saved as Jupyter writes them (metadata.widgets["application/vnd.jupyter.widget-state+json"], version
             2.0), so the file stays portable; a reopened notebook draws them disabled, marked as saved, until its
             cell runs again; a page that comes back to a running kernel gets them from the engine (its resync).
             R's htmlwidgets: a self-contained output (IRkernel's repr inlines its scripts as data: addresses) is
             drawn in a closed frame (srcdoc, sandbox allow-scripts: an opaque origin, the page's own policy, no
             network), its data: scripts and styles inlined because the policy allows inline scripts only; one that
             needs a script from the network or a relative file says which and that it cannot be shown. Julia's
             Interact.jl / WebIO is not in scope. ipywidgets is not in the shared environments: it is installed with
             `pip install --target ~/.local/share/carlegid/notebook-widgets --no-deps ipywidgets==8.1.9` by the
             agent's interpreter (its dependencies comm, traitlets and IPython are already there;
             widgetsnbextension and jupyterlab_widgets are front-end packages it does not need), the folder of
             interface.notebook_widgets_path, bound read-only into the kernel's sandbox and put on its PYTHONPATH
             only with the switch on (JUPYTER_WIDGETS_ECHO=0: one front end). Missing, the owner's run bar says so.
  Animation  (kinds/page_media.py; 2026-12-13) a page, an SVG image and an infographic export as .mp4: the
             page is opened by the headless Chrome / Chromium already on the computer (through Playwright; CarlEgid
             never installs a browser), with no network (only the page's own files, written to a private temporary
             folder), and filmed frame by frame on a virtual clock at 24 frames a second and 1280 x 720, so the video
             is smooth on a slow computer too. The page's timers, requestAnimationFrame and Date follow Playwright's
             clock; CSS animations and transitions and SVG animations are set to each frame's time. The length is the
             longest finite animation (one cycle of an endless one), 4 seconds when only scripts move, at most 12
             seconds. ffmpeg encodes H.264 (MPEG-4 Part 2 when x264 is missing). A missing browser, Playwright or
             ffmpeg is named in a clear message (CarlEgid installs none of them), and a page where nothing moves says
             so and points to the .png export instead of giving a still video. Measured: a 2-second CSS animation in
             2.4 s, a 3-second SVG animation in 3.0 s, a 4-second canvas animation in 3.9 s.
  Exports and the AI mark (export_mark.py; 2026-12-13): every picture and video an artifact exports (.png of an SVG,
             a whiteboard or an infographic, each picture inside the slides' .zip, every .mp4) carries CarlEgid's
             machine-readable "AI-generated" mark (engine/storage/ai_mark.py, LC-1): written by the export route,
             metadata only, the pixels unchanged. As for every generated medium it is always written for anybody but
             the owner, and for the owner unless he turned media.ai_mark off (Settings > Generated media), which is
             his own responsibility (docs/legal/DISCLAIMER.md 6.4). The export answer says "ai_mark": true when it was written.
The libraries are pinned files of the engine (engine/assistant/artifacts/kinds/vendor/, VENDOR.md: versions, sha256,
licenses), never a CDN: a rendered version carries them under _vendor/, loaded by relative <script src> (the
artifact's own files, allowed by the CSP). They are the same bytes at every publish, so the content-addressed store
keeps one blob per artifact, and the core never reads them back as sources.
Each kind is a template the assistant fills with data; the template's own files are fixed.

Readable charts (RG-1, 2026-12-15; engine/assistant/artifacts/charts/, pure): every chart colour is MEASURED, never
taken on trust.
  palette.py   the palettes come from the theme's own tokens (kinds/theme.py): categorical --s1..--s8 in a fixed
               order (light and dark), sequential (--s1's hue, the smallest value nearest the background), diverging
               (--s1 and --s8's hues around a neutral grey, --border). The light slots 3-6 were re-stepped on
               2026-12-15 (#06a571, #bf8100, #b64e78, #21931e: hue and chroma kept, lightness lowered) so every
               series is >= 3:1 on --bg and --surface; the light --muted is #696863 (2026-12-22: 4.5:1 on --bg,
               --surface, --grid and --code-bg, so a component's grey label on a lighter panel reads too).
  check.py     marks >= 3:1 and text >= 4.5:1 (3:1 large) against the real background (WCAG 2.x); neighbouring pairs
               (pairs="all" for a scatter; a pie's ring closed) told apart: OKLab Delta E x 100 >= 15 with normal
               vision (a hard floor) and >= 8 under protanopia, deuteranopia and tritanopia simulated with the
               Machado, Oliveira, Fernandes (2009) matrices at severity 1.0 (6-8 is a warning: a legend or labels
               must carry the difference; below 6 a failure); at most 8 categories, then "Other"; never a red
               against a green told apart by hue alone. readable_palette(): the given colours when they pass on
               both themes' cards, else None (the theme's slots) and the reasons for the note.
  where        the dashboard ("colors"), the infographic (its accent), the timeline (categories past the 8th share
               the 8th colour; dates and category names in the theme's inks, the colour on borders and dots); the
               React kind keeps its run-time text guard (kinds/assets/contrast_guard.js, 0700) for HTML text.
  chart_check  the same verdict as a tool (read-only, keyword-only, on `carlegid mcp-serve` by default): colours +
               background (+ mode, pairs) -> contrast per colour, the worst pair per vision, problems, warnings and
               the theme's checked palette with its sequential and diverging ramps. It says it is a model of vision,
               not a test with readers.
  Measured: a chart (8 colours, every pair, 4 visions) is checked in ~0.16 ms; tests in
  tests/unit/assistant/artifacts/charts/ (every Vetrina dashboard, infographic and timeline passes as shipped).

## 6. Tools for the model (canonical tool model, one tool per file)

  artifact_publish   create or update (by id) with files; returns the url and the version
  artifact_read      the record and a file's content (or the version list); `part` reads one section of a large file
  artifact_list      the user's artifacts (scope, kind, query)
  artifact_data      the artifact database: get / list / query / set / update / delete / batch
  artifact_comments  read / reply to the comments of an artifact
  chart_check        a chart's colours checked (readable charts, §5): read-only, offered by keyword
  Deleting is never a model tool: only the user deletes, from the interface.

Large artifacts (assistant/artifacts/outline.py; 2026-12-13): a long page, document or program is not handed to the
model as its first few thousand characters with the rest cut off. Instead the model gets its OUTLINE: the parts of
the file, each with a number, a title, its lines and its size, for example
`§5 <section #pricing> Pricing · lines 120-180 · 2,140 chars`. What counts as a part depends on the file:
  - Markdown: its headings (a heading holds its sub-headings; headings inside code blocks do not count);
  - HTML and SVG: the named parts of <head> (style, script) and the top-level elements of <body>, one level deeper
    when one element holds nearly everything (a single <main> or <div id="app">);
  - Python: its top-level functions and classes, decorators included; other code: the declarations that start a
    line (function, class, const, export, def, fn, struct...);
  - CSV: the header and blocks of rows; a spreadsheet book: its sheets; a JSON object: its keys as well;
  - anything else, and any part that is still too long: blocks of at most 150 lines and 12,000 characters.
The model then reads only what it needs with artifact_read's `part` argument: a part's number ('§5' or '5'), words of
its title ('pricing'; the most specific match wins), a line range ('120-180'), a sheet's name or number, a JSON key,
or 'outline'. A part longer than 20,000 characters is cut and the reply names the range to read next; one very long
line (a minified file) gives its beginning. Without `part`, a file over 20,000 characters gives its outline and its
beginning; a smaller one is given whole, as before. The open artifact's turn note works the same way: a source over
6,000 characters is shown as its outline, with one line saying how to read a part and that edits must copy their
old text from a part read first (unless the user selected text: then the selected lines and those around them, as
before). The outline's titles are the names the targeted ops use (#id, .class, a function's name, a heading), so the
model can often change a part without reading it. `part` cost two schema tokens: the tool's descriptions were
shortened to keep artifact_read within its token budget.

artifact_publish for a small local model (tools/artifacts/publish_args.py): `kind` also as a synonym or in another
language ("foglio di calcolo" -> spreadsheet), `files` as a list, a {path: content} dict or one {path, content}
object, `content` as the kind's simple source, and `edits` [{old, new, path?}] for a small change of an existing
artifact (otherwise nothing is published and the reply names the nearest line).

Targeted edits (assistant/artifacts/edits/anchored.py, change_report.py; 2026-12-13): a small change of a page, a
React app, code, an SVG or a Mermaid diagram should not rewrite the whole file, so:
  - `edits` find their old text in steps: exactly; then with the spaces at the ends of lines ignored; then with the
    indentation ignored (the new text takes the file's indentation, the coding agent's own logic in
    tools/files/edit_match.py); then with every run of spaces and blank lines ignored. Each step is used only when it
    names ONE place. Two or more places stop the call with their line numbers ("the old text is found 2 times in
    index.html (lines 12, 40): add the words or the line around it"); nothing is ever guessed. A change that would
    reach outside the block it found is refused too.
  - `ops` [{op, at, text}] name one thing of the source instead of copying it:
      page, svg    an element by id (`#total` or `total`), by tag, or by a simple selector (`.card h2`, `ul li`):
                   replace / replace_inner / add (where: end, start, before, after) / delete; a selector that matches
                   several elements is refused with their lines
      react, code  a named function, component or class (`App`, `function total`): replace / delete / add (after
                   it, or at the end); the end of a JavaScript block is found by its closing line at the same
                   indentation with balanced brackets, Python by indentation (decorators included); when the end
                   cannot be told safely the reply says "use edits"
      mermaid      a node line (`B`, or by its label) or an edge line (`A --> B`): replace / delete (a node's delete
                   also removes the lines that link to it) / add
  - the tool result ends with what changed: "What changed: index.html: lines 12-13 changed (+2 -2 lines), 4,210 ->
    4,236 bytes; the other 180 lines are as they were" (and "Merged with version N ..." when §1 merged it).
  - the turn note of these kinds says to prefer ops or edits to rewriting the whole file, and to send the whole file
    only when most of it changes (chat_turn.source_ops_line, edits/source_ops.py HOWTO).
The tool's edits and ops are based on the version they were read from, so a save made meanwhile is merged (§1)
instead of lost.

Edit operations (assistant/artifacts/edits/, tools/artifacts/publish_ops.py; art-chat 2026-11-16): a 9B model fails
at rewriting a whole deck or sheet and at copying text exactly for `edits` (measured live, before / after table in the
art-chat report), so artifact_publish also takes `ops` [{op, at, text}] (and `cells` {"B3": "=SUM(B1:B2)"}) addressed
by NUMBER as the turn note shows the current state; numbers name the state before the call; each op is applied on the
version read, a wrong one publishes nothing and answers one line ("op 2 (delete): there is no slide 7 (the deck has
4)"). The aliases a model writes beside them (slides=[...], section={...}, theme="dark") are read too.
  slides       add (after slide n) / replace / delete / move (to) / theme / notes / layout / rename; the note lists
               "--- Slide 2 [content]" with each slide's Markdown (layout line, Notes:)
  spreadsheet  cells (set / clear, typed as in the grid, the style kept), add_row, insert_row / delete_row,
               insert_column / delete_column (own-sheet formula references, charts, merges, rules follow; a deleted
               cell's reference becomes #REF!), chart {type, range, series?, title, at} (series: only those columns drawn), format {at, text: bold | currency...};
               the note shows "row | A | B | C" lines with formulas as =...
  document     replace / add (after a section; 1 = under the title) / delete / rename / move by section number or
               heading; a section is a heading with its sub-sections (the title holds only its introduction); the
               note shows the outline then the text (a long one: the sections the message names in full); a text
               without headings keeps the source view and `edits`
  whiteboard   add (board lines: note:, box:, arrow: A -> B, new things in a row under the drawing), delete (its
               arrows go too) / replace / color / move by #n or text; the note lists "#2 note yellow: Boxes",
               "arrow: #2 -> #3" (arrows read from their ends' geometry)
  dashboard    add / replace / delete a chart line ("line x=mese y=costi"), rename (title), the data file's add_row /
               delete_row / cells; the note lists "Chart 1: bar x=... y=..." and the data under column letters
  notebook     a CodiCEBook's cells (edits/notebook_ops.py, 2026-12-15): replace (text = the cell's whole code;
               "type": "markdown" for a text cell) / add (after cell n, 0 = first, no at = at the end) / delete, each
               through runtime/notebook_cells.change (the MCP notebook_edit path: only that cell rewritten, a changed
               code cell loses its stale outputs, a Python syntax error refused); the note lists "--- cell 1 [code]"
               with the source and a short line per output instead of the notebook.ipynb JSON, and one rule
               (assistant/artifacts/notebook_turn.py): the code goes into the cells, never workspace scripts; a cell
               has no display (no tkinter / Qt / pygame window): ipywidgets for controls (or the setting that turns
               them on), matplotlib for charts. In that turn the loop counts the workspace calls (run_python,
               write_file, run_shell...) made while the notebook is unchanged: the third gets a note naming the
               artifact_publish call, from the sixth they are NOT RUN until a publish of the notebook succeeds
A document's note (the owner, 2026-11-16) is its raw Markdown with `edits` (83% live against 67% for the numbered
sections); the section ops stay an option named in one line of the note.
The hybrid plan (assistant/artifacts/plans/, request_plan.py; owner's rule, 2026-11-16: nothing asked is lost):
before the model, a deterministic parser cuts the message (Italian, English) into its requests and reads each one it
fully understands into the kind's ops: slide moves ("sposta la slide 4 dopo la prima", "mettila prima della
seconda", "swap slides 2 and 4"), deletions, duplicates, renames, themes, layouts; sheet charts ("un grafico a barre
dei prezzi", "di B2:B10"), computed columns ("una colonna Totale con Prezzo per Quantità", "IVA 22% sul prezzo"),
total rows, rows, values, deletions, formats; dashboard charts, KPIs, tables, type changes, two series in one chart,
data rows; whiteboard notes / boxes with arrows, colours, renames, deletions, the title; a document's structure
(delete / rename / move a section, the title, a table of contents). The SURE part is published at once (label "From
your message") and the note says what was done and lists the requests left in the user's words (a slide number that
moved is annotated "slide 3 (now slide 4, «Risparmio»)"); with nothing left the model only confirms (no publish
tool, no reminder). A GUESS (a "-la" whose slide is named only earlier in the chat, a chart over columns that are not
side by side) is published only when the model's own change failed, changed nothing or never came. A mistyped
artifact id (or none, in an update) means the open artifact (tools/artifacts/common.py target_id).
Measured live (2026-11-16, qwen3.5:9b, 32 edit requests, a fresh chat each; success = the change made and nothing
else broken): before slides 2/7, spreadsheet 3/7, document 5/6, dashboard 3/6, whiteboard 4/6 (three turns stalled 10
minutes on a read_file permission nobody answered); with ops, two runs: slides 11/14, spreadsheet 10/14, document
8/12, dashboard 11/12, whiteboard 8/12. What still fails: moving a slide ("after the first"), a sheet chart, a
compound sheet request, scope creep (other sections or slides rewritten too).
The open artifact's note of these kinds (chat_turn.state_note) is that view plus one line of how to call (op names
and placeholders only: concrete example ops were copied into unrelated calls); the turn withholds the file / code
tools (read_file, run_python, create_document...) and artifact_read when the view is whole; the change
written in the answer instead of a call (after the one reminder) is published by edit_fallback.py when it is a json
block of ops, or one fenced block of the whole source that keeps the artifact recognisable (half its headings / slide
titles, the sheet's header row); anything else is left as it is.

An artifact asked for by name (assistant/artifacts/turn_intent.py; not in coding turns, not with an artifact open):
the kind is guessed from the words (8 languages; a list — lista, elenco, checklist, cose da fare... — is a tracker
only when no other kind is named and interface.artifact_list_guess is on, OFF until its live A/B; artifact_publish
with kind "tracker" / "lista" / "elenco" / "checklist" works either way, and the fallback publishes a list of three
items or more written in the answer when a tracker was asked for), a short note names the one artifact_publish call and the kind's
simple format, and the code / file tools that a 9B model used instead (run_python, write_file, create_spreadsheet,
create_document, generate_image for an svg...) are left out of the turn and cannot be brought back by name or
find_tools, unless the request computes on given data (an attachment, "analizza", a file name). An answer with no
publish gets one reminder (final_rewrites); if the turn still ends without one, CarlEgid publishes itself
(answer_fallback.py) the answer's single fenced block of the kind (or a Markdown table / board lines), or imports
the office file the turn produced, with the same chat card and a line "I made the AppliCE ..." (or "the document", "the diagram"... by its kind). With an artifact
open, a change asked of it and not published gets the same one reminder (with its id and edits); a one-sheet book is
shown to the model as CSV with its formulas and written back as content.

## 7. Interface (the Showcase, "Vetrina")

  A sidebar entry "Showcase" ("Vetrina") with the pinned ones (and "/artifacts") opens the Showcase (#/artifacts,
  interface/js/components/artifacts_page.js): a full view in place of the chat, the sidebar kept; a chat picked in
  the sidebar, New chat or another address brings the chat back. A serif heading; the pill tabs All | Yours | Shared
  with you and, on the same row, four bare icon buttons (artifact_home_bar.js): search (an inline field), filter (a
  popover: kind, pinned only, sort), list / grid view (remembered in the browser) and + (a blank of any kind, From an
  example, Import a file, Ask in a chat, Open a shared link, Connect a connector; the owner also What is left in
  CarlEgid, §5 tracker). A one-time tip, dismissible. "Create
  something new": seven coloured tiles with our own dot-grid texture (Documents, Presentations, Spreadsheet, Design,
  Data, Whiteboard, Voice; a kind the engine does not store yet is dim, GET /api/artifacts/kinds) and a "+" tile with the
  other kinds; a tile makes a blank (POST /api/artifacts {kind, title} without files: the kind's blank, else the
  interface's minimal source) and opens it full screen (artifact_create.js). Then the entries of the tab: cards with
  a LIVE miniature of each page (the same sandboxed frame as the panel, allow-scripts only, frame_url of the list
  row: the owner's signed key, never the session token; made only when seen, at most 12 at once: artifact_tiles.js)
  or rows (kind icon, title, kind, updated, owner: artifact_rows.js). "…" opens, pins, connects a connector, opens in
  a new tab, deletes with confirmation. The examples CarlEgid ships (engine/assistant/artifacts/examples, previewed at
  /a/_example/<name>/ without a runtime bridge) open from + > From an example, with "Use as a base" and "Customize in
  chat". "Shared with you" (engine/assistant/artifacts/seen.py, main migration step 16 artifact_seen): another
  account's artifact opened by its share link (POST /api/artifacts/shared {link}: still shared, that token) stays in
  the list while that link works (a rotated link or a private artifact drops it), with its owner's name; it opens
  read-only on its share link (artifact_shared.js); "Remove from my list" leaves the artifact untouched. An artifact
  shared with his ACCOUNT is listed there too with its role ("Shared by Ada · Can edit") and opens in the full viewer
  within that role (opaque frame, Restore for an editor, no Share / Delete / folder).
  Share dialog (artifact_share.js): People (artifact_share_people.js: role pickers, Remove, Add a person), Link
  (private / shared, Copy, Rotate, "Which version the link shows": always the latest / this version), Embed
  (artifact_share_embed.js: a switch, off by default, lit green when on; on, the sites box: embedding starts only
  with at least one named site; the <iframe> snippet). Add a person lists only the accounts the owner already knows;
  anyone else is found by the exact name or username ("Find").
  Changes (artifact_changes.js): the Code view's "Changes" toggle overlays the diff with the previous version (added
  lines highlighted, removed ones struck, line diff computed in the browser from the two sources); a new version
  arriving in the open panel shows "Updated to v3 · 7 lines changed" with "Compare with the previous" (also in "…").
  Folders and Save a copy (artifact_collab_menu.js): chips over the entries (All folders · each · Not in a folder),
  "Move to a folder" and "Save a copy" in the card and panel menus (Save a copy also in the shared view's header). A chat card
  when the assistant publishes or updates one; a live publish of the artifact already open moves the panel to the new
  version ("Updated to v3").

  Working on an artifact from the chat (sized for the local model): while the panel shows one of the user's own
  artifacts, a chip "<kind icon> title ×" sits above the message box and every message carries its id
  (artifact_chat_chip.js); the engine then reads its CURRENT version into a short turn note (id, kind, title,
  version, the source file, or its outline when it is over 6000 characters (§6 "Large artifacts"), "call
  artifact_publish with artifact_id and base_version and the full new file") and offers artifact_publish + artifact_read and no other artifact tool (chat_turn.py); another
  account's id is ignored. "Ask CarlEgid" over a selection puts "At this point: «…»" in the message box and sends the
  selection, so the note carries only the selected lines and 20 around them. An answer with exactly one code block of
  the source's language (and no publish) gets "Apply to the AppliCE" (or "to the document"... by its kind): one
  click publishes it on the version read
  (artifact_apply.js), never on its own.

  The chat inside an artifact (artifact_chat_pane.js, artifact_chat_thread.js, artifact_chat_suggestions.js; art-chat
  2026-11-16): every view of an artifact the user may change (the artifacts page's full view, the panel beside a chat,
  one shared with his account as an editor) has a chat pane on its LEFT, like a design tool's: collapsible (a strip
  with the chat icon; the header's chat switch, lit green while shown), resizable (the width remembered), a bottom
  sheet on a phone; open by default in the full view, closed beside a chat (whose own chip still works). It continues
  the artifact's own conversation (§1, step 18): its history reopens with the artifact; a message goes through POST
  /api/chat with that conversation_id and the artifact_id (+ the page's selection while the pane is open: the page's
  "Ask CarlEgid" then fills the pane's box, not the chat's); the answer streams, Stop stops it, a version published
  moves the view at once (change highlight, the version arrows grow) and shows "Version 4" in the answer. Composer:
  text (Enter sends), Attach, Send / Stop; the kind's suggestion chips while the chat is empty (a chip ending in "…"
  fills the box, the others send). "Open this chat in the chat view" goes to the conversation. These chats
  (chats.is_artifact_chat) stay out of the sidebar. A deck always declares `files` (image uploads go to its asset
  store, also for a deck made before).
  "Allow / Always allow" (artifact_consent.js, runtime/grants.py): a page or a React app asks its viewer before its
  first use of its shared data, comments, files, chat files or voices in each opening; "Always allow" is kept per
  artifact and account and listed in Settings > Artifacts ("Always allowed", Revoke). CarlEgid's own kinds never ask.

  The viewer is a panel on the right of the conversation (split view: the chat keeps working beside it;
  interface/js/components/artifact_panel.js), resizable with a drag handle (the width is remembered), full screen,
  and over the whole chat under 768 px. Its header: the kind icon and title; "‹ v2 of 3 ›" through the versions (an
  older one shows a banner with Restore); Preview | Code (the source, numbered and highlighted, from /source); Copy;
  Download (the version's files and the kind's export formats); Share; "…" (Customize: a new chat that starts with a
  request naming the artifact, Pin, Open in a new tab, Version history with compare, Comments when declared, the
  folder and copy items, and LAST, under a separator and in red, Delete with confirmation: artifact_header.js
  menuOrder puts every destructive item of a menu at its end); Close. When the page throws, the runtime bridge sends an "error" notice (never answered, checked
  like every call: own frame, origin "null", nonce; a few per load) and the panel shows "This artifact has an error —
  Try fixing", which puts the error, the artifact's id and title in the composer. Beside it, "Fix" (a page, React,
  code, SVG or Mermaid artifact the user may edit; artifact_autofix.js, assistant/artifacts/autofix.py) fixes it in one
  click: the engine sends the model the error and the source (whole when short, else the lines around the error's
  place and the names it mentions; the error is fenced as untrusted text and the model has no tools), applies only a
  TARGETED change (edits or ops, as in §6) as a new version, and the panel loads it and watches the page for a few
  seconds. The same error again: one more attempt, up to interface.artifact_fix_attempts (default 2; 0 turns the
  button's work off), then it stops and says so ("The error is still there after 2 attempts: try fixing it in the
  chat, or go back to an earlier version in the history"). A different error is shown as usual; no error: "Fixed in
  version 5" with the lines that changed. Progress and the result are a line under the error bar. Nothing runs
  without the click; at most 6 fixes a minute and 60 an hour per artifact. A topbar button lists the
  artifacts of the open chat (?conversation_id=). Keyboard: Escape closes the panel's open menu, then full screen,
  then the panel (with the focus in it; the chat's Escape does not also run); in full screen the focus stays inside;
  the panel is a region named "AppliCE panel: <title>"; Ctrl+Shift+A hides the panel or opens the last artifact
  again, Ctrl+. switches Preview / Code (artifact_keys.js, listed in /help).

  The composer's "+" > AppliCE picks the kind the NEXT message makes (Document, Spreadsheet, Presentation,
  Dashboard, Whiteboard, Page, React, Diagram, Voice; a removable pill): the message carries `artifact_kind` and
  turn_intent.py makes that kind without guessing (not in a plan turn). An artifact turn sends the stream event
  "artifact_writing" {kind, chosen} at once and the panel shows "Writing…" with the seconds going by
  and, when the model writes a fenced block in the answer, its text as it grows (artifact_writing.js): Ollama sends
  nothing of a tool call until it is whole (measured: 2 chunks, both at the end), so this is the first thing seen. Icons: Lucide (ISC, interface/assets/icons/lucide/LICENSE,
  inlined by js/utils/lucide_icons.js); the palette is our own warm one (css/artifacts.css --art-*), light and
  dark, nothing copied from other products. Without the panel's container the same viewer opens in a dialog.

  Live preview (artifact_live.js, engine/assistant/artifacts/draft_stream.py). With llama-server, an
  OpenAI-compatible server or the Anthropic API, the content of artifact_publish reaches the interface WHILE the
  model writes it: the backends pass on the tool call's argument fragments, a small incremental reader picks the
  "content" string out of the JSON (each character read once, so a long artifact costs no more than a short one) and
  the stream event "artifact_draft" {text, at, kind?, path?, complete?} carries what is new (a call written as text
  in the answer works the same way). The panel then builds the artifact up as it is written, instead of the
  "Writing…" clock: a page and an SVG picture grow in a sandboxed frame with no script (an unfinished
  tag at the end is left out, the browser closes the open ones), a document is rendered and sanitized like the
  answers, a diagram is drawn by the engine only when the text written so far parses (at most once a second, one at
  a time). A React app or code shows its source growing, highlighted line by line, and appears when it is published.
  The frame is changed in place with our own morph routine (interface/js/utils/dom_morph.js), never reloaded, so it
  does not flicker; it follows the end of the text unless the user scrolled up, and never takes the focus. At most
  four renders a second, fewer when a render is slow (four times its cost, at most one every two seconds). Ollama
  sends nothing of a tool call until it is whole: there the clock and the fenced-block text stay as before.

  Live versions (artifact_push.js, live_versions.py). An open viewer listens to GET /api/artifacts/{id}/live, so it
  learns of a new version the moment it is saved: by the assistant, by the user's own edit in another tab, or by a
  member of a shared artifact. A page, a document or an SVG picture then changes in place: the engine tells whether
  it may (GET .../page: no scripts in a page, no other file changed, not too large), and the page morphs itself with
  the same routine (the runtime bridge's "morph" command, runtime/bridge_live.py), keeping its scroll, its focus and
  what was typed; what changed glows for a moment (not with reduced motion). When the user is typing in a field of
  the page, a "New version 4 · Update" chip appears instead, and the page waits. Until Update the header names the
  version the page still SHOWS ("v3 of 4", state.held; its next arrow shows the new one), the Code view and Copy
  read that version, the live region says "New version 4" once and no "Updated to v4" is said; Update moves the page,
  the header ("Version 4" announced) and the change note together. Dismiss hides the chip only. A React app, a page
  with scripts, other changed files or any failed morph reload the frame as before. The editors (document,
  spreadsheet, …) keep their own "a new version is here" question.

  Theme (artifact_theme.js, runtime/bridge.py). The frame follows CarlEgid's own theme (Settings: light / dark /
  auto), not the system's: Chrome answers prefers-color-scheme inside a frame from the system, whatever the
  <iframe>'s color-scheme (measured, Chrome 159). The frame's address carries "#carlegid-theme=light|dark" in its
  fragment (never sent to a server; none for auto), so the bridge, the page's first script, sets data-theme on
  <html> before the first paint (every kind's tokens read it: kinds/theme.py, office.css); once the styles are in it
  also rewrites the page's OWN prefers-color-scheme rules (inline and same-origin sheets; the original text kept) and
  sets color-scheme when the page offers both, and fires the window event "carlegid-theme" (the Mermaid kind draws
  again). A change of theme with the artifact open reaches the page as the bridge command "theme" (with its nonce, to
  the frame's origin, as "morph"); "auto" undoes everything, so the page follows the system as before. A page whose
  <html> names its own data-theme keeps it; a page's script that reads matchMedia itself still sees the system's (it
  may listen to "carlegid-theme" and read data-theme). The page gains nothing: two words, about its own look. The
  miniatures and a share link's frame get the theme in their address too.

  Reload (artifact_restore.js). Reloading the page brings back the artifact open beside the chat, in its view
  (Preview or Code, an older version picked, full screen), when the tab shows the same chat again. It is kept in the
  tab's sessionStorage, never in the address bar or the history: only {chat, id, mode, version, fullscreen}, no key
  and no frame address (a page address carries its capability key, §2). An artifact that is gone, or that this
  account may no longer open, is dropped without a word; so is the entry when the tab opens another chat first. The
  artifacts page's full view and a share link's view are not kept. Closing the panel forgets it.

  Compare versions (artifact_visual_diff.js, visual_diff.py). In the Code view's Changes bar, "Compare visually"
  shows two versions of a page, a document, a picture or a dashboard as pages, with what was added (green), removed
  (red, dashed) and changed (amber) outlined. Side by side scrolls both together; Overlay shows the new page with the
  removed parts put back, faded, where they were. Previous / next change (also J / K) brings each one into sight. The
  engine cuts each page into its visible blocks (paragraphs, headings, list items, rows, pictures, buttons, shapes),
  aligns them and marks them in the pages' own HTML; the frames run no script and load nothing from outside. Notes
  say when the styles changed too or when the page runs scripts (the comparison then shows what it holds before they
  run). The line-by-line source diff stays one click away ("Source changes").

  Select an element (artifact_pick.js, element_target.py). On a page, React app, document, picture, dashboard or
  design the user may change, the header's "Select an element" button turns on a select mode in the page: hovering
  outlines an element, a click (or Enter) picks it, the arrows move to its parent, first child and siblings, and
  Escape leaves; nothing of the page runs meanwhile. A small card then asks "What should change in it?", and the
  request goes to the artifact's chat with the element: a CSS selector that matches it alone (its id, or a path of
  :nth-of-type steps), its tag, and an excerpt of its HTML and text. The turn's note tells the model to change that
  element only, by its selector or by an exact-text edit, and to leave the rest as it is. The page gains nothing: the
  bridge only answers its own frame, with the nonce, and the interface checks and cuts what it sends.

  Run (artifact_run.js, engine/assistant/artifacts/run/, routes/files/artifact_run.py). A code artifact in Python
  (snippet.py) or JavaScript (snippet.js / .mjs) has a "Run" button in the header. The code runs in the browser,
  offline, and an output drawer opens at the bottom of the viewer: what the code prints (errors in red, a Python
  traceback without Pyodide's own lines), the value of the last line, every matplotlib figure as a picture (with
  Download), the time it took. Stop ends the run at once; Ctrl+Enter in the drawer runs again, Escape closes it, its
  top edge resizes it (drag or arrow keys; the height is remembered). "Insert into the chat" puts the output, fenced,
  into the message box of the artifact's chat (or of the chat beside it): nothing is sent by itself. Copy and Clear
  too. Nothing runs without the click.
  - Python is Pyodide (CPython in WebAssembly), served from a LOCAL copy, never from a CDN: the owner fetches it once
    with `python scripts/install/fetch_pyodide.py` (the pinned release 314.0.8 from GitHub, about 340 MB, refused
    unless its SHA-256 is the one recorded in run/pyodide.py; the core files and numpy, pandas, matplotlib, micropip
    with what they need, every package checked again against the release's own lock file, about 31 MB kept in
    <data_dir>/pyodide/314.0.8/, left out of the backups; --all keeps every package of the release). The engine only
    serves those files as static bytes (/a/_pyodide/314.0.8/<file>, immutable); nothing of them runs in Python.
    Without the copy the drawer says so and shows the command; JavaScript runs without it. A package the code imports
    is loaded from the same folder; micropip cannot reach PyPI (no network).
  - Where it runs: the interface frames /a/_run/runner.html (on the artifacts origin when it is on) in an OPAQUE
    sandbox (allow-scripts only, and the policy's own sandbox): it has no origin of its own, so it reaches neither the
    interface, nor an artifact's page, nor the artifacts origin's storage. The runner makes a Web Worker from a blob
    (it inherits the runner's policy), so the page itself never freezes. The policy allows the scripts of /a/_run/ and
    of the Pyodide folder, WebAssembly and eval (Pyodide's loader needs both; only the worker evaluates the code), and
    connections to the Pyodide folder ONLY: the code can fetch nothing else, open no socket, load no other script and
    frame nothing (measured in Chrome: fetch, pyfetch and importScripts to any other address fail). Messages are
    checked both ways: the interface takes them only from that frame's window with its nonce, a picture only as
    base64 PNG; the runner caps the text (1 MB) and the pictures (24, 8 MB each).
  - Limits (interface.artifact_run_seconds, default 60, 5-600; interface.artifact_run_memory_mb, default 1024,
    128-4000): Python reads an "interrupt buffer" while it runs, and CarlEgid's answers KeyboardInterrupt once the run
    is over its time or its WebAssembly memory over the limit ("Stopped: over 1024 MB of memory"); code that swallows
    it, and any JavaScript, meet the runner's hard stop a moment later, which ends the worker (and the interface
    removes the runner a few seconds after that if it does not answer). JavaScript's memory is bounded by the browser
    only. The worker stays loaded between runs of the same language (Python is loaded once, about 1 s; each run gets a
    fresh namespace) and is ended after a limit or a Stop.
  - Cell mode (a CodiCEBook's browser kernel, §5 notebook): the same runner and worker, with "warm" and "cell"
    messages: the namespace persists between cells, display() / clear_output() / figures arrive as checked MIME
    bundles (16 types, 8 MB, 64 per cell), a time limit stops only the cell and keeps the worker, the text is cut once
    at 1 MB. The runner page carries the list of importable modules (run/pyodide.py contents(): only the wheels present
    in the local copy), so a missing one is named before Pyodide tries the network.
  - Kept to code artifacts the viewer may open; a page's own scripts are untouched (they still run in the page's own
    frame, as before).
  - The code page's own Run button (2026-12-16, §5 code, §4 "(run)") uses this same runner through the bridge
    (artifact_page_run.js: one runner frame per open page, ended with it) and writes the output under the code; the
    header's Run and its drawer stay as they are.

  Settings (config/settings.yaml, interface:): artifact_live_preview (true) shows the live preview;
  artifact_live_push (true) keeps open viewers up to date and changes the page in place. Both only change what is
  shown, so they are on by default; false brings back the clock and the full reload. artifact_run (true) shows Run on a
  code artifact (it only acts on the user's click, so it is on; false: no button, and /a/_run/ and /a/_pyodide/
  answer 404), with artifact_run_seconds (60) and artifact_run_memory_mb (1024).

## 8. Off / on

The section itself is ON (an owner request, additive: nothing changes in chats until an artifact is made). The `ask`
capability and every connector of the `connectors` capability are OFF until the owner allows them per artifact. Every module small (<= 600 lines), English, tested.
The merge of saves made at the same time (§1) is ON: it is a fix of a data loss. The one-click Fix (§7) is ON
because it only runs when the user clicks it; interface.artifact_fix_attempts: 0 turns it off. Run (§7) is ON for the
same reason (interface.artifact_run: false turns it off); Python needs the one manual download of Pyodide.
The notebook kind (CodiCEBook, §5) is ON (`interface.notebook`): it shows and edits a file and runs nothing, so it adds
no capability that needs consent; false hides its tile and refuses to create one. Running its cells on this machine
(`interface.notebook_kernel`, §4 kernel) is OFF: it runs code, so the owner turns it on after a live check, and even
then each notebook runs only after he turned on its own "Run cells" switch, off by default (docs/OFF_FEATURES.md). Its run records (provenance, §4 kernel)
ride on that switch: only a kernel that runs records anything (`interface.notebook_run_records`, 0 = none).
Running its Python cells in the viewer's browser (`interface.notebook_browser_kernel`, §5 notebook) is OFF: nothing
runs on this computer and only a click runs a cell, but it is a new way to run code, so the owner turns it on.
The assistant inside the notebook (`interface.notebook_assistant`) is OFF: it sends the code around the cursor to
the completion model and shows text the model invented, so it is the owner's choice.
A notebook's own packages (`interface.notebook_environments`, §4 kernel) are OFF: a build downloads code written by
others, so it is the owner's choice, and each list still needs his approval; off, the kernel runs in the agent's
environment read-only as before (a cell's `!pip install` is refused either way).
Julia and R cells (`interface.notebook_julia_r`, §4 kernel) are OFF: they run code through the same kernel switch,
so the owner turns them on after a live check (Julia, IJulia, R and IRkernel are installed by him).
Comment answers (engine/assistant/artifacts/comment_answer.py) are ON (`interface.artifact_comment_answers`): they
run only when an editor addresses a comment to CarlEgid by hand. Bounded: one model call per comment, no tools, only
the artifact's own text can change (the edits are applied by CarlEgid's code, never run), at most 4 answers a minute
per artifact and person and 30 an hour per artifact, one at a time per thread, the comment and the artifact's text
fenced in the prompt as data. A commenter who cannot edit only notifies the assistant, as before. Each answer is
recorded (artifact_comment_answers, main migration step 38) so the thread links the reply to its version after a
reload.

Proactive artifacts (engine/assistant/artifacts/proactive.py), two parts:
  - "Keep in the Showcase" is ON (`interface.artifact_answer_offer`): a button under every saved answer of at least 1200
    characters or 30 lines (interface/js/components/artifact_offer.js). One click makes the answer an artifact of the
    chat (POST /api/conversations/{id}/messages/{message_id}/artifact, the caller's own chat only): one fenced block
    that is most of the answer becomes its kind (a diagram, a page, an SVG, code...), a table alone a spreadsheet,
    anything else the whole answer as a document; it opens in the panel and its card is saved on the answer, so a
    second click opens the same artifact. It only acts on the user's click.
  - CarlEgid making the artifact by itself is OFF (`interface.artifact_proactive`) until its trial says it helps. On,
    a request that does not name an artifact but asks to MAKE something long and self-contained (a verb such as
    "write", "scrivi", "prepara" + a report, a letter, a guide, an essay, a flowchart, a web page, a table, slides; no
    word asking for something short, no "how do I write...?", never a coding or plan turn) becomes an artifact turn
    like a named one, with one line in its note ("This is long, self-contained content: write it as an ARTIFACT").
    "due pagine" is a length (a document), "una presentazione" without a slide word an introduction (left alone).
    Trial gpu-artifact-proactive (scripts/trials/trial_artifact_proactive.py): a words part (10 long requests of 5
    kinds, 12 short questions, chats and coding requests) and 16 live chats on its own staging copy; adopt when at
    least 8 of 10 long requests make the expected kind and no short one makes any. The trial plan's five hours are
    full, so it runs only when named (`run_all.py --only gpu-artifact-proactive`).
  - The four newer kinds are proposed too only with a second switch, OFF (`interface.artifact_proactive_more_kinds`,
    and `interface.artifact_proactive` on): a request that names one with a making verb ("fammi una mappa
    concettuale", "create a calculator"), or that asks for what the kind is for: a topic to schematise or organise (a
    concept map), a history with its stages or dates (a timeline), a calculation to redo with other numbers (a form),
    tasks to plan or organise (a board). An older kind the request names keeps it ("a report on the history of X
    with its dates" stays a document), except a page, whose web word is then the topic ("plan the tasks for launching
    our website" is a board). Off, the routing is exactly the one before (a test compares every request of the trial
    sets). Trial gpu-artifact-proactive-more (`trial_artifact_proactive.py --more-kinds`, `run_all.py --only
    gpu-artifact-proactive-more`): 12 long requests of the four kinds, the 10 older ones keeping their kind, 18 short
    ones left alone, then 18 live chats with both switches on; adopt when at least 10 of 12 make the expected kind
    and no short one makes any. Not run yet.
  - Answer now, AppliCE later, OFF (`interface.artifact_answer_first`, engine/assistant/artifacts/answer_first.py):
    a turn that makes a new AppliCE (named, chosen in the composer or proactive; never a change of the open one)
    first shows a short answer as a message of its own: a template line at once (what is being made, that it appears
    here, that the user can keep writing), then a gist of one or two sentences from one no-tool call, shown only when
    it has no number, name, quote, link, list or question the request does not have; a request about news gets the
    template alone. The AppliCE is then built by the turn's own loop, exactly as with the switch off plus one note,
    under the same model ticket; its card comes when it is ready. A message written meanwhile is queued as in any
    turn and its note puts the change into the AppliCE (before publishing, or as an update of it); Stop stops the
    build. The paired phone's replica sends the short answer at once and "I made the AppliCE ..." at the end. Off, the
    turn is byte-identical (the trial's requests replayed against the turns recorded before the switch). Trial
    gpu-artifact-answer-first (scripts/trials/trial_artifact_answer_first.py, `run_all.py --only
    gpu-artifact-answer-first`, about 65 minutes, capped at 110): 10 requests on two staging copies, off then on.
    Not run yet.

Checked end to end on a staging copy (2026-12-01, docs/research/2026-12-01-artifacts_media-staging-checks.md), slow
tests run with --run-slow: tests/interface/test_artifacts_staging.py (every kind in the viewer's frame offline, React
compiled at publish, the office kinds through LibreOffice and back, the home page and the composer's menus, the
artifacts origin's cache; CARLEGID_TESTS_VOICES=1 adds a Piper and a Kokoro synthesis) and
tests/interface/test_artifact_collab_staging.py (roles, removal, fixed-version link, Save a copy, embedding, the
change highlight, folders, "Shared with you"; CARLEGID_MIGRATION_DB=<a copy> adds migration step 17 on a real
database). Left to the owner's eyes and ears: the panel's look and the voices' sound.
Checked live in a real browser on a staging copy (2026-12-13; the features of §7 framed from the artifacts origin, light
and dark, 1400 and 390 px wide): every kind, live versions, Compare visually, Select an element, Fix, saves at the same
time, Run, the quiz, the MP4 export and its AI mark, comments, Open as artifact. Found and fixed there: the interface's
service worker read on an artifact's live stream after its page closed (the seventh artifact opened hung: it now
leaves /api/ and /a/ alone), an error thrown while a page loaded never reached the error bar (so neither did Fix),
Compare visually scrolled the whole interface, the outline of Select an element stayed after a pick, the title went
out of sight beside the tools, a time limit left a traceback in the console, a finished quiz reopened on its last
card and took the focus. Each has a regression test in tests/interface.
Left from that check and fixed after it (tests/interface/test_artifact_live_check_browser.py): the header said v4
while the page, held by the "New version 4" chip, still showed v3; the frame followed the system's theme instead of
CarlEgid's; Delete sat in the middle of the "…" menu; a reload of the page closed the open artifact (§7 "Live
versions", "Theme", "Reload").

## 9. One document editor: the canvas documents (2026-12-13, removed 2026-12-14)

The chat had two editors for a text written together with CarlEgid: the old canvas document (the canvas_document
tool, its own store and panel) and the document artifact. The owner approved unifying them in this order: switch the
canvas off (2026-12-13, `interface.canvas_documents` false), copy every canvas document into a document artifact,
remove the old code (2026-12-14).
  - Removed: the canvas_document tool, the canvas store, the /api/canvas routes, the editor in the side panel, the
    canvas section of the turn's prompt and the setting `interface.canvas_documents` (an overlay that still sets it is
    read without it: engine/core/settings/retired.py RETIRED_KEYS). A recording's notes are written straight into a
    document artifact of the chat (the recording keeps its `artifact_id`).
  - Kept, so an installation that updates from a version before the copy loses nothing: the canvas tables (never
    changed nor deleted, so a previous version of CarlEgid still opens them), main migration step 38 (canvas_artifacts)
    and the copy itself (engine/assistant/artifacts/canvas_migration.py), a background step of every start-up that
    costs two small queries when there is no canvas document. Each canvas document becomes ONE document artifact of
    the same account and the same conversation, every kept version in order as an artifact version (author kept, label
    "Canvas version N · date"). A text that is one whole code fence keeps its fence.
  - A canvas document's preview in a chat of before (a tool result, a recording's notes) opens the artifact it was
    copied into: GET /api/artifacts/canvas/{id} answers its `artifact_id` (null when there is none the caller may
    open; interface/js/components/canvas_retired.js says "Document not found").
  - Idempotent: the table canvas_artifacts records each document's artifact and the last canvas version copied,
    written after every version. A second run copies nothing; a canvas version written later (by the previous version
    after a downgrade) arrives as a new artifact version; a copy the user deleted is not made again; a run cut in the
    middle resumes where it stopped. Tested on a fake database with several documents, a second run, a later version,
    a deleted copy, a failure halfway and odd content (a fenced text, an empty one, markup, control characters, a
    300-character title): tests/unit/assistant/artifacts/test_canvas_migration.py.

## 10. Phones, keyboard and screen readers (audit of 2026-12-13)

Every artifact control checked with the keyboard alone, a screen reader's view (names, roles, live regions), the
light and the dark theme, reduced motion and a touch screen 360-430 px wide. Found, and fixed:

| Check | Before | Now |
|---|---|---|
| Focus after a header action (version arrows, Preview / Code, chat, select, full screen) | lost: the header is drawn again | kept on the same control; a control that became disabled passes it on (artifact_access.js) |
| Version shown | silent | announced in a polite live region ("Version 2"); while the "New version" chip waits, the header names the version the page shows and the region says "New version 4" once |
| Preview / Code, the visual comparison's layout | two Tab stops, no arrows | one Tab stop in the header; the arrows move and choose |
| Download, More actions | no sign of a menu | aria-haspopup="menu" and aria-expanded; Tab closes the menu and goes on, Escape gives the focus back; Delete last, after a separator (End reaches it) |
| Version history, comments | opened with the focus left behind; Escape closed the whole panel | named regions; the focus goes in, Escape closes the pane first and the focus comes back to More actions |
| History buttons | "View", "View", "View"... | "View version 3", "Restore version 2" |
| Share dialog | a choice drew it again and lost the focus | the focus stays on the choice |
| Touch targets | 26-35 px (arrows 26, tools 32, Preview / Code 28) | at least 44 x 44 px on a touch screen (pointer: coarse), share dialog and comments included |
| Phone width | full screen, but under the notch | a full-screen sheet clear of the safe areas, panes full screen, 16 px fields (no zoom on focus) |
| Focus ring | the header's tools; elsewhere the browser's default (none on the menu items) | on every control of the panel, its menus, the chat card and Open as artifact; Highlight in forced colours |
| Reduced motion | the progress bars only | no transition or animation anywhere in the artifact UI |
| Contrast | not measured | at least 4.5:1 for title, subtitle, version label, segments and the primary tool, in both themes |

Already right and kept: the panel is a named region, the resize handle a separator with arrow keys, full screen
keeps the focus inside, Select an element works with the arrows, Enter and Escape, the comments panel is a named
region with labelled boxes and a live status (§4), the one-click Fix is a labelled button.

Automated: tests/interface/test_artifact_access_browser.py (headless Chromium on the real modules and style sheets:
the keyboard paths above, names, 44 px targets at 360 and 430 px, the full-screen sheet, no motion, contrast in both
themes). Left to a real device: a screen reader's actual speech (VoiceOver, TalkBack), the safe areas of a phone with
a notch, and the page inside the frame (its content is the artifact's own).
