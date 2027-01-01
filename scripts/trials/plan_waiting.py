"""
The trials prepared on 2026-12-19 (PERF-1c on 2026-12-22) and waiting for the owner's go (scripts/trials/run_all.py
runs each only when named with --only, like trial_plan.OPTIONAL; nothing starts them by itself). They pause themselves
("self": before each repetition, case or turn they wait while the owner pauses the run or chats on CarlEgid; shared-card
stops instead); all but exl3-vs-gguf and shared-card keep a checkpoint: after `pause.py pause --free-gpu`, a stop or a restart they go on from it
(`run_all.py ... --resume`).

  rt10-runtime-campaign  RT-10: llama-server, vLLM and Strata switched in every direction, the runtime coordinator
                         off then on (scripts/bench/runtime_campaign.py with its real rig, runtime_rig.py); vLLM's
                         model is the --base-model folder (none in ~/00_MODELLI_LLM fits vLLM on 8 GB)
  small-helper           RSN-10: the small helper's hint alone against silence on hard coding turns
                         (scripts/eval/reasoning_exposure.py --assistant qwen3.5-0.8b, its CPU-only llama-server on
                         4 threads, the hinted arm's helper timeout 6 s: the owner's 2026-12-19 settings for this
                         trial only, the global reasoning.assistant_timeout_s 3.0 unchanged)
  exl3-vs-gguf           RT-11: Qwen3.5-9B EXL3 3.00 bpw on TabbyAPI against the same model's GGUF in Ollama, speed
                         and a fixed quality set (scripts/bench/exl3_vs_gguf.py; refused below 6.5 GB free VRAM)
  perf-1c-next-cut       PERF-1c (owner's go 2026-12-22): memory.next_cut_with_request off then on, paired, on the
                         --editor-model (scripts/trials/trial_next_cut.py: 4 scripted long chats x 28 turns, recall
                         graded by patterns, every Ollama request counted by a loopback proxy); its rule recommends
                         ON or keeps OFF, it never changes a setting
  rsn-m2-pilot           RSN-M2 (the dry run first, the real run only after a second yes):
                         12 development problems x arms D N A G x 3 seeds (eval/plans/rsn-m2-pilot.yaml,
                         scripts/eval/reasoning_pilot.py); 144 runs do not fit one 5-hour run, so each session runs
                         the next runs within its cap and keeps them in data/trials/rsn-m2-pilot/ (the same folder on
                         every date): run it again on another night and it goes on
  shared-card            ollama.context_shared_card (2026-12-29): the 9B split by a taken card is whole again once the
                         card is free (scripts/bench/shared_card_check.py: the planner and Ollama, no staging copy,
                         about 6 minutes; refused while another program uses the card). No checkpoint: run again
  skill-set-coding,      the built-in skills on trial (18 for programming, 23 others), each on its own evaluation
  skill-set-other        case, with and without (scripts/bench/skill_set_trial.py: two staging copies' settings, two
                         chats a skill, then a blind grading); the rule proposes which to switch on, it changes none
"""

from __future__ import annotations

from trial_plan import GPU, Trial, _script

RT10_ENGINES = "llamacpp,vllm,strata"
HELPER = "qwen3.5-0.8b"
HELPER_THREADS = 4                       # owner 2026-12-19: this trial only (small_helper.HELPER_THREADS stays 2)
HELPER_TIMEOUT_S = 6.0                   # owner 2026-12-19: this trial only (settings' assistant_timeout_s stays 3.0)
PILOT_SESSION_H = 4.75                   # eval/plans/rsn-m2-pilot.yaml frozen.session_h: no run starts past it

WAITING: tuple[Trial, ...] = (
    Trial("rt10-runtime-campaign", "engines.runtime_coordinator (RT-10, plan eval/plans/rt10-runtime-campaign.yaml)",
          "switching between llama-server, vLLM and Strata loses nothing with the runtime coordinator on", GPU, 150,
          120,
          "the reduced profile on llama-server (qwen3.5-4b GGUF), vLLM (the --base-model folder) and Strata "
          "(Inkling-2-Mini Q4_K_M), coordinator off then on, one staging copy each; first every engine started "
          "through CarlEgid and answering (an OFF copy that cannot: not measured, nothing more run); per directed "
          "pair the switch, "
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
          f"{HELPER_THREADS} threads, no GPU visible), its timeout {HELPER_TIMEOUT_S:g} s; rescues, losses, decision "
          "changed, failure kinds, the helper's outcomes and the time it added",
          lambda c: [c.python, _script("scripts", "eval", "reasoning_exposure.py"), "--live", "--assistant", HELPER,
                     "--assistant-threads", str(HELPER_THREADS), "--assistant-timeout", f"{HELPER_TIMEOUT_S:g}",
                     "--out", str(c.out / "small-helper"),
                     "--checkpoint", str(c.out / "small-helper.checkpoint.json"),
                     "--facts", str(c.facts("small-helper"))],
          reduced="6 cases (the diagnostic's default), the lab's 3 seeds", pause="self", needs=("editor_model",),
          resumable=True,
          cannot_show="a gain at equal budget (RSN-M2b's arm S, the main model given the same extra tokens, is not "
                      "built); the unseen set (never run here)"),
    Trial("exl3-vs-gguf", "RT-11 ExLlamaV3 + TabbyAPI (a measure: no switch decided here)",
          "Qwen3.5-9B as EXL3 on TabbyAPI is faster than today's GGUF path at equal answer quality", GPU, 60, 30,
          "order G1 E1 E2 G2: qwen3.5:9b in Ollama, then Qwen3.5-9B-exl3-3.00bpw whole on the GPU behind TabbyAPI "
          "(127.0.0.1:8798, 16k context, Q8 cache), then the GGUF again; per block a warm-up, 5 decode and 5 prefill "
          "requests (servers' own timings), the 16-question quality set once per server; refused below 6,500 MB "
          "free VRAM (after up to 20 min of waiting for it); TabbyAPI always stopped at the end",
          lambda c: [c.python, _script("scripts", "bench", "exl3_vs_gguf.py"), "--run",
                     "--out", str(c.out / "exl3-vs-gguf"), "--facts", str(c.facts("exl3-vs-gguf"))],
          reduced="5 repetitions a block, one GGUF/EXL3/EXL3/GGUF cycle", pause="self", needs=("model",),
          cannot_show="long contexts past 16k, tool calls, the vision path (TabbyAPI runs without it)"),
    Trial("perf-1c-next-cut", "memory.next_cut_with_request (PERF-1c, paired: a recommendation, the owner decides)",
          "the next-cut forecast saves summary calls on long chats and loses no recalled fact", GPU, 75, 62,
          "4 scripted long chats x 28 turns (facts planted in turns 1, 2 and 9, asked back 7 times from turn 14, "
          "graded by fixed patterns), each in both arms on two staging copies in the order OFF ON ON OFF, "
          "CarlEgid's own window for the fixed prompt (12,288 the floor) with no growth before compaction, the "
          "history out of it before turn 14 (proved with no model before the run, and again on each copy's "
          "warm-up: else not_measured at once), temperature 0 and seed 4242; a loopback proxy counts every Ollama "
          "request: summary "
          "calls, model calls, prompt tokens read; turn time median and p90; the answers OFF vs ON (exact match); "
          "rule fixed before the run: ON recommended only if recall ON >= OFF, failed turns ON <= OFF and summary "
          "calls ON < OFF, else keep OFF; no setting is ever changed",
          lambda c: [c.python, _script("scripts", "trials", "trial_next_cut.py"), "--model", c.editor_model,
                     "--date", c.date, "--out", str(c.out / "perf-1c-next-cut"),
                     "--checkpoint", str(c.out / "perf-1c-next-cut.checkpoint.json"),
                     "--facts", str(c.facts("perf-1c-next-cut"))],
          reduced="4 chats x 28 turns per arm (112 turns), one repetition, the window planned for the fixed "
                  "prompt (no adaptive context, no growth before compaction)", pause="self", own_staging=True, needs=("editor_model",), resumable=True,
          cannot_show="other models and windows; the summaries' own sampling (the summary call is not seeded by the "
                      "engine: part of any OFF/ON difference may be noise); chats with tools or files"),
    Trial("rsn-m2-pilot", "reasoning.method_ranker's pilot (RSN-M2: a feasibility check, no switch decided here)",
          "another admissible hint, or silence, repeatedly solves problems RSN-2's hint misses, beyond a fixed action "
          "and a generic cue", GPU, 290, 290,
          "the next runs of the 144 (12 development problems x D N A G x seeds 42, 43, 44, the hard profile, "
          "qwen3.5:9b frozen by digest, 240 s cap per run for every arm, each run killed at 330 s at the latest, a "
          "warm-up first): at most 50 runs this session (the dry run: 13 h 28 min 30 s in 3 sessions at the worst); "
          "the report (rescues / losses / net vs N with 95 % intervals, recoverable misses per family, the stop "
          "rules) and the RSN-DATA rows once all have run",
          lambda c: [c.python, _script("scripts", "eval", "reasoning_pilot.py"), "--live",
                     "--out", str(c.out.parent / "rsn-m2-pilot"), "--max-hours", f"{PILOT_SESSION_H:g}",
                     "--checkpoint", str(c.out / "rsn-m2-pilot.checkpoint.json"),
                     "--facts", str(c.facts("rsn-m2-pilot"))],
          reduced="one session of the pilot (about a third of its runs at the worst): the decision waits for all 144",
          pause="self", resumable=True,
          cannot_show="a production prevalence (12 development problems); the unseen set (never run here)"),
    Trial("shared-card", "ollama.context_shared_card",
          "a model split because other programs used the card is whole again when it is free", GPU, 25, 6,
          "order OFF ON ON OFF on --model: loaded on the free card, unloaded, loaded again while the check itself "
          "holds 3,000 MB of the GPU, then the memory given back: the share on the GPU, the speed and the loads of "
          "the next turns; ON recommended only when it is whole in every ON arm, >= 1.15 x OFF's speed and loads "
          "nothing more afterwards; no setting is ever changed",
          lambda c: [c.python, _script("scripts", "bench", "shared_card_check.py"), "--run", "--model", c.model,
                     "--out", str(c.out / "shared-card"), "--facts", str(c.facts("shared-card"))],
          reduced="two repetitions an arm", pause="self", needs=("model",),
          cannot_show="other models and cards; a card taken by another Ollama model (the check holds plain memory)"),
    *(Trial(f"skill-set-{group}", "agent.builtin_skills: the skills with carlegid-trial (each skill's own mark, not a setting)",
            "with its procedure in the prompt CarlEgid does the job better", GPU, 298, expected,
            f"one evaluation case per skill ({count}, {what}) as a chat of a staging copy, OFF = proven and ON = all, in "
            "the order OFF 1 | ON 1+2 | OFF 2+3 | ON 3, seed 4242, 420 s a turn (600 for the long jobs); then both answers "
            "graded blind by the case's scripts and by the same model; rule fixed before the run: 80 % of the pairs, the "
            "skill loaded in 65 % of the ON runs, mean gain >= 0.05 with its one-sided 95 % bound > 0, then the skills "
            "whose own case did not get worse; nothing is ever changed",
            lambda c, group=group: [c.python, _script("scripts", "bench", "skill_set_trial.py"), "--run", "--group", group,
                                    "--model", c.model, "--out", str(c.out / f"skill-set-{group}"), "--checkpoint",
                                    str(c.out / f"skill-set-{group}.checkpoint.json"),
                                    "--facts", str(c.facts(f"skill-set-{group}"))],
            reduced="one case and one run per skill: the set carries the evidence, not the single skill", pause="self",
            own_staging=True, needs=("model",), resumable=True,
            cannot_show="a single skill's own gain; other models; the network and the owner's real mail and calendar")
      for group, count, what, expected in (("coding", 18, "programming", 150), ("other", 23, "everything else", 160))),
)
