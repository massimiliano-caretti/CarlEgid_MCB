from calcolo import con_iva


def test_con_iva():
    assert con_iva(100) == 122
    assert con_iva(10, 4) == 10.4
