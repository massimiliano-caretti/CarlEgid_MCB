# Two readings of a request: how others handle ambiguity, and what CarlEgid does

Decision (owner, 26 November 2026): when a phrase of a request can be taken two ways that matter, CarlEgid picks the
likelier reading, says which one and why, and offers to change it; it asks first only when a wrong pick is costly.
Switch: `agent.readings`, off until the A/B.

## Sources

| Work | What it shows | What we take | What we do differently |
|---|---|---|---|
| Min et al. 2020, *AmbigQA: Answering Ambiguous Open-domain Questions* (EMNLP) | Many open-domain questions have several plausible answers; the task is to find the readings and rewrite each one unambiguously | A reading is a concrete rewrite of the request, not a vague "it is unclear" | We keep only TWO readings and only when they change the result; we never list every reading to the user |
| Zhang et al. 2024, *CLAMBER* (ACL 2024, about 12k examples, a taxonomy of ambiguity) | LLMs are poor at noticing ambiguity; chain-of-thought and few-shot add little and can make models overconfident | Do not trust the model to notice unaided: give it a narrow, concrete question, and measure false alarms | No extra reasoning step: one optional line in an answer the turn already asks for |
| Aliannejadi et al. 2019 (Qulac) / ClariQ 2020; Kumar & Black 2020 (ClarQ) | "When to ask" is its own decision (clarification need), apart from "what to ask" | The decision is separate and mostly deterministic (clarify.py, readings.decide) | The default is to act and state, not to ask |
| Zhang & Choi 2023, *Clarify When Necessary* | Ask only when the interpretations really diverge (they sample several and compare) | "Materially different": the two readings must change what is built or answered | No sampling (no extra calls): the side question names the two readings itself |
| Mu et al. 2023, *ClarifyGPT* (FSE 2024) | For code, ambiguity shows as diverging outputs of several candidate solutions; then a targeted question | A question must name the concrete alternatives | Their check costs several model calls; ours costs none (a 9B on one GPU) |
| Vijayvargiya et al. 2025, *Ambig-SWE* (ICLR 2026) | Coding agents rarely ask on their own; asking helps a lot on underspecified tasks, less for stronger models | A small local model needs the prompt to say when asking is right | Most turns should NOT ask: the costly case only; the rest acts and states |
| Clark & Brennan 1991, *Grounding in communication*; least collaborative effort | Partners make sure they understood each other "well enough for current purposes", at the least joint effort | Repair only what threatens the purpose at hand: a reading that changes the answer, never a detail | The criterion is coded: a real fork that changes the result |
| Schegloff, Jefferson & Sacks 1977; Schegloff 2000 (other-initiated repair) | The listener's next turn points at a trouble source; the speaker repairs it in the turn after; then the talk resumes | The question comes at once, before the work, and the work resumes with its answer | One per task, never a question about a question |
| Dingemanse et al. 2015, *Universal principles in the repair of communication problems* (12 languages) | Repair is frequent in speech (about once every 1.4 minutes, mostly hearing problems); speakers prefer the most specific initiator | The candidate-understanding form: "do you mean X or Y?", naming both | Written text has no hearing problems: our rate must be far lower, and it is measured |
| Coding agents (Claude Code and similar) | State assumptions in the answer; ask with a structured question when the choice is the user's | The closing line "I took X because ...; if you meant Y, tell me" | One line, at the end, in the user's language; checked by code before the answer is saved |

## Design (our own names and structure)

1. **With the side question.** The requirements side question of long coding requests
   (`engine/agents/modes/requirements.py`) may answer one more optional line, `READING: phrase || chosen || why ||
   other || costly|cheap` (`engine/agents/intent/readings.py`): no new call, 78 estimated tokens more in its prompt.
   `readings.decide` sends a costly reading to clarify.py's one-question path (only when a question is allowed: the
   setting, somebody to answer, the task's first question, not a follow-up) and states any other: two lines of the
   Intent section (86 tokens). A final answer that drops the line is withdrawn once
   (`engine/agents/loop/reading_line.py`, in `final_rewrites.review`).
2. **Without it.** The other turns get one standing line of the turn note (`readings_note.WORK_LINE`, about 107
   tokens): the main step itself notices.

## Measured before the A/B

- Token cost: listed above (engine estimate, `context_builder.estimate_text_tokens`); no tool schema changes.

## What stays open

- The one-plan JSON answer (`agent.one_plan_per_turn`, off) does not carry the READING field yet.
- The standing line leaves the noticing to the main model: CLAMBER says small models over- and under-notice. The A/B
  counts false clarifications on clear requests; a false rate above about 1 in 40 keeps the switch off.
