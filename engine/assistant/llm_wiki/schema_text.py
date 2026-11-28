"""
The conventions file of a new wiki (SCHEMA.md): written once when the wiki folder is created, then the owner's to
edit (the wiki never rewrites it). wiki_read with the name "SCHEMA" gives it to the model before it writes.
"""

from __future__ import annotations

SCHEMA = """\
# Conventions of this wiki

This file is read by whoever writes here (CarlEgid, a synthetic person, an MCP client). Edit it freely: the
wiki never rewrites it.

## Layers

- `sources/`: what was read, kept as it arrived (a document, a reading, a web page, a conversation). Never edited:
  a changed document is added again and becomes a new version (`name~2`); pages written from the old one show as
  stale in the check.
- `pages/`: what was understood. Each page is one subject, written in plain markdown by a model and checked by the
  wiki's own code.
- `history/`: every earlier revision of every page (the newest kept), so a change can be compared and undone.
- `index.md`: the catalogue of the pages, one line each (rebuilt on every write).
- `log.md`: what happened, one line per event, newest last (append only).

## Kinds of pages

- `summary`: what one source says, nothing more (cite it).
- `concept` / `entity`: one idea, person, place or thing, gathered from several sources.
- `answer`: an answer worth keeping, filed with the pages and sources it used.
- `overview`: a map of a topic, mostly links.
- `note`: anything else.

## Rules for writers

1. Every page cites what it rests on: the sources it summarises, or the pages it builds on. A page resting only on
   other pages (never on a source) is flagged: errors repeated from page to page cannot be traced back.
2. Write from the sources, not from an earlier summary: rewriting a summary of a summary makes it drift.
3. Link a subject with `[[Its title]]` the first time a page names it. A link to a page that does not exist yet is
   a gap the check lists.
4. A fact that a later page may contradict goes in a `## Facts` section as `- attribute: value` lines (`- born:
   1809`, `- population: 2.8 million`), so the check compares it across pages without a model.
5. A page that disagrees with another says so and cites both sources; it does not silently overwrite.
6. Dates as YYYY or YYYY-MM-DD, numbers with their unit.
"""
