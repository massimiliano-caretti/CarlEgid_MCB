"""
A real model as the reviewer of scripts/bench/review_seeded.py (PC-8.8, the reduced live step of CA-4).

The reviewer's task text is the one a coding turn gives (engine/agents/review/reviewer.py review_task), sent to a local
model through Ollama's /api/chat; its answer goes through the same JSON parsing, validation and deterministic re-check
as a turn's review. The model gets no tools here (a turn's reviewer can read files and run one test), so what this
measures is a lower bound of the review a turn runs: the diff and the task alone.

    python scripts/bench/review_seeded.py --reviewer model --model qwen3.5:9b --tasks 01 07 19 --json out.json
"""

from __future__ import annotations

import time

import httpx

OLLAMA = "http://127.0.0.1:11434"
TIMEOUT_S = 240.0
NUM_CTX = 16384


class OllamaSession:
    """engine/agents/review/reviewer.py ReviewSession over Ollama's chat, no tools; the messages kept for follow-ups."""

    def __init__(self, model: str, base: str = OLLAMA, client: httpx.AsyncClient | None = None,
                 num_ctx: int = NUM_CTX, options: dict | None = None):
        self.model_name, self.base, self.num_ctx = model, base.rstrip("/"), num_ctx
        self.options = dict(options or {})          # sampling over the defaults (the verifiers: a seed each)
        self._client = client
        self.tasks: list[str] = []
        self.messages: list[dict] = []
        self.seconds = 0.0
        self.tokens = 0

    async def _ask(self) -> str:
        body = {"model": self.model_name, "messages": self.messages, "stream": False, "think": False,
                "options": {"temperature": 0, "seed": 42, **self.options, "num_ctx": self.num_ctx}}
        started = time.perf_counter()
        if self._client is not None:
            response = await self._client.post(f"{self.base}/api/chat", json=body)
        else:
            async with httpx.AsyncClient(timeout=TIMEOUT_S) as client:
                response = await client.post(f"{self.base}/api/chat", json=body)
        self.seconds += time.perf_counter() - started
        response.raise_for_status()
        data = response.json()
        self.tokens += int(data.get("eval_count") or 0) + int(data.get("prompt_eval_count") or 0)
        answer = str((data.get("message") or {}).get("content") or "")
        self.messages.append({"role": "assistant", "content": answer})
        return answer

    async def start(self, task: str) -> str:
        self.tasks.append(task)
        self.messages = [{"role": "user", "content": task}]
        return await self._ask()

    async def follow_up(self, note: str) -> str:
        self.messages.append({"role": "user", "content": note})
        return await self._ask()
