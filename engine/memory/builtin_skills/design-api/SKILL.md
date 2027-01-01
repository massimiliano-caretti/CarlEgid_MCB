---
name: design-api
description: "Designs and builds a web service (REST or similar): contract first, checks on every input, permissions, right status codes, repeated requests, tests through real calls. Use when the user wants a backend or a set of endpoints."
when_to_use: "The user wants a backend, a REST API or a web service designed and built."
license: "Apache-2.0"
compatibility: "Written for CarlEgid's tools; the steps hold for any agent with files, a shell and a browser."
user-invocable: false
metadata:
  carlegid-trial: "true"
  carlegid-examples: |
    build a REST API for my shop
    I need a backend with a database
    crea un servizio web con le API per gestire gli ordini
    progetta le rotte del backend
    Mi serve la parte server di un'app per prenotare campi da tennis: utenti, campi, orari, tutto via http con json
    Design and write the endpoints my mobile app will call to save workouts and read the history
    I need the server side for my mobile app
    mi serve il backend per l'app dei turni
    Expose our catalogue over HTTP with pagination, filters and an admin role that can edit it
    La app sul telefono deve salvare e rileggere le misure degli utenti: prepara il server con gli endpoint, l'autenticazione e il database
---

# A web service

Not for: one more route in a project that has its own style (follow that), calling somebody else's service (skill
connect-api).

1. Who calls it, and for which 5-8 actions? What data, who may see and change them?
2. The contract before the code, as a table: method, path (plural nouns), input with limits, result, errors, who may.
   Show it to the user when a choice is hard to undo.
3. The framework of the project; none: a well-known one that checks inputs and writes the OpenAPI page by itself.
   SQLite until there is a reason for more. Real versions, not memory (`lookup_api`).
4. Say the truth with the status: 201 created, 400 or 422 wrong input, 401 not logged in, 403 not allowed, 404, 409
   conflict. One shape for all errors: code, message, field. Never 200 with an error inside.
5. Lists always have a maximum, a stable order and pages. Dates in ISO 8601 with the zone, money as integers of the
   smallest unit or as decimals, never floats.
6. Writes: checked in the server, in a transaction. The same request twice must not book or pay twice; two people on the
   same thing: a constraint in the database decides, not a check before.
7. Three layers, no more: route, rule, data. SQL with parameters, changes of the schema in numbered files, secrets from
   the environment, listening on 127.0.0.1. Login with a library, never your own.
8. Tests by http: per route the good case, a wrong input, no login, somebody else's thing, a missing one. Then start it
   really (`shell_session`, `wait_for`) and call it.

Once it is used by others: add, never rename or change a meaning; otherwise a new version beside the old one.

Done when: every row of the table was called for real, right and wrong, the data are still there after a restart, and the
answer has the command to start it and one example call.

A tool named here that is not in your list: `find_tools` with its name.
