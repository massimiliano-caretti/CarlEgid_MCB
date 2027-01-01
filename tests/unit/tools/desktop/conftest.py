"""
Every desktop test runs on a fake platform whose capabilities are all confirmed ("simulated": tests/support/
desktop_platform.py), so background and direct are offered exactly as before DESK-15 and no result depends on this
machine. The tests of the platforms install their own fakes; the live tests (a private Xvfb) keep the real host.
"""

from __future__ import annotations

import pytest

from tests.support.desktop_platform import fake_platform


@pytest.fixture(autouse=True)
def _desktop_platform(request):
    if request.module.__name__.endswith("_live"):
        yield None
        return
    with fake_platform("linux-x11") as host:
        yield host
