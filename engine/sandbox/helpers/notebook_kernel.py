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
import json
import os
import sys
import tempfile
import time

MARKER = "@@CodiCEBook@@"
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


class Relay:
    def __init__(self, folder, cap):
        self.folder, self.cap = folder, cap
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
        if entry is None:
            return
        kind, content = message["header"]["msg_type"], message.get("content") or {}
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
    relay = Relay(folder, cap)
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
