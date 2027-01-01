"""
CarlEgid terminal client (`carlegid` command).

    carlegid ask "question"              one turn, answer streamed to stdout
    carlegid chat                        interactive REPL with slash commands
    carlegid run --project PATH "task"   coding task in a folder of this computer
    carlegid doctor                      deterministic health checks (no model used)
    carlegid acp                         Agent Client Protocol server on stdio (Zed, JetBrains, Neovim, Emacs)
    carlegid mcp-serve                   MCP server on stdio: a chosen subset of CarlEgid's tools for MCP clients
    carlegid run --recipe FILE --params k=v   a recipe (turns, sandboxed checks, retries) run by the engine
    carlegid run MODEL [question]        chat with a local model (a download only after a typed yes)
    carlegid start [AGENT]               start CarlEgid, or an installed coding agent on its endpoint
    carlegid train | export | list-checkpoints   fine-tuning through the running engine's Training routes

Headless flags of ask / run / chat (carlegid_cli/headless.py, docs/CLIENTS.md "Scripts and CI"): --allowed-tools,
--disallowed-tools, --permission-mode, --system-prompt, --append-system-prompt, --max-turns, --cwd, --resume,
--output-format text | json | stream-json. Exit codes: 0 ok, 1 error, 2 permission denied or usage error.
Session flags and the chat's session commands (carlegid_cli/session_commands.py): --fork-session, --worktree;
/fork, /commands, /<name>, /worktree, /rewind, /compact, /tasks.

Only the standard library is used: the CLI talks to the engine over HTTP (/api/chat, SSE)
exactly like the VS Code extension, so the engine treats it as the owner at this computer.
"""

__version__ = "1.0.0"
