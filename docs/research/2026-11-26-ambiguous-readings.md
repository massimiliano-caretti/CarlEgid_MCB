# Two readings of a request: how others handle ambiguity, and what CarlEgid does

The owner, 26 November 2026: when a phrase of a request can be taken two ways that matter, CarlEgid should do what
a careful colleague does: pick the likelier reading, say which one and why, and offer to change it; ask first only
when a wrong pick is costly. The same attention in a person's chat with her user, and in the talks between persons
(one asks back in her own voice, the other clarifies, the talk goes on). Switches: `agent.readings`,
`personality.readings_chat`, `personality.readings_talk`, all off until the A/B (`scripts/eval/readings_ab.py`).

## Sources

| Work | What it shows | What we take | What we do differently |
|---|---|---|---|
| Min et al. 2020, *AmbigQA: Answering Ambiguous Open-domain Questions* (EMNLP) | Many open-domain questions have several plausible answers; the task is to find the readings and rewrite each one unambiguously | A reading is a concrete rewrite of the request, not a vague "it is unclear" | We keep only TWO readings and only when they change the result; we never list every reading to the user |
| Zhang et al. 2024, *CLAMBER* (ACL 2024, about 12k examples, a taxonomy of ambiguity) | LLMs are poor at noticing ambiguity; chain-of-thought and few-shot add little and can make models overconfident | Do not trust the model to notice unaided: give it a narrow, concrete question, and measure false alarms | No extra reasoning step: one optional line in an answer the turn already asks for |
| Aliannejadi et al. 2019 (Qulac) / ClariQ 2020; Kumar & Black 2020 (ClarQ) | "When to ask" is its own decision (clarification need), apart from "what to ask" | The decision is separate and mostly deterministic (clarify.py, readings.decide) | The default is to act and state, not to ask |
| Zhang & Choi 2023, *Clarify When Necessary* | Ask only when the interpretations really diverge (they sample several and compare) | "Materially different": the two readings must change what is built or answered | No sampling (no extra calls): the side question names the two readings itself |
| Mu et al. 2023, *ClarifyGPT* (FSE 2024) | For code, ambiguity shows as diverging outputs of several candidate solutions; then a targeted question | A question must name the concrete alternatives | Their check costs several model calls; ours costs none (a 9B on one GPU) |
| Vijayvargiya et al. 2025, *Ambig-SWE* (ICLR 2026) | Coding agents rarely ask on their own; asking helps a lot on underspecified tasks, less for stronger models | A small local model needs the prompt to say when asking is right | Most turns should NOT ask: the costly case only; the rest acts and states |
| Clark & Brennan 1991, *Grounding in communication*; least collaborative effort | Partners make sure they understood each other "well enough for current purposes", at the least joint effort | Repair only what threatens the purpose at hand: a reading that changes the answer, never an image or a mood | The criterion is coded: an answer she must give (question or proposal) plus a real fork |
| Schegloff, Jefferson & Sacks 1977; Schegloff 2000 (other-initiated repair) | The listener's next turn points at a trouble source; the speaker repairs it in the turn after; then the talk resumes | The talk shape: question in the next turn, answer in the one after, then on | One per topic, at most two a talk, never a repair of a repair |
| Dingemanse et al. 2015, *Universal principles in the repair of communication problems* (12 languages) | Repair is frequent in speech (about once every 1.4 minutes, mostly hearing problems); speakers prefer the most specific initiator | The candidate-understanding form: "intendi X o Y?", naming both | Written talks have no hearing problems: our rate must be far lower, and it is measured |
| Coding agents (Claude Code and similar) | State assumptions in the answer; ask with a structured question when the choice is the user's | The closing line "I took X because ...; if you meant Y, tell me" | One line, at the end, in the user's language; checked by code before the answer is saved |

## Design (our own names and structure)

1. **Work turns** (`agent.readings`). The requirements side question of long coding requests
   (`engine/agents/modes/requirements.py`) may answer one more optional line, `READING: phrase || chosen || why ||
   other || costly|cheap` (`engine/agents/intent/readings.py`): no new call, 78 estimated tokens more in its prompt.
   `readings.decide` sends a costly reading to clarify.py's one-question path (only when a question is allowed: the
   setting, somebody to answer, the task's first question, not a follow-up) and states any other: two lines of the
   Intent section (86 tokens). A final answer that drops the line is withdrawn once
   (`engine/agents/loop/reading_line.py`, in `final_rewrites.review`). Turns with no side question get one standing
   line of the turn note (`readings_note.WORK_LINE`, about 107 tokens): the main step itself notices.
2. **A person's chat** (`personality.readings_chat`): the same standing line in her voice (`CHAT_LINE`, about 98
   tokens), only for a message that asks or requests something, and never when one of her last six answers already
   said how she took a message.
3. **Talks** (`personality.readings_talk`, `talk_readings.py` of the friend runtime, removed in G:001.0626): a deterministic
   trouble-source finder on the line just heard (a bare pronoun as the object of a question or proposal with two
   titles said before it and none in its own sentence; a "domani" asked after midnight) gives the listener an
   instruction naming the two candidates; the model asks only if they would change her answer. The speaker of the
   trouble source then gets "say which you meant in your first sentence, then go on".

## Measured before the A/B

- Trigger rate of the talk finder on a read-only copy of the real talk lines (139 talks, 2605 lines heard): 2 raw
  trouble sources (0.08 %), both stopped by the gates (one opening line, one guessing game): **0 instructions**.
  The talks already hold 9 spontaneous clarifying questions (0.35 % of lines), which get the "say which you meant"
  instruction. The finder is meant to be rare; the A/B snippets test its wording.
- Token cost: listed above (engine estimate, `context_builder.estimate_text_tokens`); no tool schema changes.

## What stays open

- The one-plan JSON answer (`agent.one_plan_per_turn`, off) does not carry the READING field yet.
- The standing line leaves the noticing to the main model: CLAMBER says small models over- and under-notice. The A/B
  counts false clarifications on clear requests; a false rate above about 1 in 40 keeps the switch off.
