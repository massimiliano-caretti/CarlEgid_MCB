"""
Standalone runtime tracer for Python (copied next to its config and run in the sandbox by trace_execution).

    python py_tracer.py <config.json>

Stdlib only, Python 3.8+: sys.monitoring on 3.12+ (only the focused code objects get LINE events), sys.settrace
otherwise. It traces ONLY the project files (never the standard library, site-packages, virtual environments or
itself) and records at BASIC-BLOCK granularity: the body of each traced function is cut into blocks with its AST
(a run of simple statements, or the head of an if/while/for/with/try/except/match), and on every block exit it
records the local variables that changed (bounded summaries: len/shape/dtype for collections, arrays and data
frames), the branch taken by if/while heads, the iteration of the enclosing loops (the first and the last
`sample_iterations` iterations are kept, the middle is collapsed), return values and exceptions with the locals
of their frame. Bounded: max_events kept entries, a raw transition cap, max_seconds (a watchdog thread writes the
result and exits), calls_per_function detailed calls per function. Deterministic: no clock in the output.

The result is a JSON file (config["output"]) read and rendered by engine/coding/runtime_trace/render.py.
"""

from __future__ import annotations

import ast
import json
import os
import sys
import sysconfig
import threading
import tokenize
from collections import deque

FORMAT_VERSION = 1
SKIP_DIRS = {".venv", "venv", "env", ".env", "site-packages", "dist-packages", "node_modules", ".tox", ".nox", ".git",
             "__pycache__", ".mypy_cache", ".pytest_cache", "build", "dist", ".eggs"}
VALUE_CHARS = 90
MAX_LOCALS_SHOWN = 12
TAIL_MAX = 80


# --------------------------------------------------------------------------- #
# Bounded value summaries (never repr() a big object as a whole)
# --------------------------------------------------------------------------- #

def _cut(text, limit=VALUE_CHARS):
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _is_noise(value):
    """Modules, functions, classes: not interesting as local values."""
    import types
    return isinstance(value, (types.ModuleType, types.FunctionType, types.BuiltinFunctionType, type,
                              types.MethodType))


def summarize(value, depth=0):
    """Short, bounded description of a value: never calls len()/repr() on big structures as a whole."""
    try:
        kind = type(value)
        if value is None or kind in (bool, int, float, complex):
            if kind is int and (value > 10 ** 40 or value < -10 ** 40):
                # from the bit length: str() of a huge int is slow, and refused beyond 4300 digits on 3.11+
                return "int(~%d digits)" % (int(abs(value).bit_length() * 0.30103) + 1)
            return repr(value)
        if kind in (str, bytes, bytearray):
            if len(value) <= 60:
                return repr(value)
            return "%s…(len=%d)" % (repr(value[:40]), len(value))
        shape = getattr(value, "shape", None)
        if shape is not None and not isinstance(value, type) and hasattr(value, "dtype" if not hasattr(value, "columns") else "columns"):
            name = kind.__name__
            try:
                shape_text = str(tuple(shape))
            except Exception:
                shape_text = "?"
            if hasattr(value, "columns"):
                columns = [str(c) for c in list(value.columns[:6])]
                more = ", …" if len(value.columns) > 6 else ""
                return _cut("%s(shape=%s, columns=[%s%s])" % (name, shape_text, ", ".join(columns), more))
            return _cut("%s(shape=%s, dtype=%s)" % (name, shape_text, getattr(value, "dtype", "?")))
        if isinstance(value, (list, tuple, set, frozenset, dict, deque)):
            size = len(value)
            name = kind.__name__
            if depth >= 2:
                return "%s(len=%d)" % (name, size)
            if isinstance(value, dict):
                items = []
                for index, (key, item) in enumerate(value.items()):
                    if index >= 6:
                        break
                    items.append("%s: %s" % (summarize(key, depth + 1), summarize(item, depth + 1)))
                body = "{" + ", ".join(items) + (", …" if size > 6 else "") + "}"
            else:
                elements = []
                if isinstance(value, (list, tuple, deque)) and size > 6:     # head and tail: off-by-ones show at the end
                    elements = [summarize(value[i], depth + 1) for i in range(4)] + ["…"] + \
                        [summarize(value[i], depth + 1) for i in (size - 2, size - 1)]
                    size_shown = True
                else:
                    size_shown = False
                    source = sorted(value, key=repr)[:6] if isinstance(value, (set, frozenset)) and size <= 50 else value
                    for index, item in enumerate(source):
                        if index >= 6:
                            break
                        elements.append(summarize(item, depth + 1))
                open_, close = {"list": "[]", "tuple": "()", "deque": "[]"}.get(name, "{}") if name in (
                    "list", "tuple", "deque", "set", "frozenset") else "[]"
                body = open_ + ", ".join(elements) + (", …" if size > 6 and not size_shown else "") + close
            if size > 6 or kind not in (list, tuple, dict):
                return _cut("%s(len=%d)%s" % (name, size, body))
            return _cut(body)
        if _is_noise(value):
            return "<%s %s>" % (kind.__name__, getattr(value, "__qualname__", getattr(value, "__name__", "?")))
        if type(value).__repr__ is object.__repr__:
            attributes = getattr(value, "__dict__", None)
            if isinstance(attributes, dict) and depth < 2:
                shown = ["%s=%s" % (key, summarize(item, depth + 1)) for key, item in list(attributes.items())[:4]
                         if not key.startswith("_")]
                return _cut("<%s %s>" % (kind.__qualname__, " ".join(shown)))
            return "<%s object>" % kind.__qualname__
        return _cut(repr(value))
    except Exception as exc:                                  # a broken __repr__ never breaks the trace
        return "<%s: repr failed (%s)>" % (type(value).__name__, type(exc).__name__)


def snapshot(frame_locals):
    shown = {}
    for name, value in list(frame_locals.items()):
        if name.startswith((".", "@")) or name.startswith("__") or _is_noise(value):
            continue
        shown[name] = summarize(value)
    return shown


# --------------------------------------------------------------------------- #
# Basic blocks from the AST
# --------------------------------------------------------------------------- #

COMPOUND = (ast.If, ast.While, ast.For, ast.AsyncFor, ast.With, ast.AsyncWith, ast.Try) + tuple(
    getattr(ast, name) for name in ("TryStar", "Match") if hasattr(ast, name))
DEFINITIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


class FuncInfo:
    __slots__ = ("key", "qualname", "rel", "first", "line_block", "blocks", "heads", "loops", "is_module")

    def __init__(self, key, qualname, rel, first, is_module=False):
        self.key, self.qualname, self.rel, self.first, self.is_module = key, qualname, rel, first, is_module
        self.line_block = {}          # line -> block index
        self.blocks = []              # (start, end)
        self.heads = {}               # block index -> (kind, body_range, orelse_range, node_range)
        self.loops = {}               # block index -> node range (loop heads)


def _range(statements):
    return (statements[0].lineno, max(getattr(s, "end_lineno", s.lineno) or s.lineno for s in statements)) if statements else None


def _add_block(info, start, end):
    index = len(info.blocks)
    info.blocks.append((start, end))
    for line in range(start, end + 1):
        info.line_block.setdefault(line, index)
    return index


def _visit(info, statements):
    run = []

    def flush():
        if run:
            _add_block(info, run[0].lineno, max(getattr(s, "end_lineno", s.lineno) or s.lineno for s in run))
            del run[:]

    for statement in statements:
        if isinstance(statement, DEFINITIONS):
            flush()
            first = min([d.lineno for d in statement.decorator_list] + [statement.lineno])
            _add_block(info, first, statement.lineno)
            continue
        if not isinstance(statement, COMPOUND):
            run.append(statement)
            continue
        flush()
        node_range = (statement.lineno, getattr(statement, "end_lineno", statement.lineno) or statement.lineno)
        if isinstance(statement, (ast.If, ast.While)):
            kind = "if" if isinstance(statement, ast.If) else "while"
            end = getattr(statement.test, "end_lineno", statement.lineno) or statement.lineno
        elif isinstance(statement, (ast.For, ast.AsyncFor)):
            kind = "for"
            end = getattr(statement.iter, "end_lineno", statement.lineno) or statement.lineno
        elif isinstance(statement, (ast.With, ast.AsyncWith)):
            kind = "with"
            end = max([getattr(i.context_expr, "end_lineno", statement.lineno) or statement.lineno for i in statement.items]
                      + [statement.lineno])
        elif hasattr(ast, "Match") and isinstance(statement, ast.Match):
            kind = "match"
            end = getattr(statement.subject, "end_lineno", statement.lineno) or statement.lineno
        else:
            kind, end = "try", statement.lineno
        body = getattr(statement, "body", None) or []
        orelse = getattr(statement, "orelse", None) or []
        if body and body[0].lineno <= end:
            end = max(statement.lineno, body[0].lineno - 1) if body[0].lineno > statement.lineno else statement.lineno
        index = _add_block(info, statement.lineno, end)
        info.heads[index] = (kind, _range(body), _range(orelse), node_range)
        if kind in ("for", "while"):
            info.loops[index] = node_range
        if kind == "match":
            for case in statement.cases:
                pattern_line = case.pattern.lineno
                case_end = max(pattern_line, case.body[0].lineno - 1) if case.body else pattern_line
                case_index = _add_block(info, pattern_line, case_end)
                info.heads[case_index] = ("case", _range(case.body), None, (pattern_line, case_end))
                _visit(info, case.body)
            continue
        _visit(info, body)
        for handler in getattr(statement, "handlers", None) or []:
            handler_end = max(handler.lineno, handler.body[0].lineno - 1) if handler.body else handler.lineno
            handler_index = _add_block(info, handler.lineno, handler_end)
            info.heads[handler_index] = ("except", _range(handler.body), None, (handler.lineno, handler_end))
            _visit(info, handler.body)
        _visit(info, orelse)
        _visit(info, getattr(statement, "finalbody", None) or [])
    flush()


def _functions(tree):
    """(name, first line incl. decorators) -> (node, qualname) for every function of a module."""
    found = {}

    def walk(node, prefix):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                qualname = prefix + child.name
                firsts = {child.lineno} | {d.lineno for d in child.decorator_list}
                for first in firsts:
                    found[(child.name, first)] = (child, qualname)
                walk(child, qualname + ".<locals>.")
            elif isinstance(child, ast.ClassDef):
                walk(child, prefix + child.name + ".")
            else:
                walk(child, prefix)
    walk(tree, "")
    return found


# --------------------------------------------------------------------------- #
# Recorder (shared by both backends)
# --------------------------------------------------------------------------- #

class Loop:
    __slots__ = ("block", "head", "range", "it", "tail", "skipped", "skip_from", "skip_to")

    def __init__(self, block, head, node_range):
        self.block, self.head, self.range, self.it = block, head, node_range, 0
        self.tail = deque()
        self.skipped, self.skip_from, self.skip_to = 0, None, None


class CallState:
    __slots__ = ("rec", "info", "block", "snap", "loops", "detailed", "exc", "after_exc", "last_line")

    def __init__(self, rec, info, detailed):
        self.rec, self.info, self.detailed = rec, info, detailed
        self.block, self.snap, self.loops = None, {}, []
        self.exc, self.after_exc, self.last_line = None, False, 0


class Recorder:
    def __init__(self, config):
        self.root = os.path.realpath(config["root"])
        self.focus_files = {os.path.realpath(p) for p in config.get("focus_files") or []}
        self.focus_functions = set(config.get("focus_functions") or [])
        self.module_file = os.path.realpath(config["script"]) if config.get("kind") == "script" else None
        self.max_events = max(10, int(config.get("max_events") or 400))
        self.raw_cap = max(self.max_events * 2500, 1000000)   # time is bounded by the watchdog; this by work
        self.sample = max(1, int(config.get("sample_iterations") or 2))
        self.calls_per_function = max(1, int(config.get("calls_per_function") or 4))
        excluded = {os.path.realpath(os.path.dirname(os.path.abspath(__file__)))}
        for key in ("stdlib", "platstdlib", "purelib", "platlib"):
            try:
                excluded.add(os.path.realpath(sysconfig.get_paths()[key]))
            except Exception:
                pass
        for prefix in {sys.prefix, sys.base_prefix, sys.exec_prefix}:
            real = os.path.realpath(prefix)
            if not (self.root + os.sep).startswith(real + os.sep):     # a venv INSIDE the project is excluded by name
                excluded.add(real)
        self.excluded = [e for e in excluded if e]
        self.excluded += [os.path.realpath(p) for p in config.get("exclude") or []]
        self._file_ok = {}
        self._trees = {}
        self._infos = {}
        self.active = {}
        self.calls = []
        self.counts = {}
        self.dropped = {}
        self.events = 0
        self.raw = 0
        self.next_id = 1
        self.stopped = False
        self.reason = ""
        self.busy = False
        self.lock = threading.Lock()
        self.on_stop = None

    # ------------------------------------------------------------------ what is traced
    def file_ok(self, filename):
        cached = self._file_ok.get(filename)
        if cached is not None:
            return cached
        real = os.path.realpath(filename) if filename and not filename.startswith("<") else ""
        ok = bool(real) and (real + os.sep).startswith(self.root + os.sep) and real.endswith(".py")
        if ok:
            relative = os.path.relpath(real, self.root)
            ok = not any(part in SKIP_DIRS for part in relative.split(os.sep)[:-1])
            ok = ok and not any((real + os.sep).startswith(e + os.sep) for e in self.excluded)
        if ok and self.focus_files and real not in self.focus_files and not self.focus_functions \
                and real != self.module_file:
            ok = False
        self._file_ok[filename] = ok
        return ok

    def info_for(self, code):
        key = code
        if key in self._infos:
            return self._infos[key]
        info = None
        try:
            info = self._build_info(code)
        except Exception:
            info = None
        self._infos[key] = info
        return info

    def _build_info(self, code):
        name = code.co_name
        if not self.file_ok(code.co_filename):
            return None
        real = os.path.realpath(code.co_filename)
        is_module = name == "<module>"
        if is_module and real != self.module_file:
            return None
        if name.startswith("<") and not is_module:
            return None                                      # lambdas, comprehensions, generator expressions
        qualname = getattr(code, "co_qualname", name)
        if self.focus_functions or self.focus_files:
            wanted = real in self.focus_files or name in self.focus_functions or qualname in self.focus_functions \
                or (real == self.module_file)
            if not wanted:
                return None
        tree = self._trees.get(real)
        if tree is None:
            with tokenize.open(real) as handle:
                tree = ast.parse(handle.read(), real)
            self._trees[real] = tree
        rel = os.path.relpath(real, self.root).replace(os.sep, "/")
        if is_module:
            info = FuncInfo((real, 0), "<module>", rel, 1, True)
            _visit(info, tree.body)
            return info
        found = _functions(tree).get((name, code.co_firstlineno))
        if found is None:
            return None                                      # class bodies and unmatched code
        node, qualname = found
        info = FuncInfo((real, code.co_firstlineno), qualname, rel, node.lineno)
        _visit(info, node.body)
        return info

    # ------------------------------------------------------------------ events
    def start(self, frame, info, resumed=False):
        if self.stopped or self.busy:                        # a __repr__ of the project called while summarizing
            return None
        count = self.counts.get(info.key, 0) + 1
        self.counts[info.key] = count
        parent, depth, back = 0, 0, frame.f_back
        for _ in range(60):
            if back is None:
                break
            state = self.active.get(id(back))
            if state is not None:
                parent, depth = state.rec["id"], state.rec["depth"] + 1
                break
            back = back.f_back
        rec = {"id": self.next_id, "parent": parent, "depth": depth, "func": info.qualname, "file": info.rel,
               "line": info.first, "n": count, "entries": []}
        if resumed:
            rec["resumed"] = True
        self.next_id += 1
        state = CallState(rec, info, count <= self.calls_per_function)
        self.busy = True
        try:
            if not info.is_module:
                rec["args"] = snapshot(frame.f_locals)
            if state.detailed:
                state.snap = dict(rec.get("args") or {}) if not info.is_module else snapshot(frame.f_locals)
        finally:
            self.busy = False
        self.active[id(frame)] = state
        return state

    def line(self, frame, lineno):
        if self.stopped or self.busy:
            return
        state = self.active.get(id(frame))
        if state is None:
            info = self.info_for(frame.f_code)
            if info is None:
                return
            state = self.start(frame, info, resumed=True)
            if state is None:
                return
        state.last_line, state.after_exc = lineno, False
        if not state.detailed:
            return
        block = state.info.line_block.get(lineno)
        if block is None or block == state.block:
            return
        self.raw += 1
        if self.raw > self.raw_cap:
            self.stop("raw event cap reached (%d block transitions)" % self.raw_cap)
            return
        self.busy = True
        try:
            self._transition(state, frame, block, lineno)
        finally:
            self.busy = False

    def _transition(self, state, frame, block, lineno):
        info = state.info
        new_snap = snapshot(frame.f_locals)
        if state.block is not None:
            old = state.block
            changes = {k: v for k, v in new_snap.items() if state.snap.get(k) != v}
            head = info.heads.get(old)
            branch = None
            if head is not None:
                kind, body, orelse, _ = head
                inside = body is not None and body[0] <= lineno <= body[1]
                if kind == "if":
                    branch = "True" if inside else "False"
                elif kind == "while":
                    branch = "True" if inside else "False"
                elif kind in ("except", "case"):
                    branch = "taken" if inside else None
                if kind in ("for", "while"):
                    loop = state.loops[-1] if state.loops and state.loops[-1].block == old else None
                    if loop is not None:
                        if inside:
                            loop.it += 1
                        else:
                            branch = "done (%d iterations)" % loop.it if kind == "for" else \
                                "False (%d iterations)" % loop.it
                            self._pop_loops(state, len(state.loops) - 1)
            if changes or branch:
                entry = {"k": "b", "s": info.blocks[old][0], "e": info.blocks[old][1]}
                if changes:
                    entry["ch"] = changes
                if branch:
                    entry["br"] = branch
                if head is not None:
                    entry["head"] = head[0]
                self._emit(state, entry)
        keep = 0
        for index, loop in enumerate(state.loops):
            if loop.range[0] <= lineno <= loop.range[1]:
                keep = index + 1
            else:
                break
        if keep < len(state.loops):
            self._pop_loops(state, keep)
        if block in info.loops and not (state.loops and state.loops[-1].block == block):
            state.loops.append(Loop(block, info.blocks[block][0], info.loops[block]))
        state.block, state.snap = block, new_snap

    def _route(self, state, upto):
        """The loop buffering an entry made with the first `upto` loops active (None = the call's own list)."""
        for loop in state.loops[:upto]:
            if loop.it > self.sample:
                return loop
        return None

    def _emit(self, state, entry, upto=None):
        upto = len(state.loops) if upto is None else upto
        if "lp" not in entry and upto:
            entry["lp"] = [[loop.head, loop.it] for loop in state.loops[:upto] if loop.it]
            if not entry["lp"]:
                del entry["lp"]
        loop = self._route(state, upto)
        if loop is None:
            self._keep(state, entry)
            return
        loop.tail.append((loop.it, entry))
        while loop.tail and (loop.tail[0][0] <= loop.it - self.sample or len(loop.tail) > TAIL_MAX):
            iteration, dropped = loop.tail.popleft()
            loop.skipped += 1
            loop.skip_from = iteration if loop.skip_from is None else min(loop.skip_from, iteration)
            loop.skip_to = iteration if loop.skip_to is None else max(loop.skip_to, iteration)

    def _keep(self, state, entry):
        state.rec["entries"].append(entry)
        self.events += 1
        if self.events >= self.max_events:
            self.stop("event cap reached (%d entries)" % self.max_events)

    def _pop_loops(self, state, keep):
        """Closes the loops above `keep`: collapsed marker + buffered last iterations, routed to the parent level."""
        while len(state.loops) > keep:
            loop = state.loops[-1]
            index = len(state.loops) - 1
            pending = list(loop.tail)
            loop.tail.clear()
            if loop.skipped:
                self._emit(state, {"k": "skip", "loop": loop.head, "from": loop.skip_from, "to": loop.skip_to,
                                   "n": loop.skipped, "total": loop.it}, upto=index)
            state.loops.pop()
            for _, entry in pending:
                self._emit(state, entry, upto=index)

    def exception(self, frame, exc, lineno):
        if self.stopped or self.busy:
            return
        state = self.active.get(id(frame))
        if state is None:
            return
        if state.exc is not None and state.exc.get("obj") is exc:
            state.after_exc = True
            return
        self.busy = True
        try:
            entry = {"k": "exc", "line": lineno, "type": type(exc).__name__, "msg": _cut(str(exc), 200)}
            if state.detailed or state.exc is None:
                local_values = snapshot(frame.f_locals)
                entry["locals"] = dict(list(local_values.items())[:MAX_LOCALS_SHOWN])
            state.exc = dict(entry, obj=exc)
            state.after_exc = True
            if state.detailed:
                self._flush_block(state, frame)
                self._emit(state, dict(entry))
        finally:
            self.busy = False

    def _flush_block(self, state, frame):
        """The current block ends here (return or exception): its changed values."""
        if state.block is None:
            return
        new_snap = snapshot(frame.f_locals)
        changes = {k: v for k, v in new_snap.items() if state.snap.get(k) != v}
        if changes:
            start, end = state.info.blocks[state.block]
            entry = {"k": "b", "s": start, "e": end, "ch": changes}
            head = state.info.heads.get(state.block)
            if head is not None:
                entry["head"] = head[0]
            self._emit(state, entry)
        state.snap = new_snap

    def finish(self, frame, value, unwinding=None, yielded=False):
        if self.busy:
            return
        state = self.active.pop(id(frame), None)
        if state is None:
            return
        rec = state.rec
        unwinding = state.after_exc if unwinding is None else unwinding
        self.busy = True
        try:
            if state.detailed and not self.stopped:
                if not unwinding:
                    self._flush_block(state, frame)
                self._pop_loops(state, 0)
            if unwinding and state.exc is not None:
                rec["raised"] = {k: v for k, v in state.exc.items() if k != "obj"}
            elif yielded:
                rec["yield"] = summarize(value)
            else:
                rec["return"] = summarize(value)
        finally:
            self.busy = False
        self._close(state)

    def _close(self, state):
        rec = state.rec
        if state.detailed or "raised" in rec:
            if not state.detailed:
                rec["note"] = "details not recorded (call #%d of this function)" % rec["n"]
            with self.lock:
                self.calls.append(rec)
        else:
            key = "%s:%s" % (rec["file"], rec["func"])
            self.dropped[key] = self.dropped.get(key, 0) + 1

    def stop(self, reason):
        if self.stopped:
            return
        self.stopped, self.reason = True, reason
        if self.on_stop is not None:
            try:
                self.on_stop()
            except Exception:
                pass

    def result(self):
        with self.lock:
            calls = list(self.calls)
            for state in list(self.active.values()):
                rec = dict(state.rec)
                rec["incomplete"] = True
                calls.append(rec)
        calls.sort(key=lambda r: r["id"])
        return {"calls": calls, "events": self.events, "dropped_calls": dict(sorted(self.dropped.items())),
                "stopped": self.reason}


# --------------------------------------------------------------------------- #
# Backends
# --------------------------------------------------------------------------- #

def install_settrace(recorder):
    yielded = set()

    def local(frame, event, arg):
        if recorder.stopped:
            return None
        if event == "line":
            recorder.line(frame, frame.f_lineno)
        elif event == "return":
            is_generator = bool(frame.f_code.co_flags & (0x20 | 0x80 | 0x200))
            pending_exc = recorder.active.get(id(frame))
            unwinding = bool(pending_exc and pending_exc.after_exc)
            yielding = is_generator and not unwinding and frame.f_lasti >= 0 and _is_yield(frame)
            if yielding:
                yielded.add(id(frame))
            recorder.finish(frame, arg, unwinding=unwinding, yielded=yielding)
        elif event == "exception":
            recorder.exception(frame, arg[1], frame.f_lineno)
        return local

    def global_trace(frame, event, arg):
        if recorder.stopped or event != "call":
            return None
        info = recorder.info_for(frame.f_code)
        if info is None:
            return None
        recorder.start(frame, info, resumed=id(frame) in yielded)
        return local

    def stop():
        sys.settrace(None)
    recorder.on_stop = stop
    sys.settrace(global_trace)
    return "settrace", lambda: sys.settrace(None)


def _is_yield(frame):
    """settrace 'return' of a generator frame: a yield when the frame is not finished (best effort)."""
    try:
        import dis
        code = frame.f_code.co_code
        op = code[frame.f_lasti] if frame.f_lasti < len(code) else None
        return op is not None and dis.opname[op] in ("YIELD_VALUE", "YIELD_FROM")
    except Exception:
        return False


def install_monitoring(recorder):
    monitoring = sys.monitoring
    events = monitoring.events
    tool = None
    for candidate in (monitoring.DEBUGGER_ID, 3, 4, 5, monitoring.PROFILER_ID, monitoring.OPTIMIZER_ID):
        try:
            monitoring.use_tool_id(candidate, "carlegid-trace")
            tool = candidate
            break
        except ValueError:
            continue
    if tool is None:
        raise RuntimeError("no free sys.monitoring tool id")
    disable = monitoring.DISABLE
    instrumented = set()
    getframe = sys._getframe

    def py_start(code, offset):
        if recorder.stopped:
            return disable
        info = recorder.info_for(code)
        if info is None:
            return disable
        if code not in instrumented:
            instrumented.add(code)
            monitoring.set_local_events(tool, code, events.LINE | events.PY_RETURN | events.PY_YIELD)
        recorder.start(getframe(1), info)

    def line(code, lineno):
        if recorder.stopped:
            return disable
        recorder.line(getframe(1), lineno)

    def py_return(code, offset, value):
        if not recorder.stopped:
            recorder.finish(getframe(1), value, unwinding=False)

    def py_yield(code, offset, value):
        if not recorder.stopped:
            recorder.finish(getframe(1), value, unwinding=False, yielded=True)

    def raised(code, offset, exc):
        if recorder.stopped or code not in instrumented:
            return
        frame = getframe(1)
        recorder.exception(frame, exc, frame.f_lineno)

    def unwind(code, offset, exc):
        if recorder.stopped or code not in instrumented:
            return
        frame = getframe(1)
        recorder.exception(frame, exc, frame.f_lineno)        # propagated from a callee: no RAISE in this frame
        recorder.finish(frame, None, unwinding=True)

    for event, callback in ((events.PY_START, py_start), (events.LINE, line), (events.PY_RETURN, py_return),
                            (events.PY_YIELD, py_yield), (events.RAISE, raised), (events.PY_UNWIND, unwind)):
        monitoring.register_callback(tool, event, callback)
    monitoring.set_events(tool, events.PY_START | events.RAISE | events.PY_UNWIND)

    def stop():
        try:
            monitoring.set_events(tool, 0)
            for code in list(instrumented):
                monitoring.set_local_events(tool, code, 0)
        except Exception:
            pass
    recorder.on_stop = stop

    def uninstall():
        stop()
        try:
            for event in (events.PY_START, events.LINE, events.PY_RETURN, events.PY_YIELD, events.RAISE, events.PY_UNWIND):
                monitoring.register_callback(tool, event, None)
            monitoring.free_tool_id(tool)
        except Exception:
            pass
    return "sys.monitoring", uninstall


# --------------------------------------------------------------------------- #
# Targets
# --------------------------------------------------------------------------- #

def parse_call(text):
    """'func(1, "a", k=2)' or 'Class.method(...)' -> (attribute path, args, kwargs); literals only."""
    tree = ast.parse(text.strip(), mode="eval").body
    if not isinstance(tree, ast.Call):
        raise ValueError("expected a call like function(args)")
    path, node = [], tree.func
    while isinstance(node, ast.Attribute):
        path.insert(0, node.attr)
        node = node.value
    if not isinstance(node, ast.Name):
        raise ValueError("the callee must be a name or a dotted name")
    path.insert(0, node.id)
    args = [ast.literal_eval(a) for a in tree.args]
    kwargs = {}
    for keyword in tree.keywords:
        if keyword.arg is None:
            raise ValueError("**kwargs are not supported: pass literal keyword arguments")
        kwargs[keyword.arg] = ast.literal_eval(keyword.value)
    return path, args, kwargs


def run_target(config, out):
    kind = config["kind"]
    root = config["root"]
    os.chdir(root)
    for entry in reversed([root] + [os.path.join(root, extra) for extra in ("src",) if os.path.isdir(os.path.join(root, extra))]):
        if entry not in sys.path:
            sys.path.insert(0, entry)
    if kind == "pytest":
        import pytest
        code = pytest.main(list(config.get("pytest_args") or []))
        code = int(code)
        out["outcome"] = {"kind": "pytest", "exit_code": code,
                          "status": "passed" if code == 0 else ("FAILED" if code == 1 else "error")}
    elif kind == "script":
        import runpy
        sys.argv = [config["script"]] + list(config.get("argv") or [])
        try:
            runpy.run_path(config["script"], run_name="__main__")
            out["outcome"] = {"kind": "script", "exit_code": 0, "status": "passed"}
        except SystemExit as exc:
            code = exc.code if isinstance(exc.code, int) else (0 if exc.code is None else 1)
            out["outcome"] = {"kind": "script", "exit_code": code, "status": "passed" if code == 0 else "FAILED"}
    elif kind == "call":
        import importlib
        path, args, kwargs = parse_call(config["call"])
        target = importlib.import_module(config["module"])
        for name in path:
            target = getattr(target, name)
        value = target(*args, **kwargs)
        if hasattr(value, "__await__"):
            import asyncio

            async def wait():
                return await value
            value = asyncio.run(wait())
        out["outcome"] = {"kind": "call", "exit_code": 0, "status": "returned", "value": summarize(value)}
    else:
        raise ValueError("unknown target kind: %s" % kind)


def write_result(config, out, recorder):
    data = dict(out)
    for _ in range(3):
        try:
            data.update(recorder.result())
            text = json.dumps(data, ensure_ascii=False, default=str)
            break
        except RuntimeError:                                  # changed while the watchdog was copying it
            continue
    else:
        text = json.dumps(dict(out, calls=[], stopped="result could not be serialized"))
    temporary = config["output"] + ".tmp"
    with open(temporary, "w", encoding="utf-8") as handle:
        handle.write(text)
    os.replace(temporary, config["output"])


def main(argv):
    with open(argv[1], encoding="utf-8") as handle:
        config = json.load(handle)
    recorder = Recorder(config)
    out = {"format": FORMAT_VERSION, "python": "%d.%d.%d" % sys.version_info[:3], "target": config.get("label", ""),
           "max_events": recorder.max_events}
    backend = str(config.get("backend") or "auto")
    if backend in ("auto", "monitoring") and hasattr(sys, "monitoring"):
        out["backend"], uninstall = install_monitoring(recorder)
    else:
        out["backend"], uninstall = install_settrace(recorder)
    finished = threading.Event()
    writing = threading.Lock()                                # one writer of the result: the watchdog or main

    def deadline():
        if finished.is_set() or not writing.acquire(blocking=False):
            return                                            # the target finished: main writes the result
        limit = "time limit reached (%.0f s)" % float(config.get("max_seconds") or 30)
        if recorder.stopped:
            recorder.reason = "%s; then %s" % (recorder.reason, limit)
        recorder.stop(limit)
        out["outcome"] = out.get("outcome") or {"kind": config["kind"], "exit_code": None, "status": "timeout"}
        try:
            write_result(config, out, recorder)
        finally:
            sys.stdout.flush()
            os._exit(124)

    watchdog = threading.Timer(float(config.get("max_seconds") or 30), deadline)
    watchdog.daemon = True
    watchdog.start()
    exit_code = 0
    try:
        run_target(config, out)
    except BaseException as exc:                              # the target's own failure is the outcome
        uninstall()
        if isinstance(exc, KeyboardInterrupt):
            raise
        out["outcome"] = {"kind": config["kind"], "exit_code": 1, "status": "raised",
                          "exception": "%s: %s" % (type(exc).__name__, _cut(str(exc), 300))}
        exit_code = 1
    finally:
        uninstall()
        finished.set()
        watchdog.cancel()
    with writing:                                             # (blocks only while the watchdog writes, then exits)
        write_result(config, out, recorder)
    sys.stdout.flush()
    return exit_code


if __name__ == "__main__":
    sys.exit(main(sys.argv))
