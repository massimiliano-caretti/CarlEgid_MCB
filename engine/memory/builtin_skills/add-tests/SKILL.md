---
name: add-tests
description: "Gives existing code the tests it lacks: finds where a fault would hurt, fixes the wanted behaviour in small tests, checks that each test can really fail. Use when code has few or no tests."
when_to_use: "The user wants automated tests written for existing code, or more of the code covered by tests."
license: "Apache-2.0"
compatibility: "Written for CarlEgid's tools; the steps hold for any agent with files, a shell and a browser."
user-invocable: false
metadata:
  carlegid-trial: "true"
  carlegid-examples: |
    write the tests for this module
    this project has no tests, add them
    scrivi i test per questo file
    vorrei aumentare la copertura dei test
    Questo programma non ha nemmeno un test: scrivi quelli che servono per le parti più delicate
    Cover the parsing and the totals of this package with automated tests before I touch it
    zero tests in this folder, please fix that
    metti sotto test la parte dei calcoli
    I want to change this engine without fear, so pin down its present behaviour with unit tests first
    Il modulo degli stipendi è in uso da anni e nessuno ha mai scritto una verifica automatica: partiamo dalle funzioni più rischiose, con pytest
---

# Tests for code that has none

Not for: one test for one function (write it), a test that fails now and then (skill hard-bug).

1. `run_tests` first: framework, style, folder, how long, what already fails. No framework: the usual one of the
   language.
2. Where would a fault hurt? Money, data, permissions, parsing; code changed often (`git_log`); code not covered
   (`python_dev` action coverage, or the language's own). Write 5-10 BEHAVIOURS in order of harm, not a list of functions.
3. Read the code, its callers and its documents. The expected value comes from what the code is FOR. When the code does
   something that looks wrong, do not fix that in a test as if it were right: show it to the user, and mark the test as an
   expected failure with the reason.
4. One behaviour per test, and its name says it. Expected values written by hand, never computed with the same formula.
   The normal case, the borders (empty, one, exactly at the limit, just beyond), each error with its type.
5. Use the real objects; replace only what is outside: network, clock, chance, paid services. A temporary folder, a
   database in memory. No sleep, no order between tests.
6. Code that cannot be tested: the smallest opening (the clock as a parameter), and say so. Change nothing else of the
   program.
7. A test that cannot fail is worth nothing: `mutation_test`, or put a mistake in the code by hand, see red, take it out
   again. A mistake that nobody notices is the next test.
8. Run all of them twice, once in another order.

Done when: the program is unchanged (`git_diff`), the tests pass twice, at least one planted mistake per behaviour was
caught, and the answer lists the behaviours covered, the doubts found and what is still without a test.

A tool named here that is not in your list: `find_tools` with its name.
