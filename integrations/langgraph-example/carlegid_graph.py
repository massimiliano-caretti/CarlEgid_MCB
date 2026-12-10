"""
CarlEgid's tools inside a LangGraph graph (PC-6.1): a small graph whose model node is a local Ollama model and whose
tool node calls CarlEgid's coding and document (RAG) tools through `carlegid mcp-serve`, so every call goes through
CarlEgid's own permission path (rules, dialogs, destructive and deletion guards, audit log, secret masking).

    pip install -r requirements.txt          # in a virtual environment of its own, not CarlEgid's
    python carlegid_graph.py --folder ~/my-project "Where is the retry logic and what does it do?"

No engine code is involved beyond the MCP server: start CarlEgid first (the engine on its port, 8780 by default).
The graph is written out (model node -> tool node -> model node, until the model stops calling tools) rather than
built with a prebuilt agent, so each step can be changed. See README.md.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import shutil
from typing import Annotated, TypedDict

DEFAULT_MODEL = "qwen3.5:9b"                    # any Ollama model that supports tool calls
MAX_STEPS = 12                                  # model <-> tools rounds before the graph stops
# The read-only tools `carlegid mcp-serve` offers by default (engine/integrations/mcp_server.py DEFAULT_TOOLS)
WANTED_TOOLS = ("read_file", "list_directory", "find_files", "search_code", "file_outline", "git_status", "git_diff",
                "git_log", "search_documents")


def server_config(folder: str, carlegid: str | None = None, engine: str | None = None) -> dict:
    """The MultiServerMCPClient entry that starts `carlegid mcp-serve` over stdio in `folder`."""
    program = carlegid or shutil.which("carlegid") or "carlegid"
    args = ["mcp-serve", "--folder", os.path.abspath(os.path.expanduser(folder))]
    if engine:
        args += ["--engine", engine]
    return {"carlegid": {"command": program, "args": args, "transport": "stdio"}}


def build_graph(model, tools):
    """model node -> (tool calls?) tool node -> model node ...; ends when the model answers without tool calls."""
    from langgraph.graph import END, START, StateGraph
    from langgraph.graph.message import add_messages
    from langgraph.prebuilt import ToolNode

    class GraphState(TypedDict):
        messages: Annotated[list, add_messages]

    bound = model.bind_tools(tools)

    async def think(state: GraphState) -> dict:
        return {"messages": [await bound.ainvoke(state["messages"])]}

    def route(state: GraphState) -> str:
        last = state["messages"][-1]
        return "tools" if getattr(last, "tool_calls", None) else END

    graph = StateGraph(GraphState)
    graph.add_node("think", think)
    graph.add_node("tools", ToolNode(tools, handle_tool_errors=True))   # a refused call returns its reason as text
    graph.add_edge(START, "think")
    graph.add_conditional_edges("think", route, {"tools": "tools", END: END})
    graph.add_edge("tools", "think")
    return graph.compile()


async def main(question: str, folder: str, model_name: str, engine: str | None, carlegid: str | None) -> str:
    from langchain_mcp_adapters.client import MultiServerMCPClient
    from langchain_ollama import ChatOllama

    client = MultiServerMCPClient(server_config(folder, carlegid, engine))
    tools = [tool for tool in await client.get_tools() if tool.name in WANTED_TOOLS]
    if not tools:
        raise SystemExit("carlegid mcp-serve offered none of the expected tools: is CarlEgid's engine running?")
    graph = build_graph(ChatOllama(model=model_name, temperature=0), tools)
    system = ("You answer questions about the project in the current folder. Use the tools to look before you "
              "answer, cite file paths, and say plainly when a tool was refused.")
    result = await graph.ainvoke({"messages": [("system", system), ("user", question)]},
                                 {"recursion_limit": 2 * MAX_STEPS + 1})
    return str(result["messages"][-1].content)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="A LangGraph graph over CarlEgid's tools (carlegid mcp-serve)")
    parser.add_argument("question")
    parser.add_argument("--folder", default=".", help="the project the tools work in (default: here)")
    parser.add_argument("--model", default=DEFAULT_MODEL, help=f"Ollama model of the graph (default {DEFAULT_MODEL})")
    parser.add_argument("--engine", help="CarlEgid's engine address (default: from its settings)")
    parser.add_argument("--carlegid", help="path of the carlegid command (default: found on PATH)")
    options = parser.parse_args()
    print(asyncio.run(main(options.question, options.folder, options.model, options.engine, options.carlegid)))
