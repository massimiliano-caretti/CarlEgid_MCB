# CarlEgid's tools inside LangGraph

A small LangGraph graph that answers questions about a project. Its model is a local Ollama model, and its tools are
CarlEgid's, reached through `carlegid mcp-serve` and `langchain-mcp-adapters`. CarlEgid's engine needs no change: the
graph is an MCP client like any other.

```
START -> think (the model) --tool calls--> tools (CarlEgid over MCP) --> think ... --no tool calls--> END
```

## What it shows

- **Coding tools**: `search_code`, `find_files`, `read_file`, `file_outline`, `git_status`, `git_diff`, `git_log` in
  the folder given with `--folder`.
- **Documents (RAG)**: `search_documents` over the folders CarlEgid has indexed, with its citations.
- **CarlEgid's permissions hold**: every call goes through the same path as a call in a CarlEgid chat, with the
  permission rules, the dialogs, the destructive and deletion guards, the audit log (agent label `mcp`) and the secret
  masking. `mcp-serve` offers only read-only tools unless `integrations.mcp_serve.allow_modifying` names more.
  `langchain-mcp-adapters` does not answer permission dialogs, so a call that would ask is refused. The tool node
  then hands the reason to the model as text, and the graph goes on.

## Run it

1. Start CarlEgid (its engine listens on 8780 by default) and make sure the `carlegid` command works
   (`scripts/install/install_cli.sh`).
2. Create a virtual environment for the example, not CarlEgid's own:

   ```
   python -m venv .venv
   .venv/bin/pip install -r requirements.txt
   ```

3. Ask a question:

   ```
   .venv/bin/python carlegid_graph.py --folder ~/my-project "Where is the retry logic and what does it do?"
   ```

   Options: `--model` (an Ollama model that calls tools, default `qwen3.5:9b`), `--engine` (CarlEgid's address),
   `--carlegid` (the path of the command when it is not on PATH).

## Changing it

- **More tools**: add their names to `WANTED_TOOLS`. A tool that changes files must also be named in
  `integrations.mcp_serve.allow_modifying` in CarlEgid's settings, and its calls still ask.
- **A CarlEgid agent as one node**: set `integrations.mcp_serve.ask_agent: true` and add `ask_agent` to
  `WANTED_TOOLS`. The graph can then hand a whole task to one of your custom agents and get its report back.
- **Another model**: replace `ChatOllama` with any LangChain chat model that supports `bind_tools`.

Not covered here, on purpose: checkpoints, resume and human-in-the-loop are LangGraph's own features and work as
documented there. CarlEgid's own graph API over its turns, recipes and tools, with checkpoints, resume and pauses
decided in CarlEgid's permission dialogs, is `carlegid_sdk.graph` (docs/GRAPH_API.md, PC-6.2).
