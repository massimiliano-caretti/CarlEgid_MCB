"""
Micro-benchmarks of the engine's own hot code (I217 M0 c): fixed, deterministic inputs on the REAL functions, so a
faster rewrite (or a native port, I217 M5) shows as a smaller number at the same input. Recorded by
scripts/dev/structural_measure.py as micro.<name>_s (median of `repeat` runs) and gated against the previous record.
No model, no network, no data/ folder: inputs are built in memory or in a temporary folder.

  cases.py   the cases: echo-guard similarity, chat-archive tokenize + BM25, the embedding matrix load,
             list_messages of a long chat
  football_cases.py   the football archive load (cold, warm) and football_data status

    python -m bench.engine_micro [--repeat 5]      # prints {name: median seconds} as JSON
"""
