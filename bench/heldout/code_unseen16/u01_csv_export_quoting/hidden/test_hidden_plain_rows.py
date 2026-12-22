from addressbook import Contact, DEFAULT_COLUMNS, to_csv


def test_plain_rows_unchanged():
    contacts = [Contact("Anna Neri", "anna@example.org", "050 123", "Pisa", "vip"),
                Contact("Bo", "", None, None, ""),
                Contact("Carlo Verdi", "c@v.it", "+39 333", "Lucca", "met at the fair", ["x", "y"])]
    assert to_csv(contacts) == (
        "name,email,phone,city,notes\n"
        "Anna Neri,anna@example.org,050 123,Pisa,vip\n"
        "Bo,,,,\n"
        "Carlo Verdi,c@v.it,+39 333,Lucca,met at the fair\n")
    assert to_csv(contacts, ("name", "tags")) == "name,tags\nAnna Neri,\nBo,\nCarlo Verdi,x;y\n"


def test_empty_list_is_header_only():
    assert to_csv([]) == ",".join(DEFAULT_COLUMNS) + "\n"
