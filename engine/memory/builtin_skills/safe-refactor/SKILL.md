---
name: safe-refactor
description: "Restructures or simplifies existing code without changing what it does: a safety net first, one kind of step at a time, errors and exit codes kept, whole difference read at the end. Use when code is tangled, duplicated or hard to change."
when_to_use: "The user wants existing code cleaned up, simplified, split or reorganised with the same behaviour."
license: "Apache-2.0"
compatibility: "Written for CarlEgid's tools; the steps hold for any agent with files, a shell and a browser."
user-invocable: false
metadata:
  carlegid-trial: "true"
  carlegid-examples: |
    clean up this messy code
    split this huge file into modules
    riordina questo codice senza cambiare quello che fa
    semplifica questa classe troppo lunga
    Ci sono tre funzioni quasi uguali e nessuno ci capisce più niente: rimettile in ordine, ma i risultati devono restare gli stessi
    This module grew out of control, restructure it into smaller pieces and keep every caller working
    this code is spaghetti, untangle it but keep it working
    il codice di questo modulo è illeggibile, dagli una struttura
    The Report class does everything from the database to the printing: break it into sensible parts, the callers must not notice
    L'ho scritto quando stavo imparando: variabili globali, funzioni lunghissime, copia e incolla ovunque. Rendilo leggibile, ma deve fare esattamente le stesse cose
---

# Tidying code without changing it

Not for: one rename (`refactor`), a new feature or a repair (do those apart), speed (skill performance-tuning).

1. Say what hurts (a rule written three times, a function of 300 lines, a change that touches ten files) and how one will
   see that it is better. Nothing hurts: say so and stop.
2. The net: `run_tests` green, written down. Few tests on this part: first save what it does TODAY on real inputs:
   results, files, messages, exit codes, also for wrong input.
3. What must not move: public names, signatures, exceptions, exit codes, order of the output, file formats. Who uses it:
   `code_navigation`, `code_graph`, and `search_code` for names used as text.
4. Steps of one kind only: rename, extract, move, join duplicates, delete. Renames and moves with `refactor`, never by
   replacing text. Tests after each step. Red: take that step back and make a smaller one.
5. Handling of errors IS behaviour. Every try/except, default value, early return and closing of the old code must be
   found again in the new one, or you can say why it was useless. Check them one by one.
6. Two pieces look alike: the same rule, or a coincidence? Join only the same rule. Add no layer, class or option "for
   later".
7. Delete dead code only with proof: no reference, no name built at run time, nothing in the manifest.
8. Read the whole `git_diff` as if somebody else had written it: whatever does not serve step 1 goes out. A bug found on
   the way: report it, do not mix it in.

Done when: the tests and the saved results are the same as in step 2, also for wrong input, and the answer says what was
easier to change before and after, and which bugs were seen and left.

A tool named here that is not in your list: `find_tools` with its name.
