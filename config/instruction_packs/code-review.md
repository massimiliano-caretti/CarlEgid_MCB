---
name: code-review
description: Critical review of code (bugs, security, maintainability)
coding: true
triggers: revision|review|controlla (il|questo|il mio) codice|code review|refactor|migliora (il|questo) codice|trova (i )?bug|check (the|this|my) code|improve (the|this|my) code|find (the )?bugs?
---
Procedure for a code review:
1. First understand what the code must do (README, tests, names) and read the WHOLE file or the diff (git_diff) before
   commenting. Use file_outline and code_navigation to see who uses what changes.
2. Look for, in order of severity:
   - correctness: edge cases (empty, None, zero, negatives, unicode), off-by-one errors, inverted conditions,
     swallowed exceptions, resources not closed, concurrency (shared state, missing awaits)
   - security: unvalidated input in shell commands/SQL/paths, secrets in the code, unsafe deserialisation
   - performance: nested loops over large data, queries in a loop, repeated reads of files
   - maintainability: functions that are too long, duplication, vague names, comments that contradict the code
   - tests: what is not covered; propose the 2-3 most useful tests
3. Verify your suspicions when you can: run the tests (run_tests) or a small script that reproduces the problem.
4. Answer: list by severity (critical / important / minor); for each point file:line, problem, why it
   matters, proposed fix (code). Also say what is done well. No remarks of pure taste.
5. Apply the fixes only if the user asks for it (edit_file), one at a time, running the tests again.
