from store import db
from store.users import add_user, rename_user


def test_rename():
    add_user("o'neil", "Bari")
    rename_user("o'neil", "oneil")
    names = [r[0] for r in db.query("SELECT name FROM users WHERE city = 'Bari'")]
    assert names == ["oneil"]
