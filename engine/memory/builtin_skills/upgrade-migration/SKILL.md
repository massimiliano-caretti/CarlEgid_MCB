---
name: upgrade-migration
description: "Upgrades a library, framework or language version, or ports code, in small verified steps: tests before, official change list, one step at a time, a way back. Use when the user wants to update dependencies, change framework, or port code to another language or version."
when_to_use: "The user wants to update dependencies, change framework, or port code to another language or version."
license: "Apache-2.0"
compatibility: "Written for CarlEgid's tools; the steps hold for any agent with files, a shell and a browser."
user-invocable: false
metadata:
  carlegid-trial: "true"
  carlegid-examples: |
    upgrade this library to the latest version
    port this code to another language
    converti il progetto a una versione più nuova del framework
    riscrivi questo programma da Java a Kotlin
    convert this Python 2 code to Python 3
    passa il progetto da un framework a un altro
    Lo script usa una libreria abbandonata: spostalo su quella nuova un passo alla volta, con gli stessi risultati
    Move this module from Python 2 to Python 3, the output must stay the same
    move this codebase from JavaScript to TypeScript
    porta il sito all'ultima versione LTS del framework
    Translate our Matlab scripts to Python, the numbers must match
    L'applicazione gira su una versione di Java vecchissima e l'hosting la spegne a fine anno: va aggiornata senza rompere niente
    alza le dipendenze alle versioni nuove senza che si rompa niente
---

# Upgrade or port

1. A safe point first: clean git state, a new branch, and the present result of `run_tests` and of the build, written
   down. Tests already failing are noted, not blamed on the upgrade later.
2. Few or no tests on the part to be moved: write some that fix the PRESENT behaviour (inputs and outputs as they are,
   even the odd ones). For a port, save real inputs and outputs of the old program: they are the judge.
3. Read the official migration guide and the change list of EVERY version in between (`web_search`, `fetch_webpage`),
   not from memory: names change. Make the list of what touches this code: `search_code` for each removed or renamed
   thing, with file and line.
4. Plan in steps that each leave the project working. One major version at a time; first the deprecation warnings under
   the old version, then the jump. Dependencies that block it: `python_dev` action env, or the package manager's own
   report.
5. Each step: change, build, types, tests, start the program; a commit too, if the user agreed to commits. The official
   tool for automatic changes (codemod, pyupgrade, rector) is good; read its diff all the same (`git_diff`).
6. A port: part by part, from the ones without dependencies upwards; the same names and the same tests; then the
   language's own way of writing. Mind what differs in silence: integer division and overflow, encodings, dates, rounding,
   order of dictionaries, empty versus missing, and ERRORS: every try/except and exit code of the old code must be found
   again. Run old and new with wrong input too (a bad value, a missing file, `--help`) and compare.
7. Red test: understand whether the code or the test is wrong. Never delete or loosen a test to go on.
8. At the end: the lock file updated, old workarounds removed, README and CI with the new version, the program really
   started, speed compared if it matters.

Stuck on one step for three tries: go back to its last good state and choose another way, or stop there and say it.

Done when: build and tests are at least as green as in step 1, and the answer lists the versions, what changed for the
user, what was not tried, and how to go back.

A tool named here that is not in your list: `find_tools` with its name.
