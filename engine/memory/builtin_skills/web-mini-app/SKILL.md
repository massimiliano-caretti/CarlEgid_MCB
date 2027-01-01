---
name: web-mini-app
description: "Builds a small interactive web app or browser tool in one page: designs its look, tries every control in a real browser and publishes it for the user to keep. Use when the user wants a small app, a calculator, a tracker, an interactive tool or a browser game to use right away."
when_to_use: "The user wants a small app, a calculator, a tracker, an interactive tool or a browser game to use right away."
license: "Apache-2.0"
compatibility: "Written for CarlEgid's tools; the steps hold for any agent with files, a shell and a browser."
user-invocable: false
metadata:
  carlegid-trial: "true"
  carlegid-examples: |
    build a small web app to track habits
    make an interactive calculator
    mi serve un'app semplice per la lista della spesa
    fai un giochino da usare nel browser
    una pagina che fa un calcolo con i numeri che scrivo
    a page that computes something from what I type
    Mi serve una pagina html che calcola l'età in giorni da una data, salvala in un file solo
    Make one HTML file with a shopping list I can tick off and that remembers the items
---

# Small web app

Not for: a site with a server or accounts (work in a project), a design to improve (skill web-design), a fault to find
in an existing site (skill web-app-check).

1. Say in one line what the user does with it, first thing to last. Everything on the page must serve that line.
2. Data: what is typed must survive closing the page (keep it on the device), and must be possible to correct, delete
   and export when it matters (expenses, habits, lists).
3. Write ONE page: HTML, CSS and JavaScript together, no network, no outside library unless the publishing tool
   provides it. All texts in the user's language, dates and numbers in that language's format.
4. Look: one accent colour, one font family, generous spacing, a clear main button, light and dark, usable with a thumb
   on a phone and with the keyboard on a computer. An empty list says what to do next.
5. Edge cases before the finish: nothing typed, zero, a comma in a number, a very long text, 200 items, double click.
6. `artifact_publish` (a small app = kind html or react). Then open it with `browser` (preview, or open + snapshot) and
   use it like the user: fill it in, press EVERY button, reload and check that the data are still there.
7. Any console error, a button that does nothing, or a text cut off: fix it with `edits` on the same `artifact_id`;
   never publish a second copy.

A game: also check that it can be won, lost and started again, and that the keys do not scroll the page.

Done when: every control was used in the browser after the last change, and the answer says what the app does, where it
is kept, and where its data stay.

A tool named here that is not in your list: `find_tools` with its name.
