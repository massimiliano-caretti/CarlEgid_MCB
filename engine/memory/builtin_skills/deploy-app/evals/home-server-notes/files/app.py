"""Shared notes: a page with a form, kept in SQLite."""
import html
import os
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

DATI = os.environ.get("NOTE_DB", "note.db")
PORTA = int(os.environ.get("PORT", "8000"))


def database():
    db = sqlite3.connect(DATI)
    db.execute("CREATE TABLE IF NOT EXISTS note (id INTEGER PRIMARY KEY, testo TEXT NOT NULL)")
    return db


class Pagina(BaseHTTPRequestHandler):
    def do_GET(self):
        with database() as db:
            righe = "".join(f"<li>{html.escape(t)}</li>" for (t,) in db.execute("SELECT testo FROM note ORDER BY id"))
        corpo = f"<form method=post><input name=testo><button>Aggiungi</button></form><ul>{righe}</ul>".encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(corpo)

    def do_POST(self):
        dati = parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
        with database() as db:
            db.execute("INSERT INTO note (testo) VALUES (?)", (dati["testo"][0],))
        self.send_response(303)
        self.send_header("Location", "/")
        self.end_headers()


if __name__ == "__main__":
    ThreadingHTTPServer((os.environ.get("HOST", "127.0.0.1"), PORTA), Pagina).serve_forever()
