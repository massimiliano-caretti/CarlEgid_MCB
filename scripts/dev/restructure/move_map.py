"""
The declarative move map of the engine restructure (I205): where every file under engine/ goes.

Pure data plus the small resolver that turns it into one `old path -> new path` table for the CURRENT tree
(`resolve(files)`): run on main months later, a file added since the rehearsal inside a package that moves whole is
mapped by its package rule, and a file nobody planned for is reported as UNMAPPED (the mover refuses to start).

Rules, most specific first:
  FILE_MOVES      one file -> one file (renames included); `None` = the file is removed (only empty package markers)
  DOMAINS         one folder per domain agent: engine/domains/<family>/<folder>/{__init__, agent, playbook, tools}
                  + the agent's logic package (its files keep their names)
  PACKAGE_MOVES   a whole directory -> a directory (relative layout kept)
  STAYS           directories whose files stay where they are (listed so "unmapped" means "nobody decided")

The 17 top-level packages of engine/ after the move are TOP_LEVEL. Tests are mapped by tests_map.py (mirror of the
new engine layout), not here.
"""

from __future__ import annotations

from dataclasses import dataclass

TOP_LEVEL = ("app", "core", "sandbox", "storage", "security", "llm", "formats", "knowledge", "memory", "tools",
             "coding", "domains", "agents", "assistant", "integrations", "maintenance", "api")

# Files allowed directly under engine/ besides the 17 packages: the package marker and the two entry-point shims
# (`python -m engine.main` / `python -m engine.launch` are used by start scripts, desktop autostart entries and users).
ENGINE_ROOT_FILES = ("__init__.py", "main.py", "launch.py")

# Old module names that stay importable through an alias shim because code OUTSIDE the repository uses them
# (installed autostart entries, the user's habits, documentation already handed out). Their text mentions
# ("python -m engine.main", process-match patterns) are NOT rewritten, so the start / stop scripts keep matching
# the processes; Python imports of them are rewritten to the new module.
# Paths used as EXAMPLES (tool descriptions, fake projects built by tests) that happen to name a real file: never
# rewritten, so the examples and the fake projects stay as they are.
EXAMPLE_PATHS = ("tests/test_api.py",)

EXTERNAL_SHIMS = {
    "engine.main": "engine.app.main",
    "engine.launch": "engine.app.launch",
}


@dataclass(frozen=True)
class Domain:
    """One built-in domain agent: its family folder, its folder name and the sources that form it."""
    family: str
    folder: str = ""                      # default: the agent name
    logic: tuple[str, ...] = ()           # engine/<pkg> directories merged into the folder (files keep their names)
    tools: str = ""                       # engine/tools/<file> -> <folder>/tools.py ("" = none or already in logic)


A = "engine/agents/domain/agents"

# agent name (= the module engine/agents/domain/agents/<name>.py) -> where it goes
DOMAINS: dict[str, Domain] = {
    # science
    "academic": Domain("science", logic=("academic",), tools="academic_tools.py"),
    "astronomy": Domain("science", logic=("astronomy",), tools="astronomy_tools.py"),
    "bioinformatics": Domain("science", logic=("bioinformatics",), tools="bioinformatics_tools.py"),
    "biology": Domain("science", logic=("biology",)),
    "chemistry": Domain("science", logic=("chemistry",), tools="chemistry_tools.py"),
    "mathematics": Domain("science", logic=("mathematics",), tools="mathematics_tools.py"),
    "mlresearch": Domain("science", logic=("mlresearch",), tools="mlresearch_tools.py"),
    "physics": Domain("science", logic=("physics",), tools="physics_tools.py"),
    # engineering
    "aeronautics": Domain("engineering", logic=("aeronautics",), tools="aeronautics_tools.py"),
    "architecture": Domain("engineering", logic=("architecture",), tools="architecture_tools.py"),
    "astronautics": Domain("engineering", logic=("astronautics",), tools="astronautics_tools.py"),
    "electrical": Domain("engineering", logic=("electrical",), tools="electrical_tools.py"),
    "electronics": Domain("engineering", logic=("electronics",), tools="electronics_tools.py"),
    "fabrication": Domain("engineering", logic=("fabrication",), tools="fabrication_tools.py"),
    "mechanics": Domain("engineering", logic=("mechanics",), tools="mechanics_tools.py"),
    "naval": Domain("engineering", logic=("naval",), tools="naval_tools.py"),
    "robotics": Domain("engineering", logic=("robotics",), tools="robotics_tools.py"),
    "vehicles": Domain("engineering", logic=("vehicles",), tools="vehicle_tools.py"),
    # computing
    "julia": Domain("computing", logic=("julia",), tools="julia_tools.py"),
    "security": Domain("computing", logic=("secaudit",)),
    "sysadmin": Domain("computing", logic=("sysadmin",), tools="sysadmin_tools.py"),
    # humanities
    "analyst": Domain("humanities", folder="social_science", logic=("socialscience",), tools="socialscience_tools.py"),
    "geography": Domain("humanities", logic=("geography",), tools="geography_tools.py"),
    "history": Domain("humanities", logic=("history",)),
    "psychology": Domain("humanities", logic=("psychology",), tools="psychology_tools.py"),
    "society": Domain("humanities", logic=("society",), tools="society_tools.py"),
    "teacher": Domain("humanities", logic=("teaching",), tools="teacher_tools.py"),
    "translation": Domain("humanities", logic=("translation",), tools="translation_tools.py"),
    # arts
    "film": Domain("arts", logic=("film",), tools="film_tools.py"),
    "graphics": Domain("arts", logic=("design",), tools="graphics_design_tools.py"),
    "music": Domain("arts", logic=("music",), tools="music_tools.py"),
    "writing": Domain("arts", logic=("writing",), tools="writing_tools.py"),
    # everyday life
    "agriculture": Domain("everyday", logic=("agriculture",), tools="agriculture_tools.py"),
    "cameras": Domain("everyday", logic=("cameras",)),
    "cooking": Domain("everyday", logic=("cooking",), tools="cooking_tools.py"),
    "fitness": Domain("everyday", logic=("fitness",), tools="fitness_tools.py"),
    "garmin": Domain("everyday", logic=("garmin",), tools="garmin_tools.py"),
    "health": Domain("everyday", tools="health_agent_tools.py"),
    "homeassistant": Domain("everyday", logic=("homeassistant",)),
    "presence": Domain("everyday", logic=("presence",), tools="presence_tools.py"),
    "travel": Domain("everyday", logic=("travel",), tools="travel_tools.py"),
    # professional
    "business": Domain("professional", logic=("business",), tools="business_tools.py"),
    "finance": Domain("professional", logic=("personal_finance",), tools="personal_finance_tools.py"),
    "legal": Domain("professional", logic=("legal",), tools="legal_tools.py"),
}

FAMILY_DOCS = {
    "science": "Domain agents of the sciences: astronomy, physics, chemistry, biology, bioinformatics, mathematics, "
               "ML research, academic research.",
    "engineering": "Domain agents of engineering: aeronautics, astronautics, naval, mechanics, electrical, "
                   "electronics, robotics, fabrication, architecture, vehicles.",
    "computing": "Domain agents about computers: Julia, system administration, defensive security.",
    "humanities": "Domain agents of the humanities and social sciences: geography, history, society, social-science "
                  "analysis, psychology, teaching, translation.",
    "arts": "Domain agents of the arts: music, film, graphic design, writing.",
    "everyday": "Domain agents of everyday life: fitness, Garmin, Home Assistant, cameras, presence, cooking, "
                "agriculture, travel, health.",
    "professional": "Domain agents of professional life: business, personal finance and taxes, legal.",
}

# Whole directories (recursive; relative layout kept).
PACKAGE_MOVES: dict[str, str] = {
    # sandbox: the scripts executed inside the sandbox
    "engine/agent_helpers": "engine/sandbox/helpers",
    # security
    "engine/permissions": "engine/security/permissions",
    "engine/privacy": "engine/security/privacy",
    "engine/auth": "engine/security/auth",
    # llm
    "engine/dirsteer": "engine/llm/activation_steering",
    # formats (renamed where the old name was squashed or collided)
    "engine/audio": "engine/formats/audio",
    "engine/cad": "engine/formats/cad",
    "engine/diagrams": "engine/formats/diagrams",
    "engine/finance": "engine/formats/finance",
    "engine/fiscal": "engine/formats/fiscal",
    "engine/fritzing": "engine/formats/fritzing",
    "engine/graphics": "engine/formats/graphics",
    "engine/health": "engine/formats/health",
    "engine/legislation": "engine/formats/legislation",
    "engine/mesh3d": "engine/formats/mesh3d",
    "engine/midi": "engine/formats/midi",
    "engine/notation": "engine/formats/notation",
    "engine/photos": "engine/formats/photos",
    "engine/pim": "engine/formats/pim",
    "engine/signatures": "engine/formats/signatures",
    "engine/subtitles": "engine/formats/subtitles",
    "engine/geo": "engine/formats/geodata",
    "engine/legaldocs": "engine/formats/legal_documents",
    "engine/medimaging": "engine/formats/medical_imaging",
    "engine/musicfiles": "engine/formats/musician_files",
    "engine/science": "engine/formats/scientific_files",
    "engine/sqlitedb": "engine/formats/sqlite",
    # coding
    "engine/python_pack": "engine/coding/python_pack",
    # assistant: personal-assistant features
    "engine/scheduler": "engine/assistant/scheduler",
    "engine/speech": "engine/assistant/speech",
    "engine/personal": "engine/assistant/personal",
    "engine/steering": "engine/assistant/style",
    "engine/personality": "engine/assistant/personality",
    # integrations: adapters to programs and services outside CarlEgid
    "engine/comfyui": "engine/integrations/comfyui",
    "engine/browser": "engine/integrations/browser",
    "engine/scidb": "engine/integrations/science_databases",
    "engine/weather": "engine/integrations/weather",
}

# Directories whose files stay (a later addition inside them is mapped to itself).
STAYS = ("engine/storage", "engine/memory", "engine/maintenance", "engine/integrations",
         "engine/agents/chat", "engine/agents/custom", "engine/agents/delegation", "engine/agents/intent",
         "engine/agents/loop", "engine/agents/recipes", "engine/agents/review", "engine/agents/virtual_context",
         "engine/coding/assist", "engine/coding/knowledge", "engine/coding/language_packs", "engine/coding/lsp",
         "engine/coding/repo_index", "engine/coding/runtime_trace", "engine/coding/verification")


def _group(src_dir: str, dst_dir: str, names: str, rename: dict[str, str] | None = None) -> dict[str, str]:
    """`names` (space separated module names without .py) of src_dir -> dst_dir, optionally renamed."""
    rename = rename or {}
    return {f"{src_dir}/{name}.py": f"{dst_dir}/{rename.get(name, name)}.py" for name in names.split()}


def _renamed(src_dir: str, dst_dir: str, pairs: str) -> dict[str, str]:
    """`pairs` = "old:new old:new ..." (module names without .py)."""
    moves = {}
    for pair in pairs.split():
        old, _, new = pair.partition(":")
        moves[f"{src_dir}/{old}.py"] = f"{dst_dir}/{new or old}.py"
    return moves


FILE_MOVES: dict[str, str | None] = {
    # --- app: composition root and process entry -------------------------------------------------------------
    "engine/main.py": "engine/app/main.py",
    "engine/launch.py": "engine/app/launch.py",
    "engine/services.py": "engine/app/container.py",
    "engine/llm/warm_up.py": "engine/app/warm_up.py",
    # --- core -------------------------------------------------------------------------------------------------
    **_renamed("engine/core", "engine/core/platform",
               "os_support program_paths network tls processes quick_command:probes"),
    **_group("engine/core", "engine/core/awareness", "time_awareness location_awareness"),
    **_group("engine/core", "engine/core", "__init__ i18n ids logging_setup settings stream_events checks"),
    "engine/llm/__init__.py": "engine/llm/__init__.py",
    "engine/security/__init__.py": "engine/security/__init__.py",
    "engine/core/tabular.py": "engine/formats/tabular.py",
    # --- sandbox ----------------------------------------------------------------------------------------------
    "engine/tools/sandbox.py": "engine/sandbox/core.py",
    **_renamed("engine/tools", "engine/sandbox/network", "net_proxy:proxy net_relay:relay net_settings:settings"),
    "engine/tools/git_safety.py": "engine/sandbox/git_safety.py",
    # --- security ---------------------------------------------------------------------------------------------
    **_group("engine/security", "engine/security/guards",
             "destructive_rules destructive_eval destructive_guard destructive_model deletion_net deletion_runtime "
             "tool_deletes injection_guard url_guard user_files embedded_code"),
    **_group("engine/security", "engine/security/shell", "shell_parse shell_unwrap"),
    # --- llm --------------------------------------------------------------------------------------------------
    **_renamed("engine/llm", "engine/llm/backends", "ollama_client llamacpp_backend:llamacpp"),
    **_group("engine/llm", "engine/llm/context",
             "context_builder context_plan context_calibration call_context kv_cache yarn turn_context_pin"),
    **_group("engine/llm", "engine/llm/catalogue",
             "model_registry model_catalogue model_card model_families model_router model_tasks model_queue route_cost"),
    **_group("engine/llm", "engine/llm/residency",
             "residency warm_state gpu_coordinator gpu_memory contention memory_planner planner_calibration "
             "ollama_power ollama_tuning embedding_cache prefill_cache slow_mode chat_priority"),
    # --- formats ----------------------------------------------------------------------------------------------
    "engine/knowledge/format_safety.py": "engine/formats/common/safety.py",
    "engine/knowledge/format_programs.py": "engine/formats/common/programs.py",
    # --- knowledge --------------------------------------------------------------------------------------------
    **_renamed("engine/knowledge", "engine/knowledge/loaders",
               "document_loaders:documents audio_loaders:audio diagram_loaders:diagrams ebook_loaders:ebooks "
               "graphics_loaders:graphics health_loaders:health legislation_loaders:legislation "
               "markup_loaders:markup musicfile_loaders:musician_files office_loaders:office"),
    **_group("engine/knowledge", "engine/knowledge",
             "__init__ evidence grounding inspector knowledge_index mail_source ocr reranker retrieval share_check "
             "text_chunker"),
    # --- tools: generic tools in families ---------------------------------------------------------------------
    "engine/tools/__init__.py": "engine/tools/__init__.py",
    **_group("engine/tools", "engine/tools/framework", "base registry access_guard path_repair tool_variants"),
    **_renamed("engine/tools", "engine/tools/files",
               "file_tools:files edit_tools:edit patch_tools:patch symbol_edit_tools:symbol_edit "
               "search_tools:search archive_tools:inspect document_tools:documents data_tools:show_data "
               "ocr_tools:ocr notebook_tools:notebook canvas_tools:canvas sqlite_tools:sqlite"),
    **_renamed("engine/tools", "engine/tools/code",
               "code_tools:execution python_session_tools:python_session shell_session_tools:shell_session "
               "test_tools:tests debug_tools:debugging refactor_tools:refactor code_intel_tools:intel "
               "code_graph_tools:graph index_tools:related localization_tools:localize probe_tools:probe "
               "minimize_tools:minimize trace_tools:trace usage_examples_tool:usage_examples "
               "app_check_tools:app_check candidate_tools:candidates code_mode_tools:code_mode helper_tools:helpers "
               "langpack_tools:language_packs project_tools:project security_tools:quality_gate wait_tools:wait "
               "math_tools:math python_dev_tools:python_dev script_repair"),
    **_renamed("engine/tools", "engine/tools/git", "git_tools:git forge_tools:forge"),
    **_renamed("engine/tools", "engine/tools/web",
               "web_tools:web browser_tools:browser headless_browser rss_tools:rss research_tools:deep_research "
               "science_db_tools:science_databases link_check_tools:link_check weather_tools:weather"),
    **_renamed("engine/tools", "engine/tools/media",
               "media_tools:generation image_edit_tools:image_edit video_tools:video video_editing "
               "audio_tools:audio instrument_tools:instruments voice_tools:voices voice_reply_tools:voice_reply "
               "speaker_tools:speakers subtitle_tools:subtitles media_player_tools:player media_sources "
               "model3d_tools:model3d midi_tools:midi notation_tools:notation musicfile_tools:musician_files "
               "graphics_tools:graphics photo_tools:photos diagram_tools:diagrams camera_tools:camera "
               "understanding_tools:understanding model_tools:vision"),
    **_renamed("engine/tools", "engine/tools/formats",
               "cad_tools:cad fritzing_tools:fritzing geo_tools:geodata finance_tools:finance fiscal_tools:fiscal "
               "health_tools:health medimaging_tools:medical_imaging legaldocs_tools:legal_documents "
               "legislation_tools:legislation signature_tools:signatures pim_tools:pim "
               "science_tools:scientific_files"),
    **_renamed("engine/tools", "engine/tools/personal",
               "calendar_tools:calendar email_tools:email memory_tools:memory photo_memory_tools:photo_memory "
               "user_action_tools:user_actions todo_tools:todos scheduler_tools:scheduling location_tools:location "
               "knowledge_tools:knowledge skill_tools:skills recall_tool:recall chat_tools:chats"),
    **_renamed("engine/tools", "engine/tools/orchestration",
               "delegation_tool:delegation explore_tool:explore team_tools:team arena_tools:arena "
               "meta_tools:turn_control presentation_tools:presentation agent_list_tools:agent_list"),
    **_renamed("engine/tools", "engine/tools/desktop",
               "desktop_tools:control desktop_backends:backends system_volume_tools:volume "
               "hardware_sensor_tools:hardware_sensors"),
    # --- coding -----------------------------------------------------------------------------------------------
    **_group("engine/coding", "engine/coding/workspace",
             "project project_trust project_hooks paths protected_paths added_folders scratch atomic_write "
             "file_versions checkpoints worktrees chat_worktree copy_setup command_snapshot environment "
             "shell_sessions read_tracker edit_guard"),
    **_group("engine/coding", "engine/coding/analysis",
             "code_map code_graph localization spectrum ripple reproduction spec_inference failing_test_prefetch "
             "diagnostics tree_sitter_grammars output_digest"),
    **_group("engine/coding", "engine/coding/turn",
             "conversation_detection task_detection turn_kind_votes work_state lessons project_knowledge"),
    **_group("engine/coding", "engine/coding/strategies",
             "agentless arena fast_apply code_verifier test_runner probe_scripts review_panel review_targets "
             "review_on_demand"),
    "engine/coding/__init__.py": "engine/coding/__init__.py",
    # --- domains: the framework (agents are in DOMAINS) -------------------------------------------------------
    "engine/agents/domain/__init__.py": "engine/domains/framework/__init__.py",
    **_group("engine/agents/domain", "engine/domains/framework", "spec registry dependencies online"),
    "engine/agents/on_demand.py": "engine/domains/framework/on_demand.py",
    "engine/agents/agent_names.py": "engine/domains/framework/agent_names.py",
    "engine/agents/domain_playbooks.py": "engine/domains/framework/playbooks.py",
    "engine/agents/domain_checks.py": "engine/domains/framework/checks.py",
    "engine/tools/compute_catalogue.py": "engine/domains/framework/compute_catalogue.py",
    f"{A}/__init__.py": None,
    # --- agents: orchestration of a turn ----------------------------------------------------------------------
    "engine/agents/__init__.py": "engine/agents/__init__.py",
    **_renamed("engine/agents", "engine/agents/chat",
               "chat_runner:runner chat_links title_generator followups side_question compaction context_usage "
               "structured_output"),
    **_group("engine/agents", "engine/agents/loop",
             "agent_loop tool_call_repair constrained_recovery adaptive_thinking fresh_restart task_state_compactor "
             "context_budget"),
    **_group("engine/agents", "engine/agents/strategy",
             "difficulty strategy_budget strategy_overrides harness_choice harness_profile best_of_n tree_search "
             "heavy_mode attempts route_outcomes expert_call architect_editor sequential_parts turn_classification"),
    **_group("engine/agents", "engine/agents/tool_choice",
             "tool_selector tool_fit tool_telemetry toolbox few_shot workflow_examples tool_stability"),
    **_group("engine/agents", "engine/agents/runs",
             "task_store turn_journal turn_trace turn_broadcast activity agent_runs transcripts trajectory_labels"),
    **_group("engine/agents", "engine/agents/specialists",
             "specialists specialist_runner team_mode arena_runner arena_turn deep_research project_assistant "
             "long_document result_verifier"),
    **_group("engine/agents", "engine/agents/prompts",
             "prompts prompt_fragments prompt_overrides instruction_packs source_registry prompt_snapshot"),
    **_group("engine/agents", "engine/agents/modes",
             "plan_mode hints documents_only debug_mode intent_enforcement requirements edits"),
    # --- assistant: UI services that are not agents -----------------------------------------------------------
    **_group("engine/agents", "engine/assistant", "media_player highlight_boxes vision_service canvas_editor"),
    # --- api --------------------------------------------------------------------------------------------------
    **_group("engine/api", "engine/api", "__init__ dependencies network_gate network_limits"),
    **_renamed("engine/api", "engine/api/compat",
               "compat_common:common routes_openai_compat:openai routes_anthropic_compat:anthropic "
               "routes_responses_compat:responses"),
    **_renamed("engine/api", "engine/api/routes/chat",
               "routes_chat:chat routes_chat_workspace:workspace routes_chat_links:links "
               "routes_conversations:conversations routes_runs:runs routes_tasks:tasks routes_resume:resume "
               "routes_plans:plans routes_traces:traces routes_batch:batch routes_loops:loops routes_arena:arena"),
    **_renamed("engine/api", "engine/api/routes/files",
               "routes_files:files routes_images:images routes_videos:videos routes_media:media "
               "routes_diagrams:diagrams routes_medimaging:medical_imaging routes_canvas:canvas routes_editor:editor"),
    **_renamed("engine/api", "engine/api/routes/knowledge",
               "routes_knowledge:knowledge routes_memory:memory routes_project_memory:project_memory "
               "routes_proposals:proposals routes_user_actions:user_actions routes_projects:projects"),
    **_renamed("engine/api", "engine/api/routes/system",
               "routes_system:system routes_health:health routes_models:models routes_llamacpp:llamacpp "
               "routes_ollama_power:ollama_power routes_packages:packages routes_package_catalog:package_catalog "
               "routes_sandbox_network:sandbox_network routes_permissions:permissions routes_trash:trash "
               "routes_api_keys:api_keys routes_auth:auth"),
    **_renamed("engine/api", "engine/api/routes/devices",
               "routes_camera:camera_mode routes_cameras:security_cameras routes_homeassistant:homeassistant "
               "routes_speech:speech routes_record:record routes_push:push"),
    **_renamed("engine/api", "engine/api/routes/integrations",
               "routes_channels:channels routes_telegram:telegram routes_webhooks:webhooks routes_triggers:triggers "
               "routes_automations:automations routes_mcp_serve:mcp_serve routes_forge_watch:forge_watch "
               "routes_git:git routes_browser:browser routes_remote:remote routes_shared:shared "
               "routes_society:society routes_calendar:calendar routes_briefing:briefing routes_personas:personas "
               "routes_output_styles:output_styles routes_steering:steering routes_agents:agents routes_personality:personality"),
}

# Docstrings of the package markers the mover creates (directories that did not exist before).
NEW_PACKAGE_DOCS = {
    "engine/app": "Composition root and process entry: the FastAPI app (main), the launcher, the services container.",
    "engine/core/platform": "Operating system, programs, network, TLS and child processes of this computer.",
    "engine/core/awareness": "What CarlEgid knows about the moment and the place it runs in (time, location).",
    "engine/sandbox": "Everything that runs untrusted code: detection, limits, the run itself, the network proxy, "
                      "git safety and the helper scripts executed inside the sandbox.",
    "engine/sandbox/network": "Limited network of sandboxed runs: the proxy, the relay script and the host rules.",
    "engine/security/guards": "Guards in front of actions: destructive commands, deletions, prompt injection, URLs.",
    "engine/security/shell": "Shell command parsing shared by the guards.",
    "engine/llm/backends": "Model servers: the Ollama client and the llama.cpp backend.",
    "engine/llm/context": "What goes into a model call: context window planning, calibration, KV cache, YaRN.",
    "engine/llm/catalogue": "The models known to CarlEgid: registry, catalogue, cards, families, router, tasks, queue.",
    "engine/llm/residency": "Which models stay loaded where: residency, GPU coordination, memory planning, warm state.",
    "engine/formats": "File formats: pure readers, writers and describers (no tools, no agents).",
    "engine/formats/common": "Shared by every format: hostile-file safety limits and the external programs.",
    "engine/knowledge/loaders": "Text extraction of documents for the knowledge index, one module per family.",
    "engine/tools/framework": "The tool contract (Tool, ToolContext, ToolResult), the registry and the path guards.",
    "engine/tools/files": "Tools over files: read, edit, patch, search, inspect, documents, notebooks, SQLite.",
    "engine/tools/code": "Tools of coding turns: execution, sessions, tests, debugging, refactoring, code intelligence.",
    "engine/tools/git": "Git and forge (GitHub / GitLab) tools.",
    "engine/tools/web": "Web tools: search, fetch, browser, RSS, deep research, science databases, weather.",
    "engine/tools/media": "Media tools: images, video, audio, voices, music files, 3D, diagrams, vision.",
    "engine/tools/formats": "Tools over special file formats (CAD, GIS, finance, health, legal, signatures...).",
    "engine/tools/personal": "Personal tools: calendar, e-mail, memory, todos, scheduling, location, skills, chats.",
    "engine/tools/orchestration": "Tools that steer the turn: delegation, exploration, teams, arena, turn control.",
    "engine/tools/desktop": "Desktop control, system volume and hardware sensors.",
    "engine/coding/workspace": "The project on disk: paths, trust, protection, checkpoints, worktrees, environment.",
    "engine/coding/analysis": "Code analysis: maps, graphs, fault localization, ripple checklists, diagnostics.",
    "engine/coding/turn": "What a coding turn is about: detection, votes, work state, lessons, project knowledge.",
    "engine/coding/strategies": "Coding strategies: agentless, arena, fast apply, verifiers, test runner, reviews.",
    "engine/domains": "CarlEgid's built-in domain agents, one folder each (agent, playbook, tools, logic), "
                      "grouped by family, and their framework.",
    "engine/agents/chat": "One chat turn: the ChatRunner and its phases.",
    "engine/agents/strategy": "How hard a turn is worked: difficulty, budgets, harness profile, best-of-N, search.",
    "engine/agents/tool_choice": "Which tools a turn sees: selector, fit, telemetry, few-shot workflow examples.",
    "engine/agents/runs": "Records of runs: task store, journal, traces, activity, transcripts.",
    "engine/agents/specialists": "Specialist sub-agents and multi-agent modes (team, arena, deep research).",
    "engine/agents/prompts": "The prompts: built-in texts, fragments, overrides, instruction packs, snapshots.",
    "engine/agents/modes": "Turn modes: plan, hints, documents only, debugging, intent enforcement, requirements.",
    "engine/assistant": "Personal-assistant features: scheduler, speech, calendar, styles, media player, vision.",
    "engine/api/compat": "OpenAI / Anthropic / Responses compatible endpoints.",
    "engine/api/routes": "The HTTP routes, one package per area.",
    "engine/api/routes/chat": "Routes of chats, runs, tasks, plans, traces, batches, loops and arena.",
    "engine/api/routes/files": "Routes of files, images, videos, media, diagrams, medical images, canvas, editor.",
    "engine/api/routes/knowledge": "Routes of the knowledge index, memories, proposals, user actions, projects.",
    "engine/api/routes/system": "Routes of the system: health, models, packages, sandbox network, permissions, auth.",
    "engine/api/routes/devices": "Routes of devices: camera mode, security cameras, Home Assistant, speech, push.",
    "engine/api/routes/integrations": "Routes of integrations: channels, webhooks, MCP, git, remote, briefing, styles.",
}


def domain_dir(name: str) -> str:
    spec = DOMAINS[name]
    return f"engine/domains/{spec.family}/{spec.folder or name}"


def _domain_moves(files: set[str]) -> dict[str, str | None]:
    moves: dict[str, str | None] = {}
    for name, spec in DOMAINS.items():
        target = domain_dir(name)
        moves[f"{A}/{name}.py"] = f"{target}/agent.py"
        moves[f"{A}/{name}_playbook.md"] = f"{target}/playbook.md"
        if spec.tools:
            moves[f"engine/tools/{spec.tools}"] = f"{target}/tools.py"
        for package in spec.logic:
            prefix = f"engine/{package}/"
            for path in files:
                if path.startswith(prefix):
                    moves[path] = target + "/" + path[len(prefix):]
    return moves


def resolve(files: list[str]) -> tuple[dict[str, str | None], list[str]]:
    """old -> new for every file under engine/ of `files` (repo-relative paths), plus the files no rule maps."""
    present = {path for path in files if path.startswith("engine/")}
    mapping: dict[str, str | None] = {}
    domain = _domain_moves(present)
    for path in sorted(present):
        if path in FILE_MOVES:
            mapping[path] = FILE_MOVES[path]
        elif path in domain:
            mapping[path] = domain[path]
        else:
            for old, new in PACKAGE_MOVES.items():
                if path.startswith(old + "/"):
                    mapping[path] = new + path[len(old):]
                    break
            else:
                if path == "engine/__init__.py" or any(path.startswith(keep + "/") for keep in STAYS):
                    mapping[path] = path
    unmapped = sorted(present - set(mapping))
    return mapping, unmapped


def planned_without_file(files: list[str]) -> list[str]:
    """FILE_MOVES / DOMAINS sources that do not exist in this tree (a rename on main the map must learn)."""
    present = set(files)
    wanted = [path for path in FILE_MOVES if path not in present]
    for name, spec in DOMAINS.items():
        wanted += [path for path in (f"{A}/{name}.py", f"{A}/{name}_playbook.md") if path not in present]
        if spec.tools and f"engine/tools/{spec.tools}" not in present:
            wanted.append(f"engine/tools/{spec.tools}")
        wanted += [f"engine/{package}/" for package in spec.logic
                   if not any(path.startswith(f"engine/{package}/") for path in present)]
    return sorted(wanted)
