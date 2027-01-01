"""
The coding screens (trial screens-code, group B-CODE of 2026-12-11): micro tasks of the coding bench
(bench/suite_micro, graded by their hidden checks: scripts/bench/run_coding_bench.py) on qwen3.5:9b, the coding model
of the trials, each run capped at TASK_TIMEOUT_S.

One run per task and arm cannot tell several switches apart, so the coding switches are screened in JOINT groups
(group screening, written before the run): every switch of a group is on in the group's copy, and the whole group gets
one verdict (adopt only when no run of the copy resolves less or runs much slower and one resolves more or faster:
screens.joint). The groups:
  k1  bug-fix behaviour      probe m01 (a bug), control m05 (a rename)
  k2  efficiency and tools   probe m01 and m01 through a delegated agent (--scenario delegation), control m05
  k3  multi-file / refactor  probe m06 (a refactor of an API and its callers), control m05
  f1  request fields         the coding bench's per-turn switches (blueprints, both ledgers, the debugging gate,
                             best-of-N with 2 attempts) on the BASELINE copy: probes m01 and m04, control m05
The check of every run: resolved by the hidden checks, then the time (screens.resolved_time).
"""

from __future__ import annotations

from screens import Check, NotTrialled, Probe, Screen

MODEL = "qwen3.5:9b"
TASK_TIMEOUT_S = 150
BASE: tuple[str, ...] = ()
JOINT = ("k1", "k2", "k3", "f1")
RESOLVED = Check("metric", "resolved_time")
BUG, FEATURE, RENAME, REFACTOR = "m01_clamp_order", "m04_order_discount", "m05_rename_dist_km", "m06_keyword_only_flag"
CONTROL = (Probe("", RESOLVED, task=RENAME, language="en"),)


def _task(task: str, scenario: str = "", fields: tuple = ()) -> Probe:
    return Probe("", RESOLVED, task=task, scenario=scenario, fields=fields, language="en")


FIELDS_ON = (("blueprints", True), ("task_ledger", True), ("evidence_ledger", True), ("debug_experiment_gate", "note"),
             ("best_of_n", 2))
FIELDS_OFF = (("blueprints", False), ("task_ledger", False), ("evidence_ledger", False),
              ("debug_experiment_gate", "off"), ("best_of_n", 0))
K1 = ("agent.bug_reproducer_first", "agent.repro_finish_gate", "agent.targeted_checks", "agent.verification_light_baseline",
      "agent.finish_when_green", "agent.fix_rounds_adaptive", "agent.impasse_rule", "agent.edit_keep_rejected",
      "agent.finish_diff_note", "agent.wrap_up_note")
K2 = (("agent.coding_lean_tools", "true"), ("agent.coding_short_method", "true"), ("agent.edit_line_ranges", "true"),
      ("agent.code_mode", "true"), ("agent.helper_tools", "true"), ("agent.workflow_examples", "true"),
      ("agent.family_sampling", "on"), ("agent.one_plan_per_turn", "true"), ("agent.agentless_extend_chat", "auto"),
      ("agent.delegation_resume", "true"), ("agent.delegation_rewrite_retry", "true"),
      ("agent.delegation_wrap_up_note", "true"), ("agent.delegation_step_thinking", "true"))
K3 = (("agent.sequential_decomposition", "auto"), ("agent.localization_refactor", "true"),
      ("agent.architect_editor", "auto"), ("agent.tree_search", "on"))
F1 = (("agent.blueprints", "true"), ("agent.task_ledger", "true"), ("agent.evidence_ledger", "true"),
      ("agent.debug_experiment_gate", "note"), ("agent.best_of_n", "auto"))

SCREENS: tuple[Screen, ...] = (
    *(Screen(switch, "true", _task(BUG), "k1", controls=CONTROL) for switch in K1),
    *(Screen(switch, on, _task(BUG), "k2", controls=(_task(BUG, "delegation"), *CONTROL)) for switch, on in K2),
    *(Screen(switch, on, _task(REFACTOR), "k3", controls=CONTROL) for switch, on in K3),
    *(Screen(switch, on, _task(BUG, fields=FIELDS_ON), "f1", fields_arm=True, off_fields=FIELDS_OFF,
             controls=(_task(FEATURE, fields=FIELDS_ON), _task(RENAME, fields=FIELDS_ON)),
             note="best-of-N forced to 2 attempts on a normal-effort turn; adopted as auto (deep / heavy effort only)")
      for switch, on in F1),
)

NOT_TRIALLED: tuple[NotTrialled, ...] = (
    NotTrialled("agent.acceptance_minimal", "elsewhere", "the one-small-test acceptance note (forensics of the ca0-new3arm "
                "run, 2026-12-21) is judged by a paired rerun of eval/plans/ca0-new3arm.yaml, not by the screens"),
    NotTrialled("agent.kept_behaviour_check", "elsewhere", "the colliding-records probe of a speed-up or refactor "
                "that keeps the results (study 2026-12-22, v2/15) is judged by the paired rematch "
                "eval/plans/ca0-rematch.yaml, not by the screens"),
    NotTrialled("agent.coding_embed_wait_cap", "elsewhere", "the longest wait for the request's embedding before a coding "
                "turn's first step is judged by paired coding runs with an unloaded embedding model, not by the screens"),
    NotTrialled("agent.near_variant_checks", "elsewhere", "neighbours of the examples run at the end of the turn "
                "(failure analysis 2026-12-24, visible tests green and hidden test red) are judged by a paired coding run "
                "against the same settings without it, not by the screens"),
    NotTrialled("agent.candidate_fixes", "elsewhere", "several candidate fixes chosen by tests at a bug turn's first "
                "failing reproduction (TODO CODE-NBEST) is judged by eval/plans/ca0-nbest.yaml against the rematch's "
                "CarlEgid arm, not by the screens"),
    NotTrialled("agent.second_opinion", "elsewhere", "a larger local model's one-step second opinion when the small "
                "model is stuck (TODO CODE-SECOND) is judged by eval/plans/ca0-second.yaml against the rematch's "
                "CarlEgid arm, not by the screens"),
    NotTrialled("agent.localized_code", "elsewhere", "the code of the localized places shown at the start (review "
                "2026-12-25) is judged by a paired coding run against the same settings without it, not by the screens"),
    NotTrialled("agent.decode_diet", "elsewhere", "fewer generated tokens on a small model (lean edits, no narration; "
                "TODO CODE-SPEED) is judged by eval/plans/ca0-diet.yaml against the rematch's CarlEgid arm, not by the "
                "screens"),
    NotTrialled("agent.stable_prefix", "elsewhere", "the history rendered the same with thinking on and off (a short "
                "note closes a thinking step's request; TODO CODE-SPEED) is judged by eval/plans/ca0-prefix.yaml against "
                "the rematch's CarlEgid arm, not by the screens"),
    NotTrialled("agent.prompt_diet", "elsewhere", "a smaller coding prompt with nothing the model does not already have "
                "(TODO CODE-SPEED, study 2026-12-22 item 9) is judged by eval/plans/ca0-promptdiet.yaml against the "
                "rematch's CarlEgid arm, not by the screens"),
    NotTrialled("agent.debug_stuck_handoff", "elsewhere", "the stuck decision of a debugging investigation handed to the "
                "probe counter (study 2026-12-22 item 7, witness v2/03) is judged by a paired coding run against the "
                "rematch's CarlEgid arm (eval/plans/ca0-rematch.yaml), not by the screens"),
    NotTrialled("agent.probe_cap_new_target", "elsewhere", "a debug script past the cap that checks a project name no "
                "script used yet (review of the tool layer 2026-12-25, witness v2/03) is judged by a paired coding run "
                "against the rematch's CarlEgid arm (eval/plans/ca0-rematch.yaml), not by the screens"),
    NotTrialled("agent.test_evidence", "elsewhere", "evidence-first test writing (the named code's observed results, "
                "the runner kit, legible node failures) is judged by eval/plans/ca0-testwrite.yaml against the rematch's "
                "CarlEgid arm, not by the screens"),
    NotTrialled("agent.think_budget_carry", "elsewhere", "the reasoning of a step stopped by the thinking budget carried "
                "into its retry (study 2026-12-24) is judged by eval/plans/ca0-thinkcarry.yaml against the rematch's "
                "CarlEgid arm, not by the screens"),
    NotTrialled("agent.cut_call_note", "elsewhere", "the note of a tool call cut at the output limit and kept back by the "
                "server (study 2026-12-24) is judged by eval/plans/ca0-cutnote.yaml against the rematch's CarlEgid arm, "
                "not by the screens"),
    NotTrialled("agent.cut_write_resume", "elsewhere", "the kept first part of a write_file cut at the output limit "
                "(study 2026-12-24) is judged by a paired coding run against the rematch's CarlEgid arm, with the "
                "tokens/s of Ollama's log-probabilities measured: the screens' tasks rarely reach the limit"),
    NotTrialled("lab.learned_localization", "elsewhere", "LAB-4's ranking learned from the user's own verified fixes "
                "of a project: a fresh copy has no fixes, so a screen would compare two identical rankings; judged per "
                "project on its held-out fixes (learned.measure) and by the lab's A/B (TODO EV-AB: LAB-1 ab.py on the "
                "owner's pinned live cases), its checks tests/unit/coding/analysis/test_learned_localization.py"),
    NotTrialled("lab.strategy_selector", "elsewhere", "LAB-2's measured choice of the coding strategy (route, harness, "
                "best-of-N / tree search, the extra-agent gate) is judged by the lab's A/B (TODO EV-AB: LAB-1 ab.py on the "
                "unseen set, no case worse, verified solutions per hour); a screen cannot measure a choice that needs "
                "eight measured turns per arm"),
    NotTrialled("reasoning.problem_structure", "elsewhere", "RSN-1's problem structure, asked only on hard turns: judged "
                "by its own pre-registered A/B, RSN-RUN on eval/reasoning/problems.jsonl (scripts/eval/reasoning_bench.py, "
                "arm C against arm B at equal budgets, the LAB-2c rule); a micro task at normal effort never asks for it"),
    NotTrialled("reasoning.method_hints", "elsewhere", "RSN-2's method hint, on top of the problem structure: judged by "
                "RSN-RUN (arm D against arm C, the LAB-2c rule); its checks tests/unit/agents/reasoning/test_methods.py"),
    NotTrialled("reasoning.subtask_memory", "elsewhere", "RSN-8's subtask experiences, retrieved on hard turns only and "
                "only once promoted by the LAB-2c validation: judged by RSN-RUN (the same arm with and without them); its "
                "checks tests/unit/agents/reasoning/test_experience.py"),
    NotTrialled("reasoning.exposure_counters", "elsewhere", "RSN-M1's exposure counters record what the reasoning layer "
                "did on hard coding turns; a screen at normal effort never activates it: judged by the targeted "
                "diagnostic scripts/eval/reasoning_exposure.py (the hard profile in both arms, RSN-RUN's GPU slot), "
                "its checks tests/unit/agents/reasoning/test_exposure_counters.py"),
    NotTrialled("reasoning.simulation", "elsewhere", "RSN-3's simulation runs only on hard turns whose structure fits a "
                "method card: judged by RSN-RUN (the same arm with and without it, the LAB-2c rule); its checks "
                "tests/unit/agents/reasoning/test_simulation.py"),
    NotTrialled("reasoning.rule_induction", "elsewhere", "the rule from examples acts only on a hard coding turn whose "
                "request has input -> output examples, judged by RSN-RUN on the GPU with LAB-2c"),
    NotTrialled("reasoning.backward_planning", "elsewhere", "the backward order acts only on a hard coding turn whose "
                "structure has precondition relations, judged by RSN-RUN on the GPU with LAB-2c"),
    NotTrialled("reasoning.causal_hypotheses", "elsewhere", "the causal question acts only inside an open investigation "
                "notebook with two or more open hypotheses, judged by RSN-RUN with LAB-2c"),
    NotTrialled("reasoning.edge_probes", "elsewhere", "the structural probes act only on a hard coding turn with a "
                "structure whose changed Python functions are probed, judged by RSN-RUN on the GPU with LAB-2c"),
    NotTrialled("reasoning.assistant_model", "elsewhere", "the small-model client needs a model the owner has not yet "
                "approved for download (RSN-SMALL-MODEL); judged by RSN-M2b with LAB-2c"),
    NotTrialled("reasoning.method_ranker", "elsewhere", "the learned chooser needs weights trained on RSN-M2's pilot "
                "rows first; judged by RSN-M5 against the deterministic choice with LAB-2c"),
    NotTrialled("agent.trajectory_labels", "deployer", "a deployer's choice: labels each coding turn pass / fail / "
                "reverted for an export (GET /api/runs/trajectories); it changes no turn, so there is nothing to gain "
                "or lose in a turn"),
    NotTrialled("agent.security_license_blocking", "deployer", "a deployer's choice: a policy (a new dependency with a "
                "license outside the list blocks the turn), not a quality to measure"),
    NotTrialled("agent.project_patch_baseline", "deployer", "a deployer's choice: stronger proof (reproduced and "
                "fixed) for twice the checks' time; the trade is the deployer's, not a gain without a loss"),
    NotTrialled("agent.agentless_require_named_test", "deployer", "a deployer's choice: what to do with a patch that "
                "leaves the named test failing (apply it labelled PARTIAL, or reject it and let the agent go on)"),
    NotTrialled("agent.review_adversarial", "elsewhere", "measured by its own pre-registered run, "
                "eval/plans/rg7-adversarial-review.yaml (scripts/bench/review_adversarial.py on CA-4's 108 seeded "
                "cases, about 1.5-3.5 h of GPU): far beyond a screen's slot; the owner decides when"),
    NotTrialled("agent.hook_extra_events", "elsewhere", "opt-in hook events (post_compact, subagent_start, "
                "model_request): a project's own hooks, nothing changes without one; checked by "
                "tests/unit/coding/workspace/test_hook_extra_events.py"),
    NotTrialled("agent.hook_mcp_handler", "elsewhere", "opt-in MCP handlers of the hooks: they need a project's hook "
                "and a connected MCP server; checked by tests/unit/coding/workspace/test_hook_extra_events.py"),
    NotTrialled("agent.delivery_tour", "elsewhere", "a view of the delivery report (GRK-02 tour of a change): it changes "
                "no turn the coding bench grades, so its checks are tests/unit/agents/review/test_delivery_tour.py and "
                "the interface tests, its cost the start-up and turn-end measurement (scripts/dev/profile_budget.py)"),
    NotTrialled("agent.impact_preview", "elsewhere", "EV-6, the impact list before the first edit: judged with the "
                "other EV switches by EV-AB (LAB-1 ab.py on the unseen set, no case worse); its fixture checks are "
                "tests/unit/coding/verification/test_impact_preview.py"),
    NotTrialled("agent.code_mode_programs", "elsewhere", "a refinement of agent.code_mode (A63-09: declared tools, "
                "parallel calls, a wall clock) that changes nothing while code mode is off: judged after code mode's "
                "own A/B (L3), with code mode on in both arms"),
)
# agent.fresh_restart and agent.forked_skills: synthetic triggers in the chat screens (screens_chat.py, a chat with a
# scratch folder: a small window; a project skill declared context: fork); agent.yarn: the engine screens (a qwen3 GGUF
# made from the Qwen3-1.7B folder)
