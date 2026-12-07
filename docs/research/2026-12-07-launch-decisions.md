# Launch report of 2026-12-07: decisions, what was built, verifications still to run

Source: the launch report `docs/RELAZIONE_LANCIO_CARLEGID_2026-12-07.md` (11 points, Italian). Each point was compared
with the checkout at `11b0a782f` (G:001.0621 plus the merges of 7 December). Owner's limits for this phase: no tests
or benchmarks were run; the repository stays private ("per ora il repository resta privato sarò io a decidere"); the
channel of distribution and any public service are the owner's decisions.

## Decisions

| # | Point | Decision | Why (evidence) | Done when (observable) |
|---|---|---|---|---|
| 1 | Release candidate, package contents | **complete** | Release archives already use `git archive` of a commit (scripts/release/package_manifests.py), but the version came from the working tree and no file named the commit; the Docker image copies the working tree (`COPY . .`) behind a denylist that missed `config/settings.local.yaml.bak-*` and `.claude/`; the 17 tracked `auth.json` of the eval harness were all `{}` | `RELEASE` beside `SHA256SUMS` names version and commit, the version is the archived commit's; the image and git never take local settings copies, worktrees or harness auth files; the release candidate is G:001.0622 at one commit |
| 2 | Install, update, recovery | **complete** (channel: owner) | Rollback was code-only (`git reset --keep`), no snapshot before a schema migration, an empty `allowed_signers` was silent in the installer, the updater and the CLI; the updater needs a git clone of the private repository | A migration first copies the database to `data/backups/pre_migration/`; "Going back by hand" covers code and data; with no release key every path says "Release signature: not checked"; the channel (private clone, archives, brew/winget) waits for the owner |
| 3 | Validity of the proof of a patch | **implement** (done) | `runs.py` served the proof's state stored at delivery; the chat card said "as they are now" | The Run page, its export and the diagnostic bundle compare the proof's tree with the files when read: an edit after the delivery (by hand, a rejected hunk, a later turn) shows "stale"; the chat card says "at delivery"; `delivered_state` keeps the delivery's state |
| 4 | Small models, clients | **implement** (denials on, format note off) + docs | T54: a 4B model kept an earlier "reply only OK" (3 of 4 runs) and re-proposed a denied write through another tool; a denial left no memory (only grants are stored); client differences were spread over docs/CLIENTS.md sections | A write denied on a file is refused without a new dialog when another tool tries the same file or command in the same turn (`agent.denial_memory`, on); an expired one-turn format is named in the turn note (`agent.one_turn_format_note`, off until the T54 re-run); docs/CLIENTS.md has one table of what each client supports |
| 5 | Defaults for the launch users | **implement** (invites) / **defer** (doctor additions) | `server.registration_invites` was false: from the LAN anyone could sign up; the doctor already warns on open sign-up and shows the isolation backend; it has no check for a busy GPU, a denied permission or a blocked update, and its bundle cannot be previewed | An account from the network needs the owner's invite code by default; the doctor additions and the bundle preview are planned, not built |
| 6 | Delivery of a patch as the "wow" moment | **complete** (one step) / **defer** (rest) | Per-hunk accept / reject existed only behind the verification card; the delivery report had none | The delivery report has "Review the changes" (accept or reject per hunk or file), and a rejected hunk turns the proof "stale" (point 3). Deferred: symbols beside files, a "what is missing / how to resume" block for blocked turns, before/after screenshots |
| 7 | Reproducible workspace, git flow | **verify only** | Per-chat worktrees, bubblewrap by default, a per-run Podman/Docker backend, `forge_pr` drafts asked on every call and the bot's draft PR behind the owner's click already exist | Nothing new; a per-session container only if a platform without bubblewrap is in the launch |
| 8 | Time to the first valid patch | **verify only** (measure first) | The Run page splits waiting, prefill, decode, tools and overhead (C4); fast / normal / deep effort and verification levels exist; GPU waits are named | The benchmark plan below; no C++ / Rust before a dominant, repeatable cost is measured |
| 9 | Fine-tuning path | **verify only** | Dataset, VRAM plan, resumable runs, comparison with the base on the frozen set (0621), GGUF export and `ollama create` exist; INF-9 (merged) evaluates QLoRA runs again in bf16 | "Use in a project" (assign the exported model to a chat or project) is the one missing step: deferred; FSDP / DeepSpeed deferred (one GPU) |
| 10 | Artifacts for daily work | **defer** | XLSX made by the artifact kinds keeps formulas with no cached values (`fullCalcOnLoad`), so readers that do not recalculate see empty cells; no preview before an edit or an export; bundles only for design and slides | Planned: cached values written for the formulas CarlEgid makes, an export preview, a general bundle; none blocks a coding launch |
| 11 | Knowledge, collaboration | **verify only** | Search re-checks groups and the collection gate on every turn (revocation applies to indexed sources); refresh is incremental; citations exist. Channel attachments and shared chat links are copies and keep what they quoted | Decide whether a revocation must also hide earlier quotes in channels and links (owner); no code before that |

## Built in this phase (commits on carlegid-main)

- `f5ebe1cc3` the proof of a patch checked again when read (point 3).
- `c6e1a54e5` release archives traceable, the Docker / git exclusions, invites by default, hunk review from the
  delivery report, the client table (points 1, 4, 5, 6).
- `203ecfd7f` one-turn reply formats (point 4, off).
- Branches of this phase merged before the release: the pre-migration snapshot and the signature notice (point 2),
  the denial memory (point 4).

## Verifications to run later (not run in this phase)

Unit and integration tests (CPU, no model):

1. Proof: `served_view` with a proof whose tree matches (state current, rechecked, delivered_state kept), after a file
   edit (stale), with no `proof_root` (unknown), and that `proof_root` never appears in the served view, the export
   or the bundle; the routes run the recheck off the event loop (tests/unit/api for runs).
2. Run page JS: `proofRows` says "as they are now" only for a rechecked proof, "at delivery" otherwise
   (tests/interface).
3. Release: `package_manifests.py --archives --commit <older commit>` names the older commit's version and writes
   `RELEASE`; SHA256SUMS still passes `sha256sum -c`.
4. Invites: the tests that sign up from the network without a code (tests/unit/api/test_invite_routes.py and the
   auth tests) now set `registration_invites: false` explicitly or expect the refusal; the doctor's `open_sign_up`
   is ok by default.
5. Denial memory: deny `write_file a.txt`, then `run_shell "echo x > a.txt"` in the same turn is refused with no
   dialog; a new user message clears it; `agent.denial_memory: false` is today's behaviour.
6. One-turn format: `fixed_format` on English / Italian phrases, lasting phrases never noted, the note absent when the
   setting is off or the current message asks a format again.
7. Pre-migration snapshot: a database at version N migrated to N+1 leaves `pre_migration/<db>-vN-to-vN+1-*.sqlite`
   readable by the version-N code; no snapshot for a new database or when nothing is migrated; at most 3 kept.
8. Signature notice: installer, Settings > Updates and `carlegid update` print the "not checked" line with an empty
   `allowed_signers`; nothing changes when a key is present.
9. The full suite (`pytest tests`), the structure and line-limit tests, `extract_i18n.py --check`,
   `off_features.py --check`, the OpenAPI contract.

Live checks on a staging copy (ports 8783-8785):

10. A coding turn on a real repository: deliver, reject one hunk from the delivery report, open Run details: the
    proof is "stale"; accept all again (undo the rejection): back to "current".
11. The T54 client matrix with `agent.one_turn_format_note: true` on qwen3.5:4b and 9b (S1 gone, no lost format).
12. An update from G:001.0621 to G:001.0622 and back by hand with the pre-migration snapshot.

## Benchmark plan for a claim against OpenHands (not run)

Protocol: docs/BENCH_OPENHANDS.md (equal-conditions round), results into docs/CLAIMS.md only when pre-registered.

| Item | Value |
|---|---|
| Tasks | the v2 suite (`run_coding_bench.py --suite v2`), every task, one attempt, hidden checks of the suite |
| Model | `qwen3.5:9b` through the same Ollama for both, the same context length (`OLLAMA_CONTEXT_LENGTH`, at least 22k) |
| Hardware | the reference machine: RTX 3070 Laptop 8 GB, 61 GB RAM, nothing else on the GPU (the bench refuses a busy GPU) |
| Versions | CarlEgid G:001.0622 at its release commit; OpenHands Agent Canvas 1.46.0 / openhands-sdk 1.64.1 (pinned in the label) |
| Budget | each task's time budget from `task.yaml`; no retries; the critic off; CarlEgid's verification at its default level |
| Metrics | tasks resolved (hidden checks) with 95% intervals and a paired McNemar test; median and p95 time to the first valid patch (from the Run page phases for CarlEgid, from the SDK events for OpenHands); peak VRAM and RAM; tokens in and out; for CarlEgid also the share of deliveries whose proof is "current" at the end |
| Pre-registration | the hypothesis, the primary metric (resolved rate) and the minimum effect written in eval/ before the first run |
