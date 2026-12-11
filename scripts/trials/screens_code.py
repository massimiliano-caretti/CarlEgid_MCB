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
    NotTrialled("agent.trajectory_labels", "deployer", "a deployer's choice: labels each coding turn pass / fail / "
                "reverted for an export (GET /api/runs/trajectories); it changes no turn, so there is nothing to gain "
                "or lose in a turn"),
    NotTrialled("agent.security_license_blocking", "deployer", "a deployer's choice: a policy (a new dependency with a "
                "license outside the list blocks the turn), not a quality to measure"),
    NotTrialled("agent.project_patch_baseline", "deployer", "a deployer's choice: stronger proof (reproduced and "
                "fixed) for twice the checks' time; the trade is the deployer's, not a gain without a loss"),
    NotTrialled("agent.agentless_require_named_test", "deployer", "a deployer's choice: what to do with a patch that "
                "leaves the named test failing (apply it labelled PARTIAL, or reject it and let the agent go on)"),
    NotTrialled("agent.yarn", "cannot_trigger", "impossible with this computer's models: YaRN extends only a GGUF "
                "of architecture qwen2 / qwen2moe / qwen3 / qwen3moe that is not a vision model and not already "
                "rope-scaled (engine/llm/context/yarn.py), served by llama-server, beyond its native context. Ollama "
                "here has qwen3.5:4b / 9b (architecture qwen35, a vision projector, about 262k native), qwen3-vl:8b "
                "(vision) and two embedding models; a qwen3 chat model needs a download (the owner's OK). The llama.cpp "
                "backend itself can be kept in a copy (the engine screens do)"),
)
# agent.fresh_restart and agent.forked_skills: synthetic triggers in the chat screens (screens_chat.py, a chat with a
# scratch folder: a small window; a project skill declared context: fork)
