# carlegid-sdk examples

Four small programs, ready to run, in [examples/](examples/): run a task, stream its events, approve a permission
step, and run several tasks at once. Each is a complete script (`--help` lists its options) and a module whose
functions you can copy into your own code.

They talk to a running CarlEgid: this computer's engine by default, or the one in `CARLEGID_URL` (with
`CARLEGID_TOKEN` from another device). From a checkout nothing has to be installed; with the SDK installed
(`pip install ./integrations/python-client`) they work the same way.

```bash
python integrations/python-client/examples/run_task.py "Summarise README.md in five lines" --cwd ~/project
```

Every example is tested without an engine, against the in-memory engine of the repository's tests
(tests/clients/test_sdk_examples.py): no server, no model, no network.

## 1. Run a task

[examples/run_task.py](examples/run_task.py): one prompt in a new chat, then its answer and its numbers.

```python
from carlegid_sdk import CarlEgidOptions, ResultMessage, query

async def run_task(prompt, options=None):
    async for message in query(prompt, options):
        if isinstance(message, ResultMessage):         # always the last message of a turn
            return message

result = asyncio.run(run_task("Summarise README.md", CarlEgidOptions(cwd="~/project")))
print(result.result, result.conversation_id, result.num_turns, result.usage.output_tokens, result.duration_s)
```

- `cwd` makes the chat a coding chat on that folder; without it the chat has no code folder.
- The chat stays in CarlEgid's history: open it in the interface to see every step.
- `result.is_error` is true for an error or an interrupted turn (`result.error`, `result.interrupted`);
  `result.denied` lists the tools whose permission was refused.
- A permission request is left to you in CarlEgid's interface (the default `permission_fallback="ask"`); example 3
  answers them from the script.

## 2. Stream events

[examples/stream_events.py](examples/stream_events.py): every message of a turn as it arrives, and a follow-up turn
in the same chat.

```bash
python integrations/python-client/examples/stream_events.py "Read README.md" "Now list its setup steps"
```

```python
options = CarlEgidOptions(include_partial_messages=True)      # also a TextDelta for every streamed fragment
async with CarlEgidClient(options) as client:                 # one session = one chat
    for prompt in prompts:
        await client.query(prompt)
        async for message in client.receive_response():       # ends with the turn's ResultMessage
            if isinstance(message, TextDelta):
                print(message.text, end="", flush=True)
            elif isinstance(message, ToolUse):
                print(f"\n-> {message.name} {message.input}")
            elif isinstance(message, ToolResult):
                print(f"<- {message.name}: {'ok' if message.ok else 'failed'}")
```

The message types: `SystemMessage` (the chat in use), `TextDelta` (only with
`include_partial_messages`), `StatusMessage`, `ToolUse`, `ToolResult`, `PermissionRequest`, `AssistantMessage`
(a complete message), `ErrorMessage`, and last `ResultMessage`. Any other engine event arrives as `RawEvent`, so a
new kind of event never breaks a script; every message keeps the engine's event in `raw`.

`--stop-after N` shows `client.interrupt()`: called from another task, it stops the running turn, whose
`ResultMessage` then says `interrupted=True`.

## 3. Approve a permission step

[examples/approve_step.py](examples/approve_step.py): the script answers CarlEgid's permission dialogs with its
own rules.

```python
from carlegid_sdk import Allow, CarlEgidOptions, Deny

def can_use_tool(tool, arguments, context):            # a coroutine function works too
    if context.destructive:
        return "ask"                                   # deleting or overwriting your files: always yours
    if tool == "read_file":
        return Allow()                                 # allow_once; Allow(always=True): the rest of this chat
    if tool == "run_shell" and arguments.get("command", "").startswith("pytest"):
        return "allow"
    return Deny("not in this script's list")           # or "ask": the dialog waits for you in CarlEgid

options = CarlEgidOptions(cwd="~/project", can_use_tool=can_use_tool)
```

- Each `PermissionRequest` message carries the `decision` the script sent (`allow_once`, `allow_always`, `deny`, or
  `""` when it was left to you).
- Hard limits no script passes: a destructive request is never approved by a script (an "allow" becomes "ask"),
  and the protected paths, the sandbox, the network gate and the dialogs that always ask stay the engine's.
- A callback that raises denies the request at once (the engine is never left waiting) and the error reaches your
  script.
- `--unattended` (nobody watching): a destructive request is denied as well, so the turn never waits. Without a
  callback, `CarlEgidOptions(permission_fallback="deny")` or `Policy(otherwise="deny")` denies every dialog, and
  `allowed_tools=["Bash(pytest:*)", "Read(src/**)"]` gives the rules the engine applies by itself.

## 4. Batch

[examples/batch.py](examples/batch.py): several tasks at once, each in its own chat, at most `--parallel` running
together.

```bash
printf 'Summarise README.md\nList the TODO comments in src/\nExplain setup.py\n' > tasks.txt
python integrations/python-client/examples/batch.py tasks.txt --parallel 2 --cwd ~/project --report report.json
```

```python
async def run_one(prompt, options, limit):
    async with limit:                                  # an asyncio.Semaphore(parallel)
        async for message in query(prompt, options.copy()):   # its own query: its own chat
            if isinstance(message, ResultMessage):
                return message

limit = asyncio.Semaphore(2)
results = await asyncio.gather(*(run_one(p, options, limit) for p in prompts))
```

- One `query()` per task, so one chat per task in CarlEgid's history; the outcomes come back in the order of the
  prompts, with each chat's id, answer, steps, tokens and seconds.
- A task that fails (an error event, or an exception such as the engine going away) is recorded as failed and the
  others go on; the exit code is 1 when any failed.
- Nobody watches a batch: its dialogs are denied (`permission_fallback="deny"`). Give the tasks what they need with
  `--allow` rules, or reuse example 3's callback.
- Two or three at once is usually the most that helps on one GPU: the engine queues the model calls anyway.
- For the files of a folder there is `for_each_file(folder, pattern, prompt)` (skips the files already done), and
  `tonight(...)` hands a folder to the engine's own nightly batch jobs (the script may exit; see README.md).

## Testing your own script without CarlEgid

Every entry point takes a `transport`: any object with `request(method, path, body)` and `stream(path, body)`.
A fake one makes a script's tests run with no engine:

```python
class FakeEngine:
    def request(self, method, path, body=None):
        return {"version": "G:001.0001"} if path == "/api/version" else {}

    def stream(self, path, body):
        yield {"type": "conversation", "conversation": {"id": "c1"}}
        yield {"type": "token", "text": "42"}
        yield {"type": "done"}

result = asyncio.run(run_task("What is 6 * 7?", transport=FakeEngine()))
assert result.result == "42"
```

What the SDK promises not to change within a major version, and how versions are numbered: README.md,
"Versioning".
