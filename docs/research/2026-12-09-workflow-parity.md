# Workflow parity: CarlEgid, Claude Code and Codex CLI (PC-2.2, 2026-12-09)

Item PC-2.2 of docs/documenti_di_piano/PLAN_PREFERRED_CHOICE.md: one row per workflow feature, how Claude Code and Codex CLI do it (from
their public docs, read on 2026-12-09), and where CarlEgid stands. CarlEgid's column was checked in the code, not in
the docs: each "present" names the file that does the work. A setting that exists but does nothing, or a feature
that one of CarlEgid's clients cannot reach, is "partial".

**Docs read.** Claude Code: [common workflows](https://code.claude.com/docs/en/common-workflows),
[hooks](https://code.claude.com/docs/en/hooks), [headless](https://code.claude.com/docs/en/headless),
[sessions](https://code.claude.com/docs/en/sessions),
[checkpointing](https://code.claude.com/docs/en/checkpointing),
[permission modes](https://code.claude.com/docs/en/permission-modes),
[sub-agents](https://code.claude.com/docs/en/sub-agents), [skills](https://code.claude.com/docs/en/skills),
[status line](https://code.claude.com/docs/en/statusline).
Codex: [CLI](https://learn.chatgpt.com/docs/codex/cli),
[slash commands](https://learn.chatgpt.com/docs/reference/slash-commands),
[hooks](https://learn.chatgpt.com/docs/hooks),
[non-interactive mode](https://learn.chatgpt.com/docs/non-interactive-mode),
[subagents](https://learn.chatgpt.com/docs/agent-configuration/subagents),
[code review](https://learn.chatgpt.com/docs/code-review),
[skills and plugins](https://learn.chatgpt.com/docs/skills-and-plugins).
Agent Client Protocol (for CarlEgid's editors):
[session setup](https://agentclientprotocol.com/protocol/session-setup),
[slash commands](https://agentclientprotocol.com/protocol/slash-commands).

**CarlEgid's clients.** The engine does the work; the clients are the web interface, VS Code, the terminal
(`carlegid ask` / `run` / `chat`), the editors over ACP (`carlegid acp`: Zed, JetBrains, Neovim, Emacs) and MCP
clients (`carlegid mcp-serve`, which offers tools, not sessions: "n/a" for the session rows).

## Summary (before PC-2.2)

- **Present: 13**, **partial: 7**, **missing: 0** of 20 rows.
- Every partial row is the same story: the engine and the web interface (and mostly VS Code) have the feature, but
  the terminal chat or the ACP editors cannot reach it. These are the clients a Claude Code or Codex user tries first.
- Partial: a worktree per task, background tasks, resume and fork, slash commands from files, checkpoints / rewind,
  the status line, compaction.

## Summary (after PC-2.2)

- **Present: 19**, **partial: 1**, **missing: 0** of 20 rows.
- The six rows built in PC-2.2 (1, 2, 8, 9, 14, 17) now reach the terminal chat, and the ACP editors where the
  protocol has a place for them. What these rows still lack in one client is listed under "Next".
- Partial: the status line in the terminal (row 15, next).

## The table

The table shows the state after PC-2.2; the six rows that changed say "was partial" and what was built.

| # | Feature | Claude Code | Codex CLI | CarlEgid |
|---|---|---|---|---|
| 1 | A worktree per task | `claude --worktree <name>` starts a session in a new git worktree on its own branch (common workflows; worktrees page for cleanup) | `/worktree` runs the chat in a new git worktree; `/fork` can copy a chat into a worktree (slash commands) | **Present (PC-2.2; was partial).** Engine: engine/coding/workspace/chat_worktree.py (start / status / merge with confirmation / discard to the trash), worktrees.py, the model's enter/exit tool engine/tools/code/worktree.py, the forge bot's worktree per task (engine/integrations/forge/bot.py). Web and VS Code: `/worktree`. Terminal (built): `--worktree` on ask / run / chat and `/worktree [start\|status\|merge\|discard]` (integrations/cli/carlegid_cli/session_commands.py). Gap (next): ACP. |
| 2 | Background tasks and their status | Background sub-agents and commands; `/tasks` lists them, a panel shows running sub-agents (sub-agents) | Sub-agents run in parallel; cloud tasks in parallel environments (subagents, CLI) | **Present (PC-2.2; was partial).** engine/agents/runs/background_registry.py, engine/agents/delegation/background.py (`agent.background_agents_max`), engine/tools/code/shell_session.py (`start`), engine/agents/chat/background_wake.py, the agents map engine/agents/runs/agent_board.py; routes engine/api/routes/chat/background.py. Web: interface/js/components/background_tasks_section.js. Terminal (built): `/tasks [stop <id>]` (session_commands.py). Gap (next): a list in VS Code. |
| 3 | Hooks (before / after a tool, session start / end) | 30+ events (PreToolUse, PostToolUse, SessionStart, SessionEnd, Stop, PreCompact...) in settings.json; exit 2 or JSON decisions block (hooks) | `hooks.json` / `[hooks]`: PreToolUse, PostToolUse, SessionStart, SessionEnd, Stop, PreCompact, PostCompact... exit 2 or JSON blocks (hooks) | **Present.** engine/coding/workspace/project_hooks.py, hook_events.py, hook_protocol.py (Claude Code's JSON on stdin and decisions), claude_hooks.py (`agent.claude_hooks`: .claude/settings.json joins, asked first). Events: before_tool / after_tool, prompt_submit, chat_start, turn_stop, subagent_stop, pre_compact, session_end, notification. Gaps (next): SessionStart fires only on a chat's first message (no "resume" / "compact" source); SessionEnd only when a chat is deleted; no PostToolUseFailure / PostCompact / SubagentStart. |
| 4 | Skills (SKILL.md) | `.claude/skills/<name>/SKILL.md` (project, home, plugins); `/name` or automatic by description (skills) | Skills invoked with `$name` or implicitly (skills and plugins) | **Present.** engine/memory/agent_skills.py (`agent.portable_skills`: .agents/.claude/.github skills, project + home + plugins; only the relevant ones, the body for the best match), `/name` through engine/agents/custom/slash_invocation.py, forked skills (`agent.forked_skills`, off). |
| 5 | Sub-agents defined in files | `.claude/agents/*.md`, `~/.claude/agents/`, `--agents`; frontmatter name, description, tools, model... (sub-agents) | One TOML per agent in `.codex/agents/` or `~/.codex/agents/` (subagents) | **Present.** engine/agents/custom/definition.py (`agent.custom_agents`: .agents/.claude/.goose agents, project + home; tools only restrict), offered to delegate_task (`agent.custom_agents_delegate`); `@name`, `carlegid ... --agent NAME`. |
| 6 | Plan mode (read-only plan, then approval) | `--permission-mode plan` or Shift+Tab; approve with auto / accept-edits / manual, or keep planning (permission modes) | `/plan` toggles plan mode (slash commands) | **Present.** engine/agents/modes/plan_mode.py (read-only tools, a plan card: approve and run / edit / discard). Web `/plan`, VS Code `/plan`, terminal `/plan` and `--permission-mode plan`, ACP mode `plan`. |
| 7 | PR review posted as a comment | `/code-review --comment` posts inline PR comments; GitHub Actions (headless, CLI flags) | `@codex review` on a PR posts the review on GitHub; `/review` locally posts nothing (code review) | **Present.** engine/integrations/forge/watcher.py (a drafted review per new PR, posted on the owner's click as one review with line comments, `ForgeClient.pr_review`), engine/integrations/forge/bot.py ("@carlegid review", `agent.forge_bot_autopost`), the Action's examples/review-pr.yml (posts with `gh`). Gap (next): `carlegid review --pr N` prints the findings and cannot post them. |
| 8 | Resuming a session, and forking one | `--continue`, `--resume <id\|name>`, `/resume`; `/branch` and `--fork-session` (sessions) | `codex resume`, `codex exec resume --last`; `/fork` (CLI, slash commands) | **Present (PC-2.2; was partial).** Resume: terminal `--continue` / `--resume` / `--chat`, `/switch`; crash resume engine/agents/runs/auto_resume.py; web and VS Code `/resume`. Fork: POST /api/conversations/{id}/fork (engine/api/routes/chat/conversations.py, engine/storage/fork_files.py), web and VS Code `/fork`. Built: terminal `--fork-session` and `/fork [title]` (session_commands.py); ACP `loadSession: true`, `session/load` replays the chat (integrations/cli/carlegid_cli/acp_sessions.py). Gap (next): fork in ACP. |
| 9 | Slash commands from files | `.claude/commands/*.md` (merged into skills), `$ARGUMENTS`, frontmatter (skills) | Custom prompts listed as `/prompts:<name>` (slash commands) | **Present (PC-2.2; was partial).** engine/agents/custom/file_commands.py (`agent.file_commands`: .claude/.carlegid commands, project + home + plugins), resolved by the engine (slash_invocation.py) and listed by GET /api/conversations/{id}/commands; web and VS Code menus; `carlegid ask "/name ..."` works. Built: the terminal chat's `/commands` and `/<name> [arguments]` (session_commands.py); ACP sends `available_commands_update` after `session/new` and `session/load` (acp_sessions.py). |
| 10 | Headless / CI mode with an output schema | `claude -p`, `--output-format json\|stream-json`, `--json-schema` (headless) | `codex exec`, `--json`, `--output-schema <file>`, `codex-action` (non-interactive mode) | **Present.** integrations/cli/carlegid_cli/headless.py (`--allowed-tools`, `--permission-mode`, `--output-format`...), `--output-schema` (engine/agents/chat/structured_output.py), integrations/github-action. |
| 11 | Permission modes | default, acceptEdits, plan, auto, dontAsk, bypassPermissions (permission modes) | Sandbox read-only / workspace-write / danger-full-access and approvals (non-interactive mode) | **Present.** `--permission-mode ask\|accept_edits\|plan\|full` (headless.py), `agent.permission_profiles` (modes ask / accept_edits / plan), `agent.permission_rules` in Claude Code's rule format, `agent.auto_mode` (off), engine/security/permissions/. |
| 12 | Project instruction files | CLAUDE.md (project, home, nested), `/init` (common workflows) | AGENTS.md, `/init` (CLI) | **Present.** engine/coding/workspace/project.py (CarlEgid.md, CLAUDE.md, AGENTS.md, .clinerules), engine/coding/knowledge/folder_instructions.py (nested), `agent.read_claude_home` (~/.claude/CLAUDE.md), `/init` (engine/coding/knowledge/init_draft.py). |
| 13 | MCP | `claude mcp`, `.mcp.json`, `--mcp-config` (headless) | `codex mcp`, `/mcp` (CLI) | **Present.** Client: engine/integrations/mcp_registry.py, mcp_on_demand.py, mcp_project.py (`.mcp.json`, approved once); `carlegid mcp add/list`. Server: `carlegid mcp-serve` (stdio, Streamable HTTP, OAuth). |
| 14 | Checkpoints / rewind | Every prompt is a checkpoint; `/rewind` or Esc Esc restores code, conversation or both (checkpointing) | No rewind command; Git commits as checkpoints (CLI best practices) | **Present (PC-2.2; was partial).** engine/coding/workspace/checkpoints.py (bytes of every edited file per turn), command_snapshot.py (git snapshot before commands), routes GET/POST .../checkpoints; the model's undo_changes; web and VS Code `/rewind`. Terminal (built): `/rewind [point]`, restoring only after a typed yes (session_commands.py). |
| 15 | The status line | `statusLine` command in settings, JSON on stdin, shown under the prompt (status line) | `/status` (chat id, context, limits) (slash commands) | **Partial.** engine/coding/workspace/status_line.py (`interface.status_line_command`, Claude Code's JSON shape), POST /api/status-line; web status bar and VS Code. **Missing: the terminal** (next). |
| 16 | Model and effort switching mid-session | `/model`, `/effort` (headless notes) | `/model`, `/reasoning` (slash commands) | **Present.** Web `/model` `/effort` `/fast`, VS Code `/model`, terminal `/model` `/effort`. Gap (next): ACP has no model choice. |
| 17 | Compaction | Automatic, plus `/compact [instructions]` (sessions) | `/compact` (slash commands) | **Present (PC-2.2; was partial).** Automatic: engine/memory/short_term_memory.py (progressive summary); on demand: engine/agents/chat/compaction.py (POST .../compact, PreCompact hooks); web and VS Code `/compact`. Built: terminal `/compact` (session_commands.py); ACP announces `/compact` and answers it without a turn of the model (acp_sessions.py). |
| 18 | Image input | Paste, drag or a path (common workflows) | `codex -i/--image`, paste (CLI) | **Present.** Terminal `--image`, web paste / drop, VS Code; the chat's vision model (`vision` settings). Gap (next): ACP announces `image: false`. |
| 19 | Running tests and reading their failures | Runs the project's commands, reads failures (common workflows) | Runs commands in its sandbox | **Present.** engine/tools/code/tests.py (run_tests: a compact summary, per-test ids, baseline failures marked), engine/coding/strategies/test_runner.py, engine/coding/verification, test_rerun_cache.py. |
| 20 | The git commit / PR flow | "create a pr" with `gh`; sessions linked to PRs, `--from-pr` (common workflows) | Cloud tasks open PRs; `codex-action` (non-interactive mode) | **Present.** engine/tools/git (git tools, forge.py), engine/integrations/forge/workflow.py (branch names, conventional commits, secret gate, changelog, PR body with test evidence), forge/ci.py, the bot's "Open a draft pull request". |

## Built in PC-2.2

The four most useful gaps, all in the clients that could not reach what the engine already does. Each one calls the
engine's own routes (owner and busy checks, `confirm` for what writes), so the checks are the ones the web interface
and VS Code already get. None changes what an existing command does: each is reached only by a new flag or command,
so none needed a feature switch. The file commands and skills still follow the engine's own switches
(`agent.file_commands`, `agent.portable_skills`): when they are off the list is empty and the name stays unknown.
The terminal side lives in integrations/cli/carlegid_cli/session_commands.py, the ACP side in acp_sessions.py; the
manual is docs/CLIENTS.md ("The terminal chat", the headless flags, ACP).

| Feature | Rows | What was built | Commit |
|---|---|---|---|
| Resume and fork in every client | 8 | Terminal: `--fork-session` (with `--resume` / `--chat` / `--continue`) and `/fork [title]`. ACP: `loadSession: true`, `session/load` replays the chat's history into the editor. | 6a5801a4c |
| Slash commands and skills from files in the terminal and the editors | 9, 4 | Terminal chat: `/commands` lists them, `/<name> [arguments]` runs one (the engine resolves it, as in the web). ACP: `available_commands_update` after `session/new` and `session/load`. | fadf42dd7 |
| A worktree per task from the terminal | 1 | `--worktree` on ask / run / chat: the chat works in an isolated git worktree from its first turn; the end of the run says the branch, the changed files and how to merge or discard. Terminal chat: `/worktree [start\|status\|merge\|discard]`, merge and discard only after typing yes. | 4aeedd29c |
| Rewind, compaction and background tasks in the terminal | 14, 17, 2 | Terminal chat: `/rewind [point]` (the restore points; restoring asks yes first), `/compact`, `/tasks [stop <id>]`. ACP: `/compact` announced and run by the engine. | b46f71bc5 |

## Next (not built), with a sketch

- **The status line in the terminal (row 15).** After each turn of `carlegid chat`, POST /api/status-line with the
  chat id and print the returned line dimmed under the answer (nothing when `interface.status_line_command` is "").
- **SessionStart with sources and SessionEnd at the end of a session (row 3).** chat_start with `source: resume` on
  the first turn of a chat reopened after an engine restart or a `--resume`, and `source: compact` after `/compact`;
  session_end also when a chat is archived. Off by default (it runs the owner's commands more often).
- **Post a review from the terminal (row 7).** `carlegid review --pr N --post`: the engine drafts the review exactly as
  the forge watcher does and posts it with `ForgeClient.pr_review` (line comments on the diff's lines); the flag is
  the owner's explicit request, an outward action logged like the inbox's Post.
- **ACP model choice and images (rows 16, 18).** `session/set_model` (or session config options) mapped to the chat's
  model, and `promptCapabilities.image: true` with image blocks uploaded as attachments of the chat
  (POST /api/files) before the turn.
- **ACP fork and worktree (rows 1, 8).** ACP's `session/fork` is still unstable in the protocol; when it is stable,
  map it to POST .../fork. `/worktree` in ACP needs the merge / discard confirmation as a `session/request_permission`.
- **Background tasks in VS Code (row 2).** A "Background tasks" section in the chat view, fed by
  GET /api/chat/{id}/background-tasks, with the state in words and an icon and a Stop button (POST .../stop), as the
  web's background_tasks_section.js does; its strings in the extension's l10n.
- **Missing hook events (row 3).** PostToolUseFailure, PostCompact and SubagentStart, Claude Code's names, on the
  same runner (hook_events.py), each off until a project declares it.
