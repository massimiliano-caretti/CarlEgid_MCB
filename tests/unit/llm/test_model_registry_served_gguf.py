"""
engine/llm/catalogue/model_registry.py: a GGUF that CarlEgid already serves itself (llamacpp.local_models, an extra
model source) is never listed again as "importable" into Ollama (a second copy of tens of GB, and an import that
failed live); a GGUF nobody serves still is.
"""

import asyncio

from engine.llm.catalogue.model_registry import LLAMACPP_SOURCE, ModelInfo, ModelRegistry


class NoOllama:
    async def list_models(self):
        return []


def test_a_served_gguf_is_not_importable_and_another_one_still_is(tmp_path):
    served = tmp_path / "Big_Model" / "big-Q8_0.gguf"
    other = tmp_path / "Small_Model" / "small-Q4.gguf"
    for file in (served, other):
        file.parent.mkdir()
        file.write_bytes(b"GGUF")
    registry = ModelRegistry(NoOllama(), tmp_path)
    registry.extra_sources.append(lambda: [ModelInfo(name="big:27b", source=LLAMACPP_SOURCE, gguf_path=str(served))])

    names = {info.name: info.source for info in asyncio.run(registry.refresh())}
    assert names == {"big:27b": LLAMACPP_SOURCE, "small_model:local": "importable"}
