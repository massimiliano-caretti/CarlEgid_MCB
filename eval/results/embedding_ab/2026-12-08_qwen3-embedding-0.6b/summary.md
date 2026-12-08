# Document-search embedding A/B (2026-12-08 10:35)

A = bge-m3, B = qwen3-embedding-0.6b. Load averages (1/5/15 min) at the start: [48.8, 35.74, 42.67], at the end: [7.34, 10.4, 25.06].

## Quality, hybrid (headline questions)

| model | lang | n | MRR | nDCG@5 | source_hit@5 | answer_recall@5 |
|---|---|---|---|---|---|---|
| bge-m3 | all | 30 | 0.933 | 0.937 | 1.000 | 1.000 |
| bge-m3 | en | 23 | 0.957 | 0.948 | 1.000 | 1.000 |
| bge-m3 | it | 6 | 0.833 | 0.887 | 1.000 | 1.000 |
| bge-m3 | mixed | 1 | 1.000 | 1.000 | 1.000 | 1.000 |
| qwen3-embedding-0.6b | all | 30 | 0.944 | 0.941 | 1.000 | 1.000 |
| qwen3-embedding-0.6b | en | 23 | 0.949 | 0.945 | 1.000 | 1.000 |
| qwen3-embedding-0.6b | it | 6 | 0.917 | 0.913 | 1.000 | 1.000 |
| qwen3-embedding-0.6b | mixed | 1 | 1.000 | 1.000 | 1.000 | 1.000 |

## Quality, dense (headline questions)

| model | lang | n | MRR | nDCG@5 | source_hit@5 | answer_recall@5 |
|---|---|---|---|---|---|---|
| bge-m3 | all | 30 | 0.967 | 0.968 | 1.000 | 1.000 |
| bge-m3 | en | 23 | 0.978 | 0.977 | 1.000 | 1.000 |
| bge-m3 | it | 6 | 0.917 | 0.925 | 1.000 | 1.000 |
| bge-m3 | mixed | 1 | 1.000 | 1.000 | 1.000 | 1.000 |
| qwen3-embedding-0.6b | all | 30 | 0.944 | 0.943 | 1.000 | 1.000 |
| qwen3-embedding-0.6b | en | 23 | 0.957 | 0.964 | 1.000 | 1.000 |
| qwen3-embedding-0.6b | it | 6 | 0.889 | 0.852 | 1.000 | 1.000 |
| qwen3-embedding-0.6b | mixed | 1 | 1.000 | 1.000 | 1.000 | 1.000 |

## Paired B - A (all headline questions)

| mode:metric | diff | 95% CI | B wins / losses / ties |
|---|---|---|---|
| hybrid:mrr | +0.011 | [-0.017, +0.050] | 1 / 1 / 28 |
| hybrid:ndcg@5 | +0.004 | [-0.010, +0.018] | 2 / 1 / 27 |
| hybrid:source_hit@5 | +0.000 | [+0.000, +0.000] | 0 / 0 / 30 |
| hybrid:answer_recall@5 | +0.000 | [+0.000, +0.000] | 0 / 0 / 30 |
| dense:mrr | -0.022 | [-0.061, +0.000] | 0 / 2 / 28 |
| dense:ndcg@5 | -0.025 | [-0.060, +0.002] | 1 / 3 / 26 |
| dense:source_hit@5 | +0.000 | [+0.000, +0.000] | 0 / 0 / 30 |
| dense:answer_recall@5 | +0.000 | [+0.000, +0.000] | 0 / 0 / 30 |

## Cost (interleaved, same load)

| model | s / 1000 chunks (median, min) | server CPU s / 1000 chunks | query ms p50 / p95 | RSS idle / peak MB | vector bytes | index bytes (vectors / db) |
|---|---|---|---|---|---|---|
| bge-m3 | 212.3 / 207.9 | None | 68.8 / 87.5 | None / None | 4096 | 135168 / 1196032 |
| qwen3-embedding-0.6b | 697.7 / 443.4 | 2590.2 | 237.2 / 342.2 | 1099.9 / 1105.3 | 4096 | 135168 / 1196032 |
