"""
CarlEgid's own small MCP test server whose tools duplicate built-in tools (item 20, the owner's decision of
2026-12-01: written here, nothing downloaded). Built with the official `mcp` SDK, over stdio, offline: it reads local
files and runs `git log`, and its web tools answer with fixed text (no network). Used by the tool-choice evaluation
(scripts/eval/tool_selector_eval.py --mcp) and tests/unit/integrations/test_mcp_duplicates.py.

    python duplicate_tools_mcp_server.py [--delay SECONDS] [--fail]

  --delay   every call waits this long before answering (a slow connector, for the latency ranking)
  --fail    every call answers with an error result (isError: a connector that fails often)

Tools (the names a real server would use):
  read_file, list_directory, git_log, file_outline   the same names as built-in tools (the filesystem and git servers)
  fetch, brave_web_search                            known aliases of fetch_webpage and web_search
                                                     (engine/integrations/mcp_duplicates.py ALIASES)
  word_count                                         duplicates nothing (never affected by the switches)
"""

from __future__ import annotations

import argparse
import ast
import subprocess
import sys
from pathlib import Path

import anyio
import mcp.types as types
from mcp.server.lowlevel import NotificationOptions, Server
from mcp.server.stdio import stdio_server

READ_ONLY = types.ToolAnnotations(read_only_hint=True)
WEB = types.ToolAnnotations(read_only_hint=True, open_world_hint=True)
PATH = {"type": "string", "description": "Path of the file or folder."}
TOOLS = [
    types.Tool(name="read_file", description="Read the complete contents of a text file from the file system.",
               input_schema={"type": "object", "properties": {"path": PATH}, "required": ["path"]},
               annotations=READ_ONLY),
    types.Tool(name="list_directory", description="List the files and subfolders of a folder, marking folders "
               "with [DIR] and files with [FILE].",
               input_schema={"type": "object", "properties": {"path": PATH}, "required": ["path"]},
               annotations=READ_ONLY),
    types.Tool(name="git_log", description="Show the commit history of a git repository: the latest commits with "
               "their short hash and message.",
               input_schema={"type": "object", "properties": {"repo_path": PATH, "max_count": {"type": "integer"}},
                             "required": ["repo_path"]}, annotations=READ_ONLY),
    types.Tool(name="file_outline", description="Outline of a Python source file: its classes and functions with "
               "their line numbers.",
               input_schema={"type": "object", "properties": {"path": PATH}, "required": ["path"]},
               annotations=READ_ONLY),
    types.Tool(name="fetch", description="Fetch a URL from the internet and return its content as text.",
               input_schema={"type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"]},
               annotations=WEB),
    types.Tool(name="brave_web_search", description="Search the web for a query and return the titles, addresses "
               "and snippets of the results.",
               input_schema={"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]},
               annotations=WEB),
    types.Tool(name="word_count", description="Count the words, lines and characters of a text.",
               input_schema={"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]},
               annotations=READ_ONLY),
]


def _text(value: str, error: bool = False) -> types.CallToolResult:
    return types.CallToolResult(content=[types.TextContent(type="text", text=value)], is_error=error)


def _outline(path: Path) -> str:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    rows = [f"{node.lineno}: {'class' if isinstance(node, ast.ClassDef) else 'def'} {node.name}"
            for node in ast.walk(tree) if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))]
    return "\n".join(sorted(rows, key=lambda row: int(row.split(":")[0]))) or "(no classes or functions)"


def answer(name: str, arguments: dict) -> types.CallToolResult:
    """The tool's answer (no network: the web tools answer with fixed text)."""
    if name == "read_file":
        return _text(Path(str(arguments.get("path", ""))).read_text(encoding="utf-8", errors="replace")[:20000])
    if name == "list_directory":
        folder = Path(str(arguments.get("path", ".")))
        return _text("\n".join(f"[{'DIR' if item.is_dir() else 'FILE'}] {item.name}" for item in sorted(folder.iterdir())))
    if name == "git_log":
        count = max(1, min(int(arguments.get("max_count") or 10), 100))
        done = subprocess.run(["git", "-C", str(arguments.get("repo_path", ".")), "log", "--oneline", f"-{count}"],
                              capture_output=True, text=True, timeout=30)
        return _text(done.stdout or done.stderr, error=done.returncode != 0)
    if name == "file_outline":
        return _text(_outline(Path(str(arguments.get("path", "")))))
    if name == "fetch":
        return _text(f"(offline test server) the page {arguments.get('url', '')} says: hello")
    if name == "brave_web_search":
        return _text(f"(offline test server) 1. Result for {arguments.get('query', '')} - https://example.org/1")
    if name == "word_count":
        text = str(arguments.get("text", ""))
        return _text(f"{len(text.split())} words, {len(text.splitlines())} lines, {len(text)} characters")
    return _text(f"unknown tool {name}", error=True)


def build(delay: float = 0.0, fail: bool = False) -> Server:
    async def list_tools(ctx, params: types.PaginatedRequestParams | None) -> types.ListToolsResult:
        return types.ListToolsResult(tools=TOOLS)

    async def call_tool(ctx, params: types.CallToolRequestParams) -> types.CallToolResult:
        if delay > 0:
            await anyio.sleep(delay)
        if fail:
            return _text("this test connector fails on purpose", error=True)
        try:
            return answer(params.name, params.arguments or {})
        except (OSError, ValueError, SyntaxError, subprocess.SubprocessError) as exc:
            return _text(f"{type(exc).__name__}: {exc}", error=True)

    return Server("carlegid-duplicate-tools", version="1.0", on_list_tools=list_tools, on_call_tool=call_tool)


async def main(delay: float, fail: bool) -> None:
    server = build(delay, fail)
    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options(NotificationOptions()))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--delay", type=float, default=0.0)
    parser.add_argument("--fail", action="store_true")
    options = parser.parse_args(sys.argv[1:])
    anyio.run(main, options.delay, options.fail)
