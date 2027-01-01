---
name: package-release
description: "Turns a program into something others can install, or prepares a new release: right contents, version, build from a clean state, installed and tried in an empty place, notes. Use for a package, an installer, an executable or a release."
when_to_use: "The user wants a program packaged, turned into an installer or an executable, or a new version released."
license: "Apache-2.0"
compatibility: "Written for CarlEgid's tools; the steps hold for any agent with files, a shell and a browser."
user-invocable: false
metadata:
  carlegid-trial: "true"
  carlegid-examples: |
    package this program so others can install it
    make an executable for Windows
    crea un installer per il mio programma
    prepara il rilascio della versione 2.0
    Vorrei dare questa utility ai colleghi senza che debbano avere Python: fammi un file unico che si apre con un doppio clic
    Get this library ready to be published on the registry, with the right metadata, files and version number
    turn my script into a pip package
    fammi un exe da dare ai clienti
    My friends copy the files by hand and then complain that something is missing, make it installable with one command
    Dobbiamo far uscire la nuova versione della libreria: numero, note di rilascio, pacchetto controllato e pronto da pubblicare
---

# A program that others can install

Not for: a service on a server (skill deploy-app), the checks on every push (skill ci-pipeline).

1. For whom, on which system, how will they install it: registry package, single file, installer? One to begin with.
2. The data of the package: name (free on the registry?), description, licence, lowest versions that were really tried,
   the command it gives. The version says what changes for the user: broken, added, repaired. In ONE place only.
3. What goes in? Files that are not code (templates, icons, translations) are the usual absentees; tests, secrets,
   personal paths and large data the usual intruders. Read the list of the built thing: `python_dev` action package,
   `npm pack --dry-run`, `cargo package --list`.
4. Paths: a program that finds its files from the current folder works only here. Find them from the package.
5. Build from a clean copy of what is in git, with locked versions.
6. The proof: install the BUILT thing in an empty place (a new environment, a container, another user), leave the folder
   of the sources, and run the command, `--version`, one real use, the removal.
7. Over the old version: settings and data of the user are still there.
8. A system that is not this one was not tried: say it, or build it there with automatic checks. Without a signature
   Windows and macOS warn: tell the user.
9. Notes for who uses it (`changelog_entry`), the line to install in the README.

Tag, push and publication cannot be undone: only after an explicit yes, first on the test registry. The user types their
own token.

Done when: the built thing worked in the empty place, its contents were read, and the answer gives the file, how to install
it, the systems really tried and what is left for the user to do.

A tool named here that is not in your list: `find_tools` with its name.
