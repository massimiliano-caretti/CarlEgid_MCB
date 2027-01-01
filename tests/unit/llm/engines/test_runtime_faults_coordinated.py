"""
RT-2: RT-1's eight faults (test_runtime_faults.py) checked again with the runtime coordinator attached to every
lifecycle (engines.runtime_coordinator on): its make_room, retire and identity paths keep every RT-1 guarantee.
"""

from __future__ import annotations

import pytest

from engine.llm.engines import lifecycle
from engine.llm.engines.coordinator import RuntimeCoordinator
from tests.unit.llm.engines.test_runtime_faults import *  # noqa: F401,F403  (the same tests, collected here again)


@pytest.fixture(autouse=True)
def coordinated(monkeypatch):
    made = lifecycle.EngineLifecycle.__init__

    def attached(self, *args, **kwargs):
        made(self, *args, **kwargs)
        RuntimeCoordinator(self, None).attach()
    monkeypatch.setattr(lifecycle.EngineLifecycle, "__init__", attached)
