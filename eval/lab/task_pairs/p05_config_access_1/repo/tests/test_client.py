from net.client import request_options


def test_options():
    assert request_options()["verify"] is True
