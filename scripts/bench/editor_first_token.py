"""
PC-2.4: what each editor client adds to the time of the first token (docs/research/2026-12-09-editor-first-token.md).

A fake engine on a free loopback port answers the routes the clients call; its /api/chat stream sends the first token
exactly --first-ms after the request arrives, then one token every --gap-ms. Each client's own send path runs against
it, --runs times, with a pause longer than the engine's keep-alive between two sends (a person reads and types for
more than the 5 s uvicorn keeps an idle connection: every send meets closed connections, as in real use):

  vscode     the extension's real code (src/app.js send -> lib/engine_client.js -> lib/local_fetch.js -> lib/sse.js)
             under Node, with the test stand-in of the "vscode" module (editor_first_token_vscode.js)
  jetbrains  the JDK classes EngineClient.kt uses (HttpClient HTTP/1.1, ofInputStream, InputStreamReader) in the
             same request order as CarlEgidProject.kt, run with `java` (editor_first_token_jetbrains.java); the
             Kotlin and IDE layers (EDT hops, the Swing render) are not run: the render is simulated from the
             event times with the panel's render rule (--render debounce = SwingChatPanel before PC-2.4, throttle
             = after)
  acp        `python -m carlegid_cli acp` as a subprocess, spoken to over stdio as an editor does

Per send it reports: pre_ms (send -> the /api/chat request reaches the engine: round trips and setup before the
stream), requests (how many requests came before it), deliver_ms (the engine writes the first token -> the client has
it as an event), render_ms (JetBrains only, simulated) and overhead_ms (everything the client adds: total - first-ms).
The model's real time to first token is NOT measured here: the fake engine's is fixed (the pre-warm's effect on it:
scripts/bench/editor_first_token_live.py, on a staging engine). Before / after: run it from a checkout of each (the
VS Code driver uses the extension of the checkout it is in; --render debounce = the JetBrains panel before, throttle =
after).

    python scripts/bench/editor_first_token.py [--runs 15] [--tls] [--server-ms 0] [--json FILE]
        [--clients vscode,jetbrains,acp] [--jetbrains-context always|changed] [--render debounce|throttle]
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import socket
import ssl
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
CHAT_ID = "c1"
RENDER_DELAY_MS = 80                    # SwingChatPanel.RENDER_DELAY_MS


# --------------------------------------------------------------------------- #
# Fake engine
# --------------------------------------------------------------------------- #

def make_authority(folder: Path) -> tuple[Path, Path, Path]:
    """(authority certificate, server chain, server key) for 127.0.0.1, signed by a throwaway authority (openssl)."""
    openssl = shutil.which("openssl")
    if openssl is None:
        raise SystemExit("--tls needs openssl")
    ca, ca_key, key, request, leaf, ext = (folder / name for name in
                                          ("ca.pem", "ca.key", "server.key", "server.csr", "server.pem", "ext"))
    run = lambda *args: subprocess.run([openssl, *args], check=True, capture_output=True)   # noqa: E731
    run("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-keyout", str(ca_key), "-out", str(ca),
        "-subj", "/CN=bench authority", "-addext", "basicConstraints=critical,CA:TRUE",
        "-addext", "keyUsage=critical,keyCertSign")
    run("req", "-new", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key), "-out", str(request), "-subj", "/CN=b")
    ext.write_text("subjectAltName=DNS:localhost,IP:127.0.0.1\nbasicConstraints=critical,CA:FALSE\n"
                   "extendedKeyUsage=serverAuth\n")
    run("x509", "-req", "-in", str(request), "-CA", str(ca), "-CAkey", str(ca_key), "-CAcreateserial",
        "-days", "2", "-extfile", str(ext), "-out", str(leaf))
    chain = folder / "chain.pem"
    chain.write_text(leaf.read_text() + ca.read_text())
    return ca, chain, key


class FakeEngine(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, first_ms: float, gap_ms: float, tokens: int, server_ms: float, idle_s: float,
                 folder: Path, tls: bool):
        self.first_ms, self.gap_ms, self.tokens, self.server_ms = first_ms, gap_ms, tokens, server_ms
        self.folder = folder
        self.lock = threading.Lock()
        self.requests: list[tuple[float, str, str]] = []       # (arrival, method, path)
        self.firsts: list[tuple[float, float]] = []            # (/api/chat arrival, first token written)
        handler = type("Handler", (Handler,), {"timeout": idle_s})
        super().__init__(("127.0.0.1", 0), handler)
        self.ca = None
        if tls:
            self.ca, chain, key = make_authority(folder)
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(chain, key)
            self.socket = context.wrap_socket(self.socket, server_side=True, do_handshake_on_connect=False)
        self.url = f"{'https' if tls else 'http'}://127.0.0.1:{self.server_address[1]}"

    def handle_error(self, request, client_address) -> None:        # a probe that closed early: not a finding
        pass

    def reset(self) -> None:
        with self.lock:
            self.requests.clear()
            self.firsts.clear()

    def note(self, method: str, path: str) -> float:
        now = time.time()
        with self.lock:
            self.requests.append((now, method, path))
        return now


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"          # keep-alive, closed after `timeout` idle seconds (uvicorn: 5 s)
    server: FakeEngine

    def setup(self) -> None:
        # as uvicorn (asyncio sets TCP_NODELAY on every accepted socket): no Nagle wait between two small writes
        self.request.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        if isinstance(self.request, ssl.SSLSocket):                    # the handshake in this connection's thread
            self.request.settimeout(10)
            self.request.do_handshake()
        super().setup()

    def log_message(self, *args):          # quiet
        pass

    def log_error(self, *args):            # the idle timeouts are expected
        pass

    def _json(self, body, status: int = 200) -> None:
        if self.server.server_ms:
            time.sleep(self.server.server_ms / 1000)
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _body(self) -> dict:
        size = int(self.headers.get("Content-Length") or 0)
        try:
            return json.loads(self.rfile.read(size) or b"{}") if size else {}
        except ValueError:
            return {}

    def do_GET(self):                      # noqa: N802
        self.server.note("GET", self.path)
        path = self.path.split("?")[0]
        if path == "/api/tls/authority.crt" and self.server.ca:
            data = self.server.ca.read_bytes()
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        answers = {
            "/api/health": {"status": "ok"}, "/api/auth/me": {"user": None}, "/api/models": [],
            "/api/projects": [], "/api/conversations": [],
            "/api/editor/capabilities": {"api": 3, "features": ["context", "prewarm"]},
            f"/api/conversations/{CHAT_ID}": {"id": CHAT_ID, "title": "", "code_folder": str(self.server.folder),
                                              "messages": []},
            f"/api/conversations/{CHAT_ID}/commands": {"commands": []},
        }
        self._json(answers[path] if path in answers else {"detail": "Not Found"}, 200 if path in answers else 404)

    def do_PATCH(self):                    # noqa: N802
        self.server.note("PATCH", self.path)
        self._body()
        self._json({"id": CHAT_ID})

    def do_POST(self):                     # noqa: N802
        arrival = self.server.note("POST", self.path)
        body = self._body()
        if self.path == "/api/chat":
            return self._stream(arrival)
        answers = {"/api/editor/context": {"ok": True, "file": ""}, "/api/conversations": {"id": CHAT_ID},
                   "/api/editor/prewarm": {"state": "off", "model": "", "reason": ""},
                   f"/api/chat/{CHAT_ID}/stop": {"stopped": False}}
        if self.path in answers:
            return self._json(answers[self.path])
        return self._json({"detail": f"Not Found ({len(body)})"}, 404)

    def _event(self, event: dict) -> None:
        data = f"data: {json.dumps(event)}\n\n".encode()
        self.wfile.write(f"{len(data):x}\r\n".encode() + data + b"\r\n")
        self.wfile.flush()

    def _stream(self, arrival: float) -> None:
        engine = self.server
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        self._event({"type": "activity", "phase": "queued", "elapsed_s": 0})
        self._event({"type": "message_start", "message": {"role": "assistant"}})
        for index in range(engine.tokens):
            due = arrival + (engine.first_ms + index * engine.gap_ms) / 1000
            time.sleep(max(0.0, due - time.time()))
            self._event({"type": "token", "text": f"word{index} "})
            if index == 0:
                with engine.lock:
                    engine.firsts.append((arrival, time.time()))
        self._event({"type": "message_end", "message": {"role": "assistant", "content": ""}})
        self._event({"type": "done"})
        self.wfile.write(b"0\r\n\r\n")
        self.wfile.flush()


# --------------------------------------------------------------------------- #
# Clients
# --------------------------------------------------------------------------- #

def run_vscode(engine: FakeEngine, args, work: Path) -> list[dict]:
    node = shutil.which("node")
    if node is None:
        raise RuntimeError("node is not installed")
    command = [node, str(HERE / "editor_first_token_vscode.js"), engine.url, str(engine.ca or ""), str(args.runs),
               str(int(args.pause_s * 1000)), str(work)]
    return _json_lines(subprocess.run(command, capture_output=True, text=True, timeout=600, check=False))


def run_jetbrains(engine: FakeEngine, args, work: Path) -> list[dict]:
    java = shutil.which("java")
    if java is None:
        raise RuntimeError("java is not installed")
    command = [java, str(HERE / "editor_first_token_jetbrains.java"), engine.url, str(engine.ca or ""),
               str(args.runs), str(int(args.pause_s * 1000)), args.jetbrains_context, str(work)]
    rows = _json_lines(subprocess.run(command, capture_output=True, text=True, timeout=600, check=False))
    for row in rows:
        events = row.pop("events")
        first = next(t for t, kind in events if kind == "token")
        row["t_first"] = first
        row["t_shown"] = render_time([t for t, _ in events], first, args.render)
    return rows


def render_time(times: list[float], first: float, rule: str) -> float:
    """When the Swing panel draws the first token. debounce: every event cancels the planned render and plans one
    RENDER_DELAY_MS later (before PC-2.4); throttle: the first token of an answer is drawn at once."""
    if rule == "throttle":
        return first
    delay = RENDER_DELAY_MS / 1000
    ordered = sorted(times)
    for index, moment in enumerate(ordered):
        following = ordered[index + 1] if index + 1 < len(ordered) else None
        fire = moment + delay
        if fire >= first and (following is None or following > fire):
            return fire
    return ordered[-1] + delay


def run_acp(engine: FakeEngine, args, work: Path) -> list[dict]:
    config = work / "acp-config"
    config.mkdir(exist_ok=True)
    if engine.ca:
        shutil.copy(engine.ca, config / "authority.pem")          # pinned, as after a first use
    env = {**os.environ, "CARLEGID_CLI_CONFIG": str(config / "cli.json"), "CARLEGID_HOME": str(config),
           "PYTHONPATH": str(ROOT / "integrations" / "cli")}
    env.pop("CARLEGID_TOKEN", None)
    process = subprocess.Popen([sys.executable, "-m", "carlegid_cli", "acp", "--engine", engine.url],
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                               text=True, bufsize=1, env=env, cwd=str(work))
    lines: list[tuple[float, dict]] = []
    arrived = threading.Condition()

    def reader() -> None:
        for line in process.stdout:
            with arrived:
                lines.append((time.time(), json.loads(line)))
                arrived.notify_all()

    threading.Thread(target=reader, daemon=True).start()

    def call(request_id: int, method: str, params: dict) -> tuple[float, int]:
        start, mark = time.time(), len(lines)
        process.stdin.write(json.dumps({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}) + "\n")
        process.stdin.flush()
        with arrived:
            arrived.wait_for(lambda: any(m.get("id") == request_id for _, m in lines[mark:]), timeout=60)
        return start, mark

    try:
        call(1, "initialize", {"protocolVersion": 1, "clientCapabilities": {}})
        call(2, "session/new", {"cwd": str(work), "mcpServers": []})
        session = next(m["result"]["sessionId"] for _, m in lines if m.get("id") == 2)
        rows = []
        for run in range(args.runs):
            time.sleep(args.pause_s)
            start, mark = call(10 + run, "session/prompt",
                               {"sessionId": session, "prompt": [{"type": "text", "text": f"hello {run}"}]})
            first = next(t for t, m in lines[mark:] if m.get("method") == "session/update"
                         and m["params"]["update"].get("sessionUpdate") == "agent_message_chunk")
            rows.append({"run": run, "t_send": start, "t_first": first, "t_shown": first})
        return rows
    finally:
        process.stdin.close()
        process.wait(timeout=10)


def _json_lines(done: subprocess.CompletedProcess) -> list[dict]:
    rows = [json.loads(line) for line in done.stdout.splitlines() if line.startswith("{")]
    if done.returncode != 0 or not rows:
        raise RuntimeError(f"driver failed ({done.returncode}): {done.stderr[-2000:]}")
    return rows


# --------------------------------------------------------------------------- #
# Analysis
# --------------------------------------------------------------------------- #

def analyse(rows: list[dict], engine: FakeEngine) -> list[dict]:
    """Each send joined with the engine's log: its /api/chat arrival, the requests before it, the first token."""
    requests = sorted(engine.requests)
    chats = [t for t, method, path in requests if method == "POST" and path == "/api/chat"]
    firsts = sorted(engine.firsts)
    out = []
    for row in rows:
        arrival = next(t for t in chats if t >= row["t_send"] - 0.001)
        written = next(w for a, w in firsts if abs(a - arrival) < 1e-6)
        earlier = [(t, m, p) for t, m, p in requests if row["t_send"] - 0.001 <= t < arrival]
        before = [f"{m} {re.sub(r'/c1', '/{id}', p)}" for _, m, p in earlier]
        out.append({"run": row["run"], "pre_ms": (arrival - row["t_send"]) * 1000, "requests": before,
                    "request_at_ms": [round((t - row["t_send"]) * 1000, 2) for t, _, _ in earlier],
                    "deliver_ms": (row["t_first"] - written) * 1000,
                    "render_ms": (row["t_shown"] - row["t_first"]) * 1000,
                    "overhead_ms": (row["t_shown"] - row["t_send"]) * 1000 - engine.first_ms})
    return out


def summary(rows: list[dict]) -> dict:
    def stats(key: str, items: list[dict]) -> dict:
        values = sorted(item[key] for item in items)
        if not values:
            return {}
        p90 = values[min(len(values) - 1, int(round(0.9 * (len(values) - 1))))]
        return {"median": round(statistics.median(values), 2), "p90": round(p90, 2), "max": round(values[-1], 2)}

    later = rows[1:]
    return {"first_send": {key: round(rows[0][key], 2) for key in ("pre_ms", "deliver_ms", "render_ms", "overhead_ms")}
            | {"requests": rows[0]["requests"]},
            "later_sends": {key: stats(key, later) for key in ("pre_ms", "deliver_ms", "render_ms", "overhead_ms")}
            | {"requests": sorted({" + ".join(r["requests"]) or "none" for r in later})}}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--runs", type=int, default=15)
    parser.add_argument("--first-ms", type=float, default=300.0, help="the fake model's time to first token")
    parser.add_argument("--gap-ms", type=float, default=25.0, help="time between two tokens")
    parser.add_argument("--tokens", type=int, default=40)
    parser.add_argument("--server-ms", type=float, default=0.0, help="time the engine spends on each JSON request")
    parser.add_argument("--idle-s", type=float, default=0.3, help="keep-alive of the fake engine (uvicorn: 5 s)")
    parser.add_argument("--pause-s", type=float, default=0.6, help="pause between sends (longer than --idle-s)")
    parser.add_argument("--tls", action="store_true", help="HTTPS with a throwaway local authority")
    parser.add_argument("--clients", default="vscode,jetbrains,acp")
    parser.add_argument("--jetbrains-context", choices=("always", "changed"), default="always",
                        help="always: the context posted before every send (the plugin, before and after PC-2.4); "
                             "changed: only when new, to see what that round trip costs (not shipped: the engine "
                             "keeps one context per account, two IDE windows would answer with each other's)")
    parser.add_argument("--render", choices=("debounce", "throttle"), default="debounce")
    parser.add_argument("--json", type=Path, help="write the rows and the summary here")
    args = parser.parse_args()
    runners = {"vscode": run_vscode, "jetbrains": run_jetbrains, "acp": run_acp}
    report: dict = {"settings": {k: (str(v) if isinstance(v, Path) else v) for k, v in vars(args).items()},
                    "clients": {}}
    with tempfile.TemporaryDirectory(prefix="carlegid-first-token-") as temp:
        work = Path(temp)
        engine = FakeEngine(args.first_ms, args.gap_ms, args.tokens, args.server_ms, args.idle_s, work, args.tls)
        threading.Thread(target=engine.serve_forever, daemon=True).start()
        try:
            for name in [c.strip() for c in args.clients.split(",") if c.strip()]:
                engine.reset()
                try:
                    rows = analyse(runners[name](engine, args, work), engine)
                except RuntimeError as exc:
                    report["clients"][name] = {"error": str(exc)}
                    print(f"{name}: not measured ({exc})", file=sys.stderr)
                    continue
                report["clients"][name] = {"summary": summary(rows), "rows": rows}
                print(f"{name}: {json.dumps(report['clients'][name]['summary'])}")
        finally:
            engine.shutdown()
    if args.json:
        args.json.write_text(json.dumps(report, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
