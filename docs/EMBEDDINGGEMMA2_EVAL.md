# EmbeddingGemma 2 vs bge-m3 — evaluation of 2026-10-18

**Result: do not switch.** The owner's rule was to recommend a switch only if every dimension came out equal or
better. Two dimensions came out worse: code retrieval, and the Agent Gate's similarity offers. bge-m3 stays the
default, and this round adds no TODO item. EmbeddingGemma 2 is better on tool selection, on footprint and on query
latency, and ties on the Italian memories, skills and documents. Those wins do not outweigh the losses under the
owner's rule.

## The model (checked at its sources)

- Sources: huggingface.co/unsloth/embeddinggemma-2-GGUF (README = the Google model card), ai.google.dev/gemma/docs/embeddinggemma
  and unsloth.ai/docs/models/embeddinggemma-2.
- Architecture: built on Gemma 4. The text model has 270M parameters: a 130M transformer plus a 140M embedder. It has
  24 layers, d_model 512, mean pooling and a 512→768 projection, and an 8K context. The vision (170M) and audio
  (300M) encoders are optional. The GGUF architecture name is `gemma-embedding2` (tokenizer `gemma4`), and the file
  is text only.
- Task prefixes: a search query is written `task: search result | query: {q}`, a code query
  `task: code retrieval | query: {q}`, and a document `title: {title or none} | text: {content}`. Symmetric tasks put
  the same prefix on both sides.
- Matryoshka: 768 dimensions natively, truncation to 512, 256 or 128 (renormalise after truncating).
- Precision: BF16 or F32 only. In F16 the activations overflow and give NaN or silently degraded vectors.
- Licence: Apache 2.0 plus the Gemma Prohibited Use Policy (ai.google.dev/gemma/prohibited_use_policy).

## Download and runtime

- Downloaded only `embeddinggemma-2-BF16.gguf` (557,950,240 bytes) to `~/00_MODELLI_LLM/embeddinggemma-2/`. Its
  SHA-256 `f315cbbb30dd487e44d501c8902abe88808755e43753a96beed1964f0a48aa4f` equals the HF LFS oid. Recorded in
  TO_DO_INSTAL.
- **Ollama 0.34 cannot run it.** `ollama create embeddinggemma-2-bf16 -f Modelfile` (FROM the local GGUF, with no
  registry access) failed with `failed to validate GGUF with llama-quantize`. The model was never created. The copied
  blob (`sha256-f315cbbb…`, 558 MB, owned by root) stays in `/var/snap/ollama/common/models/blobs/` until Ollama
  prunes unused blobs on its next restart.
- **The installed llama.cpp b11537 runs it.** That build contains PR #30054, "support embeddinggemma2", merged on
  2026-10-06. The command line used:
  `llama-server -m embeddinggemma-2-BF16.gguf --embeddings --pooling mean -c 2048 -b 2048 -ub 2048 -np 1 -ngl 99 --no-mmproj --port 18432`
  (with `-ngl 0` and `CUDA_VISIBLE_DEVICES=""` it runs on the CPU). `/v1/embeddings` returns unit-norm vectors of
  768 values. In this build flash attention is not supported for this model and is disabled automatically.
- The model ran only for this evaluation. Both servers were stopped afterwards, which freed the VRAM.

## Method

`scripts/dev/embedding_ab.py` with its tasks in `scripts/dev/embedding_ab_tasks.py`. Results are in
`data/bench/embeddings/<label>/results.json` (not versioned): `gemma2-vs-bge-m3-20261018`,
`gemma2-code-rerun-20261018` and `gemma2-cpu-latency-20261018`.

- Both models get the same texts, passed through CarlEgid's own code: `semantic.chunk_file` / `semantic.build` /
  `semantic.search`, the knowledge index of `scripts/bench/run_rag_bench.py`, the memory text from `embedding_text()`, the
  real `ToolSelector`, and the Agent Gate scoring (`similarity_calibration.evaluate`).
- bge-m3 went through CarlEgid's OllamaClient. Ollama kept it on the CPU, where CarlEgid's `embedding_device: auto`
  places it while qwen3.5:4b holds the VRAM. EmbeddingGemma 2 ran on the GPU server and got the model card's
  prefixes: queries `task: search result` (code: `task: code retrieval`), documents `title: none | text:`.
- 256 dimensions = the same 768-dimension vectors truncated and renormalised. No second model call was made, so 768
  and 256 differ only by the truncation.
- The query sets were written before any model ran and were never tuned:
  - Code: `bench/embeddings/code_queries.json`, 42 queries (21 Italian), each paraphrasing one module docstring, over
    the 225 files of engine/{memory, knowledge, maintenance, storage, llm, security, app, core} at commit 13297c02.
    The gemma code run was repeated on the same `git archive` export, because a file added during the first run had
    entered its copy. The numbers were identical.
  - Owner: 34 memory queries and 7 skill queries, all Italian, over a sqlite backup copy of the owner's database (read
    with `mode=ro`, never written). The labels are in `data/bench/embeddings/owner_queries.json`, outside the repo.
    The results keep only ids and scores.
  - Documents: bench/rag_qa, 31 scored questions (en / it / mixed).
  - Routing: the routing corpus. Top-1 agent of the 176 positives, plus the gate rules on near misses and everyday
    messages.
  - Tools: `bench/embeddings/tool_queries.json`, 42 requests that never name the tool.
- Statistics: paired by query. Δ = gemma − bge-m3, with a bootstrap 95% interval (2,000 resamples), wins / losses
  and an exact sign test.

## Results per dimension

### 1. Availability (measured; the other machines computed)

| | bge-m3 (Ollama) | EmbeddingGemma 2 BF16 (llama-server) |
|---|---|---|
| VRAM | ≈1.22 GB (`ollama ps` size; here it ran on the CPU because the VRAM was tight) | **688 MiB peak** (nvidia-smi, ctx 2048) |
| RAM, CPU mode | 2.2 GB peak RSS of the runner | 1.15 GB RSS |
| Runtime | Ollama, managed by CarlEgid (residency, auto CPU/GPU placement, unload, ON/OFF switch) | needs its own llama-server; Ollama 0.34 cannot load it |
| Single-query latency p50 / p95 | 144 / 640 ms (CPU, machine busy) | 70 / 122 ms (GPU); 74 / 113 ms (CPU) |
| Indexing throughput | 1.8 texts/s (CPU) | 12.2 texts/s (GPU), 5.8 texts/s (CPU) |

Fit next to the owner's chat models. Usable VRAM = card − ~0.8 GB for the desktop. Chat model need = measured
`ollama ps` size (qwen3.5:4b 5.1 GB) or file size + ~1 GB of context (qwen3-vl:8b ≈ 7.1 GB, qwen3-coder:30b ≈ 19.6 GB):

| GPU | qwen3.5:4b + bge-m3 / + gemma | qwen3-vl:8b + bge-m3 / + gemma | qwen3-coder:30b + bge-m3 / + gemma |
|---|---|---|---|
| 8 GB | fits / fits | no (8.3) / no (7.8) | no / no (the chat model is split anyway) |
| 12 GB | fits / fits | fits / fits | no / no |
| 24 GB | fits / fits | fits / fits | fits / fits |
| CPU only, 16 GB RAM | fits / fits | fits / fits | no / no |

EmbeddingGemma saves about 0.5 GB of VRAM and 1 GB of RAM. In this table that never changes a fit. Its runtime
availability is worse: it needs a separate llama.cpp server outside Ollama.

### 2. Code retrieval (42 queries, file level)

| | hit@1 | hit@5 | MRR | nDCG@10 | MRR en / it | index size |
|---|---|---|---|---|---|---|
| bge-m3 (1024) | 0.833 | 1.000 | **0.901** | **0.926** | 0.893 / 0.909 | 12.65 MB |
| gemma 768 | 0.762 | 0.976 | 0.853 | 0.890 | 0.810 / 0.897 | 9.49 MB |
| gemma 256 | 0.690 | 0.952 | 0.818 | 0.863 | 0.794 / 0.841 | 3.16 MB |

- gemma 768: ΔMRR −0.047, 95% CI [−0.138, +0.050], 4 wins / 9 losses / 29 ties, p = 0.27.
- gemma 256: ΔMRR −0.083, 95% CI [−0.173, +0.004], 3 wins / 11 losses, p = 0.057.

**Worse** in point estimate and in wins / losses, though not significant at 42 queries.

### 3. Italian memories, skills and documents

| | memories nDCG@10 | memories recall@5 | skills nDCG@10 | documents nDCG dense / hybrid | documents source hit@5 |
|---|---|---|---|---|---|
| bge-m3 | 0.985 | 0.971 | 1.000 | 0.968 / 0.937 | 1.000 |
| gemma 768 | 0.989 | 0.985 | 1.000 | 0.969 / 0.940 | 1.000 |
| gemma 256 | 0.988 | 0.985 | 1.000 | 0.966 / 0.936 | 1.000 |

- Memories, gemma 768: ΔnDCG +0.003, CI [−0.013, +0.022], 2 wins / 2 losses / 30 ties.
- Documents, dense: Δ +0.001, CI [−0.036, +0.037].

**Equal**: both models are near the ceiling on these small sets.

The bge-m3-tuned thresholds do not carry over. With gemma every memory query keeps the maximum of 6 memories above
`min_similarity` 0.45, against 3.4 with bge-m3. The cosines of unrelated texts sit around 0.7. A switch would need
the thresholds recalibrated (memory 0.45, skills 0.55, tools 0.5, the gate).

### 4. Tool and agent selection

| | tools hit@1 | tools MRR | tools offered end-to-end | routing top-1 | gate (calibrated): recall / precision / everyday offers / near-miss offers |
|---|---|---|---|---|---|
| bge-m3 | 0.786 | 0.856 | 0.976 | 0.818 | 0.506 / 0.908 / 0.9% / 2.8% |
| gemma 768 | **0.952** | **0.976** | 1.000 | 0.818 | 0.375 / 0.815 / 3.6% / 4.1% |
| gemma 256 | 0.905 | 0.938 | 1.000 | 0.835 | 0.307 / 0.871 / 2.7% / 1.8% |

- Tools: ΔMRR +0.121, CI [+0.052, +0.204], 9 wins / 0 losses, p = 0.004. **Better.**
- Routing top-1: equal (10 wins / 10 losses).
- Gate: **worse** with the current calibrated rule. Recall drops from 51% to 38%, precision from 91% to 81%, and
  everyday false offers rise from 0.9% to 3.6%, which breaks the test target of ≤3%.
- Offered tool lists are longer with gemma: 28.3 tools per request against 24.2. Its cosines pass `MIN_SIMILARITY`
  0.5 more often.

### 5. Matryoshka 768 vs 256

256 dimensions shrink the index to a third (code: 9.49 → 3.16 MB) and the in-memory matrices the same way. Memories,
skills and documents stay equal. Code drops further (MRR 0.853 → 0.818) and tools a little (0.976 → 0.938). 256 is not
a free lunch on code.

### 6. Numerical safety (BF16)

None of the 4,437 distinct gemma vectors (and none of the 4,432 bge-m3 vectors) was NaN, inf or zero. Every gemma
vector had norm 1.000000 at 768 dimensions.

## Recommendation

**No switch.** Under the owner's rule (every dimension equal or better), these dimensions fail:

1. Code retrieval is worse: MRR 0.853 against 0.901, 9 losses to 4 wins. At 256 dimensions it is worse still.
2. The Agent Gate's similarity offers are worse with the current calibration: lower recall and precision, and
   everyday false offers above the target. They would need a recalibration first, and a recalibration is not an
   equal footing.
3. Runtime availability is worse. Ollama 0.34 cannot load the model, so CarlEgid would depend on a separate
   llama.cpp server.

What EmbeddingGemma 2 does better is tool selection (MRR +0.12, significant), footprint (−0.5 GB VRAM) and speed
(about 2× lower query latency, about 7× faster indexing here). Worth re-testing when Ollama can load the model and
after a threshold recalibration. No TODO item is added (the rule says: only if it qualifies).

## How CarlEgid could use it (off by default; nothing was switched)

- `memory.embedding_server: ""` (new; "" = Ollama, as before). Set it to a URL to send the embeddings of
  `memory.embedding_model` to an OpenAI-compatible `/v1/embeddings` server, for example the llama-server command
  above. Residency then never counts that model as evicting anything.
- The prompts belong to the model and have no setting: an `embedding_model` whose name contains `embeddinggemma`
  gets the model card's prefixes (engine/llm/backends/embedding_prompts.py). The client adds the document prefix.
  The search sites add the query prefix: memories, skills, documents, conversations and the chat archive, Agent
  Skills, the tool selector, the Agent Gate and semantic code search (with the `code retrieval` task). Any other
  model gets its texts byte for byte as before.
- Switching would mean setting `memory.embedding_model: embeddinggemma-2` and `memory.embedding_server: http://127.0.0.1:18431`
  with the server running. On the next start, `engine/maintenance/embedding_migration.py` sees that the model name
  differs from `meta.embedding_model`. It re-embeds every memory, skill and chat exchange, empties and rebuilds the
  document index, and records the new model. Semantic code chunks and the tool selector's cache are keyed by model
  name and are rebuilt by themselves. **This migration was not run on the owner's data.**
- Known limits of this integration: CarlEgid neither starts nor stops that server, and the ON/OFF switch and unload
  do not reach it. The cosine thresholds stay the bge-m3 ones.
