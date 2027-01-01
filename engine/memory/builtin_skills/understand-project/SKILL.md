---
name: understand-project
description: "Explains an unknown code project: what it does, how it starts, main parts, the path of one request, risks, with file and line references. Use when the user opens a repository and wants to know how it works or where to begin."
when_to_use: "The user opens a repository and wants to know how it works or where to begin."
license: "Apache-2.0"
compatibility: "Written for CarlEgid's tools; the steps hold for any agent with files, a shell and a browser."
user-invocable: false
metadata:
  carlegid-trial: "true"
  carlegid-examples: |
    explain this codebase
    how is this repository organised
    fammi capire l'architettura di questo codice
    dammi una panoramica del repository
    È la prima volta che vedo questo programma: a cosa serve, com'è organizzato e quale file leggo per primo?
    I just inherited this code, explain what it does, how it is laid out and where to start reading
    give me a tour of this repo
    domani comincio a lavorare su questo progetto, fammi una panoramica
    Before I decide whether to use this library, tell me how it is organised inside and which parts matter
    Mi hanno affidato un programma scritto da altri e non so da che parte guardarlo: come girano i dati, quali sono i pezzi principali?
---

# Understanding a code project

Read only: change nothing, install nothing, run nothing that writes.

1. What it says of itself: README, the manifest (package.json, pyproject.toml, Cargo.toml, pom.xml...), the top
   folders, the CI file (it has the true build and test commands). Texts can be old: the code decides.
2. What it is for: one sentence, then who uses it and how (command, web app, library, service).
3. Where it starts: the entry points from the manifest and the start scripts. Read them (`read_file`).
4. Follow ONE typical request from the entry to the result, for example "a user logs in" or "one file is converted":
   `code_navigation` and `code_graph` for the calls, `search_code` for the names, `explore` for a broad question. Note
   file and line of every step. One path really followed teaches more than a list of folders.
5. The map: 5-8 parts, each with its one job, its main file and whom it depends on. A diagram (`create_diagram`) if they
   are more than four. Where the data live and what their shape is.
6. How to work on it: install, start, test, taken from the CI. Which tests cover the path you followed.
7. What needs care: the largest and most changed files (`git_log`), parts without tests, secrets in the code, abandoned
   libraries. Facts with a reference, not opinions of style.
8. Write for this reader: a beginner gets words explained and one path; an expert gets the map and the odd things.
   Answer the question that was asked first.

Every statement about the code has `file:line` that you opened. "Probably" is allowed only with the word probably. A
large project: say which parts you did not read.

Done when: the user knows where to open the editor for their first change, and the references were checked.

A tool named here that is not in your list: `find_tools` with its name.
