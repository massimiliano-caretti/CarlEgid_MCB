from store import db


def add_user(name: str, city: str) -> None:
    db.query("INSERT INTO users VALUES (?, ?)", (name, city))
