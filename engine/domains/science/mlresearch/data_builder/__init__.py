"""
The synthetic data builder (UNS-5): the owner composes a RECIPE of blocks; CarlEgid validates it, makes a few rows as
a preview, then runs it in full in the background and writes a training-ready dataset in exactly the dataset
importer's layout (the Training page trains on it after its sample is read). The Synthetic data page is its interface
(engine/api/routes/system/data_builder.py); there is no chat tool (no tool schema in any chat turn).

  blocks.py        the block kinds: seed data, samplers, a template, four model blocks, four checks, filter, dedupe,
                   an MCP tool call; each kind's fields and the value it gives the rows
  recipe.py        a recipe read from YAML / JSON, its defaults, its canonical form and hash, its YAML text
  templates.py     Jinja in a sandboxed environment; what each template reads (the graph's edges)
  field_checks.py  each field's value against its type; validate.py the whole recipe (cycles, missing inputs, unknown
                   blocks, type mismatches, the output mapping), graph.py the run order
  seeds.py, samplers.py, dedupe.py, checks.py, sandbox_checks.py, llm_blocks.py, model_port.py
                   what the blocks run on: the importer's sources, seeded draws, the importer's near-duplicate index,
                   in-memory SQLite and JSON schema, CarlEgid's code sandbox, the local models at background priority
  cache.py         the block cache: a re-run after an edit recomputes only the edited blocks and the ones after them
  executor.py      one row; pipeline.py many rows at once, written in order, with the budget and the live estimate
  output.py        the kept rows as examples, then the importer makes the dataset folder
  run_files.py, jobs.py, store.py, wiring.py
                   the files, previews and background runs (stop / resume), the owner's recipes, the services
  examples/        shipped recipes with neutral content (the correction casebook)
"""
