---
name: ci-pipeline
description: "Sets up automatic checks that run on every push (GitHub Actions, GitLab CI): same commands as on this computer, locked versions, few rights, no fake green, proved by one real run. Use when a project has no pipeline or a poor one."
when_to_use: "The user wants tests, checks or builds to run automatically on every push or pull request."
license: "Apache-2.0"
compatibility: "Written for CarlEgid's tools; the steps hold for any agent with files, a shell and a browser."
user-invocable: false
metadata:
  carlegid-trial: "true"
  carlegid-examples: |
    set up GitHub Actions for this repo
    run the tests automatically on every push
    crea la pipeline di integrazione continua
    fai partire i test da soli a ogni push
    Il progetto è su GitLab e nessuno lancia i controlli: prepara la configurazione che li esegue a ogni modifica
    Add a workflow that lints, tests and builds the package for each pull request
    we need automated builds on Linux, Windows and Mac
    voglio che i controlli girino da soli quando qualcuno carica del codice
    Nobody runs the tests before merging: block the pull requests when lint or tests fail
    Siamo in tre a lavorarci e la settimana scorsa è finito nel ramo principale del codice che non partiva: servono verifiche automatiche a ogni commit
---

# Automatic checks on every push

Not for: a run that is red in a pipeline that exists (read it with `forge_ci`), putting an app online (skill deploy-app).

1. Where is the repository (`git remote -v`), what is there already? Improve that, do not add a second one.
2. The commands: from the manifest and the README. Run them HERE first in a clean copy: whatever is red here will be red
   there. Repair or report it before going on.
3. The smallest useful one: get the code, the version of the language the project declares, install from the lock file
   (`npm ci`, `uv sync --locked`, `pip install -r`), style, types, tests, build. The quick checks first.
4. Several versions or systems only for what is given to others; an application needs its own one.
5. Rights: `permissions: contents: read`. Actions of third parties fixed to a full commit hash. Secrets only in the job
   that needs them, never for code that comes from outside (no `pull_request_target` with foreign code).
6. A time limit for each job; a new push stops the old run of the same branch; the cache keyed on the lock file.
7. No fake green: no `continue-on-error`, no `|| true`, no test skipped to pass. A missing test command must fail.
8. The present version and inputs of each action from its own page (`fetch_webpage`), not from memory. Check the file:
   `actionlint` when it is there, otherwise load it as YAML.
9. Commit and push only after a yes. Then `forge_ci` wait and read the real result. To trust it, once, on a branch: a
   test broken on purpose must turn it red.

Publishing or deploying: a job apart, from a tag, with an approval.

Done when: a real run is green and the planted fault was red; without a push, the answer says "not run yet" and what was
checked here instead.

A tool named here that is not in your list: `find_tools` with its name.
