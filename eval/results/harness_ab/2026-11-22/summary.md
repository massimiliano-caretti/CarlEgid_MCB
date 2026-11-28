# Harness A/B

Ended: calibrate-only. Wall clock used 2 of 180 min, 0 run(s).

## Arms

- **A** (engine, auto): CarlEgid today (carlegid tools, current coding model)
- **B** (harness, qwen3.8:27b-pi): pure pi harness on the pi adapter
- **C** (engine, qwen3.8:27b-pi): CarlEgid + pi dialect (dual tools) on the pi adapter
- **D** (engine, qwen3.8:27b-pi): CarlEgid + pi dialect, standard tools only, on the pi adapter

## Decision rule

Combined ON only if the combined arm (C, else D) has passes >= A and >= B in EVERY category and loses at most `tolerance` tasks that A or B solved; otherwise each category is routed to the arm with the most passes (ties: the lower mean time). Only tasks every arm completed count (paired).

## Verdict

No task was completed by every arm: nothing can be decided.

## Statistical strength

no complete task: nothing can be concluded

## Tasks per arm for other 27B speeds (planner, same budget and arms)

| 27B generation tok/s | prefill tok/s | load s | tasks per arm | arms | blocks of | planned min |
|---|---|---|---|---|---|---|
| 3 | 60 | 120 | 2 | A, B, C, D | 1 | 110 |
| 6 | 120 | 90 | 4 | A, B, C, D | 1 | 137 |
| 10 | 200 | 60 | 7 | A, B, C, D | 1 | 148 |
| 3 | 60 | 120 | 3 | A, B, C | 1 | 114 |
| 6 | 120 | 90 | 7 | A, B, C | 1 | 155 |
| 10 | 200 | 60 | 10 | A, B, C | 1 | 157 |
