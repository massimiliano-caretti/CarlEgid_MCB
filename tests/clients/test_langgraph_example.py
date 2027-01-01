"""
The LangGraph example (integrations/langgraph-example, PC-6.1): it imports without LangGraph installed, asks only for
tools `carlegid mcp-serve` offers by default (read-only), and starts the server with the folder it is given.
LangGraph itself is not installed here: the graph runs only in the example's own virtual environment.
"""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path

from engine.integrations.mcp_server import DEFAULT_TOOLS

FOLDER = Path(__file__).resolve().parents[2] / "integrations" / "langgraph-example"


def _example():
    spec = importlib.util.spec_from_file_location("carlegid_graph", FOLDER / "carlegid_graph.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_example_asks_only_for_the_default_read_only_tools():
    example = _example()
    assert set(example.WANTED_TOOLS) <= set(DEFAULT_TOOLS)
    assert {"search_code", "read_file", "search_documents"} <= set(example.WANTED_TOOLS)   # coding and RAG


def test_the_server_is_carlegid_mcp_serve_over_stdio_in_the_given_folder(tmp_path):
    entry = _example().server_config(str(tmp_path), carlegid="/opt/carlegid", engine="https://127.0.0.1:8780")
    assert entry == {"carlegid": {"command": "/opt/carlegid", "transport": "stdio",
                                  "args": ["mcp-serve", "--folder", os.path.abspath(tmp_path),
                                           "--engine", "https://127.0.0.1:8780"]}}


def test_its_packages_and_readme():
    wanted = (FOLDER / "requirements.txt").read_text(encoding="utf-8")
    assert all(name in wanted for name in ("langgraph", "langchain-mcp-adapters", "langchain-ollama"))
    readme = (FOLDER / "README.md").read_text(encoding="utf-8")
    assert "carlegid mcp-serve" in readme and "allow_modifying" in readme and "refused" in readme
