# CarlEgid — what has been measured

Every public sentence about CarlEgid's quality or speed is a bullet of this file, and every bullet links to a recorded
result of a pre-registered experiment (eval/plans/, eval/results/; TODO.md LAUNCH PLAN rules R1, R4, R6). A claim
without a link, with a broken link, or with a result recorded under an older version of its plan fails CI
(engine/maintenance/evaluation/claims.py). Anything not listed here is not claimed: the manual and the README say
what CarlEgid does, never how well, unless they quote a line of this file (checked on both by
tests/tooling/test_readme_wording.py: a quality or speed word or a percentage stands only on a line that points here;
the threshold of a rule, such as "kept only if at least 2 % faster", says when CarlEgid does something and is allowed).

Results are reported with their interval; a result that did not meet its plan's thresholds is listed too, as it is.
The method and the raw numbers of the comparisons below (PC-1.1, PC-1.2, and PC-1.3 as a description) are in
[COMPARISONS.md](COMPARISONS.md), with a section of null and negative results.

## Words for inner states (L4.4)

Any inner state a module computes (a mood, a need, a state like tiredness, curiosity and the rest) is described in
FUNCTIONAL terms only: a variable of a program, computed by rules taken from named theories (each module cites its
own) and from the real state of the computer and the conversation, that changes what CarlEgid says and does. It is
not claimed to be experienced, felt or conscious, and not claimed to be a psychologically valid model of a human mind.

The public pages therefore say "a mood variable", "a state that works like tiredness", "the model of curiosity", and
never "it feels", "it is conscious", "it really suffers" or "a psychologically accurate mind". Whether a function
helps is a measure, reported here like any other result (L4.1, L4.2); until then it is described, not claimed. CI
refuses an experience or consciousness claim on a public page (engine/maintenance/evaluation/claims.py
experience_claims).

## Quality

Documents with citations, against Open WebUI v0.14.0 (plan
[l7-documents-v2](../eval/plans/l7-documents-v2.yaml), run 2026-12-09). Setup: 35 questions over 19 private files in
three collections (4 questions have no answer in the files), the same answer model (qwen3.5:4b) and embedding
model (bge-m3) on both sides, one RTX 3070 Laptop (8 GB). Correctness is decided by a judge (qwen3.5:9b) that agreed
with 70 hand-labelled answers (kappa 1.0, which may mean the calibration set is easy). Intervals are 98.33%
(three planned looks), paired by question; all 35 questions were asked.

- Correct answers: CarlEgid 91.4%, Open WebUI 80.0%, a difference of +11.4 points (interval 0.0 to +25.7). This meets the plan's "at least as correct" bar (low end above -5 points). The gain itself is not established: the 4 questions only one system got right all went to CarlEgid, McNemar p = 0.125. ([result](../eval/results/l7-documents-v2/2026-12-09-pc12.json))
- Citations: precision 96.3% against 95.1% (+1.2 points, interval -1.9 to +6.8, 27 questions), recall 95.2% against 87.1% (+8.1 points, interval -3.2 to +22.6, 31 questions): not significantly different. Every CarlEgid answer cited a file; 4 of Open WebUI's 35 cited none. ([result](../eval/results/l7-documents-v2/2026-12-09-pc12.json))
- Against CarlEgid: Open WebUI's answers kept closer to the expected documents (0.917 against 0.849 of sentences passing CarlEgid's own document check, engine/knowledge/grounding.py; recorded as "faithfulness" then, it is a self-check, not an independent faithfulness measure: faithfulness is not measured), and both systems got question 25 wrong. Neither system read the one scanned PDF without OCR: both indexed the other 18 files; CarlEgid marked the scan as needing OCR, Open WebUI reported a failure. ([result](../eval/results/l7-documents-v2/2026-12-09-pc12.json))

The mean answer time (1.3 s for CarlEgid, 41.2 s for Open WebUI) is recorded in the result but not claimed: the gap
was not investigated and is probably Open WebUI's extra query-generation call and model reloads on a shared Ollama.

## Speed

Fine-tuning against Unsloth (plan [t55-finetune-200](../eval/plans/t55-finetune-200.yaml), run 2026-12-09). Setup:
QLoRA rank 16 on Qwen3-1.7B, 200 measured steps of the same token batches (1,024 x 2 tokens) for every engine, one
RTX 3070 Laptop (8 GB). Unsloth ran as a black box in its own environment (transformers 5.5.4, peft 0.18.1;
CarlEgid's: 5.15.0, 0.21.2). The plan allowed three passes; its stopping rule stopped it after the first, because
both speed intervals already excluded a tie. Intervals are 98.33%.

- Training speed: CarlEgid's engine as shipped trained 1,863 tokens/s, Unsloth 1,515 tokens/s on the same batches: a ratio of 1.23 (interval 1.19 to 1.27). CarlEgid's run had the lower GPU clock (1,410 MHz against 1,425), so the clock does not explain the gap. ([result](../eval/results/t55-finetune-200/2026-12-09-pc11.json))
- Same loss: at steps 50, 100, 150 and 200 every engine's loss stays within about 0.003 of the others (3.209 CarlEgid, 3.208 Unsloth, 3.211 peft at step 200); CarlEgid's largest gap from the peft reference over all steps is 0.016 (0.017 with the cache off; Unsloth's 0.010), the bar is 0.05. ([result](../eval/results/t55-finetune-200/2026-12-09-pc11.json))
- Memory: with its dequantisation cache off, CarlEgid trained at the same speed (1,861 tokens/s, ratio 1.23, interval 1.20 to 1.27) and peaked at 2,322 MB in nvidia-smi against Unsloth's 2,382 MB (torch: 1,746 against 1,828 MB). ([result](../eval/results/t55-finetune-200/2026-12-09-pc11.json))

## Measured and not adopted

- The dequantisation cache, on by default, brought no measurable speed (1,863 against 1,861 tokens/s). By design it fills the video memory the training step leaves idle and gives it back when the room shrinks, so the run peaked at 5,182 MB in nvidia-smi against 2,322 MB with the cache off (Unsloth: 2,382 MB). Since 2026-12-10 (owner's decision) it is off by default on cards up to 8 GB and on above (`mlresearch.training_dequant_cache: auto`; `on` brings it back). ([result](../eval/results/t55-finetune-200/2026-12-09-pc11.json))

## Coding against OpenHands: described, not claimed

Two pilots of 4 tasks each (240 s per task) and one run of 12 unseen tasks (300 s per task), all on the same local
model (qwen3.5:9b); none detects a difference, so none is a claim either way (details and caveats in [COMPARISONS.md](COMPARISONS.md), PC-1.3).

- Unfavourable: CarlEgid resolved 1 of 4 tasks, OpenHands Agent Canvas 1.46.0 3 of 4 (McNemar p = 0.5); CarlEgid timed out on 3 and edited a protected path once. ([result](../eval/results/ca0-trials4/trials-20261212_140503.json))
- Null and contaminated: CarlEgid's lean mode, its full harness and OpenHands resolved 4 of 4 each, on the same 4 tasks the lean mode had been tuned on; CarlEgid's model calls were not measured in that run (recorded as 0). ([result](../eval/results/ca0-lean3/lean3-3.json))
- Unfavourable, not significant: on 12 tasks never used for tuning, CarlEgid resolved 4, OpenHands Agent Canvas 1.46.0 5 and the same model in a minimal loop 3 (CarlEgid against OpenHands -0.08, interval -0.42 to 0.25, McNemar p = 1.0); CarlEgid hit the 300 s limit on 7 tasks and read the most prompt tokens. ([result](../eval/results/ca0-new3arm/new3arm-r1.json))

## Notes on the 2026-12-09 runs

The three plans written that morning carry a `fixed_at` time later than the commit that added them (07:10, 07:40 and
08:10, written ahead by mistake). `fixed_at` is part of each plan's fingerprint, so it cannot be corrected without
breaking the link to the results. The git history is the record: t55-finetune-200 was committed at 06:16 and its run
recorded at 06:27; l7-documents-v2 was committed at 06:25 and its run recorded at 06:57; ca0-reduced was committed at
06:39, before its run started.

The coding comparison against OpenHands (plan [ca0-reduced](../eval/plans/ca0-reduced.yaml), up to about 20 hours
of GPU) was stopped by the owner at 07:18, before any task was graded. A one-hour pilot is planned instead
([ca0-1h](../eval/plans/ca0-1h.yaml): 4 tasks, 420 s each); 4 pairs cannot establish a difference, so it will be
listed here as a description, whatever it shows. It never ran; the two 4-task pilots above (2026-12-12 and
2026-12-14) took its place.
