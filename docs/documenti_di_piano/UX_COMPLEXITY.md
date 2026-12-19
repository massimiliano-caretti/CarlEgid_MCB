# Visible complexity, measured (UX-1)

Status: a proposal for the owner. Nothing in it is built, and no default changes with it. The chat bar (the
composer) is outside the proposal: it stays byte-identical. The owner's own install keeps the `full` profile and
every control it has today.

## How it was measured

`python scripts/dev/ux_complexity.py [--profiles full minimal coding] [--json]` (2026-12-19). For each
`features.profile` it starts an isolated engine in its own process, with a temporary data folder, Ollama pointed at
a closed port and no live engine touched. That engine answers the page's `/api/` calls in-process. The interface is
served from the checkout on a free local port. Every other address is refused, ports 8770-8789 above all. The page
runs in headless Chromium (Playwright's installed headless shell; nothing is downloaded), in a 1366 x 768 window, in
English, with the first start's one-time steps (appearance welcome, model guide) marked as seen.

A **control** is anything a person can press or type into: buttons, links, fields, selects, switches, tabs, menu
items. The first screen counts what is visible inside the window. Settings counts every visible control of the
Settings dialog, including the ones below the fold. The counts are what a new person meets. They are not a
usability score: that is UX-2's job (sessions with SUS and SEQ).

## The numbers

Two runs per profile (three for Settings in `full`). The first screen and Settings move by a few controls between
runs, because some parts load asynchronously. The ranges are shown.

| Profile | Features that run | First screen | of which: sidebar / composer / top bar | "More" list | Settings controls | Settings switches (off) | Settings sections |
|---|---|---|---|---|---|---|---|
| full | 18 | 48-53 | 22 / 23-24 / 6 | 10 | 230-233 | 47 (19) | 44 |
| coding | 4 (core, coding, knowledge, memory) | 50 | 22 / 21 / 6 | 10 | 144-146 | 28 (12) | 28 |
| minimal | 1 (core) | 47 | 20 / 21 / 5 | 8 | 120-122 | 13 (12) | 25 |

The largest Settings sections in `full`: Native connectors 53 controls, News sources 27, Interface 16, Limited
network of the sandbox 16, Steering 14, Chat channels 13, Nightly batch jobs 10. Native connectors has 53 controls in
every profile, `minimal` included.

## What the numbers say

1. **The profile barely changes the first screen.** `minimal` runs one feature out of 18, yet it shows 47 controls
   against 48-53 for `full`. Only Documents, Memory and the code-project button go away. Channels, Media, Training
   and models, the Agents-W / Agents-L pills and the "web agents" count stay visible even though their features do
   not run in `minimal`. These look like leaks of the profile rather than choices: the entries have no
   `data-feature` mark, so `css/features.css` cannot hide them.
2. **Settings carries most of the load.** 230 controls in `full`. Switches are a fifth of them (47), and 19 are off.
   A person who only wants to chat meets 44 sections.
3. **Almost a quarter of Settings' controls is the Native connectors list** (53 of 230), in every profile.
4. **The composer is a third of the first screen** (21-24 controls). It is untouchable, so the proposal works on the
   other two thirds and on Settings.

## The proposal

Nothing here changes a default. Each point can be switched off, and each one is measured again with the same script
before and after.

- **P1, fix the profile leaks.** Mark the sidebar entries and the top-bar pills of a feature with its `data-feature`
  (Channels -> `channels`, Media -> `media`, Training and models -> `finetuning`, Agents-W -> `mcp`, Agents-L and
  the agents list -> `agents`). They then disappear when their feature does not run, as Documents and Memory already
  do. In `full` nothing changes. Expected: `minimal` first screen from 47 to about 40.
- **P2, a switch that is off stays out of the menus while it is off.** A "More" entry or a menu item that only leads
  to a feature switched off in its own setting (not in the profile) is not listed. Its setting stays in Settings,
  where it can be switched on, and the command palette still finds it. Which entries this hides with the shipped
  settings is the first thing to measure when it is built.
- **P3, a Simple / Expert view for Settings only.** One toggle at the top of Settings, remembered per browser.
  Simple shows General, Updates, Appearance, Interface, Voice, Security, Folder permissions, Backups, Health and
  Models (about 40 controls in `full` instead of 230). Expert shows everything, as today. Every Settings search
  and every "open Settings at X" link switches to Expert when its target is not in Simple. The default for new
  installs is the owner's decision; his install starts in Expert.
- **P4, long lists folded in Simple.** Native connectors (53 controls) and News sources (27) show one summary line
  ("12 connectors, 3 on: manage") that opens the full list.
- **Never.** The composer is not touched. No setting changes value. No feature is removed. The owner's install keeps
  `full` and Expert.

## How the gain is checked

- The script again, before and after each point, on all three profiles. The gain is counted in controls on the
  first screen and in Settings, with the run-to-run range above as the noise.
- The UX-2 kit (`docs/documenti_di_piano/KIT_USABILITA.md`): its "find a setting" task (time and SEQ) and the SUS
  score, with Simple and with Expert, on the people the owner invites.

## What the owner decides

1. Whether P1-P4 are built (P1 looks like a bug fix; P2-P4 are choices).
2. The default profile and the default Settings view for **new** installs (`full` + Expert today).
3. Which sections belong in Simple (the list in P3 is a starting point).
