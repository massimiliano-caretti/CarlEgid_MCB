# Redo and compare, and the personal regression suite (SG-4)

A past request is typed again, for you: the same request runs in a NEW chat on the current version, with the same
model, options and files, through the same chat path as a turn you type (`ChatRunner.stream_turn`). Then the two results
are compared side by side, mostly by code. A set of such requests, pinned as "conquered cases", becomes a personal
regression suite with one headline metric: **verified correct solutions per hour** (same model, no regressions). LAB-1
(the evaluation lab, docs/LAB.md) builds on the files described here.

Nothing runs unless you ask for it. An ordinary turn costs nothing: the replay code is imported only by its own routes.

## Use

- Web chat: under a saved answer, the compare icon **Rifai e confronta** (Redo and compare). Choose how permission
  requests are handled and press Start. The new chat `↻ <title>` opens and the turn runs there. When it ends, the
  comparison opens (**Prima e dopo**) and stays as a card on the new answer. **Fissa come caso conquistato** (Pin as a
  conquered case) adds that turn to your suite.
- CLI: `carlegid replay run [--chat ID --message ID] [--policy ask|same_as_original] [--allow-irreversible]
  [--no-judge] [--json]`, `carlegid replay pin [--expect not_worse|same|better] [--note TEXT]`, `carlegid replay cases`,
  `carlegid replay unpin CASE`, `carlegid replay suite`. Without `--chat` and `--message`, the CLI uses the last chat and
  its last message. Exit codes: 0 ok, 1 error, 3 a worse result, a regression or a failed case.
- API (only your own chats; another user's chat answers 404):

| Method | Path | Body / answer |
|---|---|---|
| POST | `/api/chat/{chat}/turns/{message}/replay` | `{policy, allow_irreversible, judge, wait}`. With `wait` false, the record as it starts; with `wait` true, the finished record |
| GET | `/api/replay/runs/{replay}` | a replay record (below) |
| POST | `/api/chat/{chat}/turns/{message}/pin` | `{expect, note, set}` returns the cases |
| GET | `/api/replay/cases` | `{cases: [...], last: {case id: latest result}}` |
| DELETE | `/api/replay/cases/{case}` | `{removed}` |
| POST | `/api/replay/suite` | `{policy (default same_as_original), allow_irreversible, judge, wait}` returns the suite run |
| GET | `/api/replay/suite/{run}` | the suite run with its report |

`{message}` may be any message of the turn: the request, or one of its answers.

## What is replayed

`engine/agents/replay/turn_source.py`:

- the request text exactly as saved;
- the model that answered (else the run's model, the request option or the chat's model);
- the request options the task store recorded (think, effort, profile, voice setting, output style, plan mode, seed,
  verification...). Full access and a turn's tool dialect are never carried over;
- the chat's settings (folder, project, voice setting, plan and permission mode, toolbox, knowledge collection...);
- the request's files, copied into the new chat, and its file-less cards.

Notes on a record explain what could not be the same: `earlier_messages` (the original turn had a history, and the
replay starts from an empty chat), `attachments_missing`, `options_unknown` (an older turn whose options were not
recorded), and `project_files_current` (the project's files are as they are now).

## Permission policy

`engine/agents/replay/permission_policy.py`. The policy is chosen when the replay starts:

- `ask` (the default): every dialog shows in the new chat and you answer it;
- `same_as_original`: the outcome of the original turn is re-applied for the same tool and arguments (it ran: allowed
  once; it was denied: denied). Anything new is denied and noted.

Irreversible actions are refused under both policies unless `allow_irreversible` is set for that replay. These are
outward tools (send e-mail and messages, push, pull requests, calendar, scheduling), package installs, and the explicit
confirmations of destructive actions and purchases. An explicit confirmation is always left to you, even when allowed.
Every replay request carries the rule `{"ask": outward tools}`, so those tools show their dialog even where your
settings made them automatic. Each decision is in the record's `permissions`:
`{tool, decision, reason: left_to_person | reapplied | new_denied | irreversible_refused | confirmation_left,
irreversible: outward | install | confirmation | ""}`.

## The comparison

`engine/agents/replay/snapshot.py` reduces a turn to a snapshot:
`{answer, answer_id, status, tools [{name, signature, arguments, ok, denied}], files [{name, kind, path, size, exists}],
timings {first_token_s, total_s}, tokens {prompt, output}, problems {denied, tool_errors, errors, problem_decisions,
repairs}, visual [visual-check scores], checks [{kind, status}], receipts {ok, failed}}`.

`engine/agents/replay/compare.py` gives each dimension a verdict, **better / same / worse / not_comparable**, with its
evidence:

| Dimension | Rule (code) |
|---|---|
| status | finished > question > other |
| answer | identical (whitespace aside): same; one side empty: decided. Otherwise the diff (similarity, words added and removed, the first changed lines) and, if asked, the model's judgement (below) |
| tools | same calls with the same arguments and the same failures: same. Fewer or more failed or denied calls: better or worse. Otherwise not comparable |
| files | broken files (missing or empty) decide. Fewer files: worse. The same kinds: same |
| visual | mean visual-check score, a step of 0.5 |
| checks | failed effect receipts, then the lowest verification or delivery status |
| problems | the total of denied calls, tool errors, errors, problem decisions and repairs: fewer is better |
| first_token, total_time | ±15 % is the same |
| tokens | ±10 % is the same |

The quality verdict covers status, answer, tools, files, visual, checks and problems. Any worse gives worse; otherwise
any better gives better; otherwise same. The cost verdict covers time and tokens and never changes the quality verdict.

**The model judge** (`engine/api/replay_judge.py`) is used only when code cannot decide the answer (two different
non-empty answers) and the replay asked for it. It is the Arena's pairwise judge, already used by the training gate
(`gate_samples`), run on the replay's own model and asked in both orders. A verdict is given only when both orders agree.
The dimension is then marked `by: "model"`, and the votes are kept as evidence.

For the card, a contact sheet of the first video of each side is made with SG-1's `visual_sheet`.

## Files

Everything is under `<data_dir>/replay/<user>/`, and `<user>` is `guest` without an account. They are plain JSON or
JSON Lines and belong to their user. A record of another user is never read: every line carries `user_id`, and a reader
skips lines it cannot parse and fields it does not know. Every object has `"format": 1`, and a later version only adds
fields.

### `cases.jsonl` (one pinned case per line)

```json
{"format": 1, "id": "…", "user_id": null, "created_at": "2026-12-18T10:00:00+00:00",
 "title": "first line of the request", "expect": "not_worse", "note": "", "set": "regression",
 "source": {"format": 1, "request": "…", "model": "qwen3.5:9b", "options": {"effort": "deep"}, "chat": {"code_folder": "…"},
            "project_id": null, "title": "…", "attachments": [{"name": "a.png", "path": "/…/a.png", "kind": "image"}],
            "cards": [], "allowed": ["<sha256 of tool+arguments>"], "denied": [], "conversation_id": "…",
            "message_id": "…", "earlier_messages": 0, "recorded_options": true},
 "baseline": {"…": "a snapshot (above)"}}
```

`expect` takes one of three values. `not_worse` passes when the quality verdict is same or better, `same` passes only
when it is same, and `better` only when it is better. Pinning the same turn again replaces its case. A case keeps its
source and baseline, so it still runs after its chat is deleted.

`set` is the lab's set of the case (EV-9, docs/LAB.md): `development`, `regression` (the default, also of a line
without the field) or `unseen`. An unseen case is listed without its title, note and chat, and the suite run skips it:
only the lab's gate and A/B run it.

### `results.jsonl` (one line per case per suite run, appended)

```json
{"format": 1, "suite_run": "…", "case_id": "…", "started_at": "…", "seconds": 84.2, "passed": true, "verified": true,
 "regression": false, "verdict": "same", "cost": "better", "replay_id": "…", "conversation_id": "…",
 "dimensions": {"answer": "same", "tools": "same", "...": "..."}, "error": ""}
```

- **passed**: the quality verdict meets `expect`;
- **verified**: passed, and the answer dimension was decided (by code, or by the judge's agreeing votes). A passed case
  whose answer nobody could decide is *unverified* and never counts as a solution;
- **regression**: the case passed at its previous run and does not pass now.

### `runs/<replay id>.json` (one replay, the last 200 kept)

`{format, id, user_id, status: running|done|failed, created_at, finished_at, seconds, conversation_id (the new chat),
case_id, source {conversation_id, message_id, request, model}, options {policy, allow_irreversible, judge}, notes,
permissions, errors, before (snapshot), after (snapshot), comparison {verdict, cost, dimensions [{dimension, verdict,
before, after, by: code|model, evidence}]}, sheets {before|after: {image (PNG base64), frames, duration, file}}}`

### `suite/<run id>.json` (one suite run, the last 50 kept)

`{format, id, user_id, status: running|done|stopped, started_at, finished_at, options, total, done, current, report}`.
The report has this shape:

```json
{"cases": 12, "passed": 11, "verified": 10, "unverified": 1, "failed": 1, "errors": 0, "regressions": ["case id"],
 "worse": ["case id"], "seconds": 1630.4, "hours": 0.4529, "verified_per_hour": 22.08,
 "per_case": [{"case_id": "…", "title": "…", "seconds": 84.2, "passed": true, "verified": true, "regression": false,
               "verdict": "same", "cost": "better", "replay_id": "…", "error": ""}]}
```

**verified_per_hour** = verified cases / (the cases' wall seconds / 3600). It is null before anything has run. Cases run
one after the other, and there is one suite run at a time per user. Nobody answers dialogs during a suite, so it uses
`same_as_original` by default.
