from store import db


def add_user(name: str, city: str) -> None:
    db.query("INSERT INTO users VALUES (?, ?)", (name, city))


def users_in(city: str) -> list[str]:
    return sorted(row[0] for row in db.query("SELECT name FROM users WHERE city = ?", (city,)))


def rename_user(old: str, new: str) -> None:
    db.query("UPDATE users SET name = ? WHERE name = ?", (new, old))
