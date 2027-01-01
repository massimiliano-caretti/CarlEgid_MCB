from units.temperature import celsius_to_fahrenheit


def test_c_to_f():
    assert celsius_to_fahrenheit(100) == 212
