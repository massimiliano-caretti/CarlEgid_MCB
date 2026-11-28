"""
A FAKE language server for the tests (stdio, Content-Length framing). It understands a tiny Python-like world by
whole-word search over the *.py files of the workspace, which is enough to exercise the client, the manager and the
refactor tool without any real server installed.

Implements: initialize, shutdown/exit, didOpen/didChange/didClose (publishes diagnostics), definition, references,
hover, documentSymbol, workspace/symbol, prepareRename, rename, prepareCallHierarchy + incoming/outgoing calls,
workspace/willRenameFiles (with --will-rename).

Options:
  --log FILE           append every received method name (one per line)
  --no-prepare         prepareRename answers null (the position "cannot be renamed")
  --no-prepare-provider  rename without prepareProvider
  --doc-changes        rename answers with documentChanges (versioned) instead of changes
  --will-rename        advertise and implement workspace/willRenameFiles (Python import updates)
  --crash-once MARKER  exit abruptly on the first `references` request if MARKER does not exist (then create it)
  --slow METHOD:SECONDS  sleep before answering METHOD
  --pull-diagnostics   advertise diagnosticProvider and answer textDocument/diagnostic
Diagnostics: every identifier starting with `missing_` is reported as `"<name>" is not defined` (error).
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path
from urllib.parse import unquote, urlparse

ARGS = sys.argv[1:]


def option(name: str) -> str | None:
    if name in ARGS:
        index = ARGS.index(name)
        return ARGS[index + 1] if index + 1 < len(ARGS) and not ARGS[index + 1].startswith("--") else ""
    return None


LOG = option("--log")
SLOW = {}
if option("--slow"):
    method, _, seconds = option("--slow").partition(":")
    SLOW[method] = float(seconds or 5)

ROOT: Path | None = None
OPEN: dict[str, tuple[int, str]] = {}
KEYWORDS = {"def", "class", "return", "import", "from", "if", "else", "for", "in", "while", "pass", "None", "True", "False"}


def log(method: str) -> None:
    if LOG:
        with open(LOG, "a", encoding="utf-8") as handle:
            handle.write(method + "\n")


def read() -> dict | None:
    length = None
    while True:
        line = sys.stdin.buffer.readline()
        if not line:
            return None
        text = line.decode().strip()
        if not text:
            if length is None:
                continue
            break
        name, _, value = text.partition(":")
        if name.lower() == "content-length":
            length = int(value)
    return json.loads(sys.stdin.buffer.read(length))


def send(payload: dict) -> None:
    body = json.dumps(payload).encode()
    sys.stdout.buffer.write(f"Content-Length: {len(body)}\r\n\r\n".encode() + body)
    sys.stdout.buffer.flush()


def to_path(uri: str) -> Path:
    return Path(unquote(urlparse(uri).path))


def to_uri(path: Path) -> str:
    return path.resolve().as_uri()


def text_of(path: Path) -> str:
    known = OPEN.get(to_uri(path))
    if known is not None:
        return known[1]
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return ""


def files() -> list[Path]:
    return sorted(p for p in ROOT.rglob("*.py") if "__pycache__" not in p.parts)


def word_at(text: str, line: int, character: int) -> tuple[str, int, int]:
    lines = text.split("\n")
    if line >= len(lines):
        return "", 0, 0
    current = lines[line]
    for match in re.finditer(r"[A-Za-z_]\w*", current):
        if match.start() <= character <= match.end():
            return match.group(0), match.start(), match.end()
    return "", 0, 0


def rng(line: int, start: int, end: int) -> dict:
    return {"start": {"line": line, "character": start}, "end": {"line": line, "character": end}}


def occurrences(word: str) -> list[tuple[Path, int, int, int]]:
    result = []
    pattern = re.compile(rf"\b{re.escape(word)}\b")
    for path in files():
        for number, line in enumerate(text_of(path).split("\n")):
            for match in pattern.finditer(line):
                result.append((path, number, match.start(), match.end()))
    return result


def definitions(word: str) -> list[tuple[Path, int, int, int]]:
    result = []
    pattern = re.compile(rf"^\s*(def|class)\s+({re.escape(word)})\b")
    for path in files():
        for number, line in enumerate(text_of(path).split("\n")):
            match = pattern.match(line)
            if match:
                result.append((path, number, match.start(2), match.end(2)))
    return result


def symbols_of(path: Path) -> list[dict]:
    top: list[dict] = []
    current_class = None
    lines = text_of(path).split("\n")
    for number, line in enumerate(lines):
        match = re.match(r"^(\s*)(def|class)\s+(\w+)", line)
        if not match:
            continue
        indent, kind, name = match.groups()
        symbol = {"name": name, "kind": 5 if kind == "class" else (6 if indent else 12), "detail": line.strip(),
                  "range": rng(number, 0, len(line)), "selectionRange": rng(number, match.start(3), match.end(3)),
                  "children": []}
        if indent and current_class is not None:
            current_class["children"].append(symbol)
        else:
            top.append(symbol)
            current_class = symbol if kind == "class" else None
    return top


def enclosing_function(path: Path, line: int) -> tuple[str, int, int, int] | None:
    lines = text_of(path).split("\n")
    for number in range(line, -1, -1):
        match = re.match(r"^\s*def\s+(\w+)", lines[number])
        if match:
            return match.group(1), number, match.start(1), match.end(1)
    return None


def diagnostics_for(uri: str, text: str) -> dict:
    items = []
    for number, line in enumerate(text.split("\n")):
        for match in re.finditer(r"\bmissing_\w+", line):
            items.append({"range": rng(number, match.start(), match.end()), "severity": 1, "source": "fake",
                          "message": f"\"{match.group(0)}\" is not defined", "code": "undefined"})
    return {"uri": uri, "diagnostics": items, "version": OPEN.get(uri, (None,))[0]}


def item_for(path: Path, number: int, start: int, end: int, name: str) -> dict:
    return {"name": name, "kind": 12, "uri": to_uri(path), "range": rng(number, 0, end), "selectionRange": rng(number, start, end)}


def handle(method: str, params: dict):
    global ROOT
    if method == "initialize":
        ROOT = to_path(params["rootUri"])
        rename = {"prepareProvider": True} if option("--no-prepare-provider") is None else True
        capabilities = {"textDocumentSync": 1, "definitionProvider": True, "referencesProvider": True,
                        "hoverProvider": True, "documentSymbolProvider": True, "workspaceSymbolProvider": True,
                        "renameProvider": rename, "callHierarchyProvider": True, "positionEncoding": "utf-16"}
        if option("--will-rename") is not None:
            capabilities["workspace"] = {"fileOperations": {"willRename": {"filters": [{"pattern": {"glob": "**/*.py"}}]}}}
        if option("--pull-diagnostics") is not None:
            capabilities["diagnosticProvider"] = {"interFileDependencies": False, "workspaceDiagnostics": False}
        return {"capabilities": capabilities, "serverInfo": {"name": "fake-lsp", "version": "1"}}
    if method == "shutdown":
        return None
    document = (params or {}).get("textDocument") or {}
    position = (params or {}).get("position") or {}
    path = to_path(document["uri"]) if document.get("uri") else None
    if method in ("textDocument/definition", "textDocument/references", "textDocument/hover",
                  "textDocument/prepareRename", "textDocument/rename", "textDocument/prepareCallHierarchy"):
        word, start, end = word_at(text_of(path), position.get("line", 0), position.get("character", 0))
        if method == "textDocument/definition":
            return [{"uri": to_uri(p), "range": rng(n, s, e)} for p, n, s, e in definitions(word)]
        if method == "textDocument/references":
            if option("--crash-once") is not None:
                marker = Path(option("--crash-once"))
                if not marker.exists():
                    marker.write_text("crashed")
                    sys.stderr.write("fake server crashing on purpose\n")
                    sys.stderr.flush()
                    os._exit(3)
            include = (params.get("context") or {}).get("includeDeclaration", True)
            defs = {(p, n) for p, n, s, e in definitions(word)}
            return [{"uri": to_uri(p), "range": rng(n, s, e)} for p, n, s, e in occurrences(word)
                    if include or (p, n) not in defs]
        if method == "textDocument/hover":
            found = definitions(word)
            if not found:
                return None
            p, n, s, e = found[0]
            return {"contents": {"kind": "plaintext", "value": text_of(p).split("\n")[n].strip()}}
        if method == "textDocument/prepareRename":
            if option("--no-prepare") is not None or not word or word in KEYWORDS:
                return None
            return {"range": rng(position["line"], start, end), "placeholder": word}
        if method == "textDocument/rename":
            new_name = params["newName"]
            by_file: dict[str, list] = {}
            for p, n, s, e in occurrences(word):
                by_file.setdefault(to_uri(p), []).append({"range": rng(n, s, e), "newText": new_name})
            if option("--doc-changes") is not None:
                return {"documentChanges": [{"textDocument": {"uri": uri, "version": OPEN.get(uri, (None,))[0]},
                                             "edits": edits} for uri, edits in by_file.items()]}
            return {"changes": by_file}
        if method == "textDocument/prepareCallHierarchy":
            found = definitions(word)
            return [item_for(p, n, s, e, word) for p, n, s, e in found[:1]] or None
    if method == "callHierarchy/incomingCalls":
        name = params["item"]["name"]
        callers: dict[tuple, list] = {}
        for p, n, s, e in occurrences(name):
            line = text_of(p).split("\n")[n]
            if not line[e:].lstrip().startswith("(") or re.match(r"^\s*def\s", line):
                continue
            function = enclosing_function(p, n)
            if function:
                callers.setdefault((p, *function), []).append(rng(n, s, e))
        return [{"from": item_for(p, fn, fs, fe, fname), "fromRanges": ranges}
                for (p, fname, fn, fs, fe), ranges in callers.items()]
    if method == "callHierarchy/outgoingCalls":
        item = params["item"]
        p = to_path(item["uri"])
        lines = text_of(p).split("\n")
        start = item["selectionRange"]["start"]["line"]
        result = []
        for number in range(start + 1, len(lines)):
            if re.match(r"^\S", lines[number]) or re.match(r"^\s*def\s", lines[number]):
                break
            for match in re.finditer(r"(\w+)\(", lines[number]):
                for dp, dn, ds, de in definitions(match.group(1)):
                    result.append({"to": item_for(dp, dn, ds, de, match.group(1)),
                                   "fromRanges": [rng(number, match.start(1), match.end(1))]})
        return result
    if method == "textDocument/documentSymbol":
        return symbols_of(path)
    if method == "workspace/symbol":
        query = params.get("query", "")
        result = []
        for p in files():
            for number, line in enumerate(text_of(p).split("\n")):
                match = re.match(r"^\s*(def|class)\s+(\w+)", line)
                if match and query in match.group(2):
                    result.append({"name": match.group(2), "kind": 5 if match.group(1) == "class" else 12,
                                   "location": {"uri": to_uri(p), "range": rng(number, match.start(2), match.end(2))}})
        return result
    if method == "textDocument/diagnostic":
        return {"kind": "full", "items": diagnostics_for(document["uri"], text_of(path))["diagnostics"]}
    if method == "workspace/willRenameFiles":
        changes: dict[str, list] = {}
        for entry in params["files"]:
            old_module = to_path(entry["oldUri"]).stem
            new_module = to_path(entry["newUri"]).stem
            for p in files():
                for number, line in enumerate(text_of(p).split("\n")):
                    match = re.match(rf"^(\s*(?:from|import)\s+)({re.escape(old_module)})\b", line)
                    if match:
                        changes.setdefault(to_uri(p), []).append(
                            {"range": rng(number, match.start(2), match.end(2)), "newText": new_module})
        return {"changes": changes}
    raise KeyError(method)


def main() -> None:
    while True:
        message = read()
        if message is None:
            return
        method = message.get("method")
        log(str(method))
        if method in SLOW:
            time.sleep(SLOW[method])
        if "id" not in message:
            params = message.get("params") or {}
            if method == "exit":
                sys.exit(0)
            if method == "textDocument/didOpen":
                document = params["textDocument"]
                OPEN[document["uri"]] = (document["version"], document["text"])
                if option("--pull-diagnostics") is None:
                    send({"jsonrpc": "2.0", "method": "textDocument/publishDiagnostics",
                          "params": diagnostics_for(document["uri"], document["text"])})
            elif method == "textDocument/didChange":
                document = params["textDocument"]
                OPEN[document["uri"]] = (document["version"], params["contentChanges"][-1]["text"])
                if option("--pull-diagnostics") is None:
                    send({"jsonrpc": "2.0", "method": "textDocument/publishDiagnostics",
                          "params": diagnostics_for(document["uri"], OPEN[document["uri"]][1])})
            elif method == "textDocument/didClose":
                OPEN.pop(params["textDocument"]["uri"], None)
            continue
        if method is None:
            continue                                     # answer to a request of ours (none are sent)
        try:
            result = handle(method, message.get("params") or {})
            send({"jsonrpc": "2.0", "id": message["id"], "result": result})
        except KeyError:
            send({"jsonrpc": "2.0", "id": message["id"], "error": {"code": -32601, "message": f"unknown {method}"}})


if __name__ == "__main__":
    main()
