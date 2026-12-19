"""
The reasoning layer (TODO_LIST 1.0b, the owner 2026-12-19): smarter with the same model, on hard turns only, folded
into the existing intent call (no extra model call, no GPU, nothing at start-up). Every switch (reasoning.*) is OFF
until the RSN-BENCH A/B (scripts/eval/reasoning_bench.py) shows a gain at equal tokens and time; off, and on every
simple turn, the prompts are byte for byte as before. The system never edits its own rules.

  representation.py  RSN-1: the problem's structure from the intent side question, schema-checked
  methods/           RSN-2: the method library (versioned cards) and the deterministic structural matcher
  slot.py            the single hint slot of the Intent note (RSN-2 methods now; RSN-8 experiences share it)
  exposure.py        what the layer did on a turn (RSN-M1's counters and failure kinds; RSN-M3's inputs)
  turn.py            the loop's one entry point after the Intent Contract is built
"""
