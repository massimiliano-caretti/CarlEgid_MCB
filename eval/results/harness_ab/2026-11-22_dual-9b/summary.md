# Harness A/B dual-9b

Ended: calibrate-only. Wall clock used 0 of 180 min, 0 run(s).

## Arms

- **A** (engine, qwen3.5:9b): CarlEgid today (carlegid tools, current coding model)
- **B** (harness, qwen3.5:9b): pure pi harness on qwen3.5:9b
- **C** (engine, qwen3.5:9b): CarlEgid + pi dialect (dual tools) on qwen3.5:9b
- **D** (engine, qwen3.5:9b): CarlEgid + pi dialect, standard tools only, on qwen3.5:9b

## Decision rule

Combined ON only if the combined arm (C, else D) has passes >= A and >= B in EVERY category and loses at most `tolerance` tasks that A or B solved; otherwise each category is routed to the arm with the most passes (ties: the lower mean time). Only tasks every arm completed count (paired).

## Verdict

No task was completed by every arm: nothing can be decided.

## Statistical strength

no complete task: nothing can be concluded

## Tasks per arm for other 27B speeds (planner, same budget and arms)

| 27B generation tok/s | prefill tok/s | load s | tasks per arm | arms | blocks of | planned min |
|---|---|---|---|---|---|---|
| 3 | 60 | 120 | 18 | A, B, C, D | 1 | 146 |
| 6 | 120 | 90 | 18 | A, B, C, D | 1 | 145 |
| 10 | 200 | 60 | 18 | A, B, C, D | 1 | 145 |
| 3 | 60 | 120 | 18 | A, B, C | 1 | 108 |
| 6 | 120 | 90 | 18 | A, B, C | 1 | 108 |
| 10 | 200 | 60 | 18 | A, B, C | 1 | 107 |
