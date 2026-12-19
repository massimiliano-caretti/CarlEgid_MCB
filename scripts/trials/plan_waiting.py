"""
The trials prepared on 2026-12-19 and waiting for the owner's go (scripts/trials/run_all.py runs each only when named
with --only, like trial_plan.OPTIONAL; nothing starts them by itself). Both pause themselves ("self": before each
repetition or case they wait while the owner pauses the run or chats on CarlEgid) and keep a checkpoint: after
`pause.py pause --free-gpu`, a stop or a restart they go on from it (`run_all.py ... --resume`).

  rt10-runtime-campaign  RT-10: llama-server, vLLM and Strata switched in every direction, the runtime coordinator
                         off then on (scripts/bench/runtime_campaign.py with its real rig, runtime_rig.py); vLLM's
                         model is the --base-model folder (none in ~/00_MODELLI_LLM fits vLLM on 8 GB)
  small-helper           RSN-10: the small helper's hint alone against silence on hard coding turns
                         (scripts/eval/reasoning_exposure.py --assistant qwen3.5-0.8b, its CPU-only llama-server)
"""

from __future__ import annotations

from trial_plan import GPU, Trial, _script

RT10_ENGINES = "llamacpp,vllm,strata"
HELPER = "qwen3.5-0.8b"

WAITING: tuple[Trial, ...] = (
    Trial("rt10-runtime-campaign", "engines.runtime_coordinator (RT-10, plan eval/plans/rt10-runtime-campaign.yaml)",
          "switching between llama-server, vLLM and Strata loses nothing with the runtime coordinator on", GPU, 150,
          120,
          "the reduced profile on llama-server (qwen3.5-4b GGUF), vLLM (the --base-model folder) and Strata "
          "(Inkling-2-Mini Q4_K_M), coordinator off then on, one staging copy each: per directed pair the switch, "
          "the VRAM released, the A->B->A residue and an answer on A never cut, then a hang (SIGSTOP) and a missing "
          "model; per mode the third party's Ollama model kept and no orphan; LAB-2c's rule decides",
          lambda c: [c.python, _script("scripts", "bench", "runtime_campaign.py"), "--run", "--profile", "reduced",
                     "--engines", RT10_ENGINES, "--vllm-model", c.base_model, "--fit", "--out", str(c.out),
                     "--checkpoint", str(c.out / "rt10-runtime-campaign.checkpoint.json"),
                     "--facts", str(c.facts("rt10-runtime-campaign"))],
          reduced="the six pairs x3 instead of x5 (--fit: the reduced profile's 2-hour limit)", pause="self",
          own_staging=True, needs=("base_model",), resumable=True,
          cannot_show="Ollama and colibrì (with them the profile is over 2 h); 30 repetitions on every switch (the "
                      "full profile, 7.8 h)"),
    Trial("small-helper", "reasoning.assistant_model (RSN-10, a diagnostic: RSN-M2b decides)",
          "a small CPU model's hint changes hard coding turns for the better", GPU, 150, 115,
          "6 development task cases x 3 seeds x 2 arms on the hard profile: silent, and the helper's hint alone "
          "(method hints off in both); the helper Qwen3.5-0.8B Q4_K_M on a CPU-only llama-server (127.0.0.1:8803, "
          "2 threads, no GPU visible); rescues, losses, decision changed, failure kinds, the helper's outcomes",
          lambda c: [c.python, _script("scripts", "eval", "reasoning_exposure.py"), "--live", "--assistant", HELPER,
                     "--out", str(c.out / "small-helper"),
                     "--checkpoint", str(c.out / "small-helper.checkpoint.json"),
                     "--facts", str(c.facts("small-helper"))],
          reduced="6 cases (the diagnostic's default), the lab's 3 seeds", pause="self", needs=("editor_model",),
          resumable=True,
          cannot_show="a gain at equal budget (RSN-M2b's arm S, the main model given the same extra tokens, is not "
                      "built); the unseen set (never run here)"),
)
