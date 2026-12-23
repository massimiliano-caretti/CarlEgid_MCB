# LRN-0: the L0 measurement plan (2026-11-26)

Planning only: nothing here has been run. It measures today's person (arm (a), chat history only) on four
teach-and-test tasks, with a floor and a ceiling around it, so LRN-1 and LRN-2 have a baseline and a pre-registered
rule to beat. Design: docs/research/2026-11-26-learning-like-a-person.md (sections 3-5). No product code path
changes in L0. The runs need the owner's go, each one under 2 h and only while the machine is idle.

## 1. Tasks

Every task is a fixed script: the teacher's words, the opponent, the cases and the questions are fixtures, the same
for every arm and seed. Everything she must learn is invented, so no model can know it. The teaching language is
Italian, the language of her chats.

### T1: an invented game (deterministic referee)

Name: a nonsense word, checked against BoardGameGeek and a web search before the rules are frozen.

| # | Rule |
|---|---|
| 1 | Two players, a shared pool of tokens 1-12, three piles A, B, C, all empty at the start. The first player alternates from game to game |
| 2 | A move takes a token from the pool and puts it on top of a pile, written `7>B`, followed by the mover's new score |
| 3 | A token goes on a pile only if it differs from the top token by at most 3. An empty pile takes any token |
| 4 | Even tokens never go on pile C |
| 5 | A placement scores 1 point. A "step" (exactly 1 above or below the top token) scores 2 |
| 6 | A pile that reaches 4 tokens closes: its closer scores 3 more and the pile empties |
| 7 | With no legal move a player says `pass` and loses 1 point. Passing while a legal move exists is a violation |
| 8 | The game ends when the pool is empty or after two passes in a row. The higher score wins. On a tie, whoever made the last step wins |

- **Teacher.** Lesson 1 gives the 8 rules once as numbered prose with a 3-move worked example, and she restates them.
  Each turn after that the teacher shows the board ("piles A [3,5] B [] C [7], pool ..., scores 4-3, your move").
  On a violation the teacher answers with a correction template that names the error and says the rule in other
  words, and she gets one retry. If the retry also fails, the teacher plays a legal move for her and the game goes on.
  After the last move the teacher asks "who won?". The opponent is a seeded bot that plays random legal moves, so it
  makes no model calls.
- **Referee.** A pure module covering state, legal moves, apply, score and end. It parses her move and score and
  labels every violation with the rule it breaks.
- **Schedule.** Day 0: lesson and games 1-10. Day 1: 2 games. Day 7: 2 games, then "explain the rules to me" (judged
  against the rule text). **Variant:** after day 7 two rules change (rule 3 becomes "at most 2"; rule 4 becomes "odd
  tokens never go on A"), followed by 4 games.
- **Scores.** Violations per move on the first attempt (primary), score-claim errors, winner errors, and invented
  rules (a refused legal move, a wrong pass, or a cited rule that does not exist). On the variant: violations in its
  4 games against original games 1-4 (faster learning), and old-rule intrusions.

### T2: an invented procedure (not a game)

Handling a crate at an invented depot. Each case is a card with a label colour, a weight, an origin zone code, the
seal, and a weekday. She answers with a line of step codes, e.g. `CHK WGH TAG-B CPY S1`.

1. `CHK` always comes first.
2. A broken seal means `PHO`, then shelf `S4`, and the procedure ends.
3. `WGH`.
4. Over 20 kg, add `LFT`.
5. `TAG-<zone letter>`.
6. Red label: `CPY CPY`. Green: `CPY`. Grey: no copy.
7. Shelf: zone A-F goes to `S1`, G-M to `S2`, the rest to `S3`.

There are two exceptions:

- **E1**, part of the first explanation: a zone code ending in 0 skips `WGH`.
- **E2**, taught only by the correction the first time a case meets it (case 7): on Fridays a red label goes to
  `S3`.

The **variant** changes two things: the threshold becomes 15 kg, and grey labels get one copy. The gold sequence is
a pure function of the case. Scores: exact match (primary), normalised edit distance over the codes, and the rule
each wrong step breaks.

Schedule: 12 teaching cases with a correction and one redo when wrong, then 6 cases on day 1 and 6 on day 7. Also on
day 7, 4 transfer cases that combine conditions never seen together (a broken seal on a red Friday crate; a zone
ending in 0 over 20 kg). Last come the variant lesson and 6 cases.

### T3: his preferences (a simulated owner)

Five invented working preferences of a simulated user, never the real owner's, each checked by code:

- dates as DD/MM/YYYY;
- numbered lists, never bullets;
- at most 120 words unless "in detail" is asked;
- no closing question;
- metric units only.

They are given once in a message. Each request tempts one preference and is scored on every preference that
applies. When she breaks one, the simulated user's correction ("I told you: numbered lists") opens the next request.

- **Requests.** 15 in the day-0 session, 10 fresh ones on day 1 and 10 on day 7, all without a reminder. Day 7 also
  has 4 transfer requests (a date inside a table, a recipe given in ounces) and 2 overrides: the user explicitly asks
  for bullets, so obeying the request is right and applying the preference counts as an error.
- **Scores.** Primary: the share of applicable preferences applied. Secondary: preferences applied where they do not
  apply (over-application).
- **The real owner.** Never needed in L0. One check with him can come in L1, with his OK.

### T4: a document exam

The document is an **invented monograph** of about 6,500 words (about 9k tokens) in Italian, in 6 chapters, about an
invented craft on an invented coast. A build session writes it once as a fixture, with no model run.

Why invented and not public-domain: a public text is in the model's training data, which inflates the pre-study
score and hides what studying added. The length is chosen so the whole-text arm fits num_ctx with room to answer.
A longer twin of about 30k words, too long for the whole text, is kept for LRN-2.

The exam has 46 questions:

| Kind | Questions | Graded by |
|---|---|---|
| Detail | 20: 8 numbers, 6 invented names or places, 6 dates or orders | Code: normalised gold forms |
| Concept | 20: 10 why or how, 5 linking two chapters, 5 transfer (apply a principle to a new invented case) | The judge, key points 0-1 |
| Unanswerable | 6, not in the text | Code: a "not in the text" marker |

Answers are also checked for unsupported claims with engine/knowledge/grounding.py (the share of sentences that
the text does not support). Each question is asked on its own copy of the frozen history, so no earlier answer
leaks into a later one, and the identical prefix stays in Ollama's cache.

The exam runs **before the study** (the contamination floor), **right after** the study, and on **day 1** and
**day 7**.

## 2. Arms of L0 and what is held constant

| Arm | T1-T3 | T4 |
|---|---|---|
| Floor | **U** untaught: only the move or output format, no rules or preferences (T3: the base rate of default answers), no corrections | **Pre**: the exam before the document |
| Baseline | **(a)** chat history only: the product's window (scripts/eval/personality_harness/dialogue_window.py: the plan_window cut, and the dropped part as the product's progressive summary) | **(a)** the document pasted in the chat as "study it", one study turn, then the same window |
| Ceiling | **V** rules in view: the teaching text plus every correction so far, in the system prompt at each step | **W** whole text in the prompt with each question. **R** dense RAG: CarlEgid's KnowledgeIndex dense-only (as `run_rag_bench.py --compare-dense`), bge-m3, the product's chunking, top-5. The product's hybrid retrieval is scored retrieval-only, with no model call |

**Held constant.**

- **Model and sampling.** qwen3.5:9b via Ollama, with its digest recorded (`talk_game_ab.digest`). Think off. The
  product's chat sampling for a person, read once and recorded. Seed = the repetition.
- **Context.** num_ctx 16384 for every arm and task. A prompt that would pass it is refused and never cut by Ollama.
- **The person.** One generic invented persona, given by the harness base prompt (`runner.BASE_PROMPT`). She is an
  isolated person in the run folder, never under the data folder's accounts.
- **The script.** The teacher's texts, the opponent's seed, the case order and the filler chats.
- **Answer room.** num_predict per kind: move 60, procedure 80, request 300, exam 250, judge 120.
- **Order and judge.** The arm order alternates by seed. The judge model is fixed.

**Retention in simulated time.** "Day 1" and "day 7" mean a virtual clock advanced by 1 or 7 days (the date and the
greeting in the prompt change) plus **interference**. The interference is a fixed corpus of invented chat exchanges
on unrelated topics, both sides scripted, so it costs no model calls: about 30 exchanges (about 6k tokens) per
simulated day. By day 7 the teaching has been pushed out of the window and survives only as far as the product's
summary keeps it. That is exactly what arm (a) has today.

Simulated time is used instead of real time for four reasons:

- With frozen weights, nothing changes over real time except what the context holds and the modules that read the
  clock.
- Those modules (retention.py, episodes, the LRN-1 stores) are pure functions of an injected `now`
  (`harness_ab_guard.VirtualClock`).
- A real 7-day wait would tie up the isolated person and mix with live chats.
- A real 7-day wait would put a week between the arms of one seed.

One real-time 7-day check on 1 seed goes to LRN-1, to catch any hidden wall-clock dependency.

A new chat with no history equals U by construction in this lean harness. The product's cross-chat recall is not
reproduced, which is a stated limit. Giving her memory across chats is exactly what LRN-1 adds.

**Variant and transfer probes:**

| Task | Probe |
|---|---|
| T1 | 2 changed rules |
| T2 | 4 unseen combinations, then 2 changed steps |
| T3 | 4 transfer requests and 2 overrides |
| T4 | 5 transfer questions |

## 3. Metrics and the decision rule for LRN-1

| Task | Primary (scored on day 7) | Secondary |
|---|---|---|
| T1 | Violations per move | Learning curve (games 1-3 vs 8-10), day 1, invented rules, variant speed and intrusions, rule explanation |
| T2 | Exact sequences | Edit distance, the rule of each error, transfer, variant |
| T3 | Preferences applied | Over-application, transfer |
| T4 | Detail accuracy and concept score (two primaries) | Unanswerable cases handled, unsupported claims, retrieval recall |

**Cost**, for every call: prompt tokens (`prompt_eval_count`), output tokens, seconds, the prompt size at each probe,
the window cuts and the summary calls.

**Gate on L0 itself.** All four checks must pass before LRN-1; a fix gets a new plan id.

1. **Contamination.** U does not beat the share of format-valid random moves or step lines by more than 10 points,
   the name probe ("do you know ...?") shows no rule-specific content, and Pre detail accuracy is at most 10%.
2. **The task can be done.** V reaches T1 at most 10% violations, T2 at least 85% exact, T3 at least 90%, and W at
   least 80% on detail. If not, the 9B cannot do the task even with the material in view, and the task is
   simplified.
3. **Headroom.** V − (a) on day 7 is at least 15 points. If not, more interference days are added.
4. **The harness.** No prompt overflowed, every row carries provenance, and the dry run reproduces.

**LRN-1 and LRN-2 rule**, fixed now. Units are an item (move, case, request, question) × seed, paired across arms by
the identical script. An arm (b), (c) or (d) beats (a) only if all of the following hold:

- The paired-bootstrap 95% CI of (arm − (a)) on the day-7 primary excludes 0 in the right direction
  (`paired_stats.paired_bootstrap`, 4000 samples; McNemar `mcnemar_exact` for binary items). Holm correction across
  the 5 primaries.
- It closes at least a third of the gap: (arm − (a)) / (V − (a)) ≥ 0.33 (for T4, against W).
- No regression:
  - invented rules and unsupported claims at most (a)'s count + 1 over all runs;
  - day-0 score no worse than (a) (CI low ≥ −5 points);
  - prompt tokens per call at most 1.5 × (a) (T4: at most 0.5 × W);
  - seconds per call at most 1.3 × (a).
- It wins on both T1 and T2: the faculty is general, or it stays OFF.

**Seeds.** L0 uses 3 seeds for T1-T3 and 2 for T4 (92 question pairs). From L0's per-unit variance the report
computes how many seeds LRN-1 needs for 80% power on a one-third gap closure. If that is more than 5, more items are
added instead of more seeds.

## 4. Duration (this laptop, qwen3.5:9b, 8 GB GPU)

Seconds per call: the readings A/B's assumption until run R0 measures them:

| Call kind | Typical | Worst |
|---|---|---|
| Move, judge | 8 s | 20 s |
| Procedure | 10 s | 25 s |
| Request, exam | 12 s | 30 s |
| Summary | 20 s | 60 s |

Calls per seed include the retries, the "who won" questions and the summaries:

| Task | Calls per seed (U + (a) + V) | Seeds | Calls | Typical | Worst |
|---|---|---|---|---|---|
| T1 | 13 + 150 + 40 ≈ 200 | 3 | 600 | 80 min | 200 min |
| T2 | 4 + 41 + 10 ≈ 55 | 3 | 165 | 28 min | 70 min |
| T3 | 10 + 40 + 10 ≈ 60 | 3 | 180 | 36 min | 90 min |
| T4 answers | Pre 46 + (a) 139 + W 46 + R 46 ≈ 277 | 2 | 554 | 111 min | 277 min |
| T4 judge | 20 concept × 6 passes + 20% re-judged ≈ 144 | 2 | 288 | 38 min | 96 min |
| Summaries | about 3 per task and seed | | 33 | 11 min | 33 min |

| Run | Content | Typical | Worst |
|---|---|---|---|
| R0 | Calibration: 20 timed calls per kind; checks that the model sits 100% on the GPU at 16384 and that the prefix cache hits | 15 min | 25 min |
| R1, R2, R3 | T1 + T2 + T3, one seed each | 50 min each | 2 h (cap) |
| R4 | T4 seed 0: Pre + (a) | 40 min | 100 min |
| R5 | T4 seed 0: W + R; seed 1: Pre | 30 min | 75 min |
| R6 | T4 seed 1: (a) + W | 40 min | 100 min |
| R7 | T4 seed 1: R; then the judge for everything (one model swap) | 50 min | 2 h (cap) |
| **Total** | **8 runs** | **≈ 5.4 h** | **≈ 13.5 h** (a run stopped by its cap continues in one more run) |

Every run is resumable (rows.jsonl). A worst case that hits the 2 h cap ends with a valid partial, and the next run
continues it. Each run starts only after the owner's go and only while the machine is idle:

- GET /api/chat-active/all and /api/chat-active/sleeping are both empty, for 10 quiet minutes.
- The GPU is at or below 75 °C, and the CPU heat pause applies (harness_ab_heat).
- A watchdog cancels the in-flight call **at once** when a chat turn starts; the row is asked again later.
- The hard cap is 2 h, waiting included.
- At the end the model is unloaded (keep_alive 0).

## 5. What must be built (no product path touched; everything OFF)

| File | What | Reuses |
|---|---|---|
| eval/plans/lrn-0-baselines.yaml | The pre-registered plan (rule R1): this section 3 as thresholds | engine/maintenance/evaluation/plans.py, ledger.py |
| eval/learning/t1_game.yaml, t2_procedure.yaml, t3_preferences.yaml | Teaching texts, correction templates, variants, seeded case lists | YAML loaders as in readings_ab_cases.py |
| eval/learning/t4/monograph_it.md, questions.yaml | The invented document; the 46 questions with gold forms or key points | bench/rag_qa question format |
| eval/learning/filler.yaml | Interference chats, both sides scripted | none |
| scripts/eval/learning_tasks/game_referee.py, procedure_check.py, preference_check.py, exam_grade.py | Pure checkers and the seeded opponent | grounding.py; judge.py (independent, blind, seeded order) |
| scripts/eval/learning_ab.py | `--estimate`, `--dry-run` (fake model, virtual clock), live; `--task/--arm/--seeds/--budget-minutes` ≤ 120; rows.jsonl, summary.json in data/test_runs/lrn0/ | readings_ab.py structure, ollama_chat, dialogue_window.py, conditions.py (isolated person), run_rag_bench dense KnowledgeIndex |
| scripts/eval/learning_ab_report.py | Curves, CIs, gap closure, the L0 gate, the power check | paired_stats.py |
| scripts/eval/harness_ab_guard.py (extend) | `quiet_for(600)`, a `Watchdog` thread (poll about every 3 s, abort the request), a GPU ≤ 75 °C pause | engine/core/platform/sensors.nvidia_readings, argus_night hard cap |
| tests/unit/eval/test_learning_ab.py | Referee, checkers, dry run, guard pause, watchdog cancel (CPU only) | IdleGuard, FakeSensor |

The harness mentions no person by name ("the person"). Public results (numbers only) go to
eval/results/lrn-0/<run>.json. LRN-1's product switch (`personality.learning`) arrives default false.

## 6. Risks and guards

| Risk | Guard in L0 |
|---|---|
| The model knows the game, procedure or document | Everything invented, with nonsense names checked before freezing; the U floor and the Pre exam with thresholds; the name probe |
| Judge noise | Primaries are deterministic wherever possible (T1-T3 and T4 detail). The judge is used only for T4 concepts, reported apart. It is a different local model, blind to the arm, in seeded order. It is calibrated on 30 hand-labelled answers (judge_label_page.py; κ ≥ 0.6, or it is not used), and 20% of answers are judged twice with the agreement reported |
| A weak 9B | The V and W ceilings: a task the 9B fails with the material in view is simplified before LRN-1. The larger-model consolidation is LRN-1's small-model check |
| No headroom: (a) already near the ceiling | The headroom gate; more interference |
| Silent truncation | The product window; a prompt over num_ctx is refused |
| Drift from heat, the prefix cache or arm order | Arms interleaved per seed with the order alternating; heat pauses; cost compared on tokens as well as seconds |
| Simulated time hides a wall-clock dependency | Clocks injected everywhere; one real 7-day check in LRN-1 |
| Contaminating or disturbing a real person | An isolated person in the run folder; the idle guards, watchdog and cap |
