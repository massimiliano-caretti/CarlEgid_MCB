"""
A switched-off feature costs nothing at start-up: with the shipped switches (speech.stt_parakeet both since the trials
of 2026-12-19, its worker starting on the first speech request only; knowledge.granite_docling off,
knowledge.reranker auto with no reranker GGUF, no separation asked) a real start (the app built, its lifespan run, a
first request) imports none of their workers. Measured in a fresh process, as the minimal profile is
(tests/unit/app/test_features.py).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]

# The modules a start with the defaults must not load: the workers of the optional engines, their GPU lease and
# their helpers (run as programs in their own environments, never imported by the engine)
OFF_AT_START = ("engine.assistant.speech.parakeet_worker", "engine.knowledge.reranker_server",
                "engine.knowledge.granite_docling", "engine.llm.residency.helper_gpu", "engine.sandbox.helpers",
                # RAG-NLI's knowledge.claim_nli: off, its worker module is never imported
                "engine.knowledge.claim_nli",
                # FEAT-22's knowledge.pgvector: off, no vector-store module nor Postgres client is imported
                "engine.knowledge.vector_stores", "psycopg", "pgvector",
                # RT-7's switches (engines.adaptive_keep_alive, predict_context_growth, slot_across_swaps,
                # small_model_coexistence, agent.stable_agent_prefix): off, none of their modules is imported
                "engine.llm.engines.memory_reuse", "engine.llm.engines.keep_alive", "engine.llm.engines.chat_growth",
                "engine.llm.backends.llamacpp.slot_keep", "engine.llm.residency.coexistence",
                "engine.agents.specialists.agent_prefix",
                # RT-8's engines.native_suspend: off, its modules are never imported
                "engine.llm.engines.native_suspend", "engine.llm.engines.suspend_adapters",
                "engine.llm.engines.suspend_costs",
                # RT-9's engines.llamacpp_router, adaptive_parallel, drafter_per_task, param_autocalibration: off,
                # none of their modules is imported
                "engine.llm.engines.throughput", "engine.llm.backends.llamacpp.router_host",
                "engine.llm.backends.llamacpp.router_preset", "engine.llm.engines.router_compare",
                "engine.llm.engines.adaptive_slots", "engine.llm.speeds.drafter_net", "engine.llm.engines.param_space",
                "engine.llm.engines.param_tuner", "engine.llm.engines.calibration_params",
                # desktop_agent (DESK): off, the desktop helper's modules are never imported (docs/DESKD.md)
                "engine.tools.desktop.deskd_route", "engine.tools.desktop.deskd_client",
                "engine.tools.desktop.deskd_proto", "engine.tools.desktop.deskd_release",
                "engine.tools.desktop.deskd_build",
                # desktop_agent.overlay (DESK-05 / DESK-D1): off, neither the X11 window nor the GNOME Shell link
                "engine.tools.desktop.overlay_window", "engine.tools.desktop.overlay_gnome")

CHILD = """
import json, os, sys
from pathlib import Path
folder = Path(sys.argv[1])
folder.mkdir(parents=True)
from tests import conftest as setup
os.environ["CARLEGID_CONFIG"] = str(setup.write_isolated_config(folder))
from engine.core import settings as settings_module
settings_module.get_settings.cache_clear()
settings = settings_module.get_settings()
from fastapi.testclient import TestClient
from engine.main import create_app
app = create_app()
built = sorted(sys.modules)
with TestClient(app, client=("127.0.0.1", 50000)) as client:     # the real lifespan: tools, jobs, stop
    client.get("/api/ready")
    started = sorted(sys.modules)
OFF = json.loads(sys.argv[2])
loaded = lambda names: sorted(n for n in names for p in OFF if n == p or n.startswith(p + "."))
print(json.dumps({"built": loaded(built), "started": loaded(started), "engine_modules": sum(
                      n == "engine" or n.startswith("engine.") for n in built),
                  "switches": [settings.speech.stt_parakeet, settings.knowledge.granite_docling,
                               settings.knowledge.reranker, settings.knowledge.reranker_gpu_layers]}))
"""


def test_a_start_with_the_defaults_loads_no_worker_of_a_switched_off_feature(tmp_path):
    # the code is measured, never this machine: no local overlay, as on any other computer
    child_env = {**os.environ, "CARLEGID_LOCAL_CONFIG": str(tmp_path / "no-local-overlay.yaml")}
    done = subprocess.run([sys.executable, "-c", CHILD, str(tmp_path / "carlegid"), json.dumps(OFF_AT_START)],
                          cwd=ROOT, capture_output=True, text=True, timeout=600, env=child_env)
    assert done.returncode == 0, done.stderr[-3000:]
    result = json.loads(done.stdout.strip().splitlines()[-1])
    assert result["switches"] == ["both", False, "auto", 0]     # the shipped switches are what was started
    assert result["built"] == [] and result["started"] == [], result
    assert result["engine_modules"] > 500                       # the census itself still sees the engine
