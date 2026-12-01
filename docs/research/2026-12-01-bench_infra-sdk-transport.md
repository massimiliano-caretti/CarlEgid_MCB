# Coding bench on the SDK transport, and the evaluation package (2026-12-01)

TODO_LIST S1 (SDK benchmarks: TurnResult, the bench moved onto the SDK) and L8.3 (the reproducible evaluation package).

## S1: what changed

- `carlegid_sdk.TurnResult` (integrations/python-client/carlegid_sdk/turn_result.py): files changed, diff, tests run,
  resources, trace names and events of one turn, from its stream and its Run page; a value the engine did not report
  is `None`, never 0. `CarlEgidClient.measure(prompt)` returns it; `carlegid_client.CarlEgidClient.download()` reads a
  trace file as bytes.
- The coding bench has `--transport httpx|sdk` (default `httpx`, the reference path, unchanged). The SDK path
  (scripts/bench/coding_bench_sdk.py) sends the same requests and counts the stream and the Run page with the same
  functions, now shared (`count_event`, `log_event`, `numbers_from_view` in coding_bench_turns.py). It adds a
  `turn.json` (the TurnResult) to each task's artifacts; the row itself is the same.

## Equivalence (tests/tooling/test_bench_transports.py)

A fake engine over real HTTP (tests/clients/local_engine_fake.py `BenchEngine`) scripts one turn with a permission
request, a failed tool, a repeated activity phase, an error, the final activity numbers, a Run page with
verification, claims and telemetry, and two trace files (one with an invalid name). On both transports:

| Check | Result |
|---|---|
| stream stats, events log (without the time stamps), requests sent | identical |
| run numbers, run.json, traces/*.jsonl bytes | identical |
| v1 task row (without `seconds` / `timing`) and the requests of the whole task | identical |
| v2 engine turn: stats, numbers, budget, events.jsonl, requests | identical |
| budget stop (0.3 s), rollback check, follow-up answers | identical |
| a turn never answered | `read_timeout` on the SDK path too (idle timeout = the httpx client's 3600 s) |

## Cost of the stream (method and numbers)

Script: a fake engine streams 20 402 events (20 000 text deltas, 400 tool calls / results, 1 000 activity events);
each path reads the whole stream with an events log, 30 interleaved repetitions after one warm-up, Python 3.12.14,
httpx 0.28.1, on the shared machine (load average about 65 on 20 cores during the run: other jobs, so the spread is
wide). `old` = coding_bench_turns.stream_turn at HEAD before the change, `new` = after, `sdk` = SdkEngine.stream_turn.

| Path | Median wall | Min | Traced peak memory |
|---|---|---|---|
| old (httpx) | 285 ms | 171 ms | 469 KiB |
| new (httpx, default) | 290 ms | 168 ms | 471 KiB |
| sdk | 512 ms | 268 ms | 1 245 KiB |

The default path does not move (+5 ms median, -3 ms min: noise at this load). The SDK path costs about 11 us more per
event (urllib + the shared SSE parser + a queue between threads): about 0.2 s over a 20 000-event turn of several
minutes. Its memory is the events it keeps for the TurnResult; keeping the text deltas too made it 8 MiB, so they
are dropped (the answer comes with `message_end`). Until a live A/B shows the same rows on a real engine, the default
stays `httpx`.

## L8.3: the package

`python scripts/release/eval_package.py --model NAME=DIGEST` from this commit (dirty tree allowed for the
measurement): 887 files, 788 KB, about 2.4 s; the same commit gives the same bytes; `--verify` finds a changed
file. eval/REPRODUCE.md now has a row for every committed plan (12; the to-do line counted 13, the folder holds 12
plans and a README), and the test fails on a plan without one. lrn-0-baselines and lrn-3-skills have no runner in
this commit (their harness was removed with the features they measure): their rows say so.
