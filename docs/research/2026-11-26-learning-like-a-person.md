# Learning like a person, with frozen weights (2026-11-26)

Owner request (26/11): a synthetic person learns the way a human does, ANYTHING she is taught. She learns from an
explanation, from her own mistakes and their correction, from feedback (the owner, sensors, a camera) and from
studying a document. What she learns stays hers, grows with practice, fades without use, and she knows what she
knows. The model's weights are not touched.

This is ONE general learning faculty, not a module per example. The owner's examples (an invented card game, an RC
car driven by joystick, "this is my thesis, study it") are TEST CASES used to measure the faculty, never special
code. Other things it should learn the same way: a procedure he shows her, his preferences and ways of working, a
tool, a recipe, a language rule, a new subject.

## 1. Research (searched 26/11; dates and numbers to be re-checked on the full papers before relying on them)

| Technique | Evidence | What we take | Caveat |
|---|---|---|---|
| Evolving playbook: ACE, Agentic Context Engineering (Zhang et al., arXiv 2510.04618) | Generator, reflector and curator roles grow a structured playbook through small incremental edits. Reported online +7.6% over Dynamic Cheatsheet on AppWorld, +8.6% on finance tasks, and much lower adaptation latency and cost | Knowledge kept as itemised entries updated by small deltas (add, revise, retire), never rewritten whole, which avoids "context collapse" and the loss of detail | Depends on the reflector's quality: a weak model writes noisy lessons. Label-free gains are not uniform |
| Lessons from successes AND failures: ReasoningBank (arXiv 2509.25140), Reflexion (Shinn et al. 2023), ExpeL (Zhao et al. 2023), Training-Free GRPO | Distilled strategies retrieved before acting. Reported WebArena gains, and memory that makes repeated tries more effective | A written lesson per error and per success, retrieved by relevance before acting | Same model-quality dependence |
| Keep the raw experience too: Learn2Play Bench (arXiv 2610.08215, Oct 2026) | On hidden-rule games, keeping the full action and feedback logs beat summarising them into rules or strategies. Humans explore more and repeat less | Keep BOTH the episodes (what happened, word for word) and the distilled rules. Recall relevant episodes alongside the rules | Raw logs cost prompt tokens, so recall only the few relevant ones |
| Continual learning in memory: HippoRAG 2 (Gutiérrez et al., ICML 2025, "From RAG to Memory: Non-Parametric Continual Learning") | A knowledge graph of concepts plus passages, with Personalized PageRank recall. Better than dense RAG on associative and sense-making memory in its own paper. In an independent 2026 agentic benchmark (arXiv 2604.09666) it gave the largest gains over dense RAG, with dense RAG still competitive on general QA | A concept graph for studied material, so ideas are recalled by association like a person's | Gains vary by dataset. Measure on our own material against dense RAG |
| Hierarchical gist: RAPTOR (Sarthi et al., ICLR 2024), ReadAgent (Lee et al. 2024), GraphRAG (Edge et al. 2024) | A tree of summaries and page gists. The original is re-opened for exact detail | Study notes at three levels: the whole document, each chapter, the details, plus the source on the "shelf" | GraphRAG is costly to build and weak outside global questions |
| Motor and control learning by policy writing: Carvalho & Nolfi, Sci. Rep. 16:13575 (2026); ARCHITECT (arXiv 2607.23784, 2026); Code as Policies (Liang et al. 2022) | The LLM writes a control policy (code), runs it, and refines it over rounds from performance feedback plus a short sensory-motor trace. About 20 steps of trace worked best, and it works with compact models. In ARCHITECT, human language corrections update a skill library and the need for help decreases over tasks | The thinking part learns in words and writes a small controller. A fast loop runs it. Feedback (the owner's words, a camera or sensors) refines the controller and the library | Results come from simulated classic control. Best models were large, smaller ones were weaker |
| Testing, spacing and self-explanation (Roediger & Karpicke 2006; Cepeda et al. 2006; Chi et al. 1994) | Delayed retrieval with the material hidden builds and measures retention. Explaining in your own words builds understanding | Self-tests and spaced reviews on what was learned, with explanations in her words | Already in retention.py as a measure only |
| Memory reliability and provenance (belief-based agent memory, arXiv 2606.22030; LoCoMo / LongMemEval disputes) | Vendor memory scores differ by 20+ points depending on who grades them. Poisoned or unreliable memories are a real risk | Every learned item keeps its source, its teacher and its trust. Only a trusted teacher rewrites a rule. Anything else stays a hypothesis | We measure on our own harness and trust no leaderboard |

Surveys for the overall map: "Adaptation of Agentic AI: post-training, memory, and skills" (arXiv 2512.16301);
"Beyond Scaling: data-efficient learning for LLM agents" (IJCAI 2026); CoALA (Sumers et al. 2023) for the
episodic, semantic and procedural split; Generative Agents (Park et al. 2023) for recall by recency, importance and
relevance.

## 2. Design: one learning faculty

### Stores (per person, in her folder `<person>/mind/knowledge/`)

| Store | Holds | Kind of memory |
|---|---|---|
| Episodes | What happened while learning, kept raw: the explanation, her try, the correction, the feedback signal | Episodic (Learn2Play: keep raw) |
| Rules and methods | Itemised entries in her own words (a rule, a step, a preference, a control rule), each with its source, its teacher, its confidence and the uses that confirmed it | Procedural (ACE playbook, delta-updated) |
| Lessons | "I did X, it was wrong or right because Y, next time Z", linked to the episodes and rules involved | Procedural (Reflexion, ReasoningBank) |
| Concepts | A concept graph of studied material (concepts, claims, relations, examples, their origin) plus a gist at three levels | Semantic (HippoRAG 2, RAPTOR, ReadAgent) |
| Skills as code | Small verified programs for things that need speed or precision (a controller, a calculation), with their test results | Procedural (Voyager, Code as Policies) |
| Shelf | The original sources, untouched (documents, the rules text he wrote) | Not memory: re-opened for exact details |
| Competence | A level per subject (novice, competent, expert), from verified practice and delayed tests, decaying without use | Metacognition |

### The loop (the same for every subject)

1. **Being taught.** An explanation, a demonstration, a document or a signal source is recognised as teaching. She
   restates what she understood in her own words and asks about anything unclear, never guessing.
2. **Trying.** Before acting she recalls the few relevant rules, lessons and episodes. What she does is checked
   against her rules by a deterministic check where one exists.
3. **Feedback.** A correction or signal is classified as one of: a new rule, an exception, a mistake of her own, or
   a teacher's slip. A rule is rewritten only with the teacher's confirmation, or by repeated, consistent evidence
   from a trusted signal (a sensor).
4. **Reflection.** She writes the lesson. For speed, the small chat model writes a first draft at once.
5. **Consolidation** happens in idle time or during sleep, like a person. The larger local model, or a verifier,
   reviews the day's lessons and merges them into the playbook as delta edits (ACE curator). It removes duplicates
   and contradictions and checks the concept graph. This limits the small model's noisy lessons.
6. **Recall.** Recall is by relevance, recency and importance, and only a few items go into the prompt
   (prompts over num_ctx are silently truncated by Ollama).
7. **Practice and forgetting.** Verified uses strengthen an item. Items unused for long weaken, and a short review
   (retention.py) restores them. Her level follows.
8. **Teaching others.** She can explain a subject to her friend in her own words. The friend stores it with "taught
   by her" as its source, at a lower trust.

### Speaking like a person
She learned it, studied it, remembers it, or has to check the book. Never "my database", "my RAG" or "my memory
file". She says how sure she is and where she learned it.

## 3. Measurement (baselines first, all OFF until its A/B)

One harness of teach-and-test tasks. None is special-cased in code.

| Test case | What is taught | Measures |
|---|---|---|
| T1 invented game | About 8 rules, then 10 games with corrections | Rule violations per game (must fall); retention after 7 days; a variant with 2 changed rules (learned faster); invented rules (0) |
| T2 invented procedure (not a game) | A multi-step office or kitchen procedure with two exceptions | The same measures. This proves the faculty is general |
| T3 his preferences | Five working preferences given once, then corrected | Applied without a reminder after 1 and 7 days |
| T4 a document | His thesis or a long text: "study it" | An exam with concept and detail questions, before the study, right after it and after 7 days, compared with dense RAG and with the whole text in context. Zero unsupported claims; exact details after re-opening the source; prompt tokens |
| T5 motor, simulated first | A simple driving simulator (a 2D track) with feedback from his words and from simulated sensors | Laps without leaving the track, lap time, corrections per lap, retention after a pause. The real RC car comes later |

Arms for every case:
- (a) today, with only the chat history;
- (b) raw episodes only;
- (c) distilled rules and lessons only;
- (d) the full faculty (both, plus consolidation).
Small-model check: run it with the default chat model, with and without consolidation by the larger model.

## 4. Order of work

1. The harness and the baselines: arm (a) on T1-T4.
2. The stores and the loop, shared by every subject, on T1 and T2. Then T3.
3. Concepts and shelf for documents: T4.
4. Skills as code plus a fast loop, on a simulator: T5. The hardware comes after, and its documentation lives ONLY
   in the private body repository. The code here supports the sense behind an opt-in setting.

## 5. Rules

- Per person; every user's persons are separate; a man's too.
- No person names or real lines in code or docs.
- Build on reading.py, retention.py, skills.py, play.py and the memory store, never beside them.
- Debatable behaviour stays OFF until its A/B. Never regress what works.
- A document studied in a temporary chat follows that chat's rules: everything stays in its folder and is removed
  with it.
- No hours-long runs without the owner's OK.
