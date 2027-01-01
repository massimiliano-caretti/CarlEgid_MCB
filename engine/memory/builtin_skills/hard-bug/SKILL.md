---
name: hard-bug
description: "Finds a bug that comes and goes or that nobody can reproduce: records facts, builds a reliable reproduction, tests one hypothesis at a time, bisects, then proves the fix. Use when the bug is intermittent, happens only sometimes, or earlier fixes did not work."
when_to_use: "The bug is intermittent, happens only sometimes, or earlier fixes did not work."
license: "Apache-2.0"
compatibility: "Written for CarlEgid's tools; the steps hold for any agent with files, a shell and a browser."
user-invocable: false
metadata:
  carlegid-trial: "true"
  carlegid-examples: |
    this bug happens only sometimes
    the test fails randomly
    l'errore compare a caso e non riesco a riprodurlo
    la correzione non ha funzionato, il problema è ancora lì
    the program freezes now and then
    si blocca solo qualche volta e poi riparte
    Un test ogni tanto fallisce e poi passa da solo: trova la vera causa nel codice e correggila
    Sometimes the counter in this file is wrong after a restart, find out why and fix it
    one file a week gets corrupted and the logs show nothing
    in locale funziona sempre, dal cliente ogni tanto no
    Works on my machine, fails once in a while in production, I already tried two fixes and it came back
    Dopo circa un'ora il programma smette di rispondere senza nessun errore; l'ho già corretto tre volte e torna sempre, sono disperato
---

# A bug that hides

Not for: an error with a clear message at a clear line (fix it), a program that is only slow (skill performance-tuning).

1. No change to the code yet. Write the facts (`update_working_memory`): exact message, when, how often, since when, on
   which machine, what was already tried and what happened. Separate what was SEEN from what is supposed.
2. An earlier fix did not work: take it out first, unless it repairs something else. It is a proof about the cause.
3. Make it happen on demand. A loop that runs the case 50-200 times and counts the failures; then push: more threads, a
   slow disk, another order of the tests, a fixed random seed, another time zone or date, a full or empty cache, large or
   empty data, a second copy of the program. The failure rate is the measure of everything that follows.
4. Still impossible: add records at the suspected points (time, thread, values), leave them on, and wait for the next
   time. Do not "fix" blindly.
5. Cut in half: `git_bisect` with the loop as the command when it worked once; `minimize_failure` for the input; switch
   off half of the parts.
6. Two or three hypotheses that explain ALL the facts, also the times it works. For each: which observation would
   disprove it? Do that one first, one at a time (`trace_execution`, `start_debugging`). Usual culprits: shared state,
   an await or lock missing, order of a set or of files, time and time zone, a cache, a resource not closed, a number
   not initialised, a test that leaves something behind.
7. Cause found: explain the whole chain, from the cause to the message. If a link is missing, it is not the cause.
8. Repair the cause, not the symptom: no sleep, no blind retry, no swallowed exception. Look for the same mistake
   elsewhere.
9. Prove it: a test that fails without the fix and passes with it; the loop again, at least 3 times the runs that used
   to give one failure, zero failures; then `run_tests`.

Not found in the time given: hand over facts, excluded hypotheses, the records left on.

Done when: before and after are two numbers (failures out of runs), and the answer explains the cause in plain words.

A tool named here that is not in your list: `find_tools` with its name.
