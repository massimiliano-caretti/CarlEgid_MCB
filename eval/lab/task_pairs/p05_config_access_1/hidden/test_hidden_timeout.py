from conf import settings
from net.client import request_options


def test_default():
    settings.override()
    assert request_options()["timeout"] == 10


def test_set():
    settings.override(net_timeout=3)
    assert request_options()["timeout"] == 3
    settings.override()
