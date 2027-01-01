# Domain agents — how to build one (binding for every domain-agent group)

Read first, in this order: `scripts/dev/IMPLEMENT_GUIDE.md` (binding rules), the rules at the top of `TODO.md`
("RULE FOR EVERY AGENT": free tools that compute TRUE results, ASK before installing anything, record installs in
`docs/OPTIONAL_COMPONENTS.md`, the file formats of the field, the best free tool PER OS), your item's full text, and
`scripts/dev/FORMATS_GUIDE.md` when you add readers / writers. The framework is `engine/domains/framework/` and
`engine/domains/framework/on_demand.py`; the file format of an agent is `engine/domains/framework/agent_files.py`
(section 2). Worked examples: any built-in agent folder (e.g. `engine/domains/everyday/garmin/`: `garmin.md` +
`agent.py`), and `tests/support/samples/domain_agent_sample.py` (+ its playbook and the
`tests/unit/domains/framework/test_framework_*.py` files) for the tests. Copy their shape.

## 1. What a domain agent is

A built-in expert sub-agent. It is **offered to `delegate_task` only in the turns that need it** (on demand): an
unrelated turn sends a prompt and tool schemas byte-identical to a CarlEgid without the agent. When the model
delegates, the agent runs in its own context (the delegated task only) with its own tools, its playbook, its model,
the dependency report of this computer and its declared online services. No nested delegation. Owner only by default.

Flow of a turn: `chat_runner` -> `on_demand.for_turn` (once, before the first request) -> the agent's name joins the
`delegate_task` / `delegate_parallel` enum and a short "Agents available for this request" section joins the TURN
NOTE (never the stable prompt) -> the model calls `delegate_task(agent="<name>", task=...)` ->
`specialist_runner.run_specialist` -> `registry.domain_run` builds the run. The decision (offered, reason, scores,
unsure) is on the run page (`on_demand_agents`).

## 2. Files and registration

```
engine/domains/<family>/<name>/__init__.py   the package docstring: a map of the folder
engine/domains/<family>/<name>/<name>.md     the DECLARATION: YAML frontmatter (what the agent is) + the playbook
engine/domains/<family>/<name>/agent.py      its CODE: AGENT = load_agent(Path(__file__).with_name("<name>.md"),
                                             agent_tools=..., main_tools=..., dependencies=..., online=...)
engine/domains/<family>/<name>/tools.py      its tools (a tools/ package with one module per tool when it grows)
engine/domains/<family>/<name>/*.py          the real logic (readers, clients, computations), unit-testable alone
tests/unit/domains/<family>/<name>/test_*.py the tests (section 9)
```

Families: science, engineering, computing, humanities, arts, everyday, professional (one folder per agent, nothing
else in a family folder; tests/test_structure.py checks it). Shared file formats go to engine/formats/, not into an
agent's folder.

The agent file (D43, hybrid; the same shape as the custom agents of `engine/agents/custom/definition.py` and Claude
Code's `.claude/agents/*.md`): the data fields of section 3 in the frontmatter, the playbook as the body. Omitted
keys take the field's default; lists are YAML lists of strings (quote values YAML would read as something else:
`'yes'`, `'1.5'`, `'*.fit'`); a `re:` trigger and `main_keywords` stay on one line (single quotes when needed);
YAML comments explain choices (why a word is a phrase, which agent owns a near-miss).

```markdown
---
# The declaration of a CarlEgid domain agent (engine/domains/framework/agent_files.py); its code is in agent.py.
name: garmin
label: Garmin
description: >-
  analyses the user's Garmin watch data: sleep, HRV, resting heart rate, ...
boundary: the user's own Garmin devices and data; training plans and formulas belong to fitness
triggers:
  - garmin
  - body battery
files:
  - .fit
examples:
  - how did I sleep this week, and why is my Body Battery low today?
tools:
  - inspect_file
main_keywords: \bgarmin\b|body ?battery|\bhrv\b
owner_only: true
auto_tools:
  - garmin_health
---
## Method (Garmin)
...
```

What is CODE stays in `agent.py` and is passed to `load_agent()`: `agent_tools`, `main_tools` (tool factories),
`dependencies`, `online`, `network_access`, `report_check`. A data field that is computed in Python (the health
agent's `main_keywords`, built from the triage patterns of `engine/formats/health`) may be passed there instead of
the file, never in both. The file is checked strictly when the module is imported: an unknown key, a code field in
the file, a wrong type, a name different from the file name, a field given twice or a declaration `validate()`
refuses raises `AgentSpecError` with the file and the field, and the registry lets it through (a malformed built-in
agent fails at startup instead of disappearing). An agent assembled from modules (the social-science `analyst`)
loads its core file and adds the modules' parts with `dataclasses.replace`. `registry.register(DomainAgent(...))`
still takes a declaration built in Python (tests, packages).

Add `"engine.domains.<family>.<name>.agent"` to `registry.BUILTIN_MODULES` (one line, keep the tuple sorted: several
groups append to it, the coordinator merges). Nothing else registers an agent. A module that fails to import (a
missing library) is skipped with a warning and never breaks a turn; a malformed `<name>.md` is raised (above). Your
test asserts `registry.validate(AGENT) == []`.

Agent names: lower-case `[a-z][a-z0-9_-]{1,39}`, never a built-in specialist (coder, researcher, documents, media,
computer, email, explorer). Use the names of the TODO items: `cameras`, `homeassistant`, `garmin`, `astronomy`,
`society`, `history`, `writing`, `fitness`, `presence`, `music`, `julia`, `geography`, ... A custom agent file with
the same name is ignored (built-in names are never shadowed).

## 3. The declaration (`engine/domains/framework/spec.py`)

Data fields go to the `<name>.md` frontmatter; `agent_tools`, `main_tools`, `dependencies`, `online` (and
`network_access`, `report_check`) are code in `agent.py`; the playbook is the body of the `.md`.

| Field | Rule |
|---|---|
| `name`, `label` | id (`@name`, `delegate_task`) and display name |
| `description` | the scope: what it covers, concrete nouns of the field (no "not for" text: that is `boundary`). Shown to the model when offered and embedded for the similarity: write it for both |
| `summary` | ONE sentence of at most 160 characters ending with ".", written to fit (never cut), no CarlEgid tool names (it reaches MCP clients): list_agents, the @ menu, MCP ask_agent |
| `inputs`, `produces`, `limits` | what a task must give it; what it returns (report, files, devices changed); approximations, what it cannot do, optional programs ("with X when installed", never "installed"). With `summary`, `description` and `boundary` they are the agent's descriptor (`engine/domains/framework/descriptor.py`), which renders every view; network use, what it may change and the optional programs are read from the code, never written as text. Every claim must be backed by the code: no "exact" for numeric or empirical results, no unconditional GPU. `scripts/dev/agent_descriptor_inventory.py` lists them (docs/inventory/AGENT_DESCRIPTORS.md) |
| `triggers` | words / phrases, **Italian AND English** at least (other languages when the field needs them). Specific terms only: product names, technical words, jargon. NEVER common words ("time", "photo", "file", "casa", "luce" alone): one false trigger changes every such turn. Matching is whole words, case-insensitive, any spacing; `"re:<regex>"` for patterns (`"re:\\bHA\\b"` is case-insensitive too: prefer a phrase) |
| `files` | the extensions / globs of the FILE FORMATS of your item (`".fit"`, `"*.eaf"`, `"automations.yaml"`). Matched on the files attached to the message and on file names written in it. Only formats specific to the field (not `.csv`, `.json`, `.pdf`, `.txt`, `.mp4` alone: use a glob such as `"*_events.json"` if needed) |
| `examples` | 2-4 typical requests, IT and EN, embedded next to the description (similarity) |
| `tools` | names of REGISTERED tools the agent may use (`read_file`, `run_python`, `web_search`, your keyword-only tools...). `delegate_task`, `delegate_parallel`, `find_tools`, `arena`, `team_task` are always removed (delegation only through `can_call`) |
| `agent_tools` | factories (usually the classes) of tools that exist ONLY in this agent's runs: the main loop never sees them |
| `playbook` | the body of `<name>.md` (a `Path` or a string only in a declaration built in Python) |
| `models` | preferred models, best first (used only when installed with tool support); then the chat's model. The owner's `agent.specialists.<name>.model` always wins when it is an Ollama model (a model of another backend is ignored and logged). Never download a model |
| `effort`, `think`, `max_steps` | optional; `agent.specialists.<name>.effort/think/max_steps` (owner) win. `max_steps` is a MINIMUM: the budget follows the turn's effort (fast 8, normal 20, deep 35), capped by the model's context (engine/agents/delegation/budget.py) |
| `can_call` | helper agents it may delegate to (`("bioinformatics",)`, `("julia",)`): its run gets a `delegate_task` listing ONLY them, depth 1, their steps taken from its budget (`agent.nested_delegation`). Existing agents or built-in specialists, never itself, never two agents calling each other (`delegation.helpers.helper_problems`) |
| `boundary` | ONE line: what it owns vs its neighbouring agents ("pH and buffers; enzymes belong to biology"). Shown only when two or more agents are offered together (tie-break). Every built-in agent has one |
| `main_tools`, `main_keywords` | simple reads that stay in the main loop (section 5) |
| `dependencies` | every free library / program it uses (section 6) |
| `online` | every network service it uses (section 7) |
| `file_formats` | the read / write formats of the item, as written in its FILE FORMATS line (documentation + prompt) |
| `owner_only` | default `True`. Set `False` only when the item says network users may use it (and test the access rule) |
| `auto_tools` | its READ-ONLY tools that may run without a dialog (default policy "auto", the user's `settings.yaml` wins). Never a tool that writes, sends, arms, switches or deletes |

Settings: `agent.domain_agents` (true) and `agent.domain_agents_disabled` (list) already turn agents on / off. Add
your own settings only for what the item needs (URLs, retention, sources...), in a section of your agent in
`engine/core/settings.py` AND `config/settings.yaml`, each documented, safe defaults (IMPLEMENT_GUIDE rule 5).
An agent the item wants OFF by default goes to `registry.OPTIONAL_MODULES` (`{module: "dotted.boolean.setting"}`)
instead of `BUILTIN_MODULES`: it is imported and registered only while its setting is on, so off nothing changes,
not even the snapshot or the schema-token baseline; it moves to `BUILTIN_MODULES` with its baseline entries when the
owner adopts it.

## 4. Tools

- Write tools as `engine.tools.framework.base.Tool` subclasses: `name` (unique, snake_case, prefixed by the field:
  `camera_snapshot`, `ha_call_service`), `group`, `read_only` (True only if it never writes, runs or sends),
  `path_scope` / `path_arguments` when it touches paths, short `description` (it costs tokens in every run), and
  `input_schema` (the JSON Schema of the arguments, `{"type": "object", ...}`; the old `parameters` attribute no
  longer exists). The tool's canonical, MCP-shaped definition is `Tool.definition()`: see docs/TOOL_MODEL.md.
- Results are COMPUTED by the tool (the rule of the user: never made up by the model). The playbook says so.
- Outputs go to the chat's outputs folder (`context.workspace / "outputs"`), never overwrite, never delete a user file
  (FUNDAMENTAL rule; old clips / archives go to CarlEgid's trash only with the user's OK).
- Safety: anything that acts outside (arm / disarm, unlock, open a gate, switch a heater, send, upload to a watch)
  needs the user's explicit confirmation in the same way existing tools do: `requires_confirmation()` returning True
  (the permission dialog even for an "auto" tool), `outward = True` / `remote_destination()` for data leaving this
  computer, the destructive guard for deletions. Never weaken a safety mechanism; never add such a tool to
  `auto_tools`.
- Secrets (tokens, passwords, API keys): `engine/integrations/channels/base.py SecretStore` (env var or a file
  readable only by the user under `data/secrets`), never in settings.yaml, never in a prompt, never in a log.
- Dependencies inside a tool: first line of `run()`:
  `problem = dependencies.require(AGENT, ["<key>", ...], context.services.settings)`; if `problem`:
  `return ToolResult.failure(problem)`. The model then tells the user "X is not installed: ask the user to install
  it ... `<command for this OS>`" instead of failing obscurely. NEVER install anything from a tool.

## 5. Main loop vs agent (moving existing features)

Simple, frequent reads stay available WITHOUT delegating (a delegation costs a whole sub-agent run): e.g. "is the
door locked?", "how did I sleep?", "what's the moon phase?". Declare them as `main_tools` (factories) with
`main_keywords` (a regex on the lower-cased request, IT + EN, specific words). `registry.install()` registers them as
KEYWORD-ONLY tools (`Tool.keyword_only = True`: never a semantic extra) and owner-only when the agent is; an
unrelated turn never sees them. Everything heavy or multi-step (analysis, plans, automations, archives, reports) is
an agent tool.

An EXISTING tool your item moves into an agent (e.g. today's keyword-only `read_health_file`, `legislation`,
`create_score`): keep its name, keep it in `tool_selector.KEYWORD_ONLY_TOOLS` with its `KEYWORD_TOOLS` pattern (simple
uses keep working in the main loop exactly as today), and list it in the agent's `tools` for the deep work. Do not
remove or rename existing tools; do not change existing prompts. If you change an existing tool's schema, the
byte-identical tests of unrelated turns must still pass.

## 6. Dependencies (free tools, true results, best per OS)

```python
Dependency("ffmpeg", "FFmpeg", PROGRAM, "ffmpeg", "snapshots and clips from RTSP", "LGPL-2.1+ / GPL-2.0+",
           {"linux": "sudo apt install ffmpeg", "windows": "winget install Gyan.FFmpeg", "macos": "brew install ffmpeg"},
           url="https://ffmpeg.org")
```

- `kind`: `PYTHON` (module of the AGENT env, used by run_python / sandbox scripts), `ENGINE` (module imported by the
  engine's own tools), `PROGRAM` (`"a|b"` = any; found through `program_paths.which`: PATH, extra dirs, the
  `carlegid_tools` conda env, `~/.local/opt`), `R_PACKAGE`, `PATH` (a file / folder: a SoundFont, an offline model).
- `install` MUST give the exact command for linux, windows and macos (or `"any"`), or a `url`; `licence` is required
  (validate() refuses the declaration otherwise). Free tools only.
- BEST FREE TOOL PER OS: when one OS has a better free tool, declare one `Dependency` per tool with `oses=(...)`
  (e.g. `oses=("windows",)`); the checker reports only the ones of the running OS, and the tool picks at run time the
  first installed one for this OS (`dependencies.current_os()`) and SAYS which one it used.
- The agent's prompt gets the "Tools on this computer" block automatically (installed / NOT installed + command):
  you do not write it.
- ASK before installing anything: CarlEgid never runs pip / apt / winget / brew. When the user approves and installs a
  component, add a row to `docs/OPTIONAL_COMPONENTS.md` (what it is for, which agent uses it, how to install it on
  each OS, licence). Do not install anything while implementing either: optional-if-installed, tests mock what is
  missing.

## 7. Online access and consent

Declare every network service: `OnlineService(key, label, purpose, consent=..., note=...)`.

- `consent=True` for accounts, clouds, personal data, anything with terms or that can break (Blink, Garmin Connect,
  Home Assistant Cloud, a paid API): before EVERY contact the tool calls
  `refusal = await online.ensure_online(context, SERVICE, "<what this call does>")` and returns
  `ToolResult.failure(refusal)` when it is not "". The first time the user sees the permission dialog (always shown,
  even with full access) with: Allow once / Allow in this chat / Allow for N h (`agent.online_consent_window_hours`) /
  Always allow / Deny; the grant is remembered with its scope and revocable in Settings > Folder permissions
  (`/api/permission-rules/online/<key>`). Turns nobody can answer (automations, channels) are refused with a message
  unless a grant exists. This is the D41 answer for Blink: tell the user and WAIT for the OK.
- `consent=False` for public, anonymous reads (news feeds, ephemerides, weather): `ensure_online` only declares the use
  with a status line; still call it.
- The role prompt lists the online services automatically. Respect paywalls and terms; link the originals.
- Owner-only data (cameras, health, home) never goes to an online MODEL: use the local models only.

## 8. Playbook

Markdown, short (it is read in every run of the agent): the method of the field in numbered steps, which tool
computes what, the units / standards, the safety rules of the item, the limits ("say what you could not compute"),
how to cite sources. English only (the user's language is handled by the answer rules). No secrets, no personal data.
It is the body of `<name>.md` (after the frontmatter, stripped), read when the module is imported: changing it needs
a restart.

One registry (D44, I173): a scientific topic of `engine/domains/framework/playbooks.py` that your agent owns keeps
its DETECTION there (keywords, attachments: the topic offers its `owner`, drives the result checks of `checks.py`),
but its METHOD is a section of your playbook, never a second copy in Python:

    ## Method guide: <the topic's title in playbooks.py>
    - one step per bullet, generic enough for the main loop (libraries through run_python / run_shell)

`Playbook(..., owner="<your agent>", in_agent=True)` with no steps. A main-loop turn of that topic that offers no
agent gets the section verbatim (plus the "Installed for run_python / run_shell" line; a step cannot be hidden when a
library is missing, so say what to do without it in the step itself); when an agent is offered the main-loop guide is
dropped (runner.py: the offer wins) and the section reaches the delegated run as part of your role prompt. Today:
astrophysics -> physics, H&E histology -> biology, FTIR / IR spectra -> chemistry. Bioinformatics keeps its short
main-loop guide in `engine/domains/science/bioinformatics/guide.py`; data science (owner analyst) stays a pack.
A topic without an owning agent stays an instruction pack (context, not an agent), and so do the skills.

The built-in specialists (coder, researcher, documents, media, computer, email, explorer) have the same file shape:
`engine/agents/specialists/builtin/<name>.md` with `name`, `description` (the line the orchestrator reads) and
`tools` (in order) in the frontmatter and the role prompt as the body, read by the same `read_frontmatter()`
(`engine/agents/specialists/specialists.py` keeps only the order and the custom agents' default tool groups);
`tests/fixtures/specialists_snapshot.json` holds their texts in full.

## 9. Tests to write (all mocked: never start CarlEgid, never call a real model or service)

1. `registry.validate(AGENT) == []`, and the module is in `BUILTIN_MODULES` (import it through the registry). A new
   agent joins `tests/fixtures/domain_agents_snapshot.json` (`python -m tests.support.agent_snapshot --write`, then
   review the diff): the snapshot test fails on any unintended change of any agent's fields, prompt or offer. The
   same command rewrites `tests/fixtures/specialists_snapshot.json`: its diff must be empty unless you changed a
   specialist on purpose.
2. Offering, unit level (`on_demand.decide` with fake embeddings): each IT and EN trigger, each file format (attached
   and written), `@name`; a few NEAR-MISS sentences with common words of the field must NOT offer it. Then add the
   agent to the shared routing corpus `tests/support/routing_corpus/` (run by
   `tests/unit/domains/framework/test_domain_routing_corpus.py`; at least 15 IT + EN requests, its
   near-misses, the requests it shares with a neighbour): it runs against ALL agents, so a trigger that steals another
   agent's requests fails there (`python -m tests.unit.domains.framework.test_domain_routing_corpus` prints the confusion matrix). A word
   with an everyday meaning ("regista", "palestra", "romanzo") becomes a phrase or a `re:` pattern; an acronym that
   is also a word ("Stata", "MIDI", "UTM") is case-sensitive: `"re:(?-i:\\bStata\\b)"`.
3. ChatRunner multi-turn (copy `tests/unit/domains/framework/test_framework_domain_agents.py::test_unrelated_turns_byte_identical_relevant_turns_offered`):
   an unrelated turn byte-identical to `agent.domain_agents: false` (schemas AND messages); a matching turn offers it
   with the SAME enum and turn note in every request of the turn (script a tool call then the answer); the next
   unrelated turn is back to identical.
4. A delegated run (`run_specialist("<name>", task, context)` with the scripted model): the tool list (agent tools in,
   no delegation unless `can_call`), the playbook in the system prompt, a tool result computed by your tool.
   Delegation as a whole (brief, outcome header, acceptance, retry, helpers): `tests/unit/agents/delegation/test_delegation.py`;
   add the agent's routing and delegation cases to `eval/delegation/cases.jsonl`
   (`python scripts/eval/run_delegation_eval.py --offline` after every trigger change).
5. Dependencies: the missing message of each declared dependency for linux / windows / macos
   (`dependencies.missing_message(dep, os_name)`), a tool returning the "not installed" text when its program is
   missing (monkeypatch `dependencies._program` / `probe_modules`), the per-OS choice.
6. Online services with consent: no contact before the OK (mock the client and assert it is not called), the dialog
   payload, the scopes you rely on, refusal in an unattended turn.
7. Access: a network user's turn never offers the agent nor runs it (owner-only), main-loop tools refused to it.
8. Main-loop tools: offered on their keywords only, never as a semantic extra.
9. Safety actions ask for confirmation (arming, locks, sends...); nothing deletes a user file.
10. Your readers / writers / computations: unit tests in the field package (real small fixtures, expected values
    computed independently).

Run your tests plus `tests/unit/domains/framework/test_framework_*.py` and the existing tests of the modules you touch; ruff; `node --check`
on touched JS. List new user-visible strings in your i18n file (IMPLEMENT_GUIDE rule 6): `msg(...)` texts of
`ensure_online` are already listed.

## 10. Checklist before the report

- [ ] `<name>.md` (frontmatter + playbook) + `agent.py` (code) + `BUILTIN_MODULES` line; `validate() == []`;
      snapshot fixture regenerated and reviewed
- [ ] triggers IT + EN, specific; files = the item's formats; examples
- [ ] every result computed by a tool; the playbook says so
- [ ] dependencies: free, licence, command per OS, best tool per OS; `require()` in the tools; nothing installed
- [ ] online services declared; `ensure_online()` before every contact; consent where the item asks for it
- [ ] owner-only unless the item says otherwise; safety actions confirmed; secrets in `SecretStore`
- [ ] simple reads as keyword-only main tools; existing tools kept working
- [ ] tests 1-10, unrelated turns byte-identical; settings documented in settings.py + settings.yaml
- [ ] report: what is installed vs missing on this machine, the docs/OPTIONAL_COMPONENTS.md rows the user must approve, decisions left
