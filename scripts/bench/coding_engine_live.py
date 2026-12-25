"""
The live half of coding_engine_ab.py: the only part that starts an engine or a staging copy.

  StepRig       stage 1: one arm at a time on the card, through the engine's own clients (OllamaClient, LlamaCppBackend)
  StagingTasks  stage 2: a staging copy of CarlEgid with the arm's settings, its model loaded before the first task, and
                one run_coding_bench.py per run

Before an arm starts, the models Ollama holds are unloaded (the bench holds the GPU lock and the guard found nobody
asking them anything for a minute) and the card may cool down, at most machine.cool_wait_s. No model is downloaded.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for folder in (ROOT, ROOT / "scripts" / "bench"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))
import coding_engine_arms as engine_arms  # noqa: E402
import coding_staging_ab as staging  # noqa: E402
import coding_vs_openhands as campaign  # noqa: E402
import serve_speed_bench as speed  # noqa: E402
from coding_vs_openhands_rows import rows_of  # noqa: E402

ARM = "carlegid"                       # bench_command's name for an arm of CarlEgid


def empty_card(plan: dict, log) -> None:
    speed.unload_ollama()
    state = speed.wait_for_cool(plan["machine"]["cool_c"], plan["machine"]["cool_wait_s"])
    log(f"the card before the arm: {state}, {speed.gpu_used_mb()} MB in use")


class StepRig:
    def __init__(self, plan: dict, root: Path, log):
        self.plan, self.root, self.log = plan, Path(root), log
        self.ollama = self.backend = None

    async def open(self, arm):
        from engine.llm.backends.ollama_client import OllamaClient

        empty_card(self.plan, self.log)
        self.ollama = OllamaClient(campaign.OLLAMA_URL, timeout_s=self.plan["steps"]["load_s"], keep_alive="10m")
        if not arm.local:
            return self.ollama
        self.backend = engine_arms.backend(arm, self.plan, self.root / "llamacpp" / arm.name, self.ollama)
        return self.backend

    async def close(self) -> None:
        backend, client, self.backend, self.ollama = self.backend, self.ollama, None, None
        if backend is not None:
            await backend.shutdown()
        if client is not None:
            await client.aclose()

    @staticmethod
    def vram_mb() -> int:
        return speed.gpu_used_mb()


class StagingTasks:
    def __init__(self, plan: dict, root: Path, log, services=None):
        self.plan, self.root, self.log = plan, Path(root), log
        self.services = services or campaign.Services(self.root, "", log)

    def start(self, arm) -> None:
        empty_card(self.plan, self.log)
        self.services.model = arm.model
        self.services.start_staging(engine_arms.staging_sets(arm, self.plan))
        self.services.set_context(self.plan["frozen"]["num_ctx"])
        self.load(arm)

    def load(self, arm) -> None:
        """The chat bar's Model switch, ON: the model is in memory before the first task's clock starts."""
        response = campaign.httpx.post(f"{self.services.engine}/api/ollama/power", json={"on": True, "model": arm.model},
                                       timeout=self.plan["tasks"]["load_s"] + 60)
        response.raise_for_status()
        loaded = response.json()
        if loaded.get("loaded_model") != arm.model:
            raise RuntimeError(f"{arm.model} was not loaded: {loaded.get('note')}")
        self.log(f"{arm.name}: {arm.model} loaded")

    def command(self, arm, task: str, label: str) -> list[str]:
        command = campaign.bench_command([task], ARM, label, self.services.engine, self.root, self.root, (ARM,),
                                         model=arm.model)
        return [*command, "--timeout", str(self.plan["tasks"]["budget_s"])]

    def task(self, arm, task: str, label: str) -> dict | None:
        # one guard: this run's own (it stops the staging turn, voids the run and takes it again); a second one inside
        # the bench would take it again by itself, past the time this run counted
        env = {**self.services.env, "CARLEGID_LIVE_ENGINE": "off"}
        code = staging.run_bench(self.command(arm, task, label), ROOT, env, None, campaign.MAX_WAIT_S,
                                 self.root / "carlegid.log", self.log)
        if code != 0:
            self.log(f"the bench ended with code {code}")
        return rows_of(self.root / "bench" / "results.jsonl", label).get(task)

    def stop(self) -> None:
        self.services.stop()


__all__ = ["StagingTasks", "StepRig", "empty_card"]
