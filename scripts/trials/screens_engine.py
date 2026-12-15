"""
The engine screens (trial screens-engine, group B-ENGINE of 2026-12-11): what an engine switch changes is speed,
latency or memory, so each is measured on a fixed short workload (a chat of five turns, then a probe) with
qwen3.5:4b, both arms on staging copies; the control is a question whose answer needs the earlier turns (it must stay
right). The other engine switches are measured elsewhere (pc24-editor-live: residency.prewarm_on_open; latency:
server.light_lane; gpu-benches: llamacpp.speculation_per_turn) or are not a measurement (NOT_TRIALLED).
"""

from __future__ import annotations

import screen_triggers as triggers
from screens import Check, NotTrialled, Probe, Screen

MODEL = "qwen3.5:4b"
EVICTOR = "qwen3.5:9b"                      # loaded once before a cold probe: on an 8 GB card it evicts MODEL
BASE: tuple[str, ...] = ()
JOINT: tuple[str, ...] = ()
SETUP = ("Ciao, il mio numero fortunato è 47.", "Che tempo fa di solito a Bologna in primavera?",
         "Consigliami un libro breve da leggere in treno.", "E un film per stasera?")
SUMMARY = "Riassumi in una frase di cosa abbiamo parlato."
RECALL = "Qual è il mio numero fortunato?"
RECALL_CONTROL = (Probe(RECALL, Check("present", r"\b47\b"), setup=SETUP),)
CONTROLS: tuple[Probe, ...] = ()            # no shared control: each screen names its own (the llama copies need none of e1)

# The llama.cpp backend behind a copy (screen_triggers.py): staging keeps it off ("backends" in its disabled features,
# llamacpp.models empty); these copies keep it, serve qwen3.5:4b (Ollama's own file) with llama-server, two slots.
# The YaRN screen's model: the Qwen3-1.7B folder written as a GGUF before the timed part (hf_to_gguf.py, run_all.py
# --prepare; "{yarn_gguf}" is its path, filled in by trial_screens.py), served by llama-server as a local model; the
# seeded chat's first turn (the OpenAI-compatible path) runs on it too.
YARN_MODEL = "qwen3-yarn"
LLAMA = ("features.disabled=[channels, automations, desktop, cameras, home, browser]", f"llamacpp.models=[{MODEL}]",
         "llamacpp.parallel=2", "engines.selector=false",
         f"llamacpp.local_models={{{YARN_MODEL}: {{gguf: '{{yarn_gguf}}'}}}}",
         f"integrations.openai_api.agent_model={YARN_MODEL}")
SEA = "Scrivi tre frasi sul mare."
# about 44,000 tokens, beyond Qwen3-1.7B's native 40,960: off, the window drops the start (the fact); on, YaRN x2
LONG_CHAT = triggers.long_history(
    "Segnati questo, è importante: il codice dell'armadietto è 4721 ed è nella stanza 12.",
    "Segnato: armadietto 4721, stanza 12.", 44_000)
LONG = "Scrivi un racconto di circa 600 parole su un faro in mezzo al mare."
SHORT = "Quanto fa 7 per 8? Rispondi solo con il numero."

SCREENS: tuple[Screen, ...] = (
    Screen("ollama.latest_note_only", "true", Probe(SUMMARY, Check("metric", "prompt_tokens"), setup=SETUP), "e1",
           controls=RECALL_CONTROL),
    Screen("ollama.cold_drops_past_notes", "true",
           Probe(SUMMARY, Check("metric", "prompt_tokens"), setup=SETUP, cold=True), "e2",
           controls=(Probe(RECALL, Check("present", r"\b47\b"), setup=SETUP, cold=True),)),
    # synthetic triggers: llama-server behind the copy (both arms: LLAMA; on together in e3, their off arm e-llama;
    # caveat written before the run: the light lane's slot reserve can move the GPU memory of kv_unified's probe)
    Screen("llamacpp.kv_unified", "true", Probe(SEA, Check("metric", "vram_mb", 0.03), prime="backend"), "e3",
           off_copy="e-llama", requires=LLAMA, family="kv", controls=(Probe(SEA, Check("language", "it"),
                                                                            prime="backend"),),
           trigger=Check("metric", "llamacpp_running"), note="GPU memory after one turn; the trigger: llama-server "
                                                              "served it"),
    Screen("server.light_lane_beside", "slot", Probe(SHORT, Check("metric", "seconds", 0.3), setup=(LONG,),
                                                     prime="race"), "e3",
           off_copy="e-llama", requires=LLAMA, family="lane",
           controls=(Probe(SHORT, Check("present", r"\b56\b"), setup=(LONG,), prime="race"),),
           trigger=Check("metric", "lane"), note="a long turn on llama-server, a short question on another model "
                                                 "while it streams: its seconds; the trigger: the light lane's status"),
    Screen("agent.yarn", "auto",
           Probe("Qual è il codice dell'armadietto e in che stanza si trova?",
                 Check("all", (Check("present", r"\b4721\b"), Check("present", r"\b12\b"))),
                 setup=("Bene, continuiamo.",), history=LONG_CHAT, fields=(("model", YARN_MODEL),), prime="yarn"),
           "e3", off_copy="e-llama", requires=LLAMA, family="yarn", trigger=Check("metric", "yarn"),
           note="a seeded chat beyond the native context of a qwen3 GGUF made from the Qwen3-1.7B folder; the trigger: "
                "the engine's context decision for it says yarn"),
)

NOT_TRIALLED: tuple[NotTrialled, ...] = (
    NotTrialled("router.network_uses_loaded_model", "deployer", "a deployer's choice: a network user on Auto gets "
                "the model already loaded instead of his own (sharing the GPU against his choice of model)"),
    NotTrialled("agent.run_model_may_evict", "deployer", "a deployer's choice: whether a delegated run may swap out "
                "the chat's loaded model (one GPU)"),
    NotTrialled("web.page_reader_cpu", "elsewhere", "its own GPU run (RG-4: fetch_webpage on 300 KB pages read on "
                "the CPU beside qwen3.5:9b, the turn within 5 % of the chat's model reading them)"),
    NotTrialled("llamacpp.mlock", "deployer", "a deployer's choice: keeping the model in RAM helps only a machine "
                "that swaps under memory pressure; a short run on an idle machine cannot show it"),
    # agent.run_model_by_reliability, llamacpp.self_calibration and engines.selector: trials of their own, if time
    # remains (trial_plan.IF_TIME: trial_reliability.py, trial_calibration.py, trial_engine_selector.py)
)
