from rules.password import MAX_LENGTH, problems, strength


def test_acceptable():
    assert problems("Abcdefg1") == []


def test_length_bounds():
    assert "too short" in problems("Abcdef1")
    assert "too short" not in problems("Abcdefg1")
    assert "too long" not in problems("A1" + "a" * (MAX_LENGTH - 2))
    assert "too long" in problems("A1" + "a" * (MAX_LENGTH - 1))


def test_digit_upper_space():
    assert problems("Abcdefgh") == ["no digit"]
    assert problems("abcdefg1") == ["no upper case"]
    assert problems("Abc defg1") == ["contains a space"]
    assert problems("Abc\tdefg1") == []


def test_user_name():
    assert problems("XmarioX12", user="Mario") == ["contains the user name"]
    assert problems("Abcdefg1", user="mario") == []


def test_strength():
    assert strength("Abcdefg1") == "medium"
    assert strength("Abcdefgh") == "weak"
    assert strength("Abcdefghij1!") == "strong"
    assert strength("Abcdefgh1!") == "medium"
    assert strength("abcdefgh1!") == "medium"
    assert strength("Ab1!") == "weak"
