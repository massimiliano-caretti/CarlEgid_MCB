# CA-7: compare fine-tuning runs, repeat with one change (2026-12-01)

## What
- `engine/domains/science/mlresearch/training/run_compare.py` reads only what a run already recorded:
  `reproducibility.json` (data hash, seed, hardware fingerprint), `run_config.yaml` (`params.*`, the exact
  configuration), `plan.json` (`plan.*`, the plan's own choices), `run.json` (status), `metrics/run_metrics.json`
  (steps, tokens, tokens/s, peak VRAM, peak device memory, peak RSS, train and run wall time, energy Wh),
  `metrics/eval.json` (`eval.*`, the held-out loss and accuracy) and `metrics/retrieval.json` (`retrieval.*`, an
  embedding run's held-out retrieval). A field a run did not record is `null` for it; nothing is estimated.
- `compare(run_dirs)` puts up to 8 runs side by side and lists the fields whose values differ.
- `clone_with_change(run_dir, field, value, folder)` writes a NEW saved configuration
  (`<training_root>/configs/<run>-<setting>.yaml`). It is the run's `run_config.yaml` byte for byte except the lines
  of that one setting (a splice of the YAML text, checked by parsing it back; a layout the splice does not know
  falls back to the plain dump). An unknown field (a measure, `data_hash`, `plan.*`), a value the configuration
  checks refuse, or no change is refused. It never replaces a file and never starts a run.
- Routes: `GET /api/training/runs/compare?ids=a,b` and `POST /api/training/runs/{handle}/repeat {field, value, name}`,
  owner only, typed (`TrainingComparison`, `TrainingRepeat`).
- Training page: a "Compare runs" button opens `training_compare.js`, which loads only when it is first used. It
  shows only the differing fields until "Show every field" is ticked. "Repeat with one change" saves the
  configuration and loads it in the form, so the owner checks the plan and starts it.

## Measured (synthetic run folders, engine Python, 50 repetitions)
| operation | median | max |
|---|---|---|
| compare 8 runs (read and parse 8 x 6 files, YAML included) | 12.8 ms | 38.4 ms |
| clone with one change (parse, splice, parse back, write) | 4.0 ms | 11.3 ms |

Start-up: unchanged. `run_compare` is imported only at the first compare or repeat request
(`_Later("run_compare")`). Importing the routes module does not load it (checked with `sys.modules`). The page
module also loads on demand.

## Not done here
No real run was available to compare: there is no `data/training/lora` folder in the default location
(`mlresearch.training_dir` is not set). The view will show real numbers once two runs have finished.
