"""Review r8: dropping a provisional rule merged into an existing memory restores that memory completely."""

import asyncio
from pathlib import Path
from types import SimpleNamespace

from engine.memory.correction_learner import CorrectionLearner, CorrectionSignal, _Job


class FakeLongTerm:
    def __init__(self):
        self.updates = []

    async def update_and_reembed(self, memory_id, **fields):
        self.updates.append((memory_id, fields))
        return {"id": memory_id, **fields}

    def delete(self, memory_id, user_id=None):
        raise AssertionError("a merged memory must be restored, not deleted")


def test_drop_provisional_restores_the_type_of_the_merged_memory():
    long_term = FakeLongTerm()
    learner = CorrectionLearner(SimpleNamespace(long_term_memory=long_term))
    job = _Job("c1", None, CorrectionSignal("explicit", "x", "From now on use tabs.", strong=True), "From now on use tabs.",
               "", "", Path("."), "", provisional_id="m1",
               provisional_previous={"description": "Uses tabs", "content": "The user uses tabs.", "type": "user"})
    asyncio.run(learner._drop_provisional(job, {"id": "m1"}))
    (memory_id, fields), = long_term.updates
    assert memory_id == "m1"
    assert fields["content"] == "The user uses tabs." and fields["description"] == "Uses tabs"
    assert fields.get("type") == "user"              # re-embedded with the restored text (review r10b)
