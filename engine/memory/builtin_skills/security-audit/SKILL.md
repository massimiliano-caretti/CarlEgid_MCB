---
name: security-audit
description: "Checks the user's own code for security holes: entry points, untrusted data, missing permission checks, secrets, weak dependencies; proves each finding harmlessly and ranks it. Use when the user wants their own code or app checked for vulnerabilities, or made safe before it goes public."
when_to_use: "The user wants their own code or app checked for vulnerabilities, or made safe before it goes public."
license: "Apache-2.0"
compatibility: "Written for CarlEgid's tools; the steps hold for any agent with files, a shell and a browser."
user-invocable: false
metadata:
  carlegid-trial: "true"
  carlegid-examples: |
    check my code for security holes
    is this app safe to put online?
    controlla se il mio programma ha falle di sicurezza
    cerca le vulnerabilità in questo progetto
    Tra poco metto in rete questo gestionale: guarda se qualcuno potrebbe leggere o cambiare i dati degli altri
    Go through the login and the upload code of my site and tell me how an attacker could abuse them
    could a stranger steal the data of my users?
    ho paura che qualcuno possa entrare nel mio programma, verificalo
    Before we publish it, look for injections, leaked passwords and pages that anyone can open without logging in
    Ho scritto io il portale dei soci in PHP, ci sono dentro documenti e indirizzi: un malintenzionato cosa riuscirebbe a fare? Dimmi i punti deboli dal più grave
---

# Security check of the user's own code

Not for: somebody else's system, a general review (`review_changes`), trying an app as a user (skill web-app-check).

1. What is worth protecting, and from whom? List the doors: routes, forms, uploaded files, command arguments, messages,
   scheduled jobs. Mark the ones open without a login (`code_graph`, `search_code`).
2. Ready-made checks, all read only: `review_changes` kind security, target repo; weak dependencies (`python_dev` action
   audit, `npm audit`, `cargo audit`). What a tool reports is a suspicion until you have read the code.
3. From each door follow the data to the place where it can do harm: SQL, shell, path, template or HTML built from text;
   unsafe loading (pickle, yaml.load); an address chosen by the user; an upload. Is the value checked, or only passed on?
4. Rights, the hole most often missed: for every action that reads or changes something, who is logged in AND is that
   thing theirs? Try with the id of another user.
5. Secrets: in the code, in the git history, in logs and error pages. Passwords with argon2 or bcrypt, tokens that
   expire. Never print a secret whole: `file:line` and its first 4 characters. A secret that was published must be
   changed, deleting it is not enough.
6. Settings: debug off, cookies, CORS, encryption, listening address, limits on size and attempts.
7. Prove it on a local copy with harmless input (a quote, `../`, another id). Never on a live system or on real data.
8. For each finding: severity (who can do what, from where), `file:line`, proof, repair. What only looks dangerous and is
   safe: say why in one line, do not count it.

Repair only if asked: the worst first, each with a test that fails before; then the same mistake elsewhere.

Done when: every door of step 1 has a result, findings are sorted by severity with their proof, and the answer says what
was not looked at. Never "the app is secure".

A tool named here that is not in your list: `find_tools` with its name.
