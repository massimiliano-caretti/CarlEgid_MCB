# The update notice (FEAT-2): method and measurements, 2026-12-01

FEAT-2 left one piece besides signed releases (SEC-4, done elsewhere): an update notice in the interface. Before
this change, `updates_settings.js` asked GitHub only when the button was pressed, and nothing else in `interface/js`
called the update check.

## What was built

- **The setting.** `updates.notify` (`config/settings.yaml`, the `UpdatesSettings` dataclass) is off by default,
  because it contacts GitHub. Settings > Updates has a checkbox, "Tell me when a new version is out". It calls
  `PUT /api/system/updates/notify {on}`, which writes the key into `config/settings.local.yaml` with
  `engine/core/settings/local_edit.py` (a copy of the old file is kept) and applies it at once, with no restart.
  `GET /api/system/updates` now also returns `notify`.
- **The daily check.** A system job, "Update check" (`engine/app/main.py`), looks every 15 minutes. With the setting
  off it returns at once and imports nothing. With the setting on, `updates.NoticeCheck.run_if_due()` runs in a worker
  thread (`asyncio.to_thread`), so git never runs on the event loop. It makes the same check as the button
  (`git fetch origin main`, saved in `data/run/update_check.json`), but only when the saved check is a day old
  (`notice_due`). The button's check counts as that day's check. A failed check also waits a day, because its error is
  saved with its time. An attempt that could not even be saved, such as on a full disk, is remembered in memory for a
  day. A clock moved back makes the check due once. Nothing is checked while the WEB button blocks the Internet
  (`net_block`).
- **The notice.** `GET /api/config` carries `update_notice` for the owner: `{version, head, behind}` when the saved
  check found a newer version for this version, otherwise null. It is null whenever the setting is off. It never
  makes a request of its own. The file is read again only when its mtime or size changes. `main.js` imports
  `components/update_notice.js` only when that field is set, and again on a later config refresh. The notice is a
  persistent toast (`role="status"`) with "Open Updates", which opens Settings and scrolls to Updates, and a close
  button. Closing it stores the remote head in localStorage, wrapped in try/catch, so a newer version shows the
  notice again. It sits in the toast layer and never touches the chat composer.
- **i18n.** Six new strings, translated in all ten languages. "Update check" (the job name) went into the start-up
  catalogs. The notice's and the Settings page's strings went into the `updates` page catalog, which
  `extract_i18n.py` PAGE_CATALOGS now also maps from `update_notice`. `extract_i18n.py --check` reports ok for every
  language.
- **Contracts.** `InterfaceConfig.update_notice`, `UpdateStatus.notify` and `NotifyBody` were added.
  `docs/openapi.json` was re-recorded and `interface/js/types/api.d.ts` regenerated. `docs/UPDATES.md` has a new
  section, "The update notice (optional)".
- **Not changed:** `integrations/cli/carlegid_cli/update.py`. After a CLI update the version changes, and the notice
  shows only a saved check made for the running version, so it disappears by itself.

## Measurements (minimal set, this laptop, busy with other agents)

| What | Before | After |
|---|---|---|
| Engine modules at a start with the lifespan and two turns (`scripts/dev/start_load.py --repeat 3 --modes turns`) | 1591 | 1591 |
| RSS of that start (MB, median of 3) | 240.2 / 241.8 | 241.6 |
| Seconds of that start | 6.8-11.6 (noise) | 7.4 (in the same noise) |
| Cost added to `GET /api/config`, setting off (`_update_notice`, best of 5 x 20,000) | 0 | 1.4 us |
| The same, setting on, no check saved | - | 28.9 us |
| The same, setting on, a notice shown | - | 59.4 us |
| Requests from the interface at start with the setting off | 0 | 0 (the module is not even loaded) |

A first version imported `engine/app/updates.py` when the jobs were registered, which added one module at start
(1592). The import was moved inside the job, behind the setting check, and the count went back to 1591. The end-to-end
`GET /api/config` medians (TestClient, 300 calls) moved between 2.0 and 5.4 ms from run to run with nothing
changed, so only the micro-measurement above is meaningful.

Scripts: `feat2_config_bench.py`, `feat2_micro.py` and `feat2_import.py` in the session scratchpad. The "before" start
was measured on a `git archive HEAD` copy.

## Tests

- `tests/unit/app/test_update_notice.py`: off by default and never asks; the daily throttle (once, then nothing for
  the same day, once more a day later; a check made with the button counts); a failed or unsaved attempt is not
  retried every tick; a clock moved back; the WEB block; the notice comes only from the saved check, for this version;
  the settings route writes `settings.local.yaml` (the test's own) and `/api/config` carries the notice; the engine's
  "Update check" job asks nothing when off and asks once when due; another device is refused.
- `tests/interface/test_update_notice_interface.py`: headless Chromium on the real module (nothing without a
  notice; shown once; closed stays closed for that version; a newer one shows again); `main.js` loads it only
  dynamically.
- These pass: `tests/test_structure.py`, `tests/unit/app/test_updates.py`, `tests/unit/api/test_updates_routes.py`,
  `tests/unit/api/test_openapi_contract.py`, `tests/interface/test_js_types.py`, `tests/integration/test_i18n.py`,
  `tests/tooling/test_language_tools.py` and the scheduler tests. `ruff check engine tests scripts` passes.

## Not done here

- No live check against a running instance. A real daily check runs `git fetch` against the private GitHub
  repository, and this wave kept to tests that make no network request. The owner can try it by turning the checkbox
  on. The first look comes 15 minutes after the engine starts, and after that GitHub is asked at most once a day. When
  a newer version is on `main`, the notice appears at the next page load or config refresh after that day's check.
