---
name: full-application
description: "Builds a complete application from nothing: numbered requirements, simplest stack, one thin path from screen to data first, then one requirement at a time, each tried as a user. Use when the user wants a whole program with interface, logic and saved data."
when_to_use: "The user wants a complete application built from scratch, with several screens or parts and data that last."
license: "Apache-2.0"
compatibility: "Written for CarlEgid's tools; the steps hold for any agent with files, a shell and a browser."
user-invocable: false
metadata:
  carlegid-trial: "true"
  carlegid-examples: |
    build a complete app from scratch
    develop a full management system with login and database
    sviluppa un programma completo per la gestione del magazzino
    crea da zero un gestionale con più schermate
    Vorrei un'applicazione intera per la mia palestra: iscritti, abbonamenti, pagamenti e scadenze, che resti salvata e si apra dal browser
    Create the whole software for a small clinic's appointments, interface, server and archive, ready to be used
    make me a complete app to run a condominium
    fammi un programma intero per gestire una scuola di musica
    I want a platform with a web interface, a server, accounts, storage and rankings, there is nothing yet, start from zero
    Serve un'applicazione per i volontari della protezione civile: schermate, archivio delle persone, turni, stampa dei registri. Non esiste ancora niente, parti da zero
---

# A whole application

Not for: a one-page tool (skill web-mini-app), a game (skill godot-game), only the server (skill design-api).

1. Who uses it, for which 3-5 things, alone or with others, on which device, with which data? At most 3 questions; write
   the rest as assumptions. Requirements numbered R1, R2..., each with "one sees that it works when...". Keep them in
   `project_memory`: they are the judge at the end. Say what is NOT in the first version.
2. The simplest stack that does it, already on this computer (ask it: `--version`); one language if possible, SQLite, no
   paid service. Look up the libraries (`lookup_api`), do not remember them.
3. The data first: tables, links, what must never happen (as a constraint), how they survive an update.
4. One thin path from the screen to the data and back: one real action, one command to start, one test. Start it and see
   it. Only then the rest.
5. One requirement at a time, the most useful first: code, test, start, try it as a user (`check_app`, `browser`). The
   application starts at every step. Parts that do not touch each other: `delegate_task`, with their contract written.
6. Each screen has its empty, waiting and error state, long texts and a narrow window. The server checks again whatever
   the screen checks. Several users: whose data is it?
7. No pretending: `search_code` for TODO, sample data, buttons that do nothing. Finish or remove them.
8. Start it from a clean copy with only the README: install, start, test. Where the data are and how to save them.

Not enough time: fewer requirements that really work, never all of them half done.

Done when: every R has its proof (test or seen in the browser) or is listed as not done, the data are there after a
restart, and the answer opens with the command to start it.

A tool named here that is not in your list: `find_tools` with its name.
