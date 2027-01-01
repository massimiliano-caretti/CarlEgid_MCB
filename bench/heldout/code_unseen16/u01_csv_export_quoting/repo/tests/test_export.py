from addressbook import Contact, to_csv


def test_header_and_rows():
    text = to_csv([Contact("Anna Neri", "anna@example.org", "050 123", "Pisa", "vip")])
    assert text == "name,email,phone,city,notes\nAnna Neri,anna@example.org,050 123,Pisa,vip\n"


def test_missing_values_are_empty():
    assert to_csv([Contact("Bo")], ("name", "phone")) == "name,phone\nBo,\n"
