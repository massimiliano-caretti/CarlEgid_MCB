"""
Julia support of CarlEgid (scientific / high-performance computing), used in two places:

  - the Julia LANGUAGE PACK of the coding turns (engine/coding/language_packs/julia.py): a Julia project gets the
    Julia tools and a short note, chosen once per chat; every other project is untouched;
  - the "julia" domain agent (engine/domains/computing/julia/agent.py): heavy numerical work in its own context.

Modules (the logic, unit-testable without Julia installed):
  runtime.py   the julia executable (setting, PATH, juliaup folders), its version, the depot and the packages of the
               environments (read from the TOML files: no Julia process)
  project.py   Julia project detection and facts (Project.toml / Manifest.toml / test layout / compat bounds)
  testing.py   the Test stdlib output parsed into per-testset counts and failures; .cov coverage files
  scripts.py   the Julia programs run by the tools (Pkg, tests, formatter, JET, Aqua, benchmarks...) and the result
               lines they print
  safety.py    destructive calls in Julia code (rm / mv / cp with force / run(`...`)) for the destructive guard; the
               free VRAM before GPU work (the GPU is shared with the local models)
  session.py   the persistent Julia session of a chat (one long-lived process: no compile latency between calls)

Nothing is ever installed: a missing Julia or package is reported with the command the user can run.
"""
