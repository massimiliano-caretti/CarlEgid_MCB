---
name: project-docs
description: "Writes the documentation of a software project: README, installation, usage examples that really run, reference, changelog. Use when the user wants a README, a user guide or the documentation of code."
when_to_use: "The user wants a README, a user guide or the documentation of code."
license: "Apache-2.0"
compatibility: "Written for CarlEgid's tools; the steps hold for any agent with files, a shell and a browser."
user-invocable: false
metadata:
  carlegid-trial: "true"
  carlegid-examples: |
    write a README
    document this code
    prepara la documentazione del software
    scrivi le istruzioni di installazione del programma
    write the user guide of this package
    Questo programma non ha istruzioni: scrivi il README con installazione, uso ed esempi che hai provato
    Write the user guide of this tool: how to install it, the main commands and the usual errors
    none of the options is described anywhere, write a reference page
    scrivi una guida passo passo per chi usa il programma
    New users always ask me how to set it up: write the pages that answer them, with commands that work
    La libreria ha decine di funzioni pubbliche e nessuna spiegazione: prepara la documentazione leggendo il codice, con un esempio per ognuna
---

# Documentation of a project

Not for: explaining a project to the user in the chat (skill understand-project), a manual that is not about software
(skill long-document).

1. For whom: who uses it, who installs it, who changes it? One page per reader; do not mix them.
2. Learn the truth from the code: manifest, entry points, options (run `--help`), settings, CI commands, licence file.
   Read the existing documents and keep what is right, the user's tone included.
3. README, in this order, on one screen before the details: what it does in one sentence; a picture or an example of the
   result; installation; the first use in 3 commands; the most used options; where the rest is; licence. No badge, number
   or praise that you cannot prove.
4. Every command and example is RUN in a clean copy (`run_shell`) before it is written, and the output shown is the
   real one, shortened. A command that you could not run is marked "not tried".
5. Reference: from the code (docstrings, `--help`, OpenAPI) by a generator when one exists, so that it does not grow old.
   For each function: what it does, inputs with limits, result, errors, one example. Not "gets the user" for get_user.
6. Comments in the code: only the why, a trap, a unit. Do not repeat the line in words. Change no behaviour while
   documenting.
7. Guides by task: "How to restore a backup", with steps, what one must see, and what to do when it fails.
8. Changelog: for the user, not the list of commits: added, changed, repaired, to do by hand (`changelog_entry`).
9. Check: links and paths exist, names equal to the code, spelling, no secret, no path of this computer, no personal name.

Done when: somebody who follows the README from an empty folder reaches the first result, tried by you, and the answer
says what was not tried.

A tool named here that is not in your list: `find_tools` with its name.
