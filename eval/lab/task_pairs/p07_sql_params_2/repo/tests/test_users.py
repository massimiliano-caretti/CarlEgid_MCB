from store import db
from store.users import add_user


def test_add():
    add_user("ann", "Rome")
    assert ("ann", "Rome") in db.query("SELECT * FROM users")
