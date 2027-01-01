"""
Dataset import for LoRA fine-tuning (UNS-3): local tables and documents in, the train.jsonl / validation.jsonl folder
scripts/training/train_lora.py trains on out, converted once and cached.

  sources.py   which files, read as one stream (JSONL / JSON / CSV / TSV / Parquet; PDF / DOCX / TXT / Markdown and
               a few other prose formats CarlEgid's document readers know)
  formats.py   alpaca, sharegpt, messages (chatml / OpenAI), prompt / response columns, text: detected or forced,
               columns mapped, every conversation checked (empty turns, role order)
  convert.py   the pass: row range, exact duplicates, the seeded content-hash split, token lengths, near duplicates
  tokens.py    token lengths with the base model's own tokenizer and chat template, or a labelled estimate
  dedupe.py    exact duplicates (datasets.py's normalisation), the split score, the near drops
  near_index.py  near duplicates: datasets.py's shingles, bands and exact Jaccard check, lean and vectorised
  tally.py     rows read, kept and dropped with the reason
  cache.py     the import key (sources' content, options, tokenizer) and the folders that hold its result
  outputs.py   the split files, sample.md, DATASET_CARD.md, manifest.json, import_report.json
  importer.py  import_dataset(): the entry point of the training page, an HTTP route and the CLI
               (scripts/training/import_dataset.py)
"""

from engine.domains.science.mlresearch.dataset_import.importer import (
    ImportResult,
    ImportTargetError,
    default_root,
    import_dataset,
)
from engine.domains.science.mlresearch.dataset_import.options import FORMATS, ImportOptions, ImportOptionsError
from engine.domains.science.mlresearch.dataset_import.sources import ImportSourceError

__all__ = ["FORMATS", "ImportOptions", "ImportOptionsError", "ImportResult", "ImportSourceError",
           "ImportTargetError", "default_root", "import_dataset"]
