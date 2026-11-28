# R-track pre-registration: three memory hypotheses against published human data

Registered 2026-11-22 on base G:001.0450, branch `rtrack-hypotheses`. Research, not launch.

**Status.** Nothing in this document has been run. No confirmatory run and no pilot run were made before it was
written: every prediction below was worked out by hand from the code, so some of them may be wrong, and that is the
point of testing them. The unit tests (`tests/tooling/test_memory_hypotheses.py`) only exercise the plumbing on tiny
made-up inputs. They never check an outcome direction, and they use none of the registered seeds. Any change to a size,
a seed, a threshold or a rule after today is an amendment and goes in the log at the end.

**Code.**

- `scripts/eval/memory_hypotheses.py` holds the protocols, the statistics and the decision rules.
- `scripts/eval/memory_hypotheses_sim.py` drives CarlEgid's own pure functions on a fresh in-memory state.
- `python scripts/eval/memory_hypotheses.py --plan` prints the registered sizes and runs nothing.
- `python scripts/eval/memory_hypotheses.py --hypothesis h1|h2|h3|all --confirm` is the confirmatory run.
- `--small` is an exploratory run with disjoint seeds. It never replaces the confirmatory run.

**Runs left.** H1, H2 and H3 are all offline and deterministic, on CPU only, with no model and no live data. The
estimated cost at `nice -n 19` is about 20 minutes on one core, measured on one unit: one H2 seed of 30 days takes
2.3 s, and one H1 pair takes 0.011 s. No GPU minutes are needed.

---

## 1. Choosing the hypotheses

The owner's rules apply here: study the existing work first, ground every function in a real theory, and be honest
about evidence. A candidate qualifies only if three things hold:

1. Solid published **human** data with an effect size exists.
2. A named CarlEgid mechanism (file + function) should produce the phenomenon. If no mechanism does, the candidate is
   rejected.
3. It can be measured offline, or with a short model run.

| # | Candidate | Human evidence | CarlEgid mechanism | Verdict |
|---|---|---|---|---|
| 1 | Peak-end rule and duration neglect, in how a past episode is judged | Strong: meta-analysis, r = .58 (Alaybek et al. 2022) | `episodes/recording.py::_close` (remembered valence = (peak + end) / 2), fed by `affect.py::step`'s dynamics | **H1** |
| 2 | Emotional memory advantage that grows with delay | Strong in direction (Yonelinas & Ritchey 2015 review; Sharot & Phelps 2004). Effect size per delay not pooled anywhere I could verify | `recording.py::importance_of` (W_EMOTION = 0.4), `remembering.py::strength` (IMPORTANCE_BOOST = 3), `forgetting.py::_enforce_capacity`, `sleep.py::replay_priority` | **H2** |
| 3 | Sleep-dependent consolidation, and whether it favours emotional material | Sleep benefit: meta-analysis, g = 0.44, or 0.28 bias-corrected (Berres & Erdfelder 2021). Preferential emotional consolidation: not found overall (Lipinska et al. 2019; Schäfer et al. 2020) | `sleep.py::sleep_step` → `_replay_next` (replay = `remembering.rehearse`), `replay_priority` = importance × need | **H3** |
| 4 | Spacing effect in long-term memory | Strong: Cepeda et al. 2006 (317 experiments) | `remembering.py::base_level` with a fixed decay d = 0.5. Rehearsals come from used recalls and sleep replays | **Rejected.** The mechanism predicts the opposite (section 1.1) |
| 5 | Forgetting curve shape (power law) | Strong (Wixted & Ebbesen 1991; Rubin & Wenzel 1996) | `base_level`: power law by construction (Anderson & Schooler 1991) | **Rejected as a test.** It is true by construction. The population curve appears in H2's neutral class |
| 6 | Mood-congruent recall | Small: d ≈ .08 to .19 by group (Matt, Vázquez & Campbell 1992) | `remembering.py::mood_term` (MOOD_CAP 0.5, NEGATIVE_MOOD_CAP 0.25). `mood_recall.py::bias` (BIAS_MAX 0.15, off by default) | **Deferred** (section 1.2) |
| 7 | Serial position / recency in recall of one conversation | Strong (Murdock 1962) | **None in CarlEgid's code.** A conversation is one episode (SEGMENT_GAP_S = 10 min), so recall inside a talk is the language model's context window | **Rejected** (section 1.3) |

### 1.1 Why the spacing effect is not a candidate (a finding in itself)

ACT-R with a **fixed** decay gives B = ln Σ t_j^-d. With the retention interval held from the last presentation (the
spacing paradigm), massed presentations are younger at the test than spaced ones. So massed comes out stronger, which
is the **reverse** of the human spacing effect. With CarlEgid's constants (ages in hours, d = 0.5), three
presentations and a 7-day retention interval give:

| Schedule | B |
|---|---|
| Massed (1 min apart) | -1.463 |
| Spaced 1 day apart | -1.526 |
| Spaced 3 days apart | -1.618 |

CarlEgid's episodic store therefore cannot reproduce the spacing or lag effects. ACT-R's own published fix is the
activation-dependent decay of Pavlik & Anderson (2005), where d_i = c·e^{m_{i-1}} + α, so a presentation made while
the memory is still strong decays faster. It would be a model change, to be A/B-tested, and is not part of this
pre-registration. `recency.py` and `retest_spacing.py` cite the spacing effect, but they only schedule free-time
activities. They do not touch memory strength.

### 1.2 Why mood-congruent recall is deferred

`mood_term` and `mood_recall.bias` are ranking terms. Their size is set directly by constants, and their effect on
which memory is recalled depends entirely on how close the competing memories' strengths are, which is a property
of the live store. A synthetic store would therefore measure only our own choice of store. The meaningful run would
use a read-only copy of a live memory store, which needs the owner's OK (live data are never read here).

One point to check before that run. Matt et al. (1992) report induced-depressed d = -.12 (p < .05) and induced-elated
d = .08 (p < .10). In induced moods, then, the negative induction gave the significant effect. CarlEgid's cap halves
the negative-negative case as a rumination brake, a design choice. `mood_recall.py`'s docstring summarises the
meta-analysis as "smaller, even reversed, for negative moods in non-depressed people". That fits the nondepressed
baseline bias (d = .15 towards positive material) but not obviously the induced-mood rows. **Unverified:** the
paper's sign convention could not be confirmed without the full text.

### 1.3 Serial position (not chosen, cost noted)

There is no CarlEgid mechanism for serial position. A test would measure the chat model (qwen3.5:9b), not CarlEgid's
psychology. For the record, a run would look like this:

- 20 lists × 3 probe positions × 2 seeds = 120 trials.
- Each trial is about 600 prompt tokens plus about 60 output tokens. At 45 tok/s that is about 1.3 s of generation
  plus about 1 s of prefill.
- Total: about **5 GPU minutes**.

The human benchmark would be Murdock 1962. The related LLM result is "lost in the middle" (Liu et al. 2024).

---

## 2. Common method

- **Code under test.** These are the default functions and constants of the base commit:
  - `affect.step` / `affect.snapshot`, with rebalance off: `personality.emotion_rebalance: false` is the shipped
    default.
  - `episodes.record`.
  - `episodes.strength`.
  - `sleep.sleep_step`, the one-block night: `personality.sleep_architecture.enabled: false` and
    `personality.decision_replay: false` are the shipped defaults.
  - Mood recall off (default), traits baseline = `affect.DEFAULT_BASELINE`.

  A synthetic person's live settings may differ. A later run with the live settings is a separate, future
  registration.
- **Cadence.** One heartbeat every 30 s (`personality.tick_s` default). As in `mind_step`, affect is stepped first,
  and then `episodes.record` gets the affect snapshot of the same moment.
- **Determinism and seeds.** CarlEgid's functions are deterministic, so there is no noise inside a run. A **seed**
  draws the stimulus or study parameters from the registered ranges, the way human samples vary by participant.
  Inferential tests therefore generalise over the registered parameter space, not over noise. A test that comes out
  significant says only that the effect holds across that space.
- **"Retrievable"** (the primary memory measure) means the episode is still live and `strength(now)` is at least
  `RETRIEVAL_THRESHOLD` (-3). These are exactly the episodes that a cue-free `recall()` may return.
- **Measurement model** (secondary only). CarlEgid's recall is deterministic. To get a graded expected recall, the
  analysis applies ACT-R's own retrieval equation, P = 1 / (1 + exp(-(strength + 3) / s)), with s = 0.4 reported and
  0.25 and 0.5 as sensitivity values (the ACT-R literature uses roughly 0.25 to 0.5). This is an analysis
  assumption, not part of CarlEgid.
- **Alpha** = 0.01, one-sided in the registered direction. For H2's six delays, the p-values are Holm-adjusted.
- **No live data.** A fresh `AffectState` / `EpisodeStore` is used for every run, nothing is read from or written to
  `data/`, and there are no names or texts.
- **Validity rule (H1).** If more than 10 % of the episodes of any H1 part split into several chapters (MAX_EVENTS =
  24, MAX_SPAN_S = 2 h), the run is invalid. The protocol is then amended, never interpreted.

---

## 3. H1: peak-end rule and duration neglect

### 3.1 Human phenomenon and evidence

- **Kahneman, Fredrickson, Schreiber & Redelmeier (1993).** Hands went in 14 °C water.
  - The short trial was 60 s.
  - The long trial was the same 60 s plus 30 s while the water warmed to about 15 °C (still painful, but less so).
  - 22 of 32 subjects (**69 %**) chose to repeat the long trial (sign test, p < .05).
  - Among the 21 subjects whose discomfort fell by 2 or more points in the last 30 s, 17 (**81 %**) did.

  All of this was **verified in the full text**.
- **Alaybek et al. (2022), meta-analysis of 174 effect sizes.**
  - Peak-end effect on retrospective evaluations: r = **.581** (95 % CI .487 to .661).
  - The overall average predicts about as well as the peak-end score.
  - The duration effect is "essentially nil".

  This was **verified from the abstract**; moderators were not read.
- **Caveat: Ariely (1998, JBDM 11, 19-45).** Duration has little impact for constant intensity but does matter when
  intensity changes, and the trend of the latter half also counts (**verified, abstract**).
- **Redelmeier & Kahneman (1996, Pain).** Colonoscopy (n = 154) and lithotripsy (n = 133): judgments followed peak and
  end, not duration. The exact r values are **unverified**.

### 3.2 CarlEgid mechanism

1. `episodes/recording.py::_add` keeps, among the snapshots its events receive, the **peak** (the largest
   max(|valence|, arousal+)) and the **last** one.
2. `_close` sets the remembered valence to (peak + last) / 2. The peak-end rule itself is coded, so this part is true
   by construction.
3. Two things are **emergent** and are what H1 tests:
   - **(a) The affect dynamics** that make the snapshots (`affect.py::relax`, `apply_impulse`, `habituation`):
     - the excursion relaxes with TAU_AFFECT_S = 10 min;
     - impulses add in tanh space;
     - a repeated appraisal habituates to 0.25 after three repeats;
     - valence is capped at -0.7.
   - **(b) The episode's end is its last event, not the last stimulus.** A reaction, such as an `affect.emotion`
     event when the emotion is renamed while the affect recovers, joins the episode if it comes within SEGMENT_GAP_S
     (10 min) of the episode's last event.

### 3.3 Protocol

An unpleasant stimulus is a sequence of `outcome.failure` events, each carrying its own appraisal (affect's generic
entry). The appraisal is relevance *r*, congruence -0.6, agency world, coping 0.5, novelty 0, urgency 0, present. It
is lived on a fresh self, and the heartbeats continue until the episode closes. The comparison is between the two
versions' remembered valences: the long version "is preferred" when its remembered valence is higher (less
unpleasant), and ties count as not preferred.

| Part | N / seeds | Stimulus | Metric |
|---|---|---|---|
| **H1a** scaled cold-pressor (minutes, the affect's own time scale) | 200 pairs, seeds 1-200 | r_hi ~ U(0.5, 1.0). Short: 8-12 moments, one a minute, at r_hi. Long: the same plus 4-8 moments at r_hi × U(0.3, 0.7) | Share of pairs where the long version is remembered as less unpleasant. Exact one-sided binomial test vs 0.5, plus a Wilson 95 % CI |
| **H1b** human time scale | the same 200 pairs (seeds 1-200) | Short: 2 moments 30 s apart (60 s). Long: plus 1 milder moment (90 s) | The same share. Exact one-sided binomial test, **less than** 0.5 |
| **H1c** duration neglect | 200 streams, seeds 1001-1200 | Constant r ~ U(0.3, 1.0). Length 3-20 moments, one a minute | Spearman ρ(duration, remembered valence), two-sided p |

Reported diagnostics, which are not decisions:

- the share of episodes whose last event was a reaction rather than a stimulus;
- the peak-end identity check on stimulus-ended episodes: |remembered - (experienced peak + end) / 2| ≤ 0.001;
- ρ(experienced mean, remembered).

### 3.4 Predictions (derived by hand from the code), falsification, benchmark

- **H1a: supported** if the share is at least **0.69** (the human 22 / 32) with p < .01. **Falsified** if the share is
  at most 0.5. Anything in between is inconclusive.
  - Why it should hold: after 8-12 minutes the habituated input has brought the affect near its own level, so a
    milder tail lifts the affect immediately, the end lies above the peak, and (peak + end) / 2 is higher for the long
    version.
  - Known risk: if a recovery reaction joins both versions' episodes, both ends are set by the renaming threshold
    (about -0.2 valence) rather than by the stimulus. The share would then drift towards ties or 0.5. The test is
    there to find out.
- **H1b: supported** if the share is at most **0.5** with p_less < .01. **Falsified** if the share is at least 0.69.
  - At 60 s + 30 s the system is far from its equilibrium: the excursion relaxes only about 5 % in 30 s while every
    milder impulse still adds negativity. The long version's end is then the most unpleasant moment, and it is
    remembered as **worse**.
  - This is a **predicted failure** to reproduce the human result at the human time scale. If H1b is falsified, our
    reading of the affect dynamics is wrong.
- **H1c: supported** (CarlEgid **diverges** from human duration neglect) if ρ ≤ **-0.2** with p < .01. **Falsified**
  (CarlEgid shows human-like duration neglect) if |ρ| < 0.1.
  - Why: with constant input over 3-20 min (0.3 to 2 × TAU_AFFECT_S), the excursion keeps accumulating towards its
    equilibrium, so a longer stream has a deeper peak.
  - Human benchmark: about 0 (Alaybek et al. 2022). The caveat: Ariely 1998 found duration matters when intensity
    changes, and here the intensity is constant.

**Offline:** yes, deterministic, about 6 s of CPU.

---

## 4. H2: the emotional advantage emerges with the delay

### 4.1 Human phenomenon and evidence

- **Yonelinas & Ritchey (2015), TiCS 19, 259-267, review.** Emotional and neutral items are often remembered equally
  well shortly after encoding. The emotional advantage emerges after a delay: 5 min equal vs 24 h better in Sharot &
  Yonelinas 2008 (their Fig. 1), and already after 2 h in other studies. The effect is on recollection, not on
  familiarity (**verified, full text**).
- **Sharot & Phelps (2004), CABN 4, 294-306.** Recognition of neutral words fell over 24 h, while recognition of
  arousing words stayed level and was better at the delay, not immediately (**verified, abstract**; exact values not
  read).
- **Diary scale: Storms (2024), J. Cognition 7(1):16.** Over 24 years of one's own diary (2,542 events, 63.9 %
  remembered), emotional involvement correlated r = **.16** with retention, but had no unique effect once rehearsal
  was included. Pleasantness r = .23, salience r = .17. The ratings were made at recall (**verified**).
- **Wagenaar (1986).** Salience, pleasantness and emotional involvement related to remembering. Numbers not verified.
- No pooled effect size per delay was found (searched 2026-11-22). The human benchmark is therefore **qualitative in
  time** (equal immediately, advantage within 2-24 h) and **r ≈ .16 at the diary scale**.

### 4.2 CarlEgid mechanism

1. `recording.py::importance_of` gives emotion the largest weight (0.4, citing McGaugh 2004). The emotion term is the
   largest named-emotion intensity, or the peak snapshot's max(|valence|, arousal).
2. `remembering.py::strength` = B + 3 × importance. At the threshold this shifts survival by e^(6 × Δimportance) in
   time.
3. `forgetting.py::_enforce_capacity` archives the weakest beyond MAX_LIVE = 400 at every record.
4. `sleep.py` replays the top 24 per night by importance × exp(-age / 72 h). Each replay is a presentation. It also
   archives consolidated episodes below FORGET_THRESHOLD.

### 4.3 Protocol

- **Study set.** 100 study episodes, seeds 1-20. Each is a reading of its own topic, encoded one a minute from 10:00
  on day 0:
  - 50 emotional: negative and arousing, with valence -U(0.4, 0.7), arousal U(0.4, 0.7), and a named emotion of
    intensity U(0.4, 0.8);
  - 50 neutral: valence U(-0.1, 0.15), arousal U(0, 0.1), no named emotion;
  - order shuffled.
- **Life.** Nightly sleep 23:00-07:00 from day 0. From day 1, **background** episodes fill each day 09:00-21:00 with
  mild affect (valence U(-0.4, 0.4), arousal U(0, 0.4)):
  - primary: 60 a day, which is realistic given about 45-50 readings a day plus turns;
  - secondary: 20 a day.
- **Tests.** 10 min after the study, then at 08:30 on days 1, 7, 30, 90 and 180. Each test is taken before the day's
  events.
- **Metric per delay.** Δ = retrievable share (emotional) - retrievable share (neutral). Also reported:
  - φ, the class × retrievable correlation, comparable with Storms' r;
  - the secondary expected-recall difference.
- **Test.** An exact one-sided sign test of Δ over the 20 seeds, Holm-adjusted over the six delays, α = .01.

### 4.4 Predictions (derived by hand from the code), falsification, benchmark

All of these are for the primary condition (60 a day).

- **H2a: equal early.** |Δ| < 0.05 at 10 min and at 1 day. Both classes are far above the threshold. This matches the
  human "equal immediately". **Falsified** if |Δ| ≥ 0.05 at either test.
- **H2b: the advantage emerges.** The largest Δ is at least **0.5**, with Holm p < .01. **Falsified** if the largest
  Δ is below 0.2. The reasoning, with a capacity of 400 and 60 a day:
  - The steady-state cut-off is about the strength of a 6.7-day-old background episode.
  - Neutral study episodes (importance about 0.15) fall below it in about 5 days.
  - Emotional ones (about 0.36) last about 17 days, plus their replays.
  - So Δ should peak near day 7.
- **H2c: slower than humans (an expected mismatch).** The first delay with Δ ≥ 0.10 is **≥ 7 days**, against the
  human 2-24 h. This is reported as true or false. CarlEgid's forgetting is tuned to an autobiographical life ("an
  unimportant episode fades in about a month"), not to the laboratory.
- **H2d: convergence.** Δ at 180 days is below the peak Δ: both classes reach the floor. Reported, not tested.
- **The secondary condition (20 a day)** is reported as the same Δ by delay. Expected: the peak moves later (around
  day 30), because neutral episodes last about 15 days and emotional ones about 50.
- **Benchmark.** The human pattern is equal at once, then an advantage within hours. The diary φ is .16. CarlEgid is
  predicted to match the *shape* (equal, then diverging) and to differ in *scale*: days rather than hours, and a peak
  φ far above .16.

**Offline:** yes, deterministic, about 10 minutes of CPU (2 conditions × 20 seeds × 180 days).

---

## 5. H3: sleep after encoding, and what the night favours

### 5.1 Human phenomenon and evidence

- **Berres & Erdfelder (2021), Psychol. Bull. 147, 1309-1353, meta-analysis.** 823 effect sizes from 271 samples. The
  sleep benefit in episodic memory is g = **0.44**, or **0.28** after correcting for selective reporting. It is larger
  with repeated study, free recall, and natural night sleep (**verified from secondary summaries of the abstract**;
  full text not read).
- **Lipinska et al. (2019), Front. Psychol. 10:1014.** 31 articles, 36 datasets, N = 2,832. **No overall** preferential
  sleep-dependent consolidation of emotional over neutral material. Effects appear only under some methods
  (**verified, abstract**).
- **Schäfer et al. (2020), Sleep Med. Rev. 51:101280.** Across 22 sleep-vs-wake studies, the emotional advantage did
  not differ between sleep and wake. With the wake parameters estimated for 34 studies, it was larger in wake. REM vs
  slow-wave sleep (8 studies) showed selective emotional enhancement after REM (**verified, abstract**).

### 5.2 CarlEgid mechanism

`sleep.py::sleep_step` drives `_replay_next`. That replays the top episodes by `replay_priority` = importance ×
exp(-age / 72 h), from 0.05 and at most 24 a night, and each replay is a `remembering.rehearse` presentation. Then
come the gists and the archiving. Nothing happens while awake: there is no awake replay with `decision_replay` off.
REM (`sleep_stages.py`) is off by default, so the REM finding has no counterpart in the default night.

### 5.3 Protocol

- **Seeds and study set.** Seeds 1-20, the same 100-episode study set as H2, encoded from 19:00 on day 0.
- **Two arms, identical except for the first retention interval:**
  - **sleep:** a night 23:00-07:00;
  - **wake:** no night.
- **The 12-h test.** Retrievable share, expected recall (s = 0.4), and mean strength, each by class.
- **Night one.** In the sleep arm, the replayed study episodes are counted by class.
- **Long term.** From day 1 both arms live the same life (60 or 20 background episodes a day, a night every night),
  with tests at 08:30 on days 30 and 90.
- **Tests.**
  - The strength gain (sleep - wake, per seed, by class) gets an exact one-sided sign test, α = .01.
  - The replay share is descriptive.

### 5.4 Predictions (derived by hand from the code), falsification, benchmark

- **H3a: no measurable sleep benefit at the human delay (an expected mismatch).** Δretrievable(sleep - wake) is below
  0.05 and Δexpected-recall is below 0.01 at 12 h, for both classes. At 12 h every study episode is far above the
  threshold, so retention is at the ceiling in both arms. **Falsified** if either difference is at or above these
  bounds. Human benchmark: g = 0.28-0.44.
- **H3b: selective replay (an expected mismatch with the human meta-analyses).** H3b is supported when all four of
  these hold:
  - at least **90 %** of night one's replayed study episodes are emotional;
  - the emotional mean strength gain is at least **0.2**, sign test p < .01;
  - the neutral mean gain is at most 0.05 in absolute value;
  - otherwise H3b is falsified.

  The reasoning:
  - Every study episode is the same age, so the priority ranks by importance, and every emotional episode outranks
    every neutral one.
  - With 24 replays, only emotional episodes are replayed.
  - One replay about 2-4 h after encoding raises B at the 12-h test from about -1.24 to about -0.50, a gain of about
    0.74 for each replayed episode.
  - That works out to about 0.36 averaged over all 50 emotional episodes.

  Human benchmark: no preferential emotional consolidation overall (Lipinska 2019; Schäfer 2020).
- **H3c: the long term (30 and 90 days).** Exploratory, with no direction registered. In the wake arm, night two may
  replay the same episodes later, or day 1's newer background episodes may displace them. I could not settle which
  by hand.

**Offline:** yes, deterministic, about 10 minutes of CPU.

---

## 6. What the outcomes would mean

| Outcome | Reading |
|---|---|
| H1a supported, H1b supported, H1c supported | The peak-end rule works only on the affect's own time scale (minutes), not the human seconds-to-minutes scale. Duration is not neglected for short episodes. That is a candidate design question (a faster excursion, or an end taken from the stimulus, not the recovery reaction). It is not a fix to make without an A/B |
| H1a falsified with many reaction-ended episodes | The recovery reaction, not the stimulus, sets the remembered end. The peak-end rule as coded does not survive its own pipeline |
| H2a + H2b supported, H2c true | The right shape at the wrong time scale, consistent with an autobiographical rather than a laboratory memory |
| H2b falsified | Emotion's weight in importance is too small to matter against capacity and replay. The McGaugh citation is not earned |
| H3a supported | The sleep benefit humans show at 12 h does not exist in CarlEgid at that delay. Its sleep matters only weeks later, through archiving |
| H3b supported | CarlEgid's night is far more selective for emotional material than human sleep is, on the meta-analytic evidence. One candidate to weigh: replay priority with less weight on importance, e.g. Mattar & Daw's need term only, to A/B later |

None of these outcomes switches a function on or off by itself. Any change follows the owner's rule: grounded in
theory, then A/B, then on.

---

## 7. Amendment log

| Date | Change | Reason |
|---|---|---|
| 2026-11-22 | Registered | — |

---

## 8. References and verification status

V = verified this session, from the source named. A = verified from the abstract or a secondary summary only.
U = unverified (DOI or numbers from memory, to be checked).

- Alaybek, B., Dalal, R. S., Fyffe, S., Aitken, J. A., Zhou, Y., Qu, X., Roman, A., & Baines, J. I. (2022). All's well
  that ends (and peaks) well? A meta-analysis of the peak-end rule and duration neglect. *OBHDP*, 170, 104149.
  https://doi.org/10.1016/j.obhdp.2022.104149 (A)
- Anderson, J. R., & Schooler, L. J. (1991). Reflections of the environment in memory. *Psychological Science*, 2,
  396-408. https://doi.org/10.1111/j.1467-9280.1991.tb00174.x (U)
- Ariely, D. (1998). Combining experiences over time: The effects of duration, intensity changes and on-line
  measurements on retrospective pain evaluations. *JBDM*, 11, 19-45. (V, text read; DOI U)
- Berres, S., & Erdfelder, E. (2021). The sleep benefit in episodic memory: An integrative review and a meta-analysis.
  *Psychological Bulletin*, 147(12), 1309-1353. https://doi.org/10.1037/bul0000350 (A: g = 0.44 and 0.28 from two
  secondary summaries)
- Cepeda, N. J., Pashler, H., Vul, E., Wixted, J. T., & Rohrer, D. (2006). Distributed practice in verbal recall
  tasks. *Psychological Bulletin*, 132(3), 354-380. https://doi.org/10.1037/0033-2909.132.3.354 (U)
- Kahneman, D., Fredrickson, B. L., Schreiber, C. A., & Redelmeier, D. A. (1993). When more pain is preferred to less:
  Adding a better end. *Psychological Science*, 4(6), 401-405. https://doi.org/10.1111/j.1467-9280.1993.tb00589.x
  (V, full text: 22 / 32, 17 / 21)
- Lipinska, G., Stuart, B., Thomas, K. G. F., Baldwin, D. S., & Bolinger, E. (2019). Preferential consolidation of
  emotional memory during sleep: A meta-analysis. *Frontiers in Psychology*, 10, 1014.
  https://doi.org/10.3389/fpsyg.2019.01014 (A)
- Liu, N. F., et al. (2024). Lost in the middle: How language models use long contexts. *TACL*, 12, 157-173. (U)
- Matt, G. E., Vázquez, C., & Campbell, W. K. (1992). Mood-congruent recall of affectively toned stimuli: A
  meta-analytic review. *Clinical Psychology Review*, 12, 227-255. (A: d values; sign convention U; DOI U)
- Murdock, B. B. (1962). The serial position effect of free recall. *Journal of Experimental Psychology*, 64,
  482-488. https://doi.org/10.1037/h0045106 (U)
- Pavlik, P. I., & Anderson, J. R. (2005). Practice and forgetting effects on vocabulary memory: An activation-based
  model of the spacing effect. *Cognitive Science*, 29, 559-586. https://doi.org/10.1207/s15516709cog0000_14 (U)
- Redelmeier, D. A., & Kahneman, D. (1996). Patients' memories of painful medical treatments. *Pain*, 66, 3-8. (A:
  design and conclusion; r values U)
- Schäfer, S. K., Wirth, B. E., Staginnus, M., Becker, N., Michael, T., & Sopp, M. R. (2020). Sleep's impact on
  emotional recognition memory: A meta-analysis of whole-night, nap, and REM sleep effects. *Sleep Medicine Reviews*,
  51, 101280. (A; author list after the third U; DOI U)
- Sharot, T., & Phelps, E. A. (2004). How arousal modulates memory: Disentangling the effects of attention and
  retention. *CABN*, 4(3), 294-306. (A; DOI U)
- Sharot, T., & Yonelinas, A. P. (2008). Differential time-dependent effects of emotion on recollective experience
  and memory for contextual information. *Cognition*, 106, 538-547. (As described in Yonelinas & Ritchey 2015, V;
  DOI U)
- Storms, G. (2024). If my memory serves me well: Investigating my memory for the past 24 years. *Journal of
  Cognition*, 7(1), 16. https://doi.org/10.5334/joc.334 (V)
- Wagenaar, W. A. (1986). My memory: A study of autobiographical memory over six years. *Cognitive Psychology*, 18,
  225-252. https://doi.org/10.1016/0010-0285(86)90013-7 (A)
- Wixted, J. T., & Ebbesen, E. B. (1991). On the form of forgetting. *Psychological Science*, 2, 409-415. (U)
- Yonelinas, A. P., & Ritchey, M. (2015). The slow forgetting of emotional episodic memories: An emotional binding
  account. *Trends in Cognitive Sciences*, 19(5), 259-267. https://doi.org/10.1016/j.tics.2015.02.009 (V, full text)
