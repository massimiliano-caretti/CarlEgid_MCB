# Review: agent usage, coding agent, SE-Personality — 2026-10-11

Read-only review (three parallel readers + direct checks). Every finding below was re-checked in the code at
main 3ca687c9; the self simulation (14 days, in memory, no store) was re-run. Traces: 949 model calls, 0 delegations,
run_python+run_shell 143 vs edit_file 52, read_file 102 vs search_code 16, 18 step limits, 94 slow first tokens.
The self has NEVER run live (no personality line in engine.log, no self note in any trace): PT13/PT14 still open.

Rule: items marked [OWNER] are decisions — ask the owner with explanation + suggestion, never decide.

## A. SE-Personality (fix BEFORE the live test PT13)

A1 Fear without threat. goals.py:384 falling-behind coping = 0.5+0.4*signal (~0.18-0.23) < affect.FEAR_MAX_COPING
   0.35 -> hourly goal.progress named "fear" (sim: 326 fears in 14 days, 694 affect.emotion events, gists "you feel
   fear on weekday afternoons: 35 episodes"). Fix: own appraisal for falling behind (frustration/dejection, coping
   >= 0.5); do not adopt desire.<need> goals with no satisfier path (goals._adopt_desires, mind._adopt_targets).
   Pride only for action-like kinds (clock.woke_up -> pride today, affect.py ~447). Test: no named emotion without an
   external cause over 7 quiet simulated days.
A2 Needs only receive negative evidence: competence/autonomy starve within a week (sim 0.99), wanting empty,
   curiosity never seeded, selfmodel only falls, development stuck at S0. instincts.step (mind.py:240) never gets
   user_distress / user_playful / blocked_goals -> CARE, RAGE = 0; PLAY needs all 7 deficits met (instincts.py ~226)
   -> 0.0002. Fix: outcome.success from verified coding results / accepted or thumbs-up answers; distress/playful
   from engine/presence/tone.py; autonomy decays to a floor until the self has own activities; PLAY "met" = body +
   relatedness. [OWNER] which signals count as positive competence.
A3 Correction false positives: correction_learner CORRECTION_MARKERS "^\s*no[,.!]\s" and UNDO "annulla" ->
   "No, grazie", "No, stasera non ho impegni", "Annulla la prenotazione del treno" = implicit correction -> guilt +
   repair line (salience 0.8) in the SAME turn (runtime.py on_turn ~515, on_user_turn ~230). Fix: only when the
   previous message was the assistant's and the signal is a real correction; implicit = thumb-weight, no repair
   line; scope the pending repair to its conversation (a coding-turn correction surfaces in a personal chat today).
A4 Suspend not handled: clock.tick elapsed uncapped (clock.py:312): a 10 h laptop suspend = 10 h of awake pressure,
   felt +12.5 h, "sleep-deprived" in the afternoon; runtime._activity extrapolates one turn over the whole gap.
   Fix: gap > k*tick_s = suspended (S decays as sleep, felt 0, emit self.suspended), align with
   predict.EXPOSURE_GAP_MAX_S / senses.STALE_S. Tests: suspend, backward clock jump (episodes.base_level can give
   -inf -> written to JSON, archived at once).
A5 Race: the heartbeat can consume the turn's user.turn from _pending before note_for_turn marks it personal
   (runtime.py 221-262, 326). Fix: mark it at the hook or match the consumed one.
A6 Store: no WAL / busy_timeout; on save failure the tick's events are lost silently while the state advanced
   (runtime ~459, ~481); mind JSON (0.4-0.7 MB) rewritten every 300 s and at every personal turn, fsync on the
   turn's critical path. Fix: WAL + busy_timeout (SQLite durability rule: keep synchronous as decided in D89),
   retry buffer, save off the critical path. [OWNER] event-log rotation vs "nothing is ever deleted" (an
   events_archive table would respect it).
A7 Note quality (workspace.py): 621 of 1300 chars are fixed TITLE+INSTRUCTIONS; same four lines for days (seeking,
   boredom, desire, clock); wording bugs: "worried that you are hot may come back", "a conversation (owner)" (internal
   id), "You feel worry/fear/pride" (nouns), "You remember: you felt autonomy" (episodes.py ~640), pride on waking;
   mind.life cleared even when the life event lost the competition. Fix: wording, refractory / on-change for chronic
   lines, gists and context-cued episodes.recall instead of most recent, a one-line delta. Monotony test.
   [OWNER] move TITLE+INSTRUCTIONS to a stable block present only while P is on (~140 tokens per request saved).
A8 Dead / unreachable: surprises and senses never appraised by affect; rumination brake unreachable (self.note never
   fed back; guilt never named; self.blame never emitted); meta.word, development.zpd, goals.add_intention,
   episodes.recall / restore (restore cannot work after take_archived), values.trait_sample never passed; dominance
   unused; body z unused; FEAR jolt re-applied on every sustained reminder (instincts.py ~264). Either wire or
   state it in docs/PERSONALITY.md (removed in G:001.0626) (docs vs code list: 15 claims not implemented as written; 0.67/0.17/0.12 are Daan,
   Beersma & Borbély 1984; sleep.py "one heartbeat is about a minute" vs tick_s 30).
A9 Panel: describe() covers phase-1 kinds only; no rules-only daily digest; PD9 controls without routes (values,
   ideals, goal removal, memory delete, archive restore).
A10 [OWNER] what "measured competence" means for the development stages (today only S0 is reachable).

## B. Agents in general

B1 delegate_task schema cloned per turn with a different enum (custom/turn.py:274, delegation_tool with_custom_agents)
   -> cross-turn prefix re-read; enum never enforced. Keep the schema fixed, offers only in the turn note; two-turn
   prefix-stability test.
B2 complex_task from model identity (chat_runner.py:224): chat on router.agent_model -> COMPLEX_TASK_MODE, skill search,
   ResultVerifier + fix round on every non-fast turn. Derive from the difficulty decision / router reason.
B3 route_outcomes.failure_cause (~77): invalid_calls > 0 counts even when the call was repaired -> needless escalation
   to the big model. Count only unrecovered invalid calls.
B4 specialist_runner.writes_project (~72) -> domain_run -> dependency probes with subprocess.run on the event loop
   (from delegate_parallel plan_writers). Derive write tools from agent.tools without instantiating.
B5 delegate_task read_only False -> dropped in read-only non-coding turns (intent_enforcement.read_only_tools) although
   sub-agents inherit plan_mode. Mark plan-safe.
B6 Playbooks (domain_playbooks.py) + instruction packs + agent offer fire together with contradictory guidance
   ("compute with astropy" vs "delegate, never compute numbers"). Merge playbooks into agents (I173) now; test
   "playbook and offer never both".
B7 One TurnClassification record shared by router / coding detection / difficulty / packs / playbooks / offers
   (six IT/EN regex families today); record it + one INFO log line per turn with tool provenance (base / keyword /
   semantic / sticky / fitted) and the pack / playbook chosen.
B8 Small: DOMAIN_GUIDE names ~12 tools not in a chat turn; registry 40-tool truncation silent (registry.py ~386);
   custom-agent allowlist not passed in the project-read-only branch (chat_runner ~441); shared working memory
   uncapped to sub-agents; "use install_package" for specialists without it (prompts.py ~435); @coder ignored;
   fast effort offers domain agents but skips packs; dead _resolve_model, files_read; I173 leftovers (explorer, enum
   twice, researcher deep_research).

## C. Coding agent

C1 Turn-kind classifier too wide (conversation_detection.py:75-95): one SOFTWARE_WORD = coding. Verified coding:
   "non funziona la lavatrice", "ho un test di matematica domani", "la funzione del fegato", "ho fatto un errore nel
   bonifico", "first class flight", "prenota un volo per il 15/06/2026" (PATH regex matches dates); any non-image
   attachment = code (PDF/DOCX). Cascades into debug_mode.is_bug_task and agentless on small models. Fix: ambiguous
   words to a two-signal tier, digit guard on PATH, code-like attachments only; let a thumbs-down on a step-1
   decision record a per-user "not a code word" (today votes never overturn steps 1-6).
C2 D40b (CRITICAL): CarlEgid.md / CLAUDE.md / AGENTS.md gated on "not conversation_turn" (chat_runner.py:374) -> they
   reach MEDIA turns and text-only (no tools) models. Gate on coding_task; tests for media and no-tools in
   tests/test_layers_i128_chat_notes.py.
C3 best_of_n auto (best_of_n.py:52) fires on error/stuck with a min(turn_seconds, timeout) cost estimate -> up to 30
   min with the same model after a 90 s failed turn. [OWNER] default: not on error/stuck below deep effort.
C4 CODING_MODE / LEAN prompt names multi_edit for BLOCK-format chats that do not have it: render the EDIT step from
   the sticky edit format.
C5 test_runner.plan_tests: npm test wins over pytest when a Python project has a package.json test script.
C6 Cache: agentless side calls and the fresh-context reviewer evict the chat prefix on a single Ollama slot; trace
   _enable_tools rebuilds and cold prefills per turn.
C7 Add: line-range edit fallback with a contiguous numbered window on NotFound (closest_lines gives 6 scattered
   lines); baseline tests at light level (lean cannot tell regressions); harness-driven sequential decomposition of
   multi-file tasks (0 delegations measured).
C8 Dead: loop/common.attach_turn_note, PromptContext.lessons_section, code_verifier.verify_code + REVIEW_PROMPT,
   looks_truncated behind its switch. .clinerules not read (Cline parity).

Already queued, not repeated: I172/I173/I205, D87, T10, T12, T27, T36, T53.
