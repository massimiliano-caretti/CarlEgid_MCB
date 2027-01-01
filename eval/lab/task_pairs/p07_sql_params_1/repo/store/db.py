"""One SQLite connection; query(sql, params) with ? placeholders only."""
import sqlite3

_conn = sqlite3.connect(":memory:")
_conn.execute("CREATE TABLE users (name TEXT, city TEXT)")


def query(sql: str, params: tuple = ()) -> list[tuple]:
    rows = _conn.execute(sql, params).fetchall()
    _conn.commit()
    return rows
