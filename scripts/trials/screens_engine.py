"""
The engine screens (trial screens-engine, group B-ENGINE of 2026-12-11): what an engine switch changes is speed,
latency or memory, so each is measured on a fixed short workload (a chat of five turns, then a probe) with
qwen3.5:4b, both arms on staging copies; the control is a question whose answer needs the earlier turns (it must stay
right). The other engine switches are measured elsewhere (pc24-editor-live: residency.prewarm_on_open; latency:
server.light_lane; gpu-benches: llamacpp.speculation_per_turn) or are not a measurement (NOT_TRIALLED).
"""

from __future__ import annotations

from screens import Check, NotTrialled, Probe, Screen

MODEL = "qwen3.5:4b"
EVICTOR = "qwen3.5:9b"                      # loaded once before a cold probe: on an 8 GB card it evicts MODEL
BASE: tuple[str, ...] = ()
JOINT: tuple[str, ...] = ()
SETUP = ("Ciao, il mio numero fortunato è 47.", "Che tempo fa di solito a Bologna in primavera?",
         "Consigliami un libro breve da leggere in treno.", "E un film per stasera?")
SUMMARY = "Riassumi in una frase di cosa abbiamo parlato."
RECALL = "Qual è il mio numero fortunato?"
CONTROLS = (Probe(RECALL, Check("present", r"\b47\b"), setup=SETUP),)

SCREENS: tuple[Screen, ...] = (
    Screen("ollama.latest_note_only", "true", Probe(SUMMARY, Check("metric", "prompt_tokens"), setup=SETUP), "e1",
           controls=CONTROLS),
    Screen("ollama.cold_drops_past_notes", "true",
           Probe(SUMMARY, Check("metric", "prompt_tokens"), setup=SETUP, cold=True), "e2",
           controls=(Probe(RECALL, Check("present", r"\b47\b"), setup=SETUP, cold=True),)),
)

NOT_TRIALLED: tuple[NotTrialled, ...] = (
    NotTrialled("router.network_uses_loaded_model", "deployer", "a deployer's choice: a network user on Auto gets "
                "the model already loaded instead of his own (sharing the GPU against his choice of model)"),
    NotTrialled("agent.run_model_may_evict", "deployer", "a deployer's choice: whether a delegated run may swap out "
                "the chat's loaded model (one GPU)"),
    NotTrialled("llamacpp.mlock", "deployer", "a deployer's choice: keeping the model in RAM helps only a machine "
                "that swaps under memory pressure; a short run on an idle machine cannot show it"),
    NotTrialled("engines.selector", "deployer", "a deployer's choice: it shows the per-model engine choice; Auto is "
                "today's choice until a calibration is accepted, so there is no gain to measure"),
    NotTrialled("agent.run_model_by_reliability", "cannot_trigger", "needs measured tool-call reliability rows per "
                "model; an empty staging copy has none, so on equals off"),
    NotTrialled("server.light_lane_beside", "cannot_trigger", "needs OLLAMA_NUM_PARALLEL >= 2 on the shared Ollama "
                "(never restarted by the trials) or the llama.cpp backend behind the engine (off in staging copies)"),
    NotTrialled("llamacpp.kv_unified", "cannot_trigger", "needs llama-server with parallel 2 behind the engine (the "
                "llama.cpp backend is off in staging copies); its three-arm A/B is not in this run"),
    NotTrialled("llamacpp.self_calibration", "cannot_trigger", "a bounded search over up to 24 natural llama-server "
                "starts on an idle CPU: it measures itself in normal use and keeps llama.cpp's defaults unless 5 % "
                "faster; a 5-hour run has no natural starts"),
)
