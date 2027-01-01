---
name: finish-project
description: "Completes a project left half done: starts it, lists what works, what is broken and what was only promised, agrees on what finished means, then closes one item at a time in its own style. Use when the user has an unfinished or abandoned project and wants it completed and working."
when_to_use: "The user has an unfinished or abandoned project and wants it completed and working."
license: "Apache-2.0"
compatibility: "Written for CarlEgid's tools; the steps hold for any agent with files, a shell and a browser."
user-invocable: false
metadata:
  carlegid-trial: "true"
  carlegid-examples: |
    finish this half-built project
    complete the missing parts of this app
    completa questo progetto lasciato a metà
    riprendi il programma che avevo abbandonato e finiscilo
    Due anni fa ho iniziato questo sito e poi l'ho mollato: capisci cosa manca, sistemalo e fallo funzionare
    A colleague left before the end, several functions are still empty: bring this tool to a state where it can be used
    there are TODOs everywhere, bring it to the end
    l'app è a metà, portala in fondo
    I started this tool last year and only the first screen works, work out what is missing and complete it
    Chi lo scriveva se n'è andato e metà delle funzioni sono vuote: capisci cosa doveva fare e finiscilo tu
---

# Completing a project left half done

Not for: only an explanation (skill understand-project), one missing function (write it).

1. Change nothing yet. `git_status`: work not saved is somebody's work, keep it. README, notes, TODO, the last commits
   (`git_log`) and open branches: where was it going?
2. Start it as a new user would: install, build, `run_tests`, start. Write what really happens.
3. The table of promises: what README, menus, buttons, options and routes announce, empty functions, skipped tests, sample
   data. For each: works / broken / missing, with the proof. "The code is there" is not "it works".
4. What does finished mean? If the project does not say it, ask once, and propose a cut: the smallest version that is
   useful.
5. Keep its language, structure and style. Rewrite a part only when it cannot be used, and say so before.
6. Order: that it starts; that data are not lost; the main path; the other promises; the finish. An old library: only when
   it blocks (skill upgrade-migration).
7. One item at a time, closed by a test or by trying it (`check_app`, `run_shell`). What a function must do comes from who
   calls it and from the documents, not from its name alone.
8. An announced thing that will not be done: take it out of the menu and the README. Never leave a button that does
   nothing.
9. For another day: `project_memory` with what is done, what is left, decisions, attempts that failed.

Done when: the table of step 3 is there again with a result for every row, what worked before still works, and the answer
says how to start it and what was left out on purpose.

A tool named here that is not in your list: `find_tools` with its name.
