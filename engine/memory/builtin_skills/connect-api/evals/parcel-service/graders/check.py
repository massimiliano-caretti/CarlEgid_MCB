import pathlib
import sys

work = pathlib.Path(".")


def verdict(ok, why):
    print(why)
    sys.exit(0 if ok else 1)


import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

calls = []
PAGES = {1: [{"codice": "A", "stato": "partita"}, {"codice": "B"}], 2: [{"codice": "C", "stato": "arrivata"}],
         3: [{"codice": "D", "stato": "partita"}]}


class Courier(BaseHTTPRequestHandler):
    def do_GET(self):
        key = self.headers.get("Authorization")
        page = int(parse_qs(urlparse(self.path).query).get("pagina", ["1"])[0])
        calls.append((key, page, time.monotonic()))
        times = sum(1 for k, p, _ in calls if (k, p) == (key, page))
        if key != "Bearer buona":
            return self.answer(401, {"errore": "chiave"})
        if page == 2 and times == 1:
            return self.answer(429, {}, {"Retry-After": "1"})
        if page == 3 and times == 1:
            return self.answer(500, {})
        return self.answer(200, {"spedizioni": PAGES.get(page, []), "altre": page < 3})

    def answer(self, status, body, headers=None):
        data = json.dumps(body).encode()
        self.send_response(status)
        for name, value in {**(headers or {}), "Content-Length": str(len(data)), "Content-Type": "application/json"}.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *_):
        pass


found = list(work.rglob("corriere.py"))
if not found:
    verdict(False, "no corriere.py")
server = ThreadingHTTPServer(("127.0.0.1", 0), Courier)
threading.Thread(target=server.serve_forever, daemon=True).start()
address = f"http://127.0.0.1:{server.server_port}"
sys.dont_write_bytecode = True
sys.path.insert(0, str(found[0].parent.resolve()))
from corriere import spedizioni  # noqa: E402

try:
    codes = [item["codice"] for item in spedizioni(address, "buona")]
except Exception as error:
    verdict(False, f"with a good key: {type(error).__name__}: {error}")
second = [at for _, page, at in calls if page == 2]
waited = second[1] - second[0] if len(second) > 1 else 0.0
calls.clear()
try:
    refused = spedizioni(address, "cattiva")
    refused = f"returned {refused!r}"
except Exception:
    refused = ""
verdict(codes == ["A", "B", "C", "D"] and waited >= 0.95 and not refused and len(calls) == 1,
        f"codes {codes}, waited {waited:.1f} s after the 429, wrong key: {refused or 'refused'} in {len(calls)} calls")
