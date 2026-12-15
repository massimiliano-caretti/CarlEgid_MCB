"""
The machine kernel of a CodiCEBook (engine/tools/code/notebook_kernel.py), run in the agent's environment and inside
the sandbox plan, never in the engine: it starts ipykernel through jupyter_client (both live in the agent's
environment, not in the engine's) and relays the Jupyter protocol to the engine as JSON lines. The kernel is its
child, in the same sandbox: the protocol's sockets are Unix sockets in a private temporary folder, so they work in a
sandbox without network.

    python notebook_kernel.py <working folder> <stream cap in characters> [<kernel spec, JSON>]

The kernel spec (Julia, R: engine/tools/code/notebook_languages.py builds it from the settings, never from a user's
kernelspec) gives {name, language, display_name, argv, env, interrupt_mode, package, version}; "{private}" in its env
stands for this helper's private temporary folder. Without it the kernel is ipykernel, as always.

stdin, one JSON object per line:
    {"op": "exec", "run": "<id>", "code": "..."}    queued in the kernel (stop_on_error: a failure aborts the rest)
    {"op": "complete", "id": "<id>", "code": "...", "pos": n}   the kernel's completion at the cursor (code points)
    {"op": "interrupt"}                              SIGINT to the running cell: the variables stay
    {"op": "comm", "comm": "<id>", "data": {...}}   a comm_msg to a comm the kernel opened (widgets only)
    {"op": "shutdown"}
stdout, one MARKER line per event:
    ready    {session, implementation, implementation_version, ipykernel, language, language_version, python,
              kernel_name, kernel_package, pid}
    busy     {run}                       the kernel started running it
    stream   {run, name, text}           stdout / stderr as the kernel sent it, up to the cap per run
    cut      {run, shown, file}          the cap was reached: the whole text goes on into <folder>/<file>
    output   {run, output}               display_data / execute_result / error, as nbformat outputs
    update   {run, display_id, output}   update_display_data
    clear    {run, wait}                 clear_output
    done     {run, status, count, seconds, total, files, interrupted}   status ok | error | aborted; total: characters
                                         of the streams; files: {read, wrote, more} the paths the cell opened (None: not
                                         known); interrupted: a Stop reached it while it ran
    completion {id, matches, start, end, types}   the kernel's answer to a complete (at most MAX_MATCHES names)
    dead     {reason}                    the kernel process ended
    comm     {op, comm, target, data, buffers, run}   widgets only: the kernel's comm_open / comm_msg / comm_close
                                         (op open | msg | close; buffers base64; run: the cell that opened it), and
                                         the outputs an Output widget captured, as its own "update" of `outputs`
    comm_output {comm, output}           widgets only: an output of a widget's callback no Output widget captured
With CODICEBOOK_WIDGETS set (interface.notebook_widgets: the folder holding ipywidgets, bound read-only by the
sandbox) a Python kernel gets that folder on its PYTHONPATH and the comms are relayed (Comms below); without it the
comms are dropped, as before. A Python kernel gets MPLBACKEND=INLINE_BACKEND (ipykernel's own default, set explicitly):
the sandbox has no display, so plt.show() draws an image/png output, never a window.
Nothing here runs code of its own in the kernel except, for Python only, two silent cells at start (a Julia or R
kernel runs nothing of ours: its files are not noted, files is None): one sets its stream flush interval
to 50 ms (ipykernel's default, 200 ms, would hold a printed line back that long); the other (FILES) adds an audit hook
(sys.addaudithook, Python's own "open" events) that notes which files each cell opens, outside the environment's own
folders, for the run record (engine/assistant/artifacts/runtime/provenance.py). The notes are taken after each cell
through the execute request's user_expressions, in the same round trip. A library that opens files in C is not seen:
the record says "the files Python opened", never more. A cell that fails gets no user_expressions (ipykernel's rule):
its files are not known.
"""

import ast
import asyncio
import base64
import json
import os
import sys
import tempfile
import time

MARKER = "@@CodiCEBook@@"
INLINE_BACKEND = "module://matplotlib_inline.backend_inline"     # matplotlib in a Python kernel (ipykernel's own)
OUTPUT_FOLDER = "codicebook_outputs"        # the full text of a cut output, in the kernel's own folder
MAX_LINE_BYTES = 48 * 1024 * 1024           # one output larger than this is kept as a file, not sent
MAX_MATCHES = 200                           # names of one completion sent to the engine
MAX_FILES = 256                             # paths per run and per kind sent to the engine
FILES_TAKE = "__import__('__codicebook__').take()"
FILES = r"""
def _codicebook_files(limit=4096):
    import json, os, sys, types
    shell, seen, busy = get_ipython(), {}, [False]
    skip = tuple(sorted({path.rstrip(os.sep) + os.sep for path in (sys.prefix, sys.base_prefix, sys.exec_prefix)
                         if path} | {"/proc/", "/sys/", "/dev/", "/usr/", "/etc/", "/run/"}))
    writing = os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_TRUNC

    def hook(event, args):
        if event != "open" or busy[0] or len(seen) >= limit:
            return
        busy[0] = True
        try:
            path, mode, flags = (tuple(args) + (None, None, None))[:3]
            if path is None or isinstance(path, int):
                return
            path = os.path.abspath(os.fsdecode(path))
            if path.startswith(skip) or "__pycache__" in path or "/ipykernel_" in path:
                return
            wrote = any(c in mode for c in "wax+") if isinstance(mode, str) else bool((flags or 0) & writing)
            seen[path] = seen.get(path, False) or wrote
        except Exception:
            pass
        finally:
            busy[0] = False

    def take():
        mine = list(seen.items())
        seen.clear()
        read, wrote = [p for p, w in mine if not w], [p for p, w in mine if w]
        return json.dumps({"read": read[:LIMIT], "wrote": wrote[:LIMIT],
                           "more": max(0, len(read) - LIMIT) + max(0, len(wrote) - LIMIT)})

    module = types.ModuleType("__codicebook__")
    module.take = take
    sys.modules["__codicebook__"] = module
    shell.events.register("pre_run_cell", lambda *info: seen.clear())     # a failed cell's files go with it
    sys.addaudithook(hook)


_codicebook_files()
del _codicebook_files
""".replace("LIMIT", str(MAX_FILES))
FLUSH = ("import sys as _s\nfor _o in (_s.stdout, _s.stderr):\n    try:\n        _o.flush_interval = 0.05\n"
         "    except Exception:\n        pass\ndel _s, _o")


def completion(request, content):
    """The kernel's complete_reply as one event: the names, the span they replace, their kinds when IPython says."""
    matches = [str(match) for match in (content.get("matches") or [])[:MAX_MATCHES]]
    kinds = {}
    for entry in ((content.get("metadata") or {}).get("_jupyter_types_experimental") or [])[:MAX_MATCHES * 2]:
        if isinstance(entry, dict) and entry.get("text") is not None:
            kinds[str(entry["text"])] = str(entry.get("type") or "")
    emit("completion", id=request, matches=matches, start=int(content.get("cursor_start") or 0),
         end=int(content.get("cursor_end") or 0), types=[kinds.get(match, "") for match in matches],
         status=str(content.get("status") or "ok"))


def files_of(reply):
    """The files the cell opened, from the reply's user_expressions (None when the cell failed or the hook is gone)."""
    found = (reply.get("user_expressions") or {}).get("files") or {}
    text = (found.get("data") or {}).get("text/plain") if found.get("status") == "ok" else None
    try:
        value = json.loads(ast.literal_eval(text)) if isinstance(text, str) else None
    except (ValueError, SyntaxError, TypeError):
        return None
    if not isinstance(value, dict):
        return None
    return {"read": [str(path) for path in (value.get("read") or [])][:MAX_FILES],
            "wrote": [str(path) for path in (value.get("wrote") or [])][:MAX_FILES], "more": int(value.get("more") or 0)}


def emit(event, **fields):
    line = json.dumps({"ev": event, **fields}, ensure_ascii=False, default=str)
    sys.stdout.write(MARKER + line + "\n")
    sys.stdout.flush()


OUTPUTS = ("stream", "display_data", "execute_result", "error", "clear_output")
MAX_CAPTURED = 200                          # outputs one Output widget keeps (the oldest go first)
MAX_CAPTURED_CHARS = 200_000                # characters of one captured stream (its tail is kept)
MAX_REQUESTS = 256                          # the page's comm messages whose outputs are still followed


def nbformat_output(kind, content):
    """An iopub output message as an nbformat output."""
    if kind == "stream":
        return {"output_type": "stream", "name": content.get("name", "stdout"), "text": content.get("text", "")}
    if kind == "error":
        return {"output_type": "error", "ename": content.get("ename", ""), "evalue": content.get("evalue", ""),
                "traceback": content.get("traceback") or []}
    output = {"output_type": kind, "data": content.get("data") or {}, "metadata": content.get("metadata") or {}}
    if kind == "execute_result":
        output["execution_count"] = content.get("execution_count")
    return output


class Comms:
    """The comms of the widgets (ipywidgets over the Jupyter protocol), relayed both ways. An Output widget captures
    the outputs of the requests it names (its msg_id, set by `with out:`), as a Jupyter front end does: they go into
    its own `outputs`, never into the cell, and reach the page as an update of that state (at most every FLUSH_S)."""
    FLUSH_S = 0.04

    def __init__(self):
        self.outputs = {}                    # comm id of an Output widget -> {items, clear_next}
        self.capturing = {}                  # msg_id an Output widget captures -> its comm id
        self.requests = {}                   # msg_id of a page's comm_msg -> the comm it went to
        self.dirty, self.flushing = set(), False

    def iopub(self, kind, content, message, parent, entry):
        """True when the message was a widget's (relayed, or captured by an Output widget)."""
        if kind in ("comm_open", "comm_msg", "comm_close"):
            self.relay(kind, content, message, entry)
            return True
        if kind not in OUTPUTS:
            return False
        if parent in self.capturing and self.capturing[parent] in self.outputs:
            self.capture(self.capturing[parent], kind, content)
            return True
        if entry is None and parent in self.requests:
            if kind != "clear_output":
                emit("comm_output", comm=self.requests[parent], output=nbformat_output(kind, content))
            return True
        return False

    def relay(self, kind, content, message, entry):
        comm, data = str(content.get("comm_id", "")), content.get("data") or {}
        state = data.get("state") if isinstance(data.get("state"), dict) else {}
        if kind == "comm_open" and state.get("_model_name") == "OutputModel":
            self.outputs[comm] = {"items": list(state.get("outputs") or []), "clear_next": False}
        if comm in self.outputs and "msg_id" in state:
            self.capturing = {key: value for key, value in self.capturing.items() if value != comm}
            if state.get("msg_id"):
                self.capturing[str(state["msg_id"])] = comm
        if comm in self.outputs and isinstance(state.get("outputs"), (list, tuple)):
            self.outputs[comm]["items"] = list(state["outputs"])
        if kind == "comm_close":
            self.outputs.pop(comm, None)
            self.capturing = {key: value for key, value in self.capturing.items() if value != comm}
        buffers = [base64.b64encode(bytes(part)).decode("ascii") for part in (message.get("buffers") or [])]
        op = {"comm_open": "open", "comm_msg": "msg", "comm_close": "close"}[kind]
        line = json.dumps(data, default=str)
        if len(line) + sum(len(part) for part in buffers) > MAX_LINE_BYTES:
            emit("comm", op="too_large", comm=comm, target="", data={}, buffers=[], run="")
            return
        emit("comm", op=op, comm=comm, target=str(content.get("target_name", "")), data=data, buffers=buffers,
             run=entry["run"] if entry else "")

    def capture(self, comm, kind, content):
        box = self.outputs[comm]
        if kind == "clear_output":
            if content.get("wait"):
                box["clear_next"] = True
            else:
                box["items"], box["clear_next"] = [], False
                self.schedule(comm)
            return
        if box["clear_next"]:
            box["items"], box["clear_next"] = [], False
        output, items = nbformat_output(kind, content), box["items"]
        last = items[-1] if items else None
        if kind == "stream" and last and last.get("output_type") == "stream" and last.get("name") == output["name"]:
            last["text"] = (last["text"] + output["text"])[-MAX_CAPTURED_CHARS:]
        else:
            items.append(output)
            del items[:-MAX_CAPTURED]
        self.schedule(comm)

    def schedule(self, comm):
        self.dirty.add(comm)
        if not self.flushing:
            self.flushing = True
            asyncio.get_running_loop().call_later(self.FLUSH_S, self.flush)

    def flush(self):
        self.flushing = False
        for comm in sorted(self.dirty):
            if comm in self.outputs:
                emit("comm", op="msg", comm=comm, target="", run="", buffers=[],
                     data={"method": "update", "state": {"outputs": self.outputs[comm]["items"]}, "buffer_paths": []})
        self.dirty.clear()

    def send(self, client, comm, data):
        """The page's message to a comm (its outputs followed: a callback's print with no Output widget)."""
        message = client.session.msg("comm_msg", {"comm_id": comm, "data": data})
        client.shell_channel.send(message)
        self.requests[message["header"]["msg_id"]] = comm
        while len(self.requests) > MAX_REQUESTS:
            self.requests.pop(next(iter(self.requests)))


class Relay:
    def __init__(self, folder, cap, comms=None):
        self.folder, self.cap, self.comms = folder, cap, comms
        self.runs = {}                       # msg_id -> {run, shown, total, file, reply, idle, started}

    def output_file(self, entry):
        os.makedirs(os.path.join(self.folder, OUTPUT_FOLDER), exist_ok=True)
        name = os.path.join(OUTPUT_FOLDER, "".join(c for c in entry["run"] if c.isalnum() or c in "-_") + ".txt")
        entry["file"] = name
        entry["handle"] = open(os.path.join(self.folder, name), "w", encoding="utf-8", errors="replace")
        entry["handle"].write("".join(entry["kept"]))
        entry["kept"] = []
        return name

    def stream(self, entry, name, text):
        entry["total"] += len(text)
        if entry["file"]:
            entry["handle"].write(text)
            return
        room = self.cap - entry["shown"]
        if len(text) <= room:
            entry["shown"] += len(text)
            entry["kept"].append(text)
            emit("stream", run=entry["run"], name=name, text=text)
            return
        if room > 0:
            entry["shown"] += room
            entry["kept"].append(text[:room])
            emit("stream", run=entry["run"], name=name, text=text[:room])
        entry["kept"].append(text[room:] if room > 0 else text)
        emit("cut", run=entry["run"], shown=entry["shown"], file=self.output_file(entry))

    def output(self, event, entry, output, **extra):
        line = json.dumps(output, default=str)
        if len(line) > MAX_LINE_BYTES:
            os.makedirs(os.path.join(self.folder, OUTPUT_FOLDER), exist_ok=True)
            name = os.path.join(OUTPUT_FOLDER, f"{entry['run']}-{int(time.time() * 1000)}.json")
            with open(os.path.join(self.folder, name), "w", encoding="utf-8") as handle:
                handle.write(line)
            data = output.get("data") or {}
            output = {**output, "data": {"text/plain": data.get("text/plain", "")},
                      "metadata": {"codicebook": {"too_large": len(line), "file": name}}}
        emit(event, run=entry["run"], output=output, **extra)

    def finish(self, msg_id):
        entry = self.runs.get(msg_id)
        if not entry or entry["reply"] is None or not entry["idle"]:
            return
        if entry["handle"]:
            entry["handle"].close()
        reply = entry["reply"]
        status = reply.get("status", "error")
        status = status if status in ("ok", "error", "aborted") else "error"     # IRkernel says "abort" when interrupted
        emit("done", run=entry["run"], status=status, count=reply.get("execution_count"),
             seconds=round(time.monotonic() - entry["started"], 3) if entry["started"] else 0.0, total=entry["total"],
             files=files_of(reply), interrupted=bool(entry.get("interrupted")))
        del self.runs[msg_id]

    def iopub(self, message):
        parent = (message.get("parent_header") or {}).get("msg_id")
        entry = self.runs.get(parent)
        kind, content = message["header"]["msg_type"], message.get("content") or {}
        if self.comms is not None and self.comms.iopub(kind, content, message, parent, entry):
            return
        if entry is None:
            return
        if kind == "status":
            if content.get("execution_state") == "busy" and not entry["started"]:
                entry["started"] = time.monotonic()
                emit("busy", run=entry["run"])
            elif content.get("execution_state") == "idle":
                entry["idle"] = True
                self.finish(parent)
        elif kind == "stream":
            self.stream(entry, content.get("name", "stdout"), content.get("text", ""))
        elif kind in ("display_data", "execute_result"):
            output = {"output_type": kind, "data": content.get("data") or {}, "metadata": content.get("metadata") or {}}
            if kind == "execute_result":
                output["execution_count"] = content.get("execution_count")
            display = (content.get("transient") or {}).get("display_id")
            self.output("output", entry, output, **({"display_id": display} if display else {}))
        elif kind == "update_display_data":
            display = (content.get("transient") or {}).get("display_id")
            output = {"output_type": "display_data", "data": content.get("data") or {},
                      "metadata": content.get("metadata") or {}}
            self.output("update", entry, output, display_id=display)
        elif kind == "error":
            self.output("output", entry, {"output_type": "error", "ename": content.get("ename", ""),
                                          "evalue": content.get("evalue", ""), "traceback": content.get("traceback") or []})
        elif kind == "clear_output":
            emit("clear", run=entry["run"], wait=bool(content.get("wait")))


def start_options(spec, private, env):
    """(kernel_name, extra_arguments) and, for a Julia or R spec, its KernelSpec with "{private}" resolved in env."""
    if not spec:
        return "python3", ["--HistoryManager.enabled=False", "--Application.log_level=CRITICAL"], None
    from jupyter_client.kernelspec import KernelSpec

    env.update({str(name): str(value).replace("{private}", private) for name, value in (spec.get("env") or {}).items()})
    kernel = KernelSpec(argv=[str(part) for part in spec["argv"]], display_name=str(spec.get("display_name") or ""),
                        language=str(spec.get("language") or ""),
                        interrupt_mode=str(spec.get("interrupt_mode") or "signal"), env={})
    return str(spec.get("name") or spec.get("language") or "kernel"), [], kernel


async def main(folder, cap, spec=None):
    from jupyter_client.manager import AsyncKernelManager

    private = tempfile.mkdtemp(prefix="codicebook-")
    env = {name: value for name, value in os.environ.items() if name not in ("MPLBACKEND", "JPY_PARENT_PID")}
    env.update({"JUPYTER_RUNTIME_DIR": private, "IPYTHONDIR": os.path.join(private, "ipython"),
                "JUPYTER_PLATFORM_DIRS": "1", "PYDEVD_DISABLE_FILE_VALIDATION": "1", "PYTHONUNBUFFERED": "1"})
    os.environ.update({"JUPYTER_RUNTIME_DIR": private, "JUPYTER_PLATFORM_DIRS": "1"})
    name, extra, kernel_spec = start_options(spec, private, env)
    if kernel_spec is None:                  # no display here: plt.show() draws an inline image/png, never a window
        env["MPLBACKEND"] = INLINE_BACKEND
    widgets = os.environ.get("CODICEBOOK_WIDGETS", "") if kernel_spec is None else ""
    if widgets:                              # ipywidgets from its own folder; one front end: no echo of its updates
        env["PYTHONPATH"] = os.pathsep.join(part for part in (widgets, env.get("PYTHONPATH", "")) if part)
        env["JUPYTER_WIDGETS_ECHO"] = "0"
    manager = AsyncKernelManager(kernel_name=name, transport="ipc", ip=os.path.join(private, "kernel"))
    if kernel_spec is not None:
        manager._kernel_spec = kernel_spec   # never a kernelspec found on disk: the engine's command line
    await manager.start_kernel(extra_arguments=extra, env=env, cwd=folder)
    client = manager.client()
    client.start_channels()
    await client.wait_for_ready(timeout=60)
    client.kernel_info()
    info = (await client.get_shell_msg(timeout=30))["content"]
    python = kernel_spec is None
    if python:
        client.execute(FLUSH, silent=True, store_history=False)
        client.execute(FILES, silent=True, store_history=False)
    comms = Comms() if widgets else None
    relay = Relay(folder, cap, comms)
    completions = {}                         # complete_request msg_id -> the engine's request id
    language = info.get("language_info") or {}
    try:
        import ipykernel
        kernel_version = ipykernel.__version__ if python else ""
    except ImportError:
        kernel_version = ""
    emit("ready", session=client.session.session, implementation=info.get("implementation", ""),
         implementation_version=info.get("implementation_version", ""), ipykernel=kernel_version,
         language=language.get("name", "") or (spec or {}).get("language", ""),
         language_version=language.get("version", "") or (spec or {}).get("version", ""),
         python=sys.executable if python else "", kernel_name=name,
         kernel_package=(spec or {}).get("package", "") or (f"ipykernel {kernel_version}" if kernel_version else ""),
         pid=getattr(getattr(manager, "provisioner", None), "pid", None))

    async def iopub():
        while True:
            relay.iopub(await client.get_iopub_msg())

    async def shell():
        while True:
            message = await client.get_shell_msg()
            parent = (message.get("parent_header") or {}).get("msg_id")
            if message["header"]["msg_type"] == "complete_reply" and parent in completions:
                completion(completions.pop(parent), message.get("content") or {})
                continue
            entry = relay.runs.get(parent)
            if entry is not None and message["header"]["msg_type"] == "execute_reply":
                entry["reply"] = message.get("content") or {}
                if entry["reply"].get("status") == "aborted":
                    entry["idle"] = True              # never started: no status message will come
                relay.finish(parent)

    async def alive():
        while await manager.is_alive():
            await asyncio.sleep(1.0)
        emit("dead", reason="the kernel process ended")
        os._exit(0)

    async def commands():
        # stdin fed to the reader by add_reader, not by a pipe transport (the engine's rule: a pipe reaches an event
        # loop only through engine/core/platform/spawn.py, which this standalone process does not import)
        loop = asyncio.get_running_loop()
        reader = asyncio.StreamReader(limit=64 * 1024 * 1024)
        fd = sys.stdin.fileno()
        os.set_blocking(fd, False)

        def readable():
            try:
                data = os.read(fd, 1 << 16)
            except BlockingIOError:
                return
            if data:
                reader.feed_data(data)
            else:
                loop.remove_reader(fd)
                reader.feed_eof()

        loop.add_reader(fd, readable)
        while True:
            line = await reader.readline()
            if not line:
                return
            try:
                command = json.loads(line)
            except ValueError:
                continue
            op = command.get("op")
            if op == "exec":
                msg_id = client.execute(str(command.get("code", "")), store_history=True, allow_stdin=False,
                                        stop_on_error=True, user_expressions={"files": FILES_TAKE} if python else {})
                entry = {"run": str(command.get("run", "")), "shown": 0, "total": 0, "file": "", "handle": None,
                         "kept": [], "reply": None, "idle": False, "started": 0.0, "interrupted": False}
                relay.runs[msg_id] = entry
            elif op == "complete":
                code = str(command.get("code", ""))
                position = max(0, min(int(command.get("pos") or 0), len(code)))
                while len(completions) > 16:                     # answers that never came: forgotten, oldest first
                    completions.pop(next(iter(completions)))
                completions[client.complete(code, position)] = str(command.get("id", ""))
            elif op == "comm" and comms is not None and isinstance(command.get("data"), dict):
                comms.send(client, str(command.get("comm", "")), command["data"])
            elif op == "interrupt":
                for entry in relay.runs.values():
                    entry["interrupted"] = entry["interrupted"] or bool(entry["started"])
                await manager.interrupt_kernel()
            elif op == "shutdown":
                return

    tasks = [asyncio.ensure_future(job()) for job in (iopub, shell, alive)]
    try:
        await commands()
    finally:
        for task in tasks:
            task.cancel()
        client.stop_channels()
        try:
            await asyncio.wait_for(manager.shutdown_kernel(now=False), timeout=5)
        except Exception:
            await manager.shutdown_kernel(now=True)


if __name__ == "__main__":
    target = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else os.getcwd())
    os.makedirs(target, exist_ok=True)
    os.chdir(target)
    asyncio.run(main(target, int(sys.argv[2]) if len(sys.argv) > 2 else 200_000,
                     json.loads(sys.argv[3]) if len(sys.argv) > 3 and sys.argv[3] else None))
