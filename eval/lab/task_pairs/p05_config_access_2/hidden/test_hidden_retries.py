from conf import settings
from net.client import request_options


def test_retries():
    settings.override()
    assert request_options()["retries"] == 2
    settings.override(net_retries=5)
    assert request_options()["retries"] == 5
    assert request_options()["timeout"] == 10
    settings.override()
