"""Arguments of the `carlegid` command: the sub-commands and their options (carlegid_cli/app.py runs them)."""

from __future__ import annotations

import argparse

from carlegid_cli import __version__
from carlegid_cli.headless import add_arguments as add_headless_arguments
from carlegid_cli.launch import add_parsers as add_launch_parsers
from carlegid_cli.session_commands import add_arguments as add_session_arguments

EFFORTS = ("auto", "fast", "normal", "deep", "heavy")      # the engine's (engine/api/compat/common.py)


# --------------------------------------------------------------------------- #
# Parser
# --------------------------------------------------------------------------- #

def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--model", help="model to use (default: the engine's; 'auto' = CarlEgid chooses)")
    common.add_argument("--effort", choices=EFFORTS, default="normal", help="reasoning effort (default: normal)")
    common.add_argument("--chat", metavar="ID", help="continue the chat with this id")
    common.add_argument("--continue", "-c", dest="continue_last", action="store_true",
                        help="continue the last chat used from the CLI")
    common.add_argument("--new", action="store_true", help="always start a new chat (default)")
    common.add_argument("--project", metavar="NAME|PATH", help="code folder of this computer or CarlEgid project")
    common.add_argument("--json", action="store_true", help="print the raw engine events as JSON lines")
    common.add_argument("--engine", metavar="URL", help="engine address (default: from config/settings.yaml)")
    common.add_argument("--yes", "-y", action="store_true", help="approve every permission request automatically")
    common.add_argument("--lang", metavar="CODE", help="answer language and translation of the engine messages (e.g. it)")
    common.add_argument("--agent", metavar="NAME", help="a custom agent of CarlEgid answers (its file in the agents "
                        "folder; the same as starting the message with @NAME)")
    add_headless_arguments(common)                 # --allowed-tools, --permission-mode, --output-format... (headless.py)
    add_session_arguments(common)                  # --fork-session, --worktree (session_commands.py)

    parser = argparse.ArgumentParser(prog="carlegid", description="CarlEgid in the terminal.",
                                     epilog="Exit codes: 0 ok, 1 error, 2 permission denied (or a usage error), 3 review found a "
                                            "confirmed high finding.")
    parser.add_argument("--version", action="version", version=f"carlegid {__version__}")
    commands = parser.add_subparsers(dest="command",
                                     metavar="{ask,chat,run,batch,review,replay,doctor,monitor,desktop,connect,acp,mcp-serve,start,"
                                            "stop,open,status,login,logout,train,export,list-checkpoints}")
    ask = commands.add_parser("ask", parents=[common], help="one question, answer on stdout",
                              description='One question. Use "-" to attach stdin: cat log | carlegid ask - "explain"')
    ask.add_argument("prompt", nargs="*", help='the question ("-" first = read stdin as context)')
    commands.add_parser("chat", parents=[common], help="interactive chat (REPL)")
    run = commands.add_parser("run", parents=[common], help="coding task in a project, a recipe, or chat with a model",
                              description="carlegid run --project PATH \"task\": a coding task; --recipe FILE: a "
                                          "recipe; carlegid run MODEL [question] (no --project / --recipe): chat "
                                          "with that local model, which is downloaded only after you type yes to "
                                          "its size and licence.")
    run.add_argument("prompt", nargs="*", help='the task ("-" first = read stdin as context), or MODEL [question]')
    for command in (ask, run):
        command.add_argument("--image", metavar="FILE", action="append",
                             help="attach an image (or another file) to the message; repeatable")
        command.add_argument("--output-schema", metavar="FILE",
                             help="print the final answer as JSON following this JSON schema (only the JSON on stdout)")
    from carlegid_cli.batch import add_parser as add_batch_parser
    add_batch_parser(commands)                     # many coding tasks in parallel (carlegid_cli/batch.py)
    from carlegid_cli.project import add_parser as add_project_parser
    add_project_parser(commands)                   # one project, several agents (carlegid_cli/project.py)
    from carlegid_cli.delivery import add_parser as add_delivery_parser
    add_delivery_parser(commands)                  # what a coding turn delivered (carlegid_cli/delivery.py)
    from carlegid_cli.replay import add_parser as add_replay_parser
    add_replay_parser(commands)                    # redo a request and compare; the regression suite (replay.py)
    from carlegid_cli.review import add_parser as add_review_parser
    add_review_parser(commands)
    add_launch_parsers(commands)
    from carlegid_cli.connectors import add_parsers as add_connector_parsers
    add_connector_parsers(commands)
    from carlegid_cli.training import add_parsers as add_training_parsers
    add_training_parsers(commands)
    doctor =commands.add_parser("doctor", help="health checks of CarlEgid (deterministic, no model used)",
                                 description="Checks the engine, Ollama, models, GPU, sandbox, ports, disk, language "
                                             "servers, MCP connectors and a project's toolchains, tests, linters and git.")
    doctor.add_argument("--engine", metavar="URL", help="engine address (default: from config/settings.yaml)")
    doctor.add_argument("--project", dest="project_path", metavar="PATH", help="also check this project folder")
    doctor.add_argument("--mcp", action="store_true", help="also a test start of every MCP connector (slower)")
    doctor.add_argument("--json", action="store_true", help="print the raw report as JSON")
    doctor.add_argument("--bundle", metavar="FILE", help="save the support bundle (secrets redacted) to FILE")
    doctor.add_argument("--lang", metavar="CODE", help="language of the check texts (e.g. it)")
    from carlegid_cli.monitor import add_parser as add_monitor_parser
    add_monitor_parser(commands)                   # the live monitor (carlegid_cli/monitor.py)
    from carlegid_cli.desktop import add_parser as add_desktop_parser
    add_desktop_parser(commands)                   # the chat's desktop session (carlegid_cli/desktop.py, DESK-14)
    from carlegid_cli.connect import add_parser as add_connect_parser
    add_connect_parser(commands)                   # the coding clients and their check (carlegid_cli/connect.py)
    acp = commands.add_parser("acp", help="Agent Client Protocol server on stdio (Zed, JetBrains, Neovim, Emacs)",
                              description="Runs CarlEgid as an ACP agent: the editor starts `carlegid acp` and talks "
                                          "JSON-RPC on stdin/stdout. Permission requests are answered in the editor.")
    acp.add_argument("--engine", metavar="URL", help="engine address (default: from config/settings.yaml)")
    from carlegid_cli.remote_folder import add_arguments as add_remote_arguments
    add_remote_arguments(acp)                      # every new session on a folder of another computer (PC-3.3)
    mcp = commands.add_parser("mcp-serve",
                              help="MCP server (stdio, or --http): a subset of CarlEgid's tools for MCP clients",
                              description="Offers CarlEgid's tools (integrations.mcp_serve in settings.yaml; default a "
                                          "read-only set) to an MCP client that starts `carlegid mcp-serve`. Every "
                                          "call keeps CarlEgid's permissions; dialogs are asked to the client. "
                                          "With integrations.mcp_serve.ask_agent on, also ask_agent(agent, task): "
                                          "one of CarlEgid's domain agents, whose actions needing a confirmation "
                                          "are refused.")
    mcp.add_argument("--engine", metavar="URL", help="engine address (default: from config/settings.yaml)")
    mcp.add_argument("--folder", metavar="PATH", help="folder the tools work in (default: the current folder)")
    mcp.add_argument("--http", nargs="?", const="", default=None, metavar="HOST:PORT",
                     help="serve the Streamable HTTP transport instead of stdio (needs integrations.mcp_serve.http: "
                          "true; default address from settings, 127.0.0.1:8789; every request needs an API key)")
    run.add_argument("--recipe", metavar="FILE", help="run a recipe (YAML, goose-compatible subset)")
    run.add_argument("--params", metavar="KEY=VALUE", nargs="+", action="append",
                     help="recipe parameters (repeatable): --params days=7 audience=managers")
    return parser
