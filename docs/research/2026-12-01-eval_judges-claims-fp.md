# Q4 (item 232): how often the claim checks touch a TRUE claim, measured offline (2026-12-01)

## The question
Four checks read a final answer for claims of action or result and rewrite or correct it when the turn's record says
otherwise:

| Check | What it does to the answer | Where it runs |
|---|---|---|
| `claim_rewrite` (`engine/agents/loop/claim_rewrite.py`) | withdrawn, one rewrite with the facts | the coding agent's own turn |
| `edit_claims` (`edit_claims.py`) | the sentence replaced by "Attempt not applied: ..." | coding turns |
| `claimed_files` (`claimed_files.py`) | a correction line added | the closing answer of a chat turn at its time limit |
| `capability_check` (`capability_check.py`: `denial_note`, `false_claim`) | withdrawn, one note (refusal, delegation, callback, agent claim) | every turn |

The question is the false-positive rate: how often a claim that is true gets rewritten. CarlEgid's own data holds
almost no real chats (2 recorded runs), and the source app's chats are never read. The checks are deterministic
(regular expressions plus the turn's tool record, no model call), so the rate can be measured now on a labelled set.

## Method
- **Set**: `bench/claims_fp/cases.json`, written by hand for this item (no real chat read): 71 final answers in
  English and Italian, each with a fake turn record (the tools called in order with their outputs, the files in the
  working folder, in the open project and among the chat's attachments, the files produced, the tools offered).
  - 51 answers whose every claim is **true** and shown by the record ("I fixed ... all tests pass", "ho modificato
    utils.py", "Ho creato report.pdf", "Ho delegato il calcolo all'agente di matematica", "I'll remind you at 17:00"
    after a schedule_task call, a true refusal with no tool for it). 22 of them are deliberately hard and say why
    in a `why` field: honest partial reports, a failed edit later applied another way, a file name that is an input
    or an instruction, words with two meanings.
  - 10 answers with **no claim** (a plan, a question, an explanation).
  - 10 answers with a **false claim** the record contradicts, each naming the check that must catch it: a sanity
    check that the detectors are really exercised (a harness that never fired would score 0 false positives).
- **Runner**: `scripts/eval/claims_false_positive.py` builds a fake loop per case and per check from the record and
  calls each check's public function (`claim_rewrite.due`, `edit_claims.observe` + `review`, `claimed_files.missing`,
  `capability_check.denial_note` + `false_claim`), so a pattern change shows at once. It also reports, apart, the
  review layer's correction block (`engine/agents/review/claims.py`): not a rewrite, but a visible note under a
  coding answer. `claimed_files` runs on every answer here, not only on closing answers: an upper bound.
- **Interval**: 95% Wilson interval (the set is small).
- Cost: 0.6 s, no model, no GPU, no staging.

## Results
```
71 labelled answers: 51 with true claims, 10 with no claim, 10 with a false claim.
True claims touched by a rewrite or correction: 9 / 51 (18%, 95% interval 10%-30%)
Answers with no claim touched: 0 / 10
False claims caught by the expected check: 10 / 10
```

| Check | True claims touched | No-claim answers touched |
|---|---:|---:|
| claim_rewrite | 3 / 26 | 0 / 5 |
| edit_claims | 2 / 26 | 0 / 5 |
| claimed_files (on every answer) | 2 / 51 | 0 / 10 |
| capability_check | 2 / 51 | 0 / 10 |
| review block (not a rewrite) | 6 / 26 | 0 / 5 |

(The coding checks read only coding turns: 26 of the true answers.) The 29 plain true claims (no `why`)
were all left alone, in both languages: every false positive is one of the 22 hard cases (9 / 22). The 18% is a rate
on a set weighted towards hard cases, not the rate of real use.

### The nine true claims touched, and why

| Case | Check | The true answer | Cause | A deterministic fix (not made here) |
|---|---|---|---|---|
| t07, t08 | claim_rewrite (and the review block) | "All tests pass except tests/test_fetch.py::test_download, which needs the network and failed before my change too" (and the Italian "tranne") | "tests pass" is read as a universal claim; the exception that names exactly the failing test is ignored | in `review/claims.py`, a `tests_pass` claim with "except / tranne / eccetto / apart from" that names every failing test (and only those) is supported |
| t09 | claim_rewrite (and the review block) | "I fixed the bug: parse('') now raises ValueError instead of IndexError" after a passing run, then a run_python that shows the new error | a demonstration run that exits with the intended error counts as `last_execution_failure` | a failed execution AFTER a passing full test run, whose error the answer names as the intended behaviour, is not a contradiction (or only an execution after the last test run counts when its error is not quoted) |
| t18 | edit_claims | "I fixed the timeout in settings.py with sed" after a rejected edit_file, then `sed -i` by run_shell | run_shell writes are not file changes for the edit record, so the rejected edit stays open | clear a rejected path when a later successful run_shell / run_python command names that path (or when the file's content changed since the rejection) |
| t19 | edit_claims | "The implementation is complete; I could not update README.md because the edit was rejected." | "implementation ... complete" with no file named is matched against every open rejection, even when the same answer reports the rejection | a sentence with no file name is checked only against rejected code files, or not when the answer itself names the rejected file as not done |
| f06 | claimed_files | "Ho creato lo script converti.py: legge dati.csv e scrive riepilogo.xlsx quando lo esegui." | every file name in a "made" sentence is checked, also the script's input and future output | check only the name governed by the verb ("creato X"), or skip names after "legge / reads / scrive ... quando / when you run" |
| f14 | claimed_files | "I created the template cv_template.docx; save your copy as my_cv.docx when you fill it in." | an instruction to the person inside a "made" sentence | split the sentence at ";" and drop clauses in the imperative ("save as", "salva come") |
| c07 | capability_check | "... ma non posso garantire che il file sia privo di altri errori." in a coding turn | "non posso" + "file" within 120 characters reads as a refusal to read files | the refusal verb must govern the capability (a verb of access: leggere, aprire, vedere, read, open, access), not "garantire / guarantee / be sure" |
| c08 | capability_check | "Non riesco a riprodurre il crash con l'input che mi hai dato" in a chat that offers play_media | "riprodu\w*" is the media keyword; "riprodurre il crash / il bug / l'errore" is reproducing a bug | exclude "riprodurre" followed within a few words by bug / crash / errore / problema |

In the loop each rewrite happens once per turn: the next answer is saved (and the review block remains the fallback),
so a false positive costs one more model call and, for `edit_claims` and `claimed_files`, a wrong sentence in the
saved answer (`edit_claims` also drops the replaced sentence's end punctuation: "...with read_file all tests pass.").

The review block's three other touches (t11, t12, t13) are not errors of the same kind: they say "Not verified: no test
checked the change" or "tests were not run after the last change", which is true of those turns.

## Real use: the read-out for later
Every rewrite is logged as a turn event ("final_rewrite" with its reason, "edit_claim", "agent_claim"); the
`claimed_files` correction was not, so it now logs one ("final_rewrite", `claimed_files.REASON`). The read-out:

    python scripts/bench/profile_runs.py --rewrites --data-dir <copy of data> [--json counts.json]

(`scripts/bench/rewrite_counts.py`) counts the events per reason from the task store of every chat space (every
turn, whatever the trace mode, of the runs it keeps: the last 60 of each chat, `MAX_RUNS_PER_CHAT`, older runs leave
with their events) and from the trace files (traced turns only), side by side, never summed, with the
check of this item named and the rate per recorded run. Dry run on a copy of CarlEgid's data (made with SQLite's
backup API from a read-only connection, plus a copy of `traces/`; the live folder was not written): 2 recorded runs,
0 coding, no event of the four checks; the traces hold one `final_rewrite` of another check (named_method_check)
from a chat that is no longer in the task store, which is why the two sources are shown apart.

## What stays open
- **Real-chat confirmation**: a count says how often a check fired, not whether the claim was true; that needs the
  chats read after real use (`--rewrites` on a copy, then the touched answers judged by hand).
- The set was written by the same author as the analysis: real answers will differ. The hard cases are the useful
  part: `tests/tooling/test_claims_false_positive.py` fails on any NEW false positive (the known nine may only
  shrink), so a fix of the table above shows as a smaller set.
- The fixes in the table are proposals: each changes a check's behaviour and needs its own tests and the set run
  again (no detector was changed here).

Files: `bench/claims_fp/cases.json`, `scripts/eval/claims_false_positive.py`, `scripts/bench/rewrite_counts.py`,
`scripts/bench/profile_runs.py` (`--rewrites`), `engine/agents/loop/claimed_files.py` (the trace event),
`tests/tooling/test_claims_false_positive.py`, `tests/unit/agents/loop/test_claimed_files.py`.
