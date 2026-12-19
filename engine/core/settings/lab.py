"""
Settings of the evaluation lab (LAB-1, engine/agents/lab/, docs/LAB.md): the `lab:` section, the unattended idle
runs and the measured strategy selector (LAB-2, engine/agents/strategy/selector/). Nothing here reaches an ordinary
turn.

Also the `reasoning:` section (TODO_LIST 1.0b, engine/agents/reasoning/), here because the lab judges it and so no
module is added at start-up: every switch is OFF until the reasoning benchmark's A/B (RSN-BENCH,
scripts/eval/reasoning_bench.py) shows a gain at equal tokens and time; off, every turn runs exactly as before (the
same prompts, byte for byte), and a simple turn never changes, whatever the switches say.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class LabSettings:
    # idle_runs: the conquered cases run unattended while the computer is idle (scripts/eval/lab_idle.py). OFF by
    # default and kept off until the owner confirms it: while false nothing starts, ever
    idle_runs: bool = False
    # idle_window: the night window ("HH:MM-HH:MM", past midnight allowed) an idle run may start in
    idle_window: str = "01:00-06:00"
    # idle_max_minutes: the most minutes of idle runs in one night (stopped at once past it)
    idle_max_minutes: float = 60
    # idle_max_load_per_cpu: the machine counts as idle below this load average per CPU
    idle_max_load_per_cpu: float = 0.5
    # strategy_selector (LAB-2, engine/agents/strategy/selector/): coding turns pick their strategies (difficulty route,
    # harness auto, best-of-N / tree search, delegation and arena calls, plan first or direct: LAB-2b) from the verified
    # solutions per hour measured for the model, the kind of task and this machine, with a bounded exploration. OFF by
    # default: turning it on changes behaviour and must be measured first; off, the turns run exactly as before (the
    # outcomes are measured either way)
    strategy_selector: bool = False
    # strategy_explore_share: the share of eligible coding turns (never one the user marked important) that try the
    # less measured arm of one strategy; clamped to 0..0.2
    strategy_explore_share: float = 0.05
    # strategy_force (LAB-2c): the lab's A/B pseudo-switches lab.strategy_force.<route | delegation | team | arena>, the
    # strategies with no setting of their own. "" = not forced (the default: never set it by hand); route normal | deep,
    # an extra agent "unused" (refused). Only scripts/eval/lab_ab.py's isolated engine sets one, so the selector can
    # keep an arm only with a paired A/B behind it (engine/agents/strategy/selector/plan.py, docs/LAB.md)
    strategy_force: dict[str, str] = field(default_factory=lambda: {"route": "", "delegation": "", "team": "",
                                                                     "arena": ""})
    # learned_localization (LAB-4, engine/coding/analysis/localization/learned.py): a coding turn's localization ranks
    # its candidates with the weights learned from this user's verified fixes of the same project, plus how often each
    # file was the right one, only when the project's own held-out fixes rank better with them. OFF by default: it
    # changes what the model sees; off, the ranking is exactly as before (the fixes are recorded and measured either way)
    learned_localization: bool = False


@dataclass
class ReasoningSettings:
    # problem_structure (RSN-1, engine/agents/reasoning/representation.py): on a turn the difficulty gate marks hard,
    # the existing intent side question also asks for the problem's structure (entities, relations, objective,
    # variables, constraints, essential facts vs conventions), schema-checked, shown in the Intent note. No extra model
    # call; OFF by default
    problem_structure: bool = False
    # method_hints (RSN-2, engine/agents/reasoning/methods/): the structure is matched against the method library (every
    # applicability condition checked, misleading analogies refused) and the one admissible method is offered as a
    # short, optional hint in the single hint slot, with its solver. Needs problem_structure; OFF by default
    method_hints: bool = False
    # subtask_memory (RSN-8, engine/agents/reasoning/experience/): the active subtask experiences (category, intent,
    # principle, prerequisite, counterexample; distilled only from CarlEgid's own verified lab runs and promoted by the
    # LAB-2c validation) are retrieved by the structure and the subtask's intent, deterministically; one takes the
    # single hint slot only when no method card did. Needs problem_structure; no model call; OFF by default
    subtask_memory: bool = False
    # idle_distillation (RSN-9, engine/agents/reasoning/experience/distill.py, scripts/eval/reasoning_distill.py):
    # while the computer is idle and the GPU free (the lab's idle rules: the night window and budget, no chat, no
    # owner's pause; the main model already loaded or nothing loaded, never evicting a chat model) the main model reads
    # CarlEgid's own verified lab runs and writes CANDIDATE subtask experiences; only the LAB-2c validation on held-out
    # development tasks makes one active. It never edits a rule or a permission. OFF until the owner's word (GPU)
    idle_distillation: bool = False
    # exposure_counters (RSN-M1, engine/agents/reasoning/counters.py): every coding turn adds its counts (activation or
    # bypass and why, the structure extracted, the admissible methods, the hint placed and kept by the note's budget, the
    # decision changed, the failure kind) to <data>/reasoning/exposure_counters.json; never a word of the request; OFF by
    # default
    exposure_counters: bool = False
    # simulation (RSN-3, engine/agents/reasoning/simulation.py): on a hard turn whose structure fits an admissible method
    # card with a builder (queueing, divide and conquer, graph colouring), the card's solver runs in the task sandbox on
    # the problem's own numbers (mathlab_engine.py "simulate"), with the request's "what if" as the same model with one
    # parameter changed; the result takes the single hint slot (above the bare method). Needs problem_structure; no model
    # call; OFF by default
    simulation: bool = False
    # rule_induction (RSN-4, engine/agents/reasoning/rules.py): on a hard turn whose request carries input -> output
    # examples, the side question's RULE line (the model's candidates) plus a bounded DSL enumerator, all verified on the
    # examples; the simplest consistent rule is a hypothesis with its support in the single hint slot. OFF
    rule_induction: bool = False
    # backward_planning (RSN-5, engine/agents/reasoning/backward.py): the precondition graph from the goal back to what
    # exists, its waves, sub-problems independent only without shared produced data; the order in the single hint slot and
    # as a project plan checked by projects/plan.py. OFF
    backward_planning: bool = False
    # causal_hypotheses (RSN-6, engine/agents/reasoning/causal.py): the investigation notebook's hypotheses split into
    # cause / effect / mechanism, the observation that tells each apart, and the one question whose worse answer removes
    # the most open hypotheses as the next step. OFF
    causal_hypotheses: bool = False
    # edge_probes (RSN-7, engine/agents/reasoning/edge_probes.py): the structure's minimal, maximal, symmetric, degenerate
    # and unconstrained cases added to the coding turn's runtime probes (ProbeOptions.extra_cases), judged by the same
    # edge-case rules. OFF
    edge_probes: bool = False
    # assistant_model (RSN-10, engine/agents/reasoning/assistant.py): the client of a small CPU model's schema-checked
    # hint or abstain, asked only with the slot free, lowest in the slot's precedence; timeout then fallback; loopback
    # only. OFF
    assistant_model: bool = False
    # RSN-10: the small model's llama-server, loopback only ("" = not configured)
    assistant_url: str = ""
    # RSN-10: the question's time limit, then the fallback
    assistant_timeout_s: float = 3.0
    # RSN-10: CPU threads of the experiment's server, capped at half the cores
    assistant_threads: int = 2
    # RSN-10: the model name in the request ("" = the server's only model)
    assistant_name: str = ""
    # method_ranker (RSN-M4, engine/agents/reasoning/ranker/): the learned chooser, trained offline on RSN-DATA rows
    # (scripts/eval/reasoning_ranker.py), may exchange the slot's method or experience hint for another admissible one
    # or for silence; missing or mismatched weights, a missing input, an error or a timeout keep the deterministic
    # choice. No inference, no GPU. OFF until RSN-M2's pilot and the RSN-M5 comparison
    method_ranker: bool = False
