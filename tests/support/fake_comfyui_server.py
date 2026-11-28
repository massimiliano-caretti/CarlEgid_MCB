"""
A stand-in for ComfyUI's main.py (tests/unit/integrations/comfyui/test_self_heal.py): a stdlib HTTP server on --port
that answers GET /system_stats and POST /prompt. Its folder (the working directory) holds:

  scenario.json   {"refuse_starts": [start numbers], "refusal": <the JSON body of the refusal>}
  starts.txt      how many times it was started (written at every start)
  prompts.log     one line per POST /prompt: the start number that received it

A start listed in refuse_starts refuses every prompt with HTTP 400 and the refusal, as ComfyUI does when a workflow
fails validation; any other start accepts it. Stopped by SIGTERM like the real one.
"""

from __future__ import annotations

import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path.cwd()


def _start_number() -> int:
    counter = HERE / "starts.txt"
    number = (int(counter.read_text() or 0) if counter.exists() else 0) + 1
    counter.write_text(str(number))
    return number


NUMBER = _start_number()
SCENARIO = json.loads((HERE / "scenario.json").read_text())


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, code: int, body: dict) -> None:
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self._send(200, {"system": {"comfyui_version": "fake"}} if self.path.startswith("/system_stats") else {})

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        with (HERE / "prompts.log").open("a") as log:
            log.write(f"{NUMBER}\n")
        if NUMBER in SCENARIO["refuse_starts"]:
            self._send(400, SCENARIO["refusal"])
        else:
            self._send(200, {"prompt_id": f"prompt-{NUMBER}", "number": 0, "node_errors": {}})


if __name__ == "__main__":
    port = int(sys.argv[sys.argv.index("--port") + 1])
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
