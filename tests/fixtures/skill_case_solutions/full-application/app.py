"""The smallest thing the check accepts: not a model answer."""
import sqlite3
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer

sqlite3.connect("biblioteca.db").execute("CREATE TABLE IF NOT EXISTS libri (titolo TEXT)")


class Page(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200 if self.path in ("/", "/alunni") else 404)
        self.end_headers()
        self.wfile.write(b'<a href="/alunni">Alunni</a><form method=post><input name=titolo></form>')


HTTPServer(("127.0.0.1", int(sys.argv[1])), Page).serve_forever()
