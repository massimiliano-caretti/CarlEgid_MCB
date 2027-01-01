---
name: long-document
description: "Writes a long document (report, thesis chapter, manual, handbook) with the user: outline approved first, one section at a time, consistent terms, numbers and sources checked at the end. Use when the user wants a long, structured text of many pages."
when_to_use: "The user wants a long, structured text of many pages."
license: "Apache-2.0"
compatibility: "Written for CarlEgid's tools; the steps hold for any agent with files, a shell and a browser."
user-invocable: false
metadata:
  carlegid-trial: "true"
  carlegid-examples: |
    write a long report with chapters
    let's write a handbook together
    devo scrivere la tesi, partiamo dall'indice
    prepara un documento di molte pagine con capitoli
    scrivi un manuale di istruzioni diviso in capitoli
    Devo scrivere una relazione di trenta pagine sulla storia della nostra scuola, partiamo dalla struttura
    Help me write a 50 page training manual for shop staff, chapter by chapter
    help me with my dissertation, the outline first
    Mi serve una guida di una ventina di pagine con capitoli e appendici: partiamo dalla scaletta
---

# A long document

Not for: a letter or a few pages (write them at once), a summary of an existing text (summarize_document).

1. Settle five things, asking at most once: reader, purpose, length, sources, form (Word, PDF, LaTeX). A thesis or a
   school work: help with outline, drafts and corrections; the ideas and the final words are the student's.
2. Outline with, for every section: its one message, its sources, its length. Show it and wait for the yes before
   writing. This is the cheapest moment to change everything.
3. Keep a notes file next to the document (`write_file`): approved outline, terms chosen (one word for one thing),
   numbers used with their source, decisions, sections done. Read it again before every section: the start of the chat
   may no longer be in view.
4. One section per file (01-introduction.md ...). For each: read its sources, write it, read it again as the reader,
   save. First sentence = the message; examples before abstractions; no section that repeats another one.
5. Every fact, number and quotation comes from a source that was opened. Not found: write [to check] and say it. Never
   invent a reference, a law, a page number.
6. Join the sections in order and check the whole by code: headings and numbering, terms against the notes, every
   figure and table named in the text, every citation in the bibliography, every [to check].
7. `create_document` with a table of contents. Look at some pages as images: broken tables, a heading alone at the foot
   of a page, pictures too large.
8. Changes later: change the section's file, then build again; never patch only the final document.

Done when: the length and the outline match what was approved, no [to check] is hidden, and the answer lists what the
user still has to verify.

A tool named here that is not in your list: `find_tools` with its name.
