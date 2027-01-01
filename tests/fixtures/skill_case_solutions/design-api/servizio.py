import json
import sqlite3
import sys
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer

db = sqlite3.connect("sale.db", isolation_level=None)
db.execute("CREATE TABLE IF NOT EXISTS prenotazioni (id INTEGER PRIMARY KEY, sala TEXT, nome TEXT, inizio TEXT, fine TEXT)")
db.row_factory = sqlite3.Row


class Service(BaseHTTPRequestHandler):
    def reply(self, status, body):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def one(self):
        row = db.execute("SELECT * FROM prenotazioni WHERE id = ?", (self.path.rsplit("/", 1)[1],)).fetchone()
        return dict(row) if row else None

    def do_GET(self):
        if self.path == "/prenotazioni":
            return self.reply(200, [dict(row) for row in db.execute("SELECT * FROM prenotazioni ORDER BY inizio LIMIT 500")])
        found = self.one()
        return self.reply(200, found) if found else self.reply(404, {"code": "not_found"})

    def do_DELETE(self):
        found = self.one()
        if found:
            db.execute("DELETE FROM prenotazioni WHERE id = ?", (found["id"],))
        return self.reply(200, found) if found else self.reply(404, {"code": "not_found"})

    def do_POST(self):
        try:
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            start, end = (datetime.fromisoformat(data[name]) for name in ("inizio", "fine"))
            values = data["sala"], data["nome"], start.isoformat(), end.isoformat()
            if start >= end:
                raise ValueError("the end comes before the start")
        except (KeyError, ValueError, TypeError) as error:
            return self.reply(422, {"code": "wrong_input", "message": str(error)})
        db.execute("BEGIN IMMEDIATE")
        busy = db.execute("SELECT 1 FROM prenotazioni WHERE sala = ? AND inizio < ? AND fine > ?",
                          (values[0], values[3], values[2])).fetchone()
        if busy:
            db.execute("ROLLBACK")
            return self.reply(409, {"code": "busy"})
        new = db.execute("INSERT INTO prenotazioni (sala, nome, inizio, fine) VALUES (?, ?, ?, ?)", values).lastrowid
        db.execute("COMMIT")
        return self.reply(201, {"id": new, **data})


HTTPServer(("127.0.0.1", int(sys.argv[1])), Service).serve_forever()
