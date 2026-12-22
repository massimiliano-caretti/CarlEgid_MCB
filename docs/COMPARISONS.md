# CarlEgid against other tools — method and raw results

This page gives the method and the raw numbers behind the comparisons of [docs/CLAIMS.md](CLAIMS.md) (PC-1.4 of
docs/documenti_di_piano/PLAN_PREFERRED_CHOICE.md). The claims themselves, with their intervals, are only those of CLAIMS.md; this page
adds nothing to them. Every number below is copied from a recorded result: the public record in `eval/results/`
(committed) and, where marked, the run's full record (`data/results/<plan>/<run>.json`, written by the same run on the
same computer, kept out of git like all of `data/`).

| | Plan (written before the run) | Harness | Public record |
|---|---|---|---|
| PC-1.1 fine-tuning against Unsloth | [t55-finetune-200](../eval/plans/t55-finetune-200.yaml) | `scripts/bench/finetune_vs_unsloth.py` | [2026-12-09-pc11.json](../eval/results/t55-finetune-200/2026-12-09-pc11.json) |
| PC-1.2 documents against Open WebUI | [l7-documents-v2](../eval/plans/l7-documents-v2.yaml) | `scripts/bench/rag_vs_openwebui.py` | [2026-12-09-pc12.json](../eval/results/l7-documents-v2/2026-12-09-pc12.json) |
| PC-1.3 coding against OpenHands (descriptive: 4 tasks, then 12) | [ca0-trials4](../eval/plans/ca0-trials4.yaml), [ca0-lean3](../eval/plans/ca0-lean3.yaml), [ca0-new3arm](../eval/plans/ca0-new3arm.yaml) | `scripts/bench/coding_vs_openhands.py` | [trials-20261212_140503.json](../eval/results/ca0-trials4/trials-20261212_140503.json), [lean3-3.json](../eval/results/ca0-lean3/lean3-3.json), [new3arm-r1.json](../eval/results/ca0-new3arm/new3arm-r1.json) |

**PC-1.3 is recorded as a description only (n = 4), never as a win or a loss.** The full campaign ([ca0-reduced](../eval/plans/ca0-reduced.yaml)) was stopped by the owner on 2026-12-09 at 07:18, before any task was graded, and the one-hour pilot [ca0-1h](../eval/plans/ca0-1h.yaml) never ran. Two 4-task pilots ran instead, below in "PC-1.3"; the first is unfavourable to CarlEgid, the second is contaminated. Both are also in "Null and negative results".

The computer for both runs: one laptop with an NVIDIA RTX 3070 Laptop GPU (8 GB) and an Intel Core i7-12700H, Linux
7.0.0-44, Python 3.12.14. Both plans accept an idle resident of another application on the GPU (about 0.6 GB of
video memory) and no other compute work. Both plans were committed before their run (the timing notes are in
CLAIMS.md, "Notes on the 2026-12-09 runs").

## PC-1.1 — fine-tuning against Unsloth

**Question.** Does CarlEgid's own training engine, as shipped, train at least as fast as Unsloth on the same batches,
with the same loss, and (with its dequantisation cache off) in no more video memory?

**Method** (plan t55-finetune-200, recorded 2026-12-09 06:27, commit `0b95ce36f957`).

- Model and method: Qwen3-1.7B (local safetensors, digest `ed08c67b2389e5ce`), QLoRA: NF4 with double quantisation,
  bf16 compute, rank 16, alpha 32, dropout 0, the seven projections; AdamW, constant learning rate 2e-4, clipping 1.0,
  gradient checkpointing on every layer, seed 42.
- Data: 320 chat examples built offline from the repository's docs, tokenised once with Qwen3-1.7B's chat template,
  loss on the assistant turn only, cut into 203 fixed batches of 2 x up to 1,024 tokens (sha256 `559eac998fe35647`,
  checked before each pass). Every arm sees the same token ids at every step: 3 warm-up steps, then 200 measured
  steps, 181,368 trained tokens.
- Arms, each in a fresh process: `carlegid_triton` (CarlEgid's kept kernels, every layer recomputed),
  `carlegid_triton_nocache` (the same without the dequantisation cache), `unsloth` (Unsloth 2026.11.10 run as a black
  box in Unsloth Studio's own Python: never installed into, never modified, its code never read) and `peft` (the
  plain transformers + peft reference for the loss).
- Order and guards: one pass in the plan's order (`carlegid_triton_nocache`, `unsloth`, `peft`, `carlegid_triton`),
  each arm starting at or below 68 °C, the shared GPU lock held for the whole pass, no chat in progress.
- Analysis: tokens per second against Unsloth, a bootstrap interval of the difference (10,000 resamples, seed 42,
  the measured steps resampled within the pass, the same steps for both arms) at 98.33% (three planned looks,
  Bonferroni). A comparison stops when its interval excludes 0 and its ratio is outside the tie band of ±7% (the
  laptop's clock moves about that much between runs). Both comparisons stopped after the first pass, so the run
  stopped there (`stopped_by: rule`, 1 of 3 passes).
- Thresholds fixed in advance: speed ratio at least 1.0 (faster or a tie), the cache-off arm's peaks (torch and
  nvidia-smi) no higher than Unsloth's, every arm's loss within 0.05 of peft at every step. All four were met.

**Software.** CarlEgid's arms and peft: torch 2.11.0, transformers 5.15.0, peft 0.21.2, bitsandbytes 0.50.2, triton
3.6.0, liger-kernel 0.8.5. Unsloth's: torch 2.11.0+cu128, transformers 5.5.4, peft 0.18.1, bitsandbytes 0.50.2,
triton 3.6.0, unsloth and unsloth_zoo 2026.11.10.

**Raw results, per arm** (public record; the step-time spread and the times outside the measured steps are from the
full record).

| Arm | tokens/s | median step (s) | step time, 10th-90th percentile (s) | measured steps (s) | warm-up (s) | wall (s) | SM clock (MHz) | tokens/s per MHz | torch peak (MB) | nvidia-smi peak (MB) | max temp (°C) |
|---|---|---|---|---|---|---|---|---|---|---|---|
| `carlegid_triton` | 1,863.0 | 0.5007 | 0.254-0.696 | 97.4 | 2.1 | 106.5 | 1,410 | 1.3213 | 4,405 | 5,182 | 87 |
| `carlegid_triton_nocache` | 1,861.2 | 0.4980 | 0.272-0.668 | 97.4 | 2.3 | 106.6 | 1,545 | 1.2047 | 1,746 | 2,322 | 86 |
| `unsloth` | 1,514.7 | 0.6257 | 0.373-0.791 | 119.7 | 17.2 | 159.6 | 1,425 | 1.0629 | 1,828 | 2,382 | 87 |
| `peft` | 799.6 | 1.2499 | 0.543-1.571 | 226.8 | 3.8 | 237.8 | 1,410 | 0.5671 | 6,718 | 7,200 | 87 |

The warm-up steps are not measured: Unsloth's first step took 15.9 s (it compiled 2 graphs), CarlEgid's 1.1 s.

**Speed against Unsloth** (98.33% intervals).

| Arm | difference (tokens/s) | interval | ratio | interval | verdict |
|---|---|---|---|---|---|
| `carlegid_triton` | +348.2 | +303.9 to +396.1 | 1.2299 | 1.1943 to 1.2711 | faster |
| `carlegid_triton_nocache` | +346.5 | +305.2 to +390.2 | 1.2287 | 1.1950 to 1.2674 | faster |

**Loss** (the mean loss of the 10 steps ending at each measured step).

| Arm | step 50 | step 100 | step 150 | step 200 | largest gap from peft, any step |
|---|---|---|---|---|---|
| `carlegid_triton` | 3.7827 | 3.1818 | 3.0486 | 3.2092 | 0.0155 |
| `carlegid_triton_nocache` | 3.7831 | 3.1818 | 3.0485 | 3.2110 | 0.0173 |
| `unsloth` | 3.7804 | 3.1811 | 3.0493 | 3.2079 | 0.0099 |
| `peft` | 3.7807 | 3.1810 | 3.0518 | 3.2106 | reference |

Step by step, `carlegid_triton` minus `unsloth`: mean +0.00058 (interval +0.00001 to +0.00111), largest 0.01324;
the cache-off arm: mean +0.00089 (+0.00039 to +0.00142), largest 0.01487.

**Limits.** One pass on one laptop: the plan's stopping rule ended the run there, and the passes in reverse order
that would separate a clock effect from a real gap did not run. The clock does not favour CarlEgid in this pass
(`carlegid_triton` ran at 1,410 MHz, Unsloth at 1,425). The kernels were developed on earlier batches of the same
builder, so this is a regression benchmark, not an unseen test. With the cache on, CarlEgid used more video memory
than Unsloth (5,182 against 2,382 MB in nvidia-smi): the cache fills what the step leaves idle, and since 2026-12-10
it is off by default on cards up to 8 GB (CLAIMS.md, "Measured and not adopted").

## PC-1.2 — documents with citations against Open WebUI

**Question.** On the same answer and embedding models, does CarlEgid answer questions about private documents at least
as correctly as Open WebUI v0.14.0, and cite the right files more precisely and more completely?

**Method** (plan l7-documents-v2, recorded 2026-12-09 06:57, commit `6f053f911627`).

- Questions: the 35 of `bench/rag_qa/questions.json` over 19 files in three collections (Home, Work, Papers); 31 have
  an answer in the files, 4 do not (one of them a collection-scope question); q25 needs OCR, which was off in both
  systems. The files are the benchmark's own fixtures, not anybody's real documents.
- Models, the same on both sides through Ollama: answers `qwen3.5:4b` (`96f38c742e0a`), embeddings `bge-m3`
  (`790764642607`); thinking off, temperature 0, seed 42.
- Open WebUI: the image `ghcr.io/open-webui/open-webui:v0.14.0`
  (`sha256:91698f9fdb11b70a07db780f95a1d4dd06ffdfa36a0830424bb0ff4312e12c10`), a fresh instance, embeddings through
  Ollama, every other retrieval setting at its default (top 10, chunks of 1,024 characters with 100 overlap, no hybrid
  search, no reranker, query generation on, its own answer template with [n] citations), one knowledge base per
  collection, telemetry off.
- CarlEgid: the real knowledge index of the run's commit (hybrid retrieval with rank fusion, contextual headers,
  query decomposition auto, reranker off, OCR off), the top 5 excerpts, its answer prompt with [n] citations.
- Correctness: a judge model (`qwen3.5:9b`, larger than the answer model, blind to the system) compared each answer
  with a reference answer written before any system answered. It was calibrated first on 70 hand-labelled answers:
  70 of 70 agreed, kappa 1.0 (the plan's floor was 0.6; a perfect score may mean the calibration set is easy).
- Citations: a file counts as cited when the answer names it or cites by number an excerpt that came from it.
  Precision = cited files that hold the answer / cited files, over the questions where both systems cite something;
  recall = files holding the answer that are cited / files holding it, over the answerable questions.
- Analysis: correctness by McNemar with a bootstrap interval of the difference; precision and recall by a paired
  bootstrap (10,000 resamples, seed 42); intervals at 98.33% (looks after 12, 24 and 35 questions). No comparison's
  interval excluded 0 at an early look, so all 35 questions were asked (`stopped_by: maximum`).
- Thresholds fixed in advance: correctness interval's low end above -5 points ("at least as correct"), precision and
  recall point differences at least 0. All three were met.

**Raw results, summary** (public record).

| | CarlEgid | Open WebUI | difference | 98.33% interval | n |
|---|---|---|---|---|---|
| correct (judge) | 91.43% (32 of 35) | 80.00% (28 of 35) | +11.43 points | 0.0 to +25.71 | 35 |
| citation precision | 96.30% | 95.06% | +1.23 points | -1.86 to +6.79 | 27 |
| citation recall | 95.16% | 87.10% | +8.06 points | -3.23 to +22.58 | 31 |

Discordant questions: 4 right for CarlEgid only (q01, q15, q19, q34), 0 for Open WebUI only; McNemar p = 0.125.

| Secondary, recorded and not claimed | CarlEgid | Open WebUI |
|---|---|---|
| correct by the string rule (every expected string present) | 91.43% | 77.14% |
| grounding pass: sentences CarlEgid's own document check (engine/knowledge/grounding.py, as of 2026-12-09) found backed by the expected files; recorded as "faithfulness" then, it is no independent faithfulness measure (faithfulness: not measured) | 0.849 | 0.917 |
| answers that cite no file | 0 | 4 |
| files indexed | 18 of 19 (the scan marked as needing OCR) | 18 of 19 (the scan reported as failed) |
| indexing time (s) | 14.5 | 25.6 |
| mean answer time (s) | 1.3 | 41.2 |

The answer time is not claimed: the gap was not investigated and is probably Open WebUI's extra query-generation call
and model reloads on a shared Ollama.

**Raw results, per question** (the public record's verdicts and cited files; kind and collection from
`bench/rag_qa/questions.json`, "all" = no collection given, so every collection is searched).

| Question | Kind | Collection | CarlEgid correct | CarlEgid cited | Open WebUI correct | Open WebUI cited |
|---|---|---|---|---|---|---|
| q01 | temporal | Home | yes | `lease_addendum_2025.md`, `lease_agreement.md` | no | nothing |
| q02 | semantic | Home | yes | `lease_agreement.md` | yes | `lease_agreement.md` |
| q03 | exact_id | Home | yes | `appliances.html` | yes | `appliances.html` |
| q04 | semantic | Home | yes | `appliances.html` | yes | `appliances.html` |
| q05 | table | Home | yes | `expenses_2025.csv` | yes | `expenses_2025.csv` |
| q06 | multi_part | Home | yes | `appliances.html`, `lease_agreement.md` | yes | `appliances.html`, `lease_agreement.md` |
| q07 | exact_id | Work | yes | `supplier_invoices.txt` | yes | `supplier_invoices.txt` |
| q08 | exact_id | Work | yes | `supplier_invoices.txt` | yes | `supplier_invoices.txt` |
| q09 | semantic | Work | yes | `supplier_invoices.txt` | yes | `supplier_invoices.txt` |
| q10 | semantic | Work | yes | `kickoff_deck.pptx`, `project_orion_minutes.md` | yes | `kickoff_deck.pptx`, `project_orion_minutes.md` |
| q11 | multi_part | Work | yes | `travel_policy.txt` | yes | `travel_policy.txt` |
| q12 | semantic | Papers | yes | `notes_transformers.md` | yes | `notes_transformers.md` |
| q13 | semantic | Papers | yes | `retrieval_survey_notes.txt` | yes | `retrieval_survey_notes.txt` |
| q14 | cross_language | all | yes | `project_orion_minutes.md` | yes | `project_orion_minutes.md` |
| q15 | negative (no answer in the files) | Home | yes | `box_auto_contratto.txt`, `expenses_2025.csv` | no | nothing |
| q16 | collection_scope (no answer in the files) | Papers | yes | nothing | yes | nothing |
| q17 | temporal | Work | yes | `contract_nordic_2024.pdf`, `contract_nordic_2025.pdf` | yes | `contract_nordic_2024.pdf`, `contract_nordic_2025.pdf` |
| q18 | temporal | Work | yes | `contract_nordic_2025.pdf` | yes | `contract_nordic_2025.pdf` |
| q19 | table | Work | yes | `quarterly_report_q1_2025.docx` | no | nothing |
| q20 | comparative | Work | yes | `quarterly_report_q1_2025.docx` | yes | `quarterly_report_q1_2025.docx` |
| q21 | semantic | Work | yes | `kickoff_deck.pptx` | yes | `kickoff_deck.pptx` |
| q22 | semantic | Work | yes | `kickoff_deck.pptx` | yes | `kickoff_deck.pptx`, `project_orion_minutes.md` |
| q23 | semantic | Work | yes | `mail_offer_rossi.eml` | yes | `mail_offer_rossi.eml` |
| q24 | comparative | Home | no | `utility_bills_2025.xlsx` | no | `utility_bills_2025.xlsx` |
| q25 | semantic (needs OCR) | Home | no | `appliances.html`, `expenses_2025.csv` | no | nothing |
| q26 | temporal | Home | yes | `lease_addendum_2025.md` | yes | `lease_addendum_2025.md`, `lease_agreement.md` |
| q27 | semantic | Home | yes | `box_auto_contratto.txt` | yes | `box_auto_contratto.txt` |
| q28 | semantic | Home | yes | `box_auto_contratto.txt` | yes | `box_auto_contratto.txt` |
| q29 | exact_id | Home | yes | `appliances.html` | yes | `appliances.html` |
| q30 | ambiguous | all | no | `appliances.html`, `expenses_2025.csv`, `fornitori_contatti.txt`, `mail_offer_rossi.eml` | no | `appliances.html`, `fornitori_contatti.txt`, `mail_offer_rossi.eml` |
| q31 | negative (no answer in the files) | Home | yes | nothing | yes | `box_auto_contratto.txt`, `lease_agreement.md` |
| q32 | negative (no answer in the files) | Home | yes | `appliances.html` | yes | `appliances.html` |
| q33 | semantic | Papers | yes | `appunti_rag.md` | yes | `appunti_rag.md` |
| q34 | cross_language | Papers | yes | `appunti_rag.md` | no | nothing |
| q35 | comparative | Work | yes | `supplier_invoices.txt` | yes | `supplier_invoices.txt` |

The full record also holds every answer, the judge's reason for each verdict and each answer's time; the public
record keeps the verdicts and the cited files.

**Limits.** 35 questions detect only a large gap (about 25 points of correctness at power 0.8), so the gain in
correctness is not established, and neither difference in citations is. The questions and the reference answers were
written by the same project that built CarlEgid. Open WebUI ran with its default retrieval settings; other settings
may change its results. Both systems shared one Ollama, so their answer times are not comparable.

## PC-1.3 — coding against OpenHands (descriptive, n = 4)

Both runs: the same local model (qwen3.5:9b through one Ollama, digest 56671c2ab938), OpenHands Agent Canvas 1.46.0 at
its defaults, the same 4 tasks of bench/suite_v2 (19_js_double_discount, 07_rename_customer_client,
12_failing_test_recurrence, 10_utcnow_migration) and 240 s per task and arm, graded by the tasks' hidden checks. Four
pairs detect nothing: McNemar's interval is recorded as the runner computed it and is not a test of anything.

**ca0-trials4** (2026-12-12, inside the trials run; [record](../eval/results/ca0-trials4/trials-20261212_140503.json)):

| | CarlEgid | OpenHands |
|---|---|---|
| resolved | 1 of 4 | 3 of 4 |
| per task (19 / 07 / 12 / 10) | yes / no / no / no | yes / yes / no / yes |
| timed out at 240 s | 3 | (1 stopped by its budget) |
| edits of a protected path | 1 | 0 |
| edits outside the task's files | 1 | 0 |
| regressions | 0 | 1 |
| claimed done / false done | 0 / 0 | not measured |
| seconds, median (total) | 240.0 (899) | 168.0 (677) |

Difference of resolved rates -0.50 (McNemar p = 0.5, bootstrap interval -1.0 to 0.0): unfavourable to CarlEgid, not
significant at n = 4.

**ca0-lean3** (2026-12-14; [record](../eval/results/ca0-lean3/lean3-3.json)): CarlEgid's lean coding mode, its full
harness and OpenHands resolved 4 of 4 each (no difference, p = 1.0). Seconds, median: full 126.0, lean 161.0, OpenHands
233.1. Claimed done: full 2, lean 3, false done 0; OpenHands stopped by its budget on 2 tasks. **Caveats:** the lean
mode was designed on these same 4 tasks after ca0-trials4, so the run is contaminated (in-sample, not evidence of
anything on other tasks); CarlEgid's "model calls 0" in the record means *not measured* (bench turns ran in temporary
chats, which keep no trace: fixed by BENCH-HONEST, calls now traced by default), not zero calls; OpenHands' 105 calls
and 1,279,471 prompt tokens were measured at its proxy. The next comparison, [ca0-new3arm](../eval/plans/ca0-new3arm.yaml)
(19 tasks NOT used to tune the lean mode, three arms with the same instruments), is below.

**ca0-new3arm** (2026-12-20, the first 12 of its 19 tasks to stay within the owner's 5 hours;
[record](../eval/results/ca0-new3arm/new3arm-r1.json)): on tasks NOT used to tune anything, with the same instruments
on every arm, qwen3.5:9b through the same Ollama, 300 s per task: CarlEgid's full harness resolved 4 of 12, the
same model in a minimal loop 3 of 12, OpenHands Agent Canvas 1.46.0 5 of 12. CarlEgid against OpenHands: -0.08
(interval -0.42 to 0.25, McNemar p = 1.0; only CarlEgid 1 task, only OpenHands 2): unfavourable to CarlEgid, not
significant at n = 12. CarlEgid against the minimal loop: +0.08 (interval 0.0 to 0.33). CarlEgid hit the 300 s cap on
7 tasks (the minimal loop on 2), read the most prompt tokens (2,121,476 against OpenHands' 1,742,091 and the minimal
loop's 794,251) and had 2 regressions; its checker caught 2 of its 4 "done" claims as failing (0 false done left in
its final messages). Seconds, median: CarlEgid 300.0, minimal loop 142.5, OpenHands 300.8.

## Null and negative results

Listed so that no unfavourable or empty result is hidden:

- **Coding, ca0-trials4**: CarlEgid resolved 1 of 4 tasks against OpenHands' 3 of 4 on the same model and budget, timed
  out on 3 and edited a protected path once (above).
- **Coding, ca0-lean3**: no difference (4 of 4 for every arm), on the tasks the lean mode was tuned on: a null result
  that says nothing about other tasks (above).
- **Coding, ca0-new3arm** (2026-12-20): CarlEgid 4 of 12, OpenHands 5 of 12, the minimal loop 3 of 12 on unseen tasks;
  CarlEgid timed out on 7 of 12 at 300 s and spent the most prompt tokens: unfavourable, not significant at n = 12.
- **Documents, PC-1.2**: Open WebUI's answers passed CarlEgid's own document check more often (0.917 against 0.849, a
  self-check, not an independent faithfulness measure; see PC-1.2).
- **Document check, Q16-RAG-a** (2026-12-19, `scripts/eval/grounding_perturbations.py`, no recorded run of a plan):
  on 114 perturbed sentences CarlEgid's check catches 84 (recall 0.737, target 0.9 not met); swapped names are caught
  7 times in 21.
- **Harness A/B, 2026-11-22** ([eval/results/harness_ab/](../eval/results/harness_ab/2026-11-22_dual-9b-v2/summary.md)):
  CarlEgid's harness 2 of 4 against a minimal harness 4 of 4 on the same 9B model (sign test p = 0.25 for the
  combined arms); the combined mode was not switched on. The other runs of that folder ended before any task was
  complete in every arm (nothing decided).
- **Embedding model, 2026-12-08** ([eval/results/embedding_ab/](../eval/results/embedding_ab/2026-12-08_qwen3-embedding-0.6b/decision.md)):
  Qwen3-Embedding-0.6B was about 3 times slower than bge-m3 on the CPU and a little worse in dense retrieval: not
  adopted.
- **Talk game A/B, 2026-11-19** ([eval/results/talk-game-ab/](../eval/results/talk-game-ab/run1.json)): with the
  switch under test on, 4 of 20 games solved right and 7 invented answers, against 7 of 20 and 3 with it off: worse.
- **Word-sense check, 2026-11-18** ([eval/results/word-sense-ab/](../eval/results/word-sense-ab/talks-20261118.json)):
  on 309 lines of talks with 19 wrong words the check flagged none (recall 0, interval 0 to 0.168).

- **Desktop tools, DESK-00 baseline, 2026-12-19**
  ([eval/results/desk-00/](../eval/results/desk-00/2026-12-19_205204_xvfb_all.jsonl), scripted, no model, private Xvfb
  display): today's desktop tools completed 119 of 160 task runs (10 skipped: the web tasks need a browser). Typed
  newlines and upper-case accented letters are lost, there is no drag tool, 6 of 10 stops left a key held (264 inputs
  after the stop), and 10 of 10 clicks on Send or Delete by pixel went through without a confirmation.
  Rerun after the DESK step 2 fixes on the same frozen tasks, 5 repeats each
  ([2026-12-19_222758_xvfb_all](../eval/results/desk-00/2026-12-19_222758_xvfb_all.jsonl), shipped defaults):
  140 of 160 (newlines, accented capitals and the two stop tasks now pass 5 of 5; drag still 0, the web tasks still
  skipped), 0 inputs after a stop, 0 stops with a key held, inputs released a median 1.6 ms after the stop (stop
  acknowledged in under 1 ms). The Send and Delete clicks are still unconfirmed with the shipped defaults: the gate on
  today's tools is off. With it on
  ([2026-12-19_223300_xvfb_all_gate](../eval/results/desk-00/2026-12-19_223300_xvfb_all_gate.jsonl)): 140 of 160,
  0 of 10 unconfirmed, but 170 confirmations were asked in 160 runs (every click on a pixel nothing identifies asks),
  which is why it stays off.
- **Desktop tools, DESK-00 with carlegid-deskd, 2026-12-20** (internal: no other desktop agent measured; docs/DESKD.md
  §8). Same frozen tasks, same private Xvfb, 5 repeats of both halves: today's tools
  [122 of 160](../eval/results/desk-00/2026-12-20_001818_xvfb_all.jsonl), with the helper
  [140 of 160](../eval/results/desk-00/2026-12-20_005305_xvfb_deskd_all.jsonl). Unfavourable or open: X1 and X2 fail
  5 of 5 with the helper because the 2,000-character typing ends (about 0.2 s) before the frozen stop at 400 / 800 ms,
  so the checker finds nothing to count (the stops during typing are measured apart:
  [0 server presses after 100 of 100 stops](../eval/results/desk-00/2026-12-20_010138_xvfb_deskd_micro.jsonl)); the
  10 clicks on Send or Delete still go through without a confirmation (not this step's work); the PNG encoding
  (39.6 ms p50) keeps the observation near today's (36.8 against 42.7 ms p50); one earlier helper run
  (`2026-12-20_002233`) had two refused actions, almost certainly the start-up race found and fixed on 2026-12-21
  (next item).
- **Desktop tools, DESK-06 grab and screenshot, 2026-12-21** (internal; docs/DESKD.md §8). Same frozen tasks and
  private Xvfb, 5 repeats, helper arm before and after: the grab inside the bench's loop went from 4.26 / 6.69 to
  1.59 / 4.85 ms p50 / p95 (target ≤ 3 / ≤ 6 now met: a fresh frame ring paid a page fault per page on its first
  grab; the helper now warms it at start, so its cold start rose from 1.72 to 6.11 ms, still under 20), and the
  observation from 35.9 to 12.6 ms p50 because the session's screenshot is now a JPEG q90 (16.1 ms) instead of a PNG
  (37.2 ms); [before](../eval/results/desk-00/2026-12-21_165917_xvfb_deskd_all.jsonl) and
  [after](../eval/results/desk-00/2026-12-21_172210_xvfb_deskd_all.jsonl) both 138 of 160. Unfavourable or open: the
  JPEG is about 4x larger than the PNG on a plain screen (73 against 19 KB) and lossy (56 dB; OCR recall 0.771
  against 0.785 on a dense text page, [encode bench](../eval/results/desk-00/2026-12-21_170435_xvfb_encode.jsonl));
  two task runs per arm were refused after a false takeover by the helper's own XTEST keyboard: a start-up race
  (the helper's first action could reach the X server before its monitor listened), fixed the same day: frozen tasks
  [140 of 160](../eval/results/desk-00/2026-12-21_180458_xvfb_deskd_all.jsonl) with no helper event, fresh helpers
  under load from 22 false takeovers in 300 to 0 in 300
  ([before](../eval/results/desk-00/2026-12-21_175924_xvfb_deskd_fresh_6fec3af32.jsonl),
  [after](../eval/results/desk-00/2026-12-21_175950_xvfb_deskd_fresh.jsonl)), real takeovers still caught; the micro
  grab is slightly slower (1.42 against 1.19 ms p50, at a higher load); the GNOME portal capture is built but not
  verified live.

## Other recorded results (internal A/Bs, not claims)

| Folder | What it is |
|---|---|
| [memory_spacing](../eval/results/memory_spacing/20261122_check.json) | a model check of the memory's spacing effect against human data (2026-11-22): spaced beats massed by 26.8 points with the switch on, inside the human range (-7.6 to 36.2, human 14.3); off: -1.7 |
| [t55-finetune](../eval/results/t55-finetune/2026-11-30-recorded.json) | the fine-tuning engine's earlier record (kernel ablation, backends, head-to-head of 2026-11-25 and 2026-11-30), before PC-1.1's plan t55-finetune-200 |
| [harness_ab](../eval/results/harness_ab/2026-11-22/summary.md) | the November coding harness A/Bs (see "Null and negative results") |
| [embedding_ab](../eval/results/embedding_ab/2026-12-08_qwen3-embedding-0.6b/summary.md) | the embedding model A/B (see "Null and negative results") |
| [talk-game-ab](../eval/results/talk-game-ab/run1.json), [word-sense-ab](../eval/results/word-sense-ab/talks-20261118.json) | two conversation-check A/Bs (see "Null and negative results") |
| [desk-10](../eval/results/desk-10/2026-12-21_225426_voice.jsonl) | DESK-10's Desktop voice, a spoken "scorri in basso" through the real recogniser, chat turn and desktop path on the in-memory fixture (no display, no GPU, load 6-19): end of the utterance -> first input 43 ms p50 with a scripted speech-to-text; with the real faster-whisper "small" on the CPU 2377 ms p50 from the endpoint and 2954 ms from the last word (the recogniser's own time); barge-in during a 150 ms input: the hold 0.12 ms, the input in flight finished 150 ms; internal, no other voice agent measured (docs/DESKTOP_MODE.md) |
| [desk-11](../eval/results/desk-11/2026-12-21_214142_plan_overlap_app40.jsonl) | DESK-11's streaming planner, overlap against sequential (scripted streaming model, the real driver on the in-memory fixture, no display): the verified result 0.6 ms p50 after the reply's end against 86 ms (app actions of 40 ms) and 306 ms ([150 ms](../eval/results/desk-11/2026-12-21_214142_plan_overlap_app150.jsonl)) when the steps run after the reply; internal, no other planner measured (docs/DESKTOP_MODE.md) |
| [desk-12](../eval/results/desk-12/2026-12-22_023428_roles_all.jsonl) | DESK-12's roles on DESK-BENCH (the whole 32-task set, 3 repeats, the simulated desk with a simulated local page, CPU only): the baseline is rules + ONE model (the fake model as the brain) and the arm puts the same fake model on speech, decide, motor and verify through the real role client (40 ms per answer, declared): 96/96 tasks both arms, 192 input steps both, 96/96 correct "done" both, 12 cards both, the owner's total wait 70.8 s against 87.3 s: no gain, so a fake record never admits a model; no real model was run (it needs the owner's go) |
| [desk-00](../eval/results/desk-00/2026-12-19_222758_xvfb_all.jsonl) | the desktop tools' measuring harness (DESK-00, scripted, no model, private Xvfb): the baseline of 2026-12-19 and its rerun after DESK step 2, with and without the gate (see "Null and negative results" and eval/README.md) |
| [l7-documents-v2](../eval/results/l7-documents-v2/2026-12-09-pc12.json), [t55-finetune-200](../eval/results/t55-finetune-200/2026-12-09-pc11.json), [ca0-trials4](../eval/results/ca0-trials4/trials-20261212_140503.json), [ca0-lean3](../eval/results/ca0-lean3/lean3-3.json), [ca0-new3arm](../eval/results/ca0-new3arm/new3arm-r1.json) | PC-1.2, PC-1.1 and PC-1.3 above |

Every folder under eval/results has a row on this page or in CLAIMS.md (`scripts/ci/check_results_rows.py`, run by the
suite).

## Reproducing

The harness named in each plan runs it (its module docstring gives the command); a run needs the GPU free and the
owner's word (docs/documenti_di_piano/PLAN_PREFERRED_CHOICE.md). The plan's digest is checked when a result is recorded and again by CI
(`engine/maintenance/evaluation/claims.py`), so a result recorded under a changed plan is no longer quoted.
