"""
The Model Hub page's engine side (UNS-9; routes: engine/api/routes/system/model_hub.py), imported at the page's first
call, never at the engine's start:

  hf_api.py        the Hub's public API, asked only when the owner presses a button (no token, no polling)
  quants.py        the quantisation choices of a repository's GGUF files
  gguf_head.py     a GGUF header's metadata from its first megabytes
  fit.py           the memory estimate: CarlEgid's context planner and fine-tuning planner, here and on other GPUs
  repo_view.py     one repository as the page shows it (the Hub's answers kept in memory)
  downloads.py     the per-file consent and the download queue (fetch.py: resumable, checksum-verified)
  finetuned.py     the "Fine-tuned" tab from the training runs
  local_models.py  the models folder's entries
  hf_cache.py      the Hugging Face hub cache's models, read in place (also the Training page's catalogue)
"""
