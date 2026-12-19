# Visible complexity, measured (UX-1)

Status: built (2026-12-19). The owner approved P1-P4 on 2026-12-19: new installs start in the Settings view
**Simple**; his own install keeps the `full` profile and starts in **Expert**. The chat bar (the composer) is outside
the work: it is not changed in any way. No setting changes value and no feature is removed.

## How it is measured

`python scripts/dev/ux_complexity.py [--profiles full minimal coding] [--json]`. For each `features.profile` it starts
an isolated engine in its own process, with a temporary data folder, Ollama pointed at a closed port and no live
engine touched. That engine answers the page's `/api/` calls in-process. The interface is served from the checkout on
a free local port. Every other address is refused, ports 8770-8789 above all. The page runs in headless Chromium
(Playwright's installed headless shell; nothing is downloaded), in a 1366 x 768 window, in English, with the first
start's one-time steps (appearance welcome, model guide) marked as seen.

A **control** is anything a person can press or type into: buttons, links, fields, selects, switches, tabs, menu
items. The first screen counts what is visible inside the window. Settings counts every visible control of the
Settings dialog, including the ones below the fold, once with the toggle on Expert and once on Simple. The counts are
what a person meets. They are not a usability score: that is UX-2's job (sessions with SUS and SEQ).

## The numbers

Two runs per profile, before and after. The first screen and Settings move by a few controls between runs, because
some parts load asynchronously: the ranges are shown, and they are the noise.

| Profile | Features that run | First screen, before / after | of which: sidebar / composer / top bar | "More" list | Settings, Expert (= before) | Settings switches (off) | Settings sections | Settings, **Simple** | Simple sections |
|---|---|---|---|---|---|---|---|---|---|
| full | 18 | 48-53 / 48-53 | 22 / 23-24 / 5-6 | 10 | 230-233 | 47 (19) | 44 | **45** | 13 |
| coding | 4 (core, coding, knowledge, memory) | 50 / 50 | 22 / 21 / 6 | 10 | 144-146 | 28 (12) | 28 | **43** | 9 |
| minimal | 1 (core) | 47 / 47 | 20 / 21 / 5 | 8 | 120-122 | 13 (12) | 25 | **43** | 9 |

Simple counts the closing card ("31 more sections in Expert: Show every setting") and the two summary lines of P4 (in
`full`; `coding` and `minimal` have no News sources); the toggle itself sits in the dialog's header, outside the
counted body. Expert shows the Settings of before: the same 230-233 controls. The first screen does not change (the
48-53 of `full` is the asynchronous noise measured before the work too): see P1 below for why. Simple gave the same
count in both runs of each profile.

The largest Settings sections in `full` (Expert): Native connectors 53 controls, News sources 27, Interface 16,
Limited network of the sandbox 16, Steering 14, Chat channels 13, Nightly batch jobs 10. In Simple, Native connectors
and News sources are one summary line each.

## What was built

- **P1, the profile's marks.** Building it showed that the entries named in the proposal are not leaks. Channels (the
  team channels), Gallery, Model Arena and Model Hub are pages of the `core` feature (their routes are `core` in
  `engine/app/features.py`): they work in `minimal`, so marking them would have removed working pages. Every More
  entry whose page belongs to a feature already carries that feature's mark; a test now keeps it so
  (`tests/interface/test_ux_simple_view.py`, every new entry must be sorted there). What P1 adds: a More group whose
  entries are all set aside (not this account's, a feature out of the profile, switched off) goes with its title.
  Before, only the `hidden` attribute counted, so a network user saw an empty "Training and models" title. The
  first screen is therefore unchanged in every profile (`full` 48-53, `coding` 50, `minimal` 47).
  Left for the owner: the Agents-W, Agents-L and WEB pills, which the proposal counted in the top bar, live in the
  chat bar's row, so they were not touched. Agents-W's own routes (`/api/mcp-web/*`) belong to the `mcp` feature,
  but its switch and its count (`/api/system/mcp-web`) are `core`, so it is not clearly a leak either.
- **P2, a switch that is off stays out of More while it is off.** `GET /api/config` sends `switched_off`, the More
  entries whose own setting is off (`engine/api/settings_view.py`): today the API monitor while
  `integrations.openai_api.monitor_size` is 0. The entry is set aside (`data-switched-off`, `css/sidebar.css`), its
  setting stays where it is, and the command palette still finds it, marked "switched off in its setting". With the
  shipped settings it hides nothing: no other More entry leads only to a feature that its own setting switches off
  ("To do for you" already hides itself when `data.user_actions` is off).
- **P3, Simple / Expert.** A two-way toggle at the top of Settings, beside the search box, remembered per browser
  (`localStorage` `carlegid.settingsView`). Simple shows General, Updates, Appearance, Interface, Voice, Security,
  Folder permissions, Backups, Health, Models and engines, Models, plus the folded lists of P4; a card at the end says
  how many sections Expert adds and switches to it. Expert shows everything, as before. The Expert sections stay in
  the page (set aside by a class), so the command palette keeps learning every heading. Settings shows Expert by
  itself, for that opening only (the stored choice stays), when a search matches a setting that Simple sets aside, and
  when a link opens Settings at a place outside Simple: the command palette's sections (`revealInSettings`) and any
  caller that scrolls Settings to its place at the opening ("Manage connectors" in the chat bar's menu and in an
  AppliCE's connect dialog, whose code is unchanged).
- **P4, long lists folded in Simple.** Native connectors and News sources show their heading and one line
  ("52 connectors, 0 on", "10 sources, 10 on") with "Manage", which opens the full list in place.

### How "a new install" is told (the first view)

A browser settles its first view once, at its first page load after this version, when the engine's config arrives
(`interface/js/state/settings_view.js`), and stores it. It is **Expert** when any of these holds:

1. the browser already held CarlEgid's state when the page loaded: any `localStorage` key starting with `carlegid.`
   except the sign-in ones (`carlegid.localProof`, `carlegid.sessionToken`, `carlegid.oidcPending`), read before the
   page writes anything (`main.js` imports the module first);
2. the engine says the install is in use: `GET /api/config` `settings_view` is `"expert"` as soon as the chat
   database holds one message, of any account (`engine/api/settings_view.py`);
3. the engine is older and does not send `settings_view`.

Only a fresh browser on a new install starts **Simple**. A non-empty `config/settings.local.yaml` is not used as a
sign: the installer (`scripts/install/setup_carlegid.py`) and the container (`seed_settings.py`) always write it, so
it would make every install look old. The owner's install has chats and its browsers hold CarlEgid's state, so it
starts Expert on both counts.

## How the gain is checked

- The script again, on all three profiles, with the run-to-run range above as the noise.
- The UX-2 kit (`docs/documenti_di_piano/KIT_USABILITA.md`): its "find a setting" task (time and SEQ) and the SUS
  score, with Simple and with Expert, on the people the owner invites.

## What the owner may still decide

1. Whether the Agents-W / Agents-L / WEB pills of the chat bar should follow the profile (P1 left them alone).
2. Which sections belong in Simple (the list above is the proposal's, with "Models and engines" next to "Models").
