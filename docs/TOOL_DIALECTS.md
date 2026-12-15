# Tool dialects

A model fine-tuned inside an open coding harness (pi, OpenCode...) learned that harness's tool names, parameters,
result texts and prompt framing. A tool dialect shows such a model exactly that interface, while every call still runs
as CarlEgid's own tool. Code: `engine/tools/dialects/` (the dialects), `engine/agents/loop/dialect_hooks.py` (the
loop's door). The canonical tool model stays the one of docs/TOOL_MODEL.md: a dialect is a view at the wire, never a
second set of tools.

## Dual system

| `agent.tool_dialect_standard_only` | What a coding turn offers |
|---|---|
| `false` (default, "dual") | the dialect's standard tools in place of their CarlEgid counterparts, plus every CarlEgid tool that has no counterpart (run_tests, git_*, delegate_task...) under its own name |
| `true` ("standard only") | only the harness's default set (pi: read, bash, edit, write): the closest match to how the model was trained |

A core tool is never offered twice (no `read_file` next to `read`). A standard tool appears only when a CarlEgid tool
it runs through is offered in the turn, so plan mode, the computer access switch, a custom agent's allowlist, the
remote workspace swap and `find_tools` restrict it exactly as before.

## Settings (`settings.agent`, `engine/core/settings/agent_tool_dialects.py`)

| Setting | Default | Meaning |
|---|---|---|
| `tool_dialect` | `carlegid` | `carlegid` = CarlEgid's tools, every request byte-identical to before; `pi`; `opencode`; `auto` = the dialect `tool_dialect_models` gives the loaded model (owner decision 22/11: off until an A/B) |
| `tool_dialect_models` | `*pi-adapted*`, `*qwen3.8:27b-pi` -> pi; `*qwen3.8:27b-opencode` -> opencode | model name pattern (case-insensitive glob) -> dialect, first match wins; no match = carlegid (e.g. `qwen3.8:27b-hermes`, `qwen3.8:27b`) |
| `tool_dialect_standard_only` | `false` | the table above |
| `tool_dialect_thinking` | `true` | apply the dialect's thinking (pi: off, how pi-adapted fine-tunes were trained) |

Only coding turns use a dialect; conversation turns keep CarlEgid's tools.

## How it works

CarlEgid keeps ONE canonical form of every call and result: its own tool names, arguments and result texts. The
transcript, the database, the interface, the permission path and every name-keyed part of the loop (snapshots, edit
tracking, verification, virtual context, audit) see only that. The dialect acts at four points:

1. **Tool list** (`prompting._tool_schemas` -> `DialectView.schemas`): standard definitions in place of their targets.
2. **Calls in** (`model_call._call_model` -> `dialect_hooks.inbound`): right after the model answered, a call by a
   standard name (native, or written in the text in any format `tool_call_repair` reads: the Qwen XML
   `<tool_call><function=read><parameter=path>...` included) becomes the CarlEgid call, BEFORE the argument check,
   the permissions, the hooks or the tool see it. There is no second execution path: a standard tool has no `run()`.
3. **History out** (`prompting._step_messages` -> `DialectView.outbound`): the last step before a request leaves, the
   stored calls are shown with the standard names and arguments (`to_dialect`) and their results in the harness's
   text (`render`). Deterministic: the same history renders the same bytes at every step (prompt cache).
4. **Texts** (`prompt_parts`, `add_note`): the harness framing (preamble, `<tools>`, `<rules>`, `<cwd>`) on top of
   CarlEgid's system prompt; CarlEgid's tool and parameter names in the prompt, the turn note, step notes and error
   results rewritten to the standard ones (`read_file` -> `read`, `old_text` -> `oldText`). File contents and command
   outputs are never rewritten.

Renderers start from CarlEgid's real result texts (`carlegid_results.py`); a text in a shape they do not know (a
folded result, a PDF, a new format) is shown unchanged, never guessed. `tests/unit/tools/dialects/test_dialect_results.py`
renders the results of the real tools, so a changed CarlEgid format shows up there.

## The pi dialect (`pi.py`)

Source: `@earendil-works/pi-coding-agent` (MIT), `dist/core/tools/*.js` and `system-prompt.js`. Names, parameter names,
types and required lists are exact; descriptions and prompt lines are CarlEgid's wording of the same facts.

| pi tool | CarlEgid tool | Arguments |
|---|---|---|
| `read{path, offset?, limit?}` | read_file | offset (1-based) -> start_line, limit -> max_lines |
| `bash{command, timeout?}` | run_shell | timeout seconds -> timeout_s (rounded up, 5-3600) |
| `edit{path, edits[{oldText,newText}]}` | multi_edit (edit_file when only it is offered and the call holds one edit) | also the JSON-string, single-object and top-level oldText/newText forms pi accepts |
| `write{path, content}` | write_file | - |
| `grep{pattern, path?, glob?, ignoreCase?, literal?, context?, limit?}` | search_code | literal -> escaped regex, limit -> options `limit=` (max 400) |
| `find{pattern, path?, limit?}` | find_files | a pattern without `/` searches at any depth (`**/`) |
| `ls{path?, limit?}` | list_directory | no path = the current folder |

Results: read = the plain file text, `[Showing lines a-b of N. Use offset=K to continue.]` / `[M more lines in file.
Use offset=K to continue.]`; bash = the output or `(no output)`, `Command exited with code N` when not 0; edit =
`Successfully replaced N block(s) in PATH.`; write = `Successfully wrote to PATH`; grep = `path:line: text`, `No
matches found`, the limit notice; find = the paths or `No files found matching pattern`; ls = sorted names, folders
with `/`, `(empty directory)`. Edit and write results keep CarlEgid's lint / formatter problems after the pi line (the
"no errors" line, the numbered excerpt and the diff are left out).

### Fidelity gaps against the real pi

- CarlEgid's safety rules stay: an unread file cannot be edited (`agent.edit_matching: exact`), writes outside the
  project are refused, commands run in CarlEgid's sandbox with its approvals; the texts of these refusals are CarlEgid's
  (tool names rewritten).
- read without `limit` shows CarlEgid's context-sized page (120-500 lines), not pi's 2000 lines / 50KB; the note tells
  the model how to continue. Images and PDFs come back as CarlEgid reads them.
- bash: CarlEgid's output limits and truncation notes, not pi's "last 2000 lines, full output in a temp file".
- edit: CarlEgid applies the edits in order (multi_edit); pi matches each against the original file. They differ only
  when a newText creates text a later oldText matches.
- grep shows at most CarlEgid's 400 matches; its default limit is 100 as pi's. find shows at most 200 files and ls
  500 entries; `limit` of find / ls is not passed on (CarlEgid has no such argument), the default notices are used.
  CarlEgid's listing hides dot folders (pi includes dotfiles).
- The system prompt is the pi framing followed by CarlEgid's own (rewritten) prompt, not pi's prompt alone; CarlEgid
  tools without a counterpart keep their names in dual mode. In "standard only" mode CarlEgid's prompt may still
  mention a CarlEgid-only tool.
- `constrained_recovery` (X1, off by default) re-asks a call against the CarlEgid schema.

## The OpenCode dialect (`opencode.py`)

Checked against the tool definitions inside the OpenCode 1.19.6 binary (npm `opencode-ai`): names, parameter names,
JSON types, required lists and result texts.

| OpenCode tool | CarlEgid tool | Arguments |
|---|---|---|
| `bash{command, timeout?, workdir?}` | run_shell | timeout in milliseconds -> timeout_s (rounded up, 5-3600), workdir -> cwd |
| `read{filePath, offset?, limit?}` | read_file | offset is 1-based; offset / limit are integers |
| `write{content, filePath}` | write_file | OpenCode lists content first |
| `edit{filePath, oldString, newString, replaceAll?}` | edit_file | - |
| `grep{pattern, path?, include?}` | search_code | include -> glob, limit 100 as OpenCode |
| `glob{pattern, path?}` | find_files | a bare pattern searches at any depth |

Results: read = `<path>`, `<type>file</type>`, `<content>` with `N: line` rows and `(Showing lines a-b of N. Use
offset=K to continue.)` or `(End of file - total N lines)`; bash = the output alone or `(no output)` (OpenCode shows no
exit code), CarlEgid's notes in `<shell_metadata>`; edit `Edit applied successfully.`; write `Wrote file
successfully.` (CarlEgid's lint problems follow, where OpenCode puts its LSP errors); grep `Found N matches` with
`path:` and `  Line N: text` rows, the "more matches" / truncation lines at 100; glob the paths joined to the folder
searched; `No files found`.

Gaps: OpenCode has no listing tool (its read lists a folder; CarlEgid's read_file of a folder answers as CarlEgid does)
and the dual mode keeps CarlEgid's list_directory under its own name; its read shows the absolute path, the dialect
the path as the model gave it; grep's paths are CarlEgid's relative ones (OpenCode: absolute); OpenCode's apply_patch
({patchText}, "*** Begin Patch" format) is not a standard tool, and CarlEgid's apply_patch ({patch}, unified diff)
keeps the same name, so a call with patchText is refused by the argument check with the expected shape.

## The lean set (`lean.py`, the lean coding mode)

Not a harness to imitate and not in `DIALECTS`: the tool set of the lean coding mode (`agent.coding_lean_mode`,
G2.1 of `docs/documenti_di_piano/PLAN_CODING_BEAT_OPENHANDS.md`, `engine/agents/loop/lean_mode.py`), chosen by the turn, never by
`agent.tool_dialect`, always standard-only, with no framing note.

| Lean tool | CarlEgid tool | Arguments |
|---|---|---|
| `terminal{command, timeout?}` | shell_session (run_shell when it is the only one) | the persistent shell: cd and variables stay |
| `editor{command: view, path, view_range?}` | read_file / list_directory | view_range [a, b] -> start_line, max_lines; [a, -1] to the end; a folder is listed |
| `editor{command: create, path, file_text}` | write_file | - |
| `editor{command: str_replace, path, old_str, new_str}` | edit_file | old_str / new_str are old_text / new_text |
| `editor{command: insert, path, insert_line, new_str}` | edit_file | rewritten before the call as a str_replace anchored on the line |
| `editor{command: undo, path}` | undo_changes | the turn's file changes, from its restore point |
| `finish{message}` | (none) | ends the turn: the message is the answer, CarlEgid's final checks still run |

Every call still runs through CarlEgid's tool (protected paths and the request's protections, the snapshot, the
write-time syntax refusal, read-before-edit, the final gate); the results are CarlEgid's (the shell's head + tail with
the full log saved, the numbered lines around an edit).

## Adding a dialect

1. A module in `engine/tools/dialects/` with one `StandardTool` per harness tool: its exact `ToolDefinition` (copy
   names, parameter names, types and required lists from the harness's sources; write the descriptions in CarlEgid's
   words), its `targets`, `to_carlegid`, `to_dialect` and `render` (start from `carlegid_results.py`; pass an unknown
   text through), its prompt `snippet` and `guidelines`, `default` for the harness's default active set.
2. A `Dialect` with the preamble, rules, vocabulary (CarlEgid parameter words -> the harness's) and thinking.
3. Register it in `DIALECTS` (`__init__.py`) and, if a model name identifies it, in `DEFAULT_MODEL_DIALECTS` and the
   `tool_dialect_models` default.
4. Tests: the schema reference table of `test_dialect_schemas.py`, translations and real renders in
   `test_dialect_results.py`.

The `/v1` OpenAI-compatible endpoints and `carlegid mcp-serve` keep CarlEgid's own tools: a client there brings its own
harness, so a dialect is not exposed there.
