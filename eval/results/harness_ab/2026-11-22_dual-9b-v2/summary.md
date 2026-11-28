# Harness A/B dual-9b-v2

Ended: the time left fits no further task on every arm. Wall clock used 141 of 145 min, 16 run(s).

## Arms

- **A** (engine, qwen3.5:9b): CarlEgid today (carlegid tools, current coding model)
- **B** (harness, qwen3.5:9b): pure pi harness on qwen3.5:9b
- **C** (engine, qwen3.5:9b): CarlEgid + pi dialect (dual tools) on qwen3.5:9b
- **D** (engine, qwen3.5:9b): CarlEgid + pi dialect, standard tools only, on qwen3.5:9b

## Decision rule

Combined ON only if the combined arm (C, else D) has passes >= A and >= B in EVERY category and loses at most `tolerance` tasks that A or B solved; otherwise each category is routed to the arm with the most passes (ties: the lower mean time). Only tasks every arm completed count (paired).

## Passes (complete tasks only)

| category | A | B | C | D |
|---|---|---|---|---|
| bugfix | 1/1 | 1/1 | 0/1 | 0/1 |
| feature | 0/1 | 1/1 | 0/1 | 0/1 |
| refactor | 1/1 | 1/1 | 1/1 | 1/1 |
| multi_file | 0/1 | 1/1 | 0/1 | 0/1 |
| **overall** | **2/4** | **4/4** | **1/4** | **1/4** |

## Paired comparisons

| pair | tasks | only first solved | only second solved | sign test p (two-sided) |
|---|---|---|---|---|
| C vs A | 4 | - | micro/m01_clamp_order | 1.0 |
| C vs B | 4 | - | micro/m01_clamp_order, micro/m04_order_discount, own/hab06_multi_currency | 0.25 |
| D vs A | 4 | - | micro/m01_clamp_order | 1.0 |
| D vs B | 4 | - | micro/m01_clamp_order, micro/m04_order_discount, own/hab06_multi_currency | 0.25 |

## Time and tokens per task

| arm | mean s / task | mean tokens in | mean tokens out | mean steps |
|---|---|---|---|---|
| A | 421 | 95514 | 2172 | 9 |
| B | 179 | 6316 | 1371 | 7 |
| C | 422 | 111872 | 2407 | 10 |
| D | 430 | 215410 | 3312 | 18 |

## Verdict

**Combined not ON.**
- C: behind in bugfix, feature, multi_file; lost micro/m01_clamp_order, micro/m04_order_discount, own/hab06_multi_currency (tolerance 0)
- D: behind in bugfix, feature, multi_file; lost micro/m01_clamp_order, micro/m04_order_discount, own/hab06_multi_currency (tolerance 0)

Routing per category (most passes, ties to the faster arm):

| category | arm |
|---|---|
| bugfix | B |
| feature | B |
| refactor | B |
| multi_file | B |

## Statistical strength

4 complete task(s). A two-sided sign test needs at least 6 discordant tasks, all in one direction, to reach p < 0.05. C vs A: 0 win(s), 1 loss(es) on 1 discordant task(s), p = 1.0 (not significant). C vs B: 0 win(s), 3 loss(es) on 3 discordant task(s), p = 0.25 (not significant). D vs A: 0 win(s), 1 loss(es) on 1 discordant task(s), p = 1.0 (not significant). D vs B: 0 win(s), 3 loss(es) on 3 discordant task(s), p = 0.25 (not significant). A non-significant result means the run cannot tell the arms apart, not that they are equal; the rule below is a pre-declared decision on what was observed, not a proof.

## Tasks per arm for other 27B speeds (planner, same budget and arms)

| 27B generation tok/s | prefill tok/s | load s | tasks per arm | arms | blocks of | planned min |
|---|---|---|---|---|---|---|
| 3 | 60 | 120 | 15 | A, B, C, D | 1 | 124 |
| 6 | 120 | 90 | 15 | A, B, C, D | 1 | 123 |
| 10 | 200 | 60 | 15 | A, B, C, D | 1 | 123 |
| 3 | 60 | 120 | 18 | A, B, C | 1 | 117 |
| 6 | 120 | 90 | 18 | A, B, C | 1 | 117 |
| 10 | 200 | 60 | 18 | A, B, C | 1 | 116 |
