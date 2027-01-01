---
name: build-mcp-server
description: "Builds an MCP server that gives an assistant new tools: few clear tools, input checks, permissions, tests with a real client. Use when the user wants an MCP server, a connector or new tools for an assistant."
when_to_use: "The user wants an MCP server, a connector or new tools for an assistant."
license: "Apache-2.0"
compatibility: "Written for CarlEgid's tools; the steps hold for any agent with files, a shell and a browser."
user-invocable: false
metadata:
  carlegid-trial: "true"
  carlegid-examples: |
    build an MCP server
    create a connector with new tools
    scrivi un server MCP con due strumenti
    aggiungi un connettore MCP per il mio database
    Scrivi in Python un server MCP che permetta agli assistenti di cercare nel mio catalogo di libri in csv
    Write an MCP server with a tool that reads our bookings file and one that adds a booking
    wrap our search service so that language models can call it
    voglio dare all'assistente uno strumento per interrogare i miei dati
    Give Claude a way to read and update our ticket list through a small server
    Vorrei poter chiedere all'intelligenza artificiale le scorte in magazzino: prepara lo strumento che le legge dal database e gliele passa
---

# An MCP server

1. Does it exist already? `find_mcp_servers`. A good one, maintained and with a clear licence, beats a new one: propose
   it (add_mcp_server asks the user).
2. Write 3-5 sentences that a user would really say to the assistant. The tools come from those, not from the list of
   the API's functions: "find a customer's open orders", not get, list and filter. Two to eight tools in all.
3. For each tool:
   - name verb_object, unique, in English;
   - description: what it does, when to use it, what it returns, in two or three sentences: the model reads only this;
   - typed inputs with limits, choices as an enum, few of them required, an example of the format;
   - a result that is short, with the identifiers needed for the next call; long lists in pages;
   - `readOnlyHint`, `destructiveHint`, `idempotentHint` set truthfully.
4. Use the official SDK (Python `mcp` with FastMCP, or TypeScript `@modelcontextprotocol/sdk`) in its present version: read
   its README, not memory. Transport stdio for a local program, Streamable HTTP for a remote one.
   With stdio nothing but the protocol goes to standard output: logs to standard error.
5. Safety: check every input again in the server; SQL with parameters, read-only unless writing was asked; paths kept
   inside one folder; times limited; secrets from the environment, never in code, results or logs. Listen on 127.0.0.1;
   anything remote needs authentication.
6. An error is an answer: `isError` with what was wrong and what to try. Never a trace of the code, never an empty
   result that looks like "nothing found".
7. Test twice: the functions with unit tests (right, wrong, empty, too large); then the real protocol with a client
   script that lists the tools and calls each one.
8. README: what it does, installation, the configuration to paste, tools, permissions. In CarlEgid it is added from the
   connectors page; its tools then ask for permission like the others.

Done when: a real client called every tool, right and wrong, and one of the sentences of step 2 works from the chat.

A tool named here that is not in your list: `find_tools` with its name.
