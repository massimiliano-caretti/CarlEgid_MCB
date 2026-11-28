"""
Coding harnesses: CarlEgid hands one coding task to an external coding agent (pi, OpenCode, Hermes Agent) that runs
in the chat's project against a local model, each harness with the model adapter trained inside it (the harness-hub
RL LoRA adapters: qwen3.8:27b-pi / -opencode / -hermes), and shows the outcome.

  base.py         the adapter contract (Launch, Parsed, Endpoint) and the shared helpers
  pi.py, opencode.py, hermes.py   one adapter each: command line, CarlEgid's own config copy, output parsing
  endpoint.py     settings -> harness, model alias, base URL; the program, its version, the endpoint check
  confinement.py  where a harness may run (the open project or the chat's folder; never home, never CarlEgid's tree)
  runner.py       one run through an executor -> HarnessResult (exit, final message, changed files + diff, tokens)
  progress.py     the live status line of a run (its output events, throttled)

The tool is engine/tools/code/harness_delegation.py (delegate_to_harness, registered only with
coding_harnesses.enabled on, false by default); the checkup exam is engine/maintenance/medical_synthetic_person/exams_harnesses.py.
"""
