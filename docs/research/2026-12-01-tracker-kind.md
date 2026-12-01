# The tracker kind and the owner's "What is left" page (2026-12-01)

The owner asked (2026-12-01) for CarlEgid's own Artifacts to show a long numbered list the way it was shown to him
once as a page: the whole to-do list, filterable, readable on a phone. Two pieces came out of it (docs/ARTIFACTS.md
§5 "tracker"):

- **a new artifact kind, `tracker`** ("Lista"): any long list (to-do list, release board, reading list, checklist)
  as a page with a big total, one stacked bar per part split by status, status chips that filter, a search over the
  text, the id and the number with highlights, a sticky index of parts and phases (folded on a phone) and the list
  with hanging numbers and status tags. The assistant makes one with `artifact_publish(kind="tracker" | "lista" |
  "elenco" | "checklist", content=<Markdown list>)`; the Markdown stays the source, so later `edits` change it.
- **the owner's "What is left in CarlEgid"**: Artifacts > + > What is left in CarlEgid (owner only) reads
  TODO_LIST.md again and publishes it as his ONE tracker artifact, a new version only when the list changed.
  `python scripts/dev/todo_artifact.py --out DIR` builds the same page offline; `--check` compares the items with
  `scripts/dev/todo_renumber.py`.

## How it is built

- The page is drawn by the kind in Python and escaped there (the strict HTML check of the kinds' tests passes; item
  text such as `<data>` or `<script>` stays text). It reads well without its script. The script only hides and shows
  rows, keeps the counts and makes highlights with DOM nodes, never markup from text.
- Status colours come from the shared theme tokens (light and dark) through `.st-<n>` rules the kind writes; a
  colour given in the data is a token name or a `#hex`, anything else falls back.
- Labels are translated in the page from the interface catalogs (the same island the office kinds use); the item
  text stays as written. Translating the items with the local model was left out (an opt-in for later, see below).

## Measured (this computer, engine Python, TODO_LIST.md at G:001.0619: 340 open items, 19 notes)

| What | Value |
| --- | --- |
| reading TODO_LIST.md into the tracker data | 6.7 ms (median of 7) |
| rendering the page | 48 ms (median of 7) |
| page size / tracker.json size | 245 KB / 241 KB |
| a status chip filtering 340 rows in Chrome (headless, 400 px window) | 0.5 ms (median of 9) |
| horizontal overflow at 400 px | none |
| engine start-up | unchanged: the kinds were already loaded by the artifacts routes; the new route module adds 2.9 ms of import |

Headless Chrome check of the page's script on the real list: search "TRK-2" -> 1 row with its highlight, "61" -> row
61 first and the rows that mention 61, chip "On hold" -> 14 rows and only their groups, two chips -> 54 rows, a
search with no match -> the "No item matches" line, "Clear the filters" -> 340 again; light and dark, Italian labels.

## Off until measured

`interface.artifact_list_guess` (default false): with it on, an artifact turn whose words name a list and no other
kind is made as a tracker; off, such a turn names no kind, as before. It waits for a live A/B with the local model
(eval/off_status.yaml). `artifact_publish` with a list kind works either way.

## Left

- The live A/B of `interface.artifact_list_guess`.
- Translating the items of "What is left" with the local model, opt-in and cached per item hash (not built).
- The owner's look at the page in his real browser.
