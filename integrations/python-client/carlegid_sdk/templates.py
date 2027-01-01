"""
The files `carlegid-sdk tool new` writes (scaffold.py): an MCP server skeleton, its test and its instructions, for
Python (standard library + carlegid_sdk.tools, nothing to install) and TypeScript (the official MCP library,
@modelcontextprotocol/sdk, listed in package.json and NOT installed: the owner runs the install command).

Placeholders: {name} the tool's name, {title} its name in words, {sdk_folder} the folder holding carlegid_sdk,
{version} the SDK's version. Every other brace of a template is doubled ({{ }}), as str.format wants.
"""

from __future__ import annotations

# --------------------------------------------------------------------------- #
# Python: an MCP server over stdio with carlegid_sdk.tools (standard library only)
# --------------------------------------------------------------------------- #

PYTHON_SERVER = '''"""
{name}: an own tool of CarlEgid, an MCP server over stdio (made with `carlegid-sdk tool new`, carlegid-sdk {version}).

Add tools with @tool(name, description, input schema): the function receives the arguments dict and returns text,
a JSON-able value or an MCP result {{"content": [...]}}; an exception becomes an error result the agent reads.
CarlEgid starts this program when one of its tools is first called (`carlegid-sdk tool register`), every call asks
the owner's permission like any MCP tool, and a failure here cannot break the engine (its own process).
Nothing but MCP messages may be written on stdout: print diagnostics to stderr.
"""

from __future__ import annotations

import sys

try:
    from carlegid_sdk.tools import create_mcp_server, tool
except ImportError:                                   # carlegid-sdk not installed: the folder it was made from
    sys.path.insert(0, {sdk_folder!r})
    from carlegid_sdk.tools import create_mcp_server, tool


@tool("greet", "Greet someone by name (an example: replace it with your own tool)", {{"name": str}})
def greet(args: dict) -> str:
    name = str(args.get("name") or "").strip()
    if not name:
        raise ValueError("a name is needed")
    return f"Hello, {{name}}!"


server = create_mcp_server({name!r}, [greet], version="0.1.0")

if __name__ == "__main__":
    server.serve_stdio()
'''

PYTHON_TEST = '''"""
Tests of {name} (standard library only): python -m unittest discover -s . -p "test_*.py"
  - the tools answer through the MCP messages CarlEgid sends (tools/list, tools/call);
  - the program itself speaks MCP over stdio (initialize, then tools/list), as CarlEgid starts it.
"""

from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from server import server  # noqa: E402


def rpc(method: str, params: dict | None = None, ident: int = 1) -> dict:
    return server.handle({{"jsonrpc": "2.0", "id": ident, "method": method, "params": params or {{}}}})


class ToolTests(unittest.TestCase):
    def test_lists_its_tools(self):
        names = [item["name"] for item in rpc("tools/list")["result"]["tools"]]
        self.assertIn("greet", names)

    def test_a_call_answers(self):
        result = rpc("tools/call", {{"name": "greet", "arguments": {{"name": "Ada"}}}})["result"]
        self.assertFalse(result["isError"])
        self.assertEqual(result["content"][0]["text"], "Hello, Ada!")

    def test_a_failure_is_an_error_result(self):
        result = rpc("tools/call", {{"name": "greet", "arguments": {{}}}})["result"]
        self.assertTrue(result["isError"])

    def test_stdio_round_trip(self):
        lines = [{{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {{"protocolVersion": "2025-06-18"}}}},
                 {{"jsonrpc": "2.0", "method": "notifications/initialized"}},
                 {{"jsonrpc": "2.0", "id": 2, "method": "tools/list"}}]
        given = "".join(json.dumps(line) + "\\n" for line in lines)
        done = subprocess.run([sys.executable, str(HERE / "server.py")], input=given, capture_output=True,
                              text=True, timeout=60, check=True)
        answers = [json.loads(line) for line in done.stdout.splitlines()]
        self.assertEqual([answer["id"] for answer in answers], [1, 2])
        self.assertEqual(answers[0]["result"]["serverInfo"]["name"], {name!r})
        self.assertIn("greet", [item["name"] for item in answers[1]["result"]["tools"]])


if __name__ == "__main__":
    unittest.main()
'''

PYTHON_README = '''# {name}

An own tool of CarlEgid: an MCP server over stdio, in Python (standard library + carlegid_sdk.tools, nothing to
install). Made with `carlegid-sdk tool new {name} --lang python` (carlegid-sdk {version}).

- `server.py`: the tools (`@tool(name, description, input schema)`); replace the example `greet`;
- `test_server.py`: the tests, `python -m unittest discover -s . -p "test_*.py"`;
- `carlegid-tool.json`: how CarlEgid starts it (read by `carlegid-sdk tool register`).

## Register it in CarlEgid

```bash
carlegid-sdk tool register {name} --project ~/my-project     # its tools in the chats of that code folder
```

This writes the server into the project's `.mcp.json` (Claude Code's format) and records the owner's approval of
that list through the engine (the same approval the chat's dialog asks). Every call of its tools asks permission
like any MCP tool; they are named `mcp__<connector>__<tool>`. Changing `.mcp.json` asks the approval again.
'''

# --------------------------------------------------------------------------- #
# TypeScript: an MCP server over stdio with the official library (installed by the owner, never by the SDK)
# --------------------------------------------------------------------------- #

TS_PACKAGE = '''{{
  "name": "{name}",
  "version": "0.1.0",
  "private": true,
  "description": "An own tool of CarlEgid: an MCP server over stdio (carlegid-sdk tool new, carlegid-sdk {version})",
  "type": "module",
  "scripts": {{
    "build": "tsc -p tsconfig.json",
    "start": "node dist/src/server.js",
    "test": "tsc -p tsconfig.json && node --test dist/test/"
  }},
  "dependencies": {{
    "@modelcontextprotocol/sdk": "^1.17.0",
    "zod": "^3.25.0"
  }},
  "devDependencies": {{
    "@types/node": "^22.0.0",
    "typescript": "^5.6.0"
  }}
}}
'''

TS_CONFIG = '''{{
  "compilerOptions": {{
    "target": "ES2022",
    "module": "NodeNext",
    "moduleResolution": "NodeNext",
    "outDir": "dist",
    "rootDir": ".",
    "strict": true,
    "esModuleInterop": true,
    "skipLibCheck": true
  }},
  "include": ["src", "test"]
}}
'''

TS_TOOLS = '''// The tools' own logic, kept apart from the MCP plumbing so it can be tested directly. Replace the example.

export function greet(name: string): string {{
  const clean = name.trim();
  if (!clean) {{
    throw new Error("a name is needed");
  }}
  return `Hello, ${{clean}}!`;
}}
'''

TS_SERVER = '''// {name}: an own tool of CarlEgid, an MCP server over stdio (carlegid-sdk tool new, carlegid-sdk {version}).
// CarlEgid starts it when one of its tools is first called (`carlegid-sdk tool register`); every call asks the
// owner's permission like any MCP tool. Nothing but MCP messages may go to stdout: log with console.error.

import {{ McpServer }} from "@modelcontextprotocol/sdk/server/mcp.js";
import {{ StdioServerTransport }} from "@modelcontextprotocol/sdk/server/stdio.js";
import {{ z }} from "zod";

import {{ greet }} from "./tools.js";

const server = new McpServer({{ name: "{name}", version: "0.1.0" }});

server.registerTool(
  "greet",
  {{
    description: "Greet someone by name (an example: replace it with your own tool)",
    inputSchema: {{ name: z.string() }},
  }},
  async ({{ name }}) => {{
    try {{
      return {{ content: [{{ type: "text", text: greet(name) }}] }};
    }} catch (error) {{
      return {{ content: [{{ type: "text", text: String(error) }}], isError: true }};
    }}
  }},
);

await server.connect(new StdioServerTransport());
'''

TS_TEST = '''// Tests of {name} (node's own test runner): npm test
//   - the tool's logic, called directly;
//   - the built server speaks MCP over stdio (initialize, then tools/list), as CarlEgid starts it.

import assert from "node:assert/strict";
import {{ spawn }} from "node:child_process";
import {{ fileURLToPath }} from "node:url";
import {{ test }} from "node:test";

import {{ greet }} from "../src/tools.js";

test("greet answers", () => {{
  assert.equal(greet("Ada"), "Hello, Ada!");
  assert.throws(() => greet("  "));
}});

test("stdio round trip", async () => {{
  const server = fileURLToPath(new URL("../src/server.js", import.meta.url));
  const child = spawn(process.execPath, [server], {{ stdio: ["pipe", "pipe", "inherit"] }});
  const lines: string[] = [];
  let buffer = "";
  const listed = new Promise<void>((resolve) => {{
    child.stdout.on("data", (chunk: Buffer) => {{
      buffer += chunk.toString("utf8");
      let end: number;
      while ((end = buffer.indexOf("\\n")) >= 0) {{
        lines.push(buffer.slice(0, end));
        buffer = buffer.slice(end + 1);
        if (lines.length === 2) resolve();
      }}
    }});
  }});
  const send = (message: object) => child.stdin.write(JSON.stringify(message) + "\\n");
  send({{ jsonrpc: "2.0", id: 1, method: "initialize",
         params: {{ protocolVersion: "2025-06-18", capabilities: {{}}, clientInfo: {{ name: "test", version: "1" }} }} }});
  send({{ jsonrpc: "2.0", method: "notifications/initialized" }});
  send({{ jsonrpc: "2.0", id: 2, method: "tools/list" }});
  await listed;
  child.kill();
  const tools = JSON.parse(lines[1]).result.tools.map((tool: {{ name: string }}) => tool.name);
  assert.ok(tools.includes("greet"));
}});
'''

TS_README = '''# {name}

An own tool of CarlEgid: an MCP server over stdio, in TypeScript with the official MCP library. Made with
`carlegid-sdk tool new {name} --lang typescript` (carlegid-sdk {version}).

- `src/tools.ts`: the tools' logic; `src/server.ts`: their MCP declarations (replace the example `greet`);
- `test/server.test.ts`: the tests (node's own runner);
- `carlegid-tool.json`: how CarlEgid starts it (read by `carlegid-sdk tool register`).

## Install (the owner's choice: it downloads packages)

`package.json` lists `@modelcontextprotocol/sdk` and `zod` (and TypeScript for the build); nothing was installed.

```bash
cd {name} && npm install && npm test        # downloads the packages into node_modules/, builds, runs the tests
```

## Register it in CarlEgid

```bash
carlegid-sdk tool register {name} --project ~/my-project     # after the build: its tools in that code folder's chats
```

This writes the server into the project's `.mcp.json` (Claude Code's format) and records the owner's approval of
that list through the engine. Every call of its tools asks permission like any MCP tool.
'''

TS_GITIGNORE = '''node_modules/
dist/
'''
