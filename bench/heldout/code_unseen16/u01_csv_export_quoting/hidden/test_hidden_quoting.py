import csv
import io

from addressbook import Contact, to_csv


def parse(text):
    return list(csv.reader(io.StringIO(text, newline="")))


def test_comma_in_name_is_quoted():
    text = to_csv([Contact("Rossi, Mario", "m@r.it", None, "Roma", "")])
    assert text.splitlines()[1] == '"Rossi, Mario",m@r.it,,Roma,'
    assert parse(text)[1] == ["Rossi, Mario", "m@r.it", "", "Roma", ""]


def test_inner_quotes_are_doubled():
    text = to_csv([Contact("Ugo", notes='says "hi" twice')], ("name", "notes"))
    assert text == 'name,notes\nUgo,"says ""hi"" twice"\n'


def test_newline_stays_inside_one_record():
    contacts = [Contact("Lia", notes="line one\nline two"), Contact("Max", notes="ok")]
    rows = parse(to_csv(contacts, ("name", "notes")))
    assert rows == [["name", "notes"], ["Lia", "line one\nline two"], ["Max", "ok"]]


def test_tags_with_comma_round_trip():
    rows = parse(to_csv([Contact("Pia", tags=["a,b", "c"])], ("name", "tags")))
    assert rows[1] == ["Pia", "a,b;c"]
