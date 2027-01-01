---
name: compare-documents
description: "Compares two versions of a document or contract: what was added, removed or changed in meaning, with the exact passages, figures and dates. Use when the user wants to know the differences between two documents or two versions."
when_to_use: "The user wants to know the differences between two documents or two versions."
license: "Apache-2.0"
compatibility: "Written for CarlEgid's tools; the steps hold for any agent with files, a shell and a browser."
user-invocable: false
metadata:
  carlegid-trial: "true"
  carlegid-examples: |
    what changed between these two versions
    compare these two contracts
    trova le modifiche tra il vecchio e il nuovo testo
    cosa è cambiato in questo documento rispetto a prima
    Ho due versioni dello statuto, vecchia.txt e nuova.txt: elenca che cosa cambia e che conseguenze ha
    Here are the first and the second offer from the builder: list every change in price and conditions
---

# Comparing two documents

Not for: products or offers to choose from (skill compare-and-choose), changes of code (git_diff, review_changes).

1. Be sure which one is the older (date, version, properties); unclear: ask. Same kind of file and both complete?
   A scan needs `ocr_document` first: say that small reading errors are possible.
2. Get the differences by program, never by reading and remembering:
   - Word: `word_revisions` action compare; action describe for tracked changes and comments already inside;
   - a law in XML: `legislation` with `compare_with`;
   - PDF and the rest: extract both texts, join the lines broken by the page, split in clauses, compare with a script
     (`run_python`, difflib).
3. First match the clauses by title and content, not by number: a moved or renumbered clause is not removed and added.
4. Sort every difference:
   A. changes a right, a duty, an amount, a date, a term, a penalty, who is responsible, how to leave;
   B. changes the meaning in a small way;
   C. only form: spelling, layout, numbering.
   One word can be an A: "may" -> "must", "and" -> "or", "not", "exclusively", "at least".
5. Table for A and B: where, before (exact words), after (exact words), what it means in plain words, whom it favours.
   For C only the count.
6. Then look for what is missing: a clause gone, an attachment named but absent, a definition no longer used, a
   reference to a number that changed.
7. All figures, dates and percentages of the two texts: list by script those present in only one of them, and check that
   each is in the table.

A contract: explain, do not give legal advice; for the A points say that a professional should look at them.

Done when: every difference found by the program is in the table or in the count, and the answer opens with the three
changes that matter most.

A tool named here that is not in your list: `find_tools` with its name.
