"""The agent loop's settings (the `agent:` and `loop:` sections)."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from engine.core.settings.agent_background import BackgroundWorkSettings
from engine.core.settings.agent_cloud import CloudStepSettings
from engine.core.settings.agent_coding import CodingReviewSettings
from engine.core.settings.agent_conversation import ConversationContinuitySettings
from engine.core.settings.agent_delegation import DelegationSettings
from engine.core.settings.agent_forge_bot import ForgeBotSettings
from engine.core.settings.agent_permissions import PermissionRuleSettings
from engine.core.settings.agent_program import ProgramRequestSettings
from engine.core.settings.agent_skill_evals import SkillEvalSettings
from engine.core.settings.agent_tool_dialects import ToolDialectSettings
from engine.core.settings.agent_tool_runs import DesktopAppSettings, ToolRunSettings


@dataclass
class AgentSettings(CodingReviewSettings, ConversationContinuitySettings, PermissionRuleSettings,
                    BackgroundWorkSettings, ToolRunSettings, ForgeBotSettings, ToolDialectSettings, DelegationSettings,
                    ProgramRequestSettings, CloudStepSettings, DesktopAppSettings, SkillEvalSettings):
    max_steps: int = 15
    # D85: the stable system prompt is a per-chat snapshot; memory index / language / complex-task / project-notes
    # changes go in the turn note (engine/agents/prompts/prompt_snapshot.py). False = rebuilt every turn (old behaviour)
    stable_prompt_per_chat: bool = True
    # Performance round (engine/tools/code/script_repair.py, task_state_compactor.py, review/reviewer.py, file_tools.py):
    # each False = exactly the old behaviour
    script_repair_by_edit: bool = True       # run_python(edits=...) fixes the last script, path=... runs a saved file
    # task-state compaction (task_state_compactor.compaction_mode): true = JSON-schema answer, tool-log summary as
    # fallback; "deterministic" (+model: decisions_why.py) = coding turns: tool-log summary, no model; false = plain
    compaction_structured: bool | str = "deterministic"
    truncation_nudge_length_only: bool = True    # "answer cut" reminder only on a real output-limit stop
    review_single_test_run: bool = True      # reviewer: the turn's test results in its brief, one run_tests at most
    read_file_multi_path: bool = True        # read_file(paths=[...]): more files in one read-only call
    # edit_file by start_line/end_line of lines the chat was shown, and a failed edit shows a numbered window
    # (engine/tools/files/edit.py); False = the nearest lines and the schema as before
    edit_line_ranges: bool = False
    python_executable: Path = Path("python3")
    pip_executable: Path = Path("pip")
    command_timeout_s: float = 600
    max_tool_output_chars: int = 12000
    # read_file: byte cap of one read (lowered automatically when the model context is small)
    read_max_bytes: int = 65536
    # Read/list tools repair a mistyped path (spaces around "/", a typo in the chat's folder id, "outputs/..." short
    # names) and the "not found" errors name the closest existing names (engine/tools/framework/path_repair.py)
    read_path_repair: bool = True
    # Edit-time syntax guard (engine/coding/workspace/edit_guard.py): edits that introduce a syntax error are refused unwritten
    edit_syntax_guard: bool = True
    # Coding turns of models with "thinking": think on/off decided per step (engine/agents/loop/adaptive_thinking.py)
    adaptive_thinking: bool = True
    # Sandbox of the code the agent runs (engine/sandbox/core/): task (default) | workspace (compatibility) | off
    sandbox: str = "task"
    # Tool-call telemetry per model and machine (engine/agents/tool_choice/tool_telemetry.py): measuring only, prompts unchanged
    tool_call_telemetry: bool = True
    # Tool-call reliability per model and machine (engine/llm/catalogue/tool_reliability.py): of the last
    # tool_reliability_window steps that offered tools, the share that called one; shown (model card, the turn's
    # classification line) and used only after tool_reliability_min_calls steps. Measuring only (the telemetry switch
    # above covers it); filled once from the existing turn traces
    tool_reliability_window: int = 200
    tool_reliability_min_calls: int = 10
    constrained_recovery_models: list[str] = field(default_factory=list)   # experiment: invalid calls re-asked with the schema
    sandbox_network_projects: list[str] = field(default_factory=list)  # projects whose tests/scripts get the network
    sandbox_cache_allowlist: list[str] = field(default_factory=list)   # writable tool caches of HOME ([] = defaults)
    sandbox_toolchains: list[str] = field(default_factory=list)        # extra read-only folders of HOME (toolchains)
    sandbox_hidden_paths: list[str] = field(default_factory=list)      # extra hidden mount points ([] = /media, /mnt)
    sandbox_seccomp: bool = True             # SEC-3: bubblewrap with the seccomp filter (engine/sandbox/core/seccomp.py)
    sandbox_gpu: str = "auto"           # auto = when requested or ML imports | always | never
    sandbox_memory_mb: int = 0          # resource limits of each run; 0 = automatic (from RAM / CPUs / timeout)
    sandbox_cpu_s: int = 0
    sandbox_open_files: int = 0
    sandbox_processes: int = 0
    sandbox_file_size_mb: int = 0       # largest file a run may write (RLIMIT_FSIZE); 0 = a quarter of the free disk space
    # Isolation of the task profile (engine/sandbox/core/container.py): bubblewrap (default) | container (always a
    # Podman / Docker container; refused while no engine or image is there) | auto (bubblewrap when it works, else a
    # container when an engine is installed). The image is downloaded only when the user asks (first use).
    sandbox_backend: str = "bubblewrap"
    sandbox_container_engine: str = "auto"      # auto (podman, then docker) | podman | docker
    sandbox_container_gpu: bool = False         # GPU devices in the container (needs the NVIDIA container toolkit)
    # Fallback where bubblewrap cannot isolate (macOS, Windows, restricted kernels): a container whose image is here
    sandbox_container: str = "auto"
    sandbox_required: bool = False              # SR26-21: nothing isolates here -> refused, not run with limits only
    sandbox_container_image: str = "docker.io/library/python:3.12-slim"
    # "Limited" network of the task sandbox (engine/sandbox/network/proxy.py): off (default: network off / on as before) |
    # offline (runs that would be offline get GET/HEAD to the allowlist through CarlEgid's filtering proxy) | all (also
    # the runs that would get the full network by default). Allowlist = presets + extra host names ("*.x.org" allowed).
    # Editable in Settings (owner, engine/sandbox/network/settings.py): saved in <data_dir>/sandbox_network.json, which wins
    sandbox_network_limited: str = "off"
    sandbox_limited_presets: list[str] = field(default_factory=lambda: ["registries", "docs"])
    sandbox_limited_hosts: list[str] = field(default_factory=list)
    # Impact-based authorization (engine/security/permissions/impact/): category -> auto | ask | deny ({} = all ask)
    impact_policies: dict[str, str] = field(default_factory=dict)
    impact_auto_allow_contained: bool = True    # commands that stay in the project/chat folders run without asking (task sandbox)
    impact_project_grant_days: float = 30       # "allow for this project" grants expire after this
    wait_for_max_s: float = 300                 # wait_for: longest wait
    # Undo for commands in projects WITHOUT git (engine/coding/workspace/command_snapshot.py): file snapshot only under these caps
    command_snapshot_max_mb: float = 50
    command_snapshot_max_files: int = 5000
    permissions: dict[str, str] = field(default_factory=dict)
    # name -> {model, effort (fast | normal | deep | heavy), think (bool), model_required (bool), model_fallback
    # (wait | refuse | notice), engine/agents/delegation/model_policy.py}; absent = as before (model = a preference)
    specialists: dict[str, dict[str, Any]] = field(default_factory=dict)
    # Coding mode: more steps and more precise sampling (code does not tolerate "imagination")
    coding_max_steps: int = 50
    # Qwen advises against temperatures that are too low (they favour looping repetitions): values close to the recommended ones
    coding_options: dict[str, Any] = field(default_factory=lambda: {"temperature": 0.5, "top_p": 0.8, "top_k": 20,
                                                                    "repeat_penalty": 1.05})
    no_progress_limit: int = 6          # consecutive steps without progress before stopping and asking
    planner_model: str = ""             # optional: model (with thinking) that writes the initial analysis in coding
    # Architect -> editor (engine/agents/strategy/architect_editor.py): off (default) | auto | on. The
    # architect (planner_model, or the turn's model) describes the change, the editor model writes the edits; auto =
    # only when both models can stay loaded together or the turn model's measured edit-reject share is high
    architect_editor: str = "off"
    editor_model: str = ""              # the editor ("" = the best installed coder model other than the architect)
    architect_editor_reject_rate: float = 0.35   # auto: measured edit-reject share of the turn model that switches on
    # Multi-file coding request: the harness walks the named files one at a time with step notes
    # (engine/agents/strategy/sequential_parts.py): off (default) | auto
    sequential_decomposition: str = "off"
    # Labelled trajectories for a future local critic (engine/agents/runs/trajectory_labels.py): the
    # outcome label of every coding turn (pass / fail / reverted / unverified) next to its run; nothing is trained
    trajectory_labels: bool = False
    # External expert calls (engine/agents/strategy/expert_call.py): off (default) | on. A few calls to
    # the user's OWN OpenAI-compatible endpoint when a coding turn keeps failing, is stuck, or attempts must be
    # picked; every payload is shown on a card and logged, secrets masked. Only the owner's turns, never network users
    expert_calls: str = "off"
    expert_endpoint: str = ""           # base URL, e.g. https://api.example.com/v1 (in config/settings.local.yaml)
    expert_model: str = ""
    expert_api_key: str = ""            # in settings.local.yaml only; the environment variable below wins
    expert_api_key_env_var: str = "CARLEGID_EXPERT_API_KEY"
    expert_max_calls: int = 3           # budget of calls per turn
    expert_triggers: list[str] = field(default_factory=list)   # [] = all: failure, stuck, selection
    expert_timeout_s: float = 120
    # Ask (default) = the permission dialog shows each expert call (endpoint, model, exact messages)
    # and nothing is sent without approval (denied = no call, the turn goes on); auto = sent without asking
    expert_calls_approval: str = "ask"
    # Remote models per role on the same endpoint (expert_call.py): {planner|architect, reviewer|final_reviewer,
    # escalation|hard_bug: model}; {} = only the escalation triggers with expert_model (today's behaviour)
    expert_roles: dict[str, str] = field(default_factory=dict)
    arena_max_steps: int = 25           # Arena / isolated delegation: steps of each attempt
    arena_attempt_timeout_s: float = 900   # Arena / isolated delegation: time budget of each attempt
    arena_cross_tests: bool = True      # Arena / best-of-N: tests written by one attempt also run on the others
    arena_critic_model: str = ""        # optional local critic model rating the attempts (only when installed)
    best_of_n: str = "off"              # automatic best-of-N for coding turns: auto | on | off (off until F113b)
    best_of_n_max_s: float = 1800       # time budget of the extra attempts
    tree_search: str = "off"            # coding: tree search over partial trajectories: off | on (agents/tree_search.py)
    tree_search_max_nodes: int = 0      # expansions per search (0 = adaptive)
    tree_search_steps: int = 8          # agent steps of one expansion
    tree_search_max_s: float = 2400     # time budget of a search
    tree_search_llm_value: bool = True  # the model rates every node next to the cheap verifier signals
    agentless_mode: str = "auto"        # bug-fix "safe mode" for small models: auto | on | off (coding/agentless.py)
    agentless_samples: int = 4          # patches sampled by the safe mode
    agentless_max_s: float = 600        # time budget of the safe mode
    # Safe-mode requests as continuations of the chat's cached prompt (one Ollama slot, full attention): auto | off
    agentless_extend_chat: str = "off"
    adaptive_strategies: str = "auto"   # extra coding strategies vs measured speed and time left: auto | off
    adaptive_strategies_budget_s: float = 3600   # turn time budget when none is known (agents/strategy_budget.py)
    reset_restore_best: bool = True     # strategy reset restores the best state observed in the turn
    # Coding: requests shorter than this (in words, single line, no code) skip the initial written analysis; 0 = always analyse
    initial_analysis_min_words: int = 20
    # "Heavy" effort: N alternative final answers (one after another on the resident model) + a judge pass
    heavy_candidates: int = 3
    heavy_max_seconds: float = 600      # beyond this estimate (from the measured tokens/s) heavy mode downgrades or skips
    # Coding with small models: a few short examples of correct tool use in the system prompt (models up to this many
    # billion parameters, from Ollama /api/show parameter_size); 0 = never
    few_shot_max_params_b: float = 9.0
    # Coding with SMALL models (model_profile POLICY "workflow_example"): one compact example of a similar workflow that
    # passed verification, in the turn note (engine/agents/tool_choice/workflow_examples.py). Experimental: off until measured
    workflow_examples: bool = False
    # Model-gap assists of coding turns (engine/coding/assist): deterministic help sized to the model
    assist: bool = True
    assist_off: list[str] = field(default_factory=list)
    # 14: below the 30B MoE coders (dense-equivalent ~15.7B), which the "small" assists only slowed down (bench 2026-10)
    assist_small_max_b: float = 14.0
    assist_large_min_b: float = 60.0
    api_card_chars: int = 900
    # Edit tools of coding mode per model (engine/coding/assist/edit_format.py): auto (size class + measured
    # failure rates) | block (replace_symbol / write_file first) | diff (edit_file / multi_edit / apply_patch)
    edit_format: str = "auto"
    edit_format_min_samples: int = 8    # edit outcomes of a model before its measured failure rate overrides the default
    apply_model: str = "auto"           # fast apply model (coding/fast_apply.py): auto | <model name> | off
    apply_model_max_lines: int = 800    # longer files are not merged
    apply_model_timeout_s: float = 90
    # Goal + plan recitation in long turns (engine/agents/loop/recitation.py): every K steps (0 = off); K is halved
    # for small models (model_profile.py size class, never below 3): 8 means every 8 steps for medium / large models
    # and every 4 for small ones. Bench knob (bench/harness_knobs.yaml): 0, 4, 8, 12; default kept until the A/B
    recitation_every_steps: int = 8
    # Intent Contract (engine/agents/intent): goal, constraints, answer format, read-only, commands, examples... of
    # the request in one step note; the user's links read before any web search, links that must work opened before
    # being given (engine/agents/intent/links.py); False = the requirements checklist exactly as before
    intent_contract: bool = True
    # Intent Contract: ONE targeted question before acting when a material detail is missing (auto) or never ask
    # (never: the agent declares its assumptions instead). Never asked in automations, benchmarks or sub-agents
    ask_clarification: str = "auto"
    # Two readings (engine/agents/intent/readings.py; off until its A/B): a phrase with two readings that would change
    # the result is acted on in the likelier one and the answer ends with one line saying so; a costly wrong pick asks
    readings: bool = False
    # A message that may be a mistake gets ONE question, or its "ignore it" answer resumes the work (intent/stray_turn.py)
    stray_message_check: bool = True
    # Tools that act outside this computer or cannot be taken back (send_email, git_push, forge_pr, calendar writes,
    # schedule_task... engine/security/permissions/permission_manager.py EXTERNAL_TOOLS): full access / "approve all" never
    # approves them, they still ask (their own "auto" policy and "always allow in this chat" keep working)
    confirm_external_actions: bool = True
    # Package installs (apt, brew, snap, pip, conda, npm, cargo... through run_shell / shell_session / run_python, and
    # install_package) always show the permission dialog naming the packages and the manager: full access, "always
    # allow", grants and an "auto" policy never approve them; unattended runs refuse them. False = the previous behaviour
    confirm_installs: bool = True
    # Alternative CODING_MODE guidance chosen from config/coding_prompt_fragments.yaml ("" = none; appended to the
    # stable coding prompt; tried on the bench by scripts/evolve/evolve_harness.py)
    coding_prompt_fragment: str = ""
    version_header: bool = True
    # Context budget of a turn (engine/agents/loop/context_budget.py): memories, skills, document excerpts and repo map share
    # at most this fraction of the context window (never less than 1500 tokens); 0 = off (everything the searches return)
    context_budget_share: float = 0.25
    probe_budget_s: float = 40
    probe_max_functions: int = 8
    escalation: str = "auto"            # auto | off
    escalation_models: list[str] = field(default_factory=list)
    escalation_allow_offload: bool = True
    trace: Any = "errors"               # data/traces/<chat>/<turn>.jsonl: off | errors (turns with a problem) | always
    trace_sample_every: int = 0         # "errors" mode: also 1 problem-free turn in N, in full (0 = none; I219-17)
    trace_keep_days: float = 30         # older trace files are deleted
    trace_max_total_mb: float = 500     # all the trace files together: beyond this the oldest are deleted (0 = no cap)
    # Mid-turn compaction: before trimming old messages inside a turn the model writes a durable task-state summary
    task_state_compaction: bool = True
    # No first token after this many seconds: GPU/memory diagnosis shown to the user (0 = off); waiting continues
    first_token_warning_s: float = 60
    # Independent reviewer of coding turns (engine/agents/review/): skipped, with the reason, when its estimated time
    # (from the measured tokens/s) exceeds this. The level itself is agent.verification (engine/coding/verification)
    review_max_seconds: float = 300
    # YaRN context extension beyond the native context of a model (Qwen family, factor up to 4) through llama-server:
    # auto = only when the context needed exceeds the native one and the memory allows more; off = never
    yarn: str = "off"
    # Test intelligence of coding turns (engine/coding/verification): off | light | standard | thorough
    verification: str = "standard"
    verification_max_s: float = 0       # seconds of automatic test runs per turn at most (0 = by level: 120/300/900)
    verification_command: str = ""      # generic test command for projects whose framework is not recognised
    # light level (and lean turns): a baseline too (cached, else the tests of the files about to change) so failures
    # are told apart as regressions or pre-existing; False = light runs no baseline (as before)
    verification_light_baseline: bool = False
    # Deterministic security gate of coding turns (engine/coding/verification/security_gate.py): secrets are always
    # scanned (and masked in tool outputs); licenses of new dependencies against this allow list (empty = the default:
    # permissive + weak copyleft); flagged licenses block the turn only when security_license_blocking is true
    security_license_allow: list[str] = field(default_factory=list)
    security_license_blocking: bool = False
    # Mutation testing of the changed lines (engine/coding/verification/mutation/; level thorough / mutation_test)
    mutation_max_mutants: int = 20
    mutation_max_s: float = 240
    # Ripple checklist of coding turns (engine/coding/analysis/ripple/): dependent tests, docs, i18n catalogs, sample config,
    # changelog, stubs/schemas and dependency manifests that may need updating after the edits
    ripple_check: bool = True
    ripple_disabled_projects: list[str] = field(default_factory=list)   # folders, project names or ids where it is off
    ripple_judge: bool = True           # ambiguous doc mentions: one batched side question to the resident model
    # Language servers (engine/coding/lsp): never installed, found on PATH / usual folders; custom ones here
    lsp_enabled: bool = True
    lsp_servers: dict[str, Any] = field(default_factory=dict)   # {name: {command: [...], extensions: [...], language}}
    lsp_request_timeout_s: float = 15
    lsp_start_timeout_s: float = 20
    lsp_idle_shutdown_s: float = 600
    lsp_max_servers: int = 0            # 0 = by memory (one per 4 GB of RAM, between 2 and 8)
    # Language servers / formatters found INSIDE the open project (node_modules/.bin, .venv/bin...) run outside the
    # sandbox (engine/coding/workspace/project_trust.py): "ask_downloaded" asks once per project when the folder looks cloned or
    # downloaded (the answer is remembered), the user's own projects are trusted; "trust" = always use them
    project_local_tools: str = "ask_downloaded"
    # Repository graph index (engine/coding/repo_index): repo map, impact tests, ripple, explorer, find_related, notes
    repo_index: bool = True
    repo_index_max_files: int = 50000
    repo_index_git_commits: int = 300
    repo_index_scan_workers: int = -1   # a first scan's worker processes (scan_pool.py): -1 auto, 0 serial, n at most
    repo_index_duplicate_notes: bool = True
    # Semantic code search (engine/coding/repo_index/semantic.py): embeddings (memory.embedding_model) of code chunks,
    # built in the background only when the embedding model fits next to the main one; auto | off
    semantic_code_search: str = "auto"
    # Per-model-family prompt / tool-call profiles (engine/llm/catalogue/model_families.py): auto (detected from /api/show) | off
    model_profiles: str = "auto"
    # Vendor-recommended sampling per model family for coding turns (model_families.SAMPLING) and thinking per role
    # (editor steps of the family profile): on | off. Off (default) = agent.coding_options for every model (the
    # bench A/B pending). Overrides: {family or exact model name: {temperature: ..., top_p: ...}}
    family_sampling: str = "off"
    family_sampling_overrides: dict[str, dict[str, Any]] = field(default_factory=dict)
    # Model-card sampling per model family for CHAT turns (engine/llm/catalogue/family_chat_sampling.py): on | off. On =
    # only the keys neither the profile / persona nor the model's own Modelfile set. Off (default) until the A/B
    family_sampling_chat: str = "off"
    # Fresh restart (engine/agents/loop/fresh_restart.py): when the context of a turn saturates AGAIN after a mid-turn
    # compaction, the window restarts from a task summary instead of stacking compactions (off by default)
    fresh_restart: bool = False
    # Adaptive fix rounds (engine/agents/review/levels.py): beyond the rounds of the level, more rounds while the
    # failure count keeps decreasing and the turn's time budget allows, up to fix_rounds_ceiling (off by default)
    fix_rounds_adaptive: bool = False
    fix_rounds_ceiling: int = 6
    # Harness profile of coding turns (engine/agents/strategy/harness_profile.py): full = every layer as configured; lean = few
    # model calls, a short prompt, context prepared by code. Per request too ("harness"). A/B pending: full by default.
    # auto (engine/agents/strategy/harness_choice.py): the profile with the better measured pass rate, then time to a verified
    # change (lean only when it wins by more than the measured noise margin), for the turn's model and kind of coding
    # task on this machine; full until both have enough turns
    harness: str = "full"
    # Small-context models (engine/agents/tool_choice/tool_fit.py): when the stable prompt + tool definitions + turn note + the smallest
    # answer exceed the model's largest context, the least relevant optional tools are left out (never the minimal set
    # nor the tools the request names) instead of refusing the turn; a request that fits is unchanged
    fit_tools_to_context: bool = True
    # Prompt cache: the turn's tools keep the order of the chat's last request (new ones after) and the list after
    # find_tools is the one the next turn keeps (engine/agents/tool_choice/tool_stability.py); off = unchanged
    stable_tool_set: bool = True
    # A chat's tool list (the selector's sticky list, the tools enabled with find_tools, the order of its last request)
    # survives an engine restart (engine/agents/tool_choice/tool_list_state.py, data/prompt_state): the first turn after
    # a restart offers what it would have offered without it, and Ollama's cached prompt still matches. false = memory only
    tool_list_survives_restart: bool = True
    # Coding strategy switches per model / family (engine/agents/strategy/strategy_overrides.py): {exact model name, name
    # without tag or family: {switch: value, tasks: {bug | change: {switch: value}}}} for family_sampling,
    # fresh_restart, fix_rounds_adaptive, architect_editor, failing_test_prefetch, probe_nudge, probe_cap, code_mode,
    # helper_tools and harness. Empty (default) = the global switches for every model, exactly as before
    strategy_overrides: dict[str, dict[str, Any]] = field(default_factory=dict)
    # Failing-test pre-fetch (engine/coding/analysis/failing_test_prefetch.py): a request naming failing pytest tests runs them
    # once before the first step; the failure and the code on its path become a note. on (default: in the bench traces
    # the failing-test tasks re-ran the test 5-8 times and spent 130-170 s before the first step) | auto (lean turns) | off
    failing_test_prefetch: str = "on"
    failing_test_prefetch_max_s: float = 60
    # Debug-script nudge (engine/coding/strategies/probe_scripts.py): after consecutive print-only scripts with no edit or
    # test run in between, one note points to the tests and the code instead. on (default) | auto (lean turns) | off
    probe_nudge: str = "on"
    # Fault localization of bug / feature coding turns (engine/coding/analysis/localization/) and reproduction tests first
    # on bug turns (engine/coding/analysis/reproduction.py)
    localization: bool = True
    localization_max_s: float = 45      # time budget of the whole phase (deterministic ranking + model picks)
    localization_model_picks: bool = True   # side questions to the resident model (symbols, then line ranges)
    # Spectrum-based localization (engine/coding/analysis/spectrum.py): failing pytest tests known -> one sandboxed run of
    # their files with per-test line coverage (coverage.py when installed, else sys.settrace), Ochiai scores
    localization_spectrum: bool = True
    localization_spectrum_max_s: float = 40
    reproduction_tests: bool = True
    # Specification inference before a bug fix (engine/coding/analysis/spec_inference.py, SpecRover): the intended behaviour of
    # the localized functions as a step note and the independent reviewer's yardstick (one bounded side question)
    spec_inference: bool = True
    spec_inference_max_s: float = 30
    # Engineering knowledge (coding/turn/project_knowledge.py): .carlegid/knowledge.md or CarlEgid.md ("carlegid_md")
    knowledge_location: str = "file"
    knowledge_max_chars: int = 1800     # compact section in the stable prompt of coding turns
    knowledge_model_summary: bool = True   # one batched call to the resident model adds to the deterministic facts
    auto_carlegid_md: bool = True          # a coding turn's project without CarlEgid.md gets it proposed (auto_init.py)
    # CarlEgid.md / AGENTS.md / CLAUDE.md / .cursorrules of SUBFOLDERS: turn note when the touched folder changes
    folder_instructions: bool = True
    # Lint of the project's instruction files (engine/coding/knowledge/instruction_lint.py): missing paths, scripts,
    # make targets, files cut by their cap; one line in the project notes only when something is found
    instruction_lint: bool = True
    folder_instructions_max_chars: int = 3000
    # "@path" lines of CarlEgid.md / AGENTS.md / CLAUDE.md import the files they name (engine/coding/knowledge/
    # imports.py): inside the project only, no hidden files or secrets, depth-limited; no "@path" = prompt unchanged
    instruction_imports: bool = True
    # Knowledge-cutoff rule: edits adding calls to external packages newer than the model's training data (or unknown
    # to the project) get a note to check the API first. Model name prefix -> "YYYY-MM" (default: "default")
    api_cutoff_check: bool = True
    model_knowledge_cutoffs: dict[str, str] = field(default_factory=lambda: {"default": "2024-06"})
    # Team mode (team_task): explorer -> implementer(s) in worktrees -> tester -> reviewer, one after another
    team_max_parts: int = 3
    team_review_steps: int = 8
    # Runtime trace for debugging (trace_execution, engine/coding/runtime_trace): output cap in characters (lowered
    # further on small context windows), block entries recorded at most, time budget of the traced run
    trace_max_chars: int = 6000
    trace_max_events: int = 400
    trace_max_seconds: float = 60
    # Agent-written helper tools of a coding turn (run_helper, engine/tools/code/helpers.py): the model writes small
    # scripts (log parser, targeted runner), sandboxed, project READ-ONLY, no network; dropped next turn or a skill. Off
    helper_tools: bool = False
    helper_max_per_turn: int = 8
    # Code mode experiment (engine/tools/code/code_mode.py): read / search / test calls in one script; off until A/B
    code_mode: bool = False
    code_mode_max_calls: int = 12
    code_mode_programs: bool = False     # scripts as programs (code_program.py): declared tools, parallel(), wall clock
    code_mode_max_seconds: float = 900   # a program's wall clock, approval dialogs not counted (one run_tests: 900 s)
    # Custom agents (engine/agents/custom): agent files of .agents/agents, .claude/agents, .goose/agents (project and
    # home) and the custom assistants, used when the user invokes one ("@name", the composer, a recipe). Their tools can
    # only restrict, their verification can only raise. custom_agents_delegate also offers them to delegate_task:
    # false = never, true = listed in every turn (one prompt line per custom agent that exists; none = byte-identical,
    # the delegate_task schema never changes), "on_demand" = only in the turns whose request matches the agent (its
    # triggers / files keys, or similarity to its description: engine/domains/framework/on_demand.py). True by default
    # since 2026-11-06 (measured: no growth for anyone without custom agents)
    custom_agents: bool = True
    custom_agents_delegate: bool | str = True
    # Domain agents (engine/domains/framework): CarlEgid's built-in expert agents, offered to delegate_task only in the
    # turns that need them (unrelated turns byte-identical); domain_agents_disabled lists names turned off. Online
    # services that need consent are used only after the user's OK (once / this chat / a time window of
    # online_consent_window_hours / always), revocable in Settings > Folder permissions
    domain_agents: bool = True            # on demand; on again since 2026-12-10 (owner), off 2026-11-28..12-09
    domain_agents_disabled: list[str] = field(default_factory=list)
    # Domain agents CarlEgid may use in its own unattended work (scheduled tasks, goals, loops) even when the text
    # does not match them; turns with a user never change
    domain_agents_autonomous: list[str] = field(default_factory=lambda: ["teacher"])
    online_consent_window_hours: float = 1.0
    # Model of a delegated run by its MEASURED tool-call reliability (engine/llm/catalogue/tool_reliability.py
    # preferred_run_model, used in engine/agents/delegation/budget.py). run_model_by_reliability: an agent without a
    # fixed model runs on the candidate (chat's model, loaded models, today's choice) with the best reliability, at
    # least run_model_min_reliability, loaded models first and never one that would evict the chat's model unless
    # run_model_may_evict. OFF until the owner's A/B: today's choice unchanged. delegation_step_thinking: the first
    # step of a turn that asks for an agent (explicit request, Agent Gate tier A) thinks on models with thinking;
    # a request option only, the messages are identical (engine/agents/loop/delegation_thinking.py); off until its A/B
    run_model_by_reliability: bool = False
    run_model_min_reliability: float = 0.6
    run_model_may_evict: bool = False
    delegation_step_thinking: bool = False
    # ask_user previews (engine/tools/orchestration/turn_control.py): ask_user gets an optional `previews` list (one short code or
    # layout snippet per option, shown under its button). Off: the ask_user schema is byte-identical (more tokens)
    ask_user_previews: bool = False
    # Deep research (UNS-14: agents/specialists/research_turn.py, tools/web/site_rules.py). review_plan: a deep_research
    # the MODEL chooses stops at its plan card (edit, reorder, remove, add searches; sites) until the user runs it;
    # False = it runs at once, as before ("/research <question>" always shows the plan first). The sites of every
    # research (example.com, *.example.com, example.com/blog, .gov): a user's saved lists or a run's own replace the
    # allowed ones; the blocked ones always add up
    research_review_plan: bool = False
    research_allowed_sites: list[str] = field(default_factory=list)
    research_blocked_sites: list[str] = field(default_factory=list)
    lean_core_tools: bool = True     # P2-9: schedule_task / remember / create_document by keywords only (tool_selector.LEAN_OUT)
    # The tool schemas are the contract (docs/TOOL_MODEL.md, engine/agents/loop/argument_check.py).
    # tool_argument_validation: "strict" refuses a call whose arguments still violate the tool's input schema after the
    # documented normalisations (missing required, wrong type, enum, additionalProperties false, the arguments of the
    # operation chosen) with an invalid_input error naming the field and the expected shape, so the model retries;
    # "report" = the behaviour before (problems reported, the tool runs and decides).
    # tool_output_validation: a tool's structured result vs its output schema: "warn" drops an invalid payload with a
    # log warning, "strict" makes it an execution error (tests), "off" no check (only tools that declare a payload).
    tool_argument_validation: str = "strict"
    tool_output_validation: str = "warn"
    tool_call_ceiling_s: float = 600              # one tool call at most this long (agents/loop/call_ceiling.py; 0 = off)
    # Tool calls from outside a model's turn (the scheduler's goal checks, the API's image edit, the
    # arena's test runs: engine/agents/loop/invoke.py): the same strict argument check, network-user restrictions,
    # path rules (deny; ask refuses an unattended run) and an audit row labelled with the origin; off = they run
    # directly, as before (no checks, no audit row)
    checked_outside_calls: bool = True
    # Per-provider JSON Schema subset (engine/llm/backends/schema_subset.py): the keywords a model server drops from
    # a tool schema (Ollama keeps only type / description / enum / items / properties / required / anyOf per
    # property) are written into the property's description instead of being lost. A schema without such keywords
    # is sent byte-identical; off = every schema sent as declared
    tool_schema_subset: bool = True
    # The turn's test state (last_test_ok / tests_after_last_edit, engine/agents/loop/progress.py), read by the turn-end
    # verification, counts only run_tests calls that RAN: one refused (denied, a policy / plan-mode refusal), a
    # protocol error or an invalid_input error leaves it untouched (owner's decision 2026-10-14); off = every failed
    # run_tests call counts as a failed run, as before
    test_state_executed_runs_only: bool = True
    # Tool listings cut on a sentence boundary with a pointer to find_tools (the text listing of a model without
    # native tool calls, the find_tools results) instead of mid-word; off = the old 140 / 160 character cut
    tool_listing_sentences: bool = True
    # find_tools "<tool> <operation>" (or "<tool>") returns that tool's operation catalogue / one operation's full
    # argument schema (engine/tools/framework/operations.py) besides enabling it; off = a plain search, as before
    tool_operation_help: bool = True
    # Recipes (engine/agents/recipes/runner.py): run the sub_recipes before the prompt's turn, each step cached so an
    # interrupted run resumes; off = sub_recipes reported as not run (as before). No sub_recipes: nothing changes
    recipe_sub_recipes: bool = True
    # Portable Agent Skills (memory/agent_skills.py): SKILL.md folders of .agents|.claude|.github/skills (project, home)
    # join the learned skills' search (body only for the best match); untrusted, never for network users, no folder = same
    portable_skills: bool = True
    skill_catalog_sources: list[str] = field(default_factory=lambda: ["anthropics/skills"])  # Skills page catalog, on Load
    # Project review checks (.agents/checks/*.md, goose-review compatible): extra criteria of the independent
    # reviewer; without the folder the reviewer's prompt is unchanged
    review_checks: bool = True
    # "## Review guidelines" of the nearest CarlEgid.md / AGENTS.md of each changed file: extra criteria of the reviewer
    # (coding turns and reviews on demand); none in the project = the reviewer's prompt is unchanged; left out in a
    # cloned / downloaded project the user has not allowed (engine/coding/workspace/project_trust.py)
    review_guidelines: bool = True
    # Reviews on demand with several reviewers (engine/coding/strategies/review_panel.py: /review-branch, /security-review, the
    # IDE commands): the reviewers of a panel (correctness, security, simplification) and how many run at once
    # (auto = as many as the model server serves together when no other turn runs; a number caps it; 1 = in turn).
    # Used only when a client asks for such a review: normal turns are unchanged
    review_on_demand_reviewers: list[str] = field(default_factory=lambda: ["correctness", "security", "simplification"])
    review_on_demand_parallel: str = "auto"
    # Scientific domains (engine/domains/framework/playbooks.py): a short method guide in the turn note of bioinformatics,
    # data science, astrophysics, FTIR and H&E histology turns only (unrelated turns unchanged), plus the reproducible
    # notebook when the user asks for one. domain_checks: deterministic checks on the turn's scripts and outputs
    # (engine/domains/framework/checks.py) adding a step note; off until measured
    domain_playbooks: bool = True
    domain_checks: bool = False
    # Global hooks (engine/coding/workspace/project_hooks.py), merged with the hooks of the open project: {event: [command |
    # {command, pattern, timeout}]} for after_edit, before_finish, before_tool, after_tool (pattern = tool-name glob),
    # prompt_submit, turn_stop, chat_start (the other events: project_hooks.py). Owner's chats with computer access only;
    # asked like run_shell. {} = none
    hooks: dict[str, Any] = field(default_factory=dict)
    # Agentic notices (with each one off the prompts are byte-identical; background_exit_notes and save_long_outputs
    # are on by default, wrap_up_note stays off).
    # wrap_up_note: near the end of a turn (last steps of the step limit, or the last part of the turn's time budget
    # when the caller gives one) one step note tells the model to wrap up (engine/agents/loop/turn_notices.py);
    # off until measured on the coding bench
    wrap_up_note: bool = False
    # background_exit_notes: a background process of the chat terminal (shell_session start) that exited adds one
    # step note at the next step boundary (exit code, log tail), no extra model call. On by default
    background_exit_notes: bool = True
    # save_long_outputs: a tool output shortened to max_tool_output_chars is saved in full in the chat's
    # scratch/outputs folder (never the project) and the shortened output names the file. On by default
    save_long_outputs: bool = True
    # forked_skills: a SKILL.md whose frontmatter says `context: fork` (or names an `agent:`) runs as a sub-agent with a
    # fresh context through run_skill, returning only its result (never inlined); skills without the key are unchanged
    forked_skills: bool = False
    # conversation_detection: in a chat bound to a code folder, a message that is not about the code (hardware,
    # shopping, weather, small talk...) is answered as a conversation: no coding prompt sections, no code tools, a short
    # turn note; anything that may refer to the code stays a coding turn (engine/coding/turn/conversation_detection.py).
    # Off = every message of such a chat is a coding request, as before (prompts byte-identical)
    conversation_detection: bool = True
    # default_output_style_conversation: output style (engine/assistant/style/output_styles.py) of the CONVERSATION turns
    # when the request chose none: "conversational" = prose like a person talking, tables and lists only when they
    # really help. Never coding turns; an explicit style, a persona or a profile with its own directives win. The
    # same style for every conversation turn of a chat (stable prompt). "" or "default" = as before (byte-identical)
    default_output_style_conversation: str = "conversational"
    # assistant_gender: neutral | feminine | masculine | machine, the grammatical gender CarlEgid uses about itself (the
    # name stays CarlEgid): not neutral = one line after the identity of every orchestrator turn, coding included
    # (grammar only). neutral = the prompts as before, byte-identical (engine/assistant/style/assistant_identity.py)
    assistant_gender: str = "neutral"
    # personal_identity: retired 2026-12-07, read by nothing (off since the first commit; its section framed a person,
    # and CarlEgid has no persons). Kept one release so an old local overlay still loads
    personal_identity: str = "off"
    # present_world_rule: one answer rule in conversation turns (never coding: their prompt is unchanged): no fact of
    # NOW about the outside world (today's weather, news, prices, opening hours, where the computer or person is) unless
    # this turn's context or a tool result of this turn says it; read the weather with the weather tool or ask; what the
    # context marks UNCERTAIN is not presented as certain; habitual statements and opinions stay free (not a word
    # filter). False = the prompts as before, byte-identical (engine/agents/prompts/prompts.py PRESENT_WORLD_RULE)
    present_world_rule: bool = False
    # own_actions_rule: its sister in the owner's personal turns (prompts.py OWN_ACTIONS_RULE): never claim to have done,
    # made or changed something that is not in its records in this turn's note or a tool result. False = as before
    own_actions_rule: bool = False
    # files_answer: a turn stopped after making a file, or ending with an empty answer, gets a short system-written one
    # (the files made, else the tools plan mode refused / the tools used; loop/file_answer.py; no model call)
    files_answer: bool = True
    # turn_kind_votes: optional thumbs up / down next to the kind of a turn in the turn view; a vote is a labelled
    # example of the user (engine/coding/turn/turn_kind_votes.py) used by conversation_detection only on unsure messages, never
    # seen by the model; votes can be undone. Off = no thumbs and the stored examples are not used
    turn_kind_votes: bool = True
    # repetition_guard: the model's narration repeats across the steps of a turn (near-identical text, the same call
    # with the same result): one short step note, then the turn ends with the best answer so far
    # (engine/agents/loop/narration_repeats.py). Acts only on a repetition: otherwise prompts are byte-identical
    repetition_guard: bool = True
    # capability_check: the final answer says "I cannot <do X>" while a tool that does X is offered or can be enabled
    # with find_tools in this turn: one step note names the tool and asks to use it instead of refusing
    # (engine/agents/loop/capability_check.py). Acts only on such a denial: otherwise prompts are byte-identical
    capability_check: bool = True
    # deliver_announced: a final answer announces a work ("ecco il poema", "here is the image") that neither it nor a
    # tool of the turn shows: one step note asks to show it (engine/agents/loop/delivery_check.py). Off = as before
    deliver_announced: bool = False
    # agent_claim_check: the final answer says an agent is at work ("uso l'agente di matematica", "the mathematics agent
    # computed") but no agent was called in the turn: the answer is withdrawn and one step note asks to delegate now
    # or to answer without the claim; a second claim is delivered with a visible flag
    # (engine/agents/loop/capability_check.py review_claim). Acts only on such a claim: otherwise byte-identical
    agent_claim_check: bool = True
    # harness_delegation: CarlEgid itself calls delegate_task (through the normal tool path) when the model only talks
    # about delegating: the agent claim check fired a second time in the turn, or the user's own message asks for an
    # agent and the model's first step called none. auto = on; off = never (prompts and answers byte-identical)
    # (engine/agents/loop/harness_delegation.py). At most one per turn; never in plan mode or autonomous turns
    harness_delegation: str = "auto"
    # agent_request_directive: the user explicitly asks for an agent ("usa l'agente di matematica", "ask the physics
    # agent", "@physics"): the turn note's agents section says "call delegate_task with agent=<name> ... now; do not
    # answer yourself first"; the section and the claim check's note also show a literal call
    # (delegate_task({"agent": "<name>", "task": "..."})). Turn notes / step notes only (the cached prefix is
    # untouched); false = the notes as before (engine/domains/framework/on_demand.py turn_note)
    agent_request_directive: bool = True
    # Agent Gate (engine/domains/framework/agent_gate.py): ONE deterministic decision per turn about the agents (candidates
    # with their sources, tier A certain / B probable / C nothing, the chosen agent), recorded in the turn's
    # classification line. gate_auto_delegate: a tier-A agent (an explicit request, a file of one agent, an owned
    # result on a strong trigger) is delegated by CarlEgid as the FIRST move of the turn and the model answers from
    # the report; false (until the live A/B) = the offers alone, every prompt byte-identical. gate_tie_break: on = a
    # tier-B turn with 2-3 candidates asks the chat's model ONE short continuation to name the agent, only when its
    # measured speeds make it cheap; off (default) = never. gate_learning: per-user marks (a miss: the user asks for
    # an agent right after a turn that did not delegate; a false positive: a thumbs-down on a turn CarlEgid
    # delegated by itself) add a candidate / demote a certain match; deleted with the account. gate_helper_budget:
    # helper calls a delegated run may make (0 = no cap). gate_auto_certainty: the certainty (0-1) a tier-A match needs
    # to be delegated automatically (engine/domains/framework/gate_certainty.py: 1.0 an agent named by the user, 0.9
    # an explicit request one agent fits or a file of one agent, 0.6 + 0.1 per distinct trigger of an owned result);
    # never for a network user, never in a coding turn for a non-coding agent
    gate_auto_delegate: bool = False
    gate_auto_certainty: float = 0.9
    gate_tie_break: str = "off"
    gate_learning: bool = True
    gate_helper_budget: int = 3
    # similarity_offers: how an agent is offered by embedding similarity alone (engine/domains/framework/on_demand.py
    # SimilarityRule). calibrated = the score must stand similarity_offer_z robust deviations (1.4826 x MAD) of the
    # request's other reference scores above their median (the embedding model's scale does not matter), requests
    # shorter than similarity_min_words words are never offered by similarity, at most similarity_max_offers agents
    # come from it, and only an offer similarity_directive_z deviations above the median may be named by a directive
    # line or started by the harness's top-offer fallback. Measured with bge-m3 on the routing corpus and ~110 everyday
    # messages: the legacy rule offered an agent to 74% of greetings / thanks / follow-ups (precision 21%), the
    # calibrated defaults to 1% (precision 95%). legacy = the fixed margin of 0.08 over the median, as before
    similarity_offers: str = "calibrated"
    similarity_offer_z: float = 6.5
    similarity_min_words: int = 6
    similarity_max_offers: int = 2
    similarity_directive_z: float = 9.0
    # answer checks' cue words in these languages too (fr es de pt ru zh ja, corrections/languages): [] = it, en only
    correction_languages: list[str] = field(default_factory=list)


@dataclass
class LoopSettings:
    """
    Loops (engine/assistant/scheduler/loops.py): a prompt repeated in a chat until a condition holds, started by the user with
    /loop. Nothing runs unless a loop is started; the interval is fixed or chosen by the assistant at every iteration."""
    min_interval_seconds: int = 60           # floor of the owner's loops (local checks); never below the scheduler tick
    network_min_interval_seconds: int = 300  # floor of a network user's loops (the scheduled tasks' minimum)
    default_interval_seconds: int = 600      # self-paced loop whose answer names no interval
    max_interval_seconds: int = 86400        # longest wait between two iterations
    max_iterations: int = 50                 # the loop stops after this many iterations
    max_hours: float = 24                    # ... or after this many hours from its start
    # Goals (/goal, engine/assistant/scheduler/goals.py): loops with a work budget and a verified stop condition
    goal_default_minutes: float = 60         # work-time budget of a goal started without one
    goal_max_minutes: float = 1440           # largest work-time budget of a goal (its turns and checks added up)
    goal_check_timeout_seconds: int = 900    # time limit of one verification (tests, command): over it = not verified
