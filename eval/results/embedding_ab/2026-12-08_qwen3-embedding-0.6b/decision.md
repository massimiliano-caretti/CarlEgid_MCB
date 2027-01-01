# Qwen3-Embedding-0.6B vs bge-m3 for document search (2026-12-08)

**Decision: no switch, and no integration.** The rule was to switch only if Qwen3-Embedding-0.6B came out equal or
better on every dimension. It is about 3× slower at indexing and at query time on the CPU, and a little worse in
dense retrieval. bge-m3 stays the embedding model. No code path was added for Qwen3-Embedding.

## Setup

- Bench: `scripts/bench/rag_embedding_ab.py` (generated numbers in `summary.md` and `results.json` in this folder).
  It uses the bench/rag_qa fixtures and questions through CarlEgid's real KnowledgeIndex. Both models get the same 33
  chunks (`same_chunks: true`). Scoring follows `run_rag_bench.py` on the 30 headline questions (23 en, 6 it,
  1 mixed). No reranker.
- A: bge-m3 F16 through Ollama, `num_gpu 0` (CPU; `ollama ps` size 1.24 GB, size_vram 0).
- B: `Qwen3-Embedding-0.6B-Q8_0.gguf` (SHA-256 06507c7b…, as in SHA256SUMS) on llama.cpp b13043 `llama-server
  --embeddings --pooling last`. It had the same shape as Ollama's bge-m3 runner: `-c 4096 -np 1 -b 2048 -ub 2048`,
  q8_0 KV cache, flash attention auto, default threads (6), and the GPU hidden. Port 8784 was used inside
  `staging.lock`.
- Prompts: queries got the model-card instruction `Instruct: Given a web search query, retrieve relevant passages
  that answer the query\nQuery:<q>`. Documents were sent as they are. The server appends `<|endoftext|>` (151643)
  itself (`tokenizer.ggml.add_eos_token = true`) and pools the last token (GGUF `pooling_type = 3`). Vectors come
  out L2-normalised.
- Sanity check against the model card's example: scores `[[0.7635, 0.1379], [0.137, 0.604]]` against the card's
  `[[0.7646, 0.1414], [0.1355, 0.6000]]` (max |Δ| 0.004, from Q8_0). Every vector had 1024 dims and norm 1. No NaN,
  inf or zero vectors.
- Cost: 330 chunk texts (the 33 chunks × 10) embedded in 3 rounds per model, in the index's batches of 32, in A B /
  B A / A B order. Then the 35 questions were sent as single queries, and which model went first alternated per
  question. The machine was loaded by other test runs. Load averages are in `results.json` (`index_load`,
  `query_load`). The 1-minute load fell from 58 at the start to about 7 at the end.

## Results

| dimension | bge-m3 | Qwen3-Embedding-0.6B Q8_0 | verdict |
|---|---|---|---|
| hybrid MRR, all (engine search) | 0.933 | 0.944 (+0.011, CI [−0.017, +0.050], 1 win / 1 loss) | equal |
| hybrid nDCG@5, all | 0.937 | 0.941 (+0.004, 2 / 1) | equal |
| hybrid source_hit@5 / answer_recall@5 | 1.000 / 1.000 | 1.000 / 1.000 | equal |
| hybrid MRR / nDCG@5, Italian (6) | 0.833 / 0.887 | 0.917 / 0.913 | better |
| hybrid MRR / nDCG@5, English (23) | 0.957 / 0.948 | 0.949 / 0.945 | slightly worse |
| dense MRR, all | 0.967 | 0.944 (−0.022, CI [−0.061, 0.000], 0 wins / 2 losses) | worse |
| dense nDCG@5, all | 0.968 | 0.943 (−0.025, 1 / 3) | worse |
| dense MRR / nDCG@5, Italian | 0.917 / 0.925 | 0.889 / 0.852 | worse |
| dense source_hit@5 / answer_recall@5 | 1.000 / 1.000 | 1.000 / 1.000 | equal |
| indexing, s per 1000 chunks (median of 3 rounds) | **212** (rounds: 2035*, 208, 212) | 698 (rounds: 812, 698, 443) | **3.3× slower** |
| query latency p50 / p95 (105 queries each, interleaved) | **69 / 88 ms** | 237 / 342 ms | **3.4× slower** |
| RAM (RSS of the model's server) | 1,267 MB† | 1,100 MB idle / 1,105 MB peak | better (−13%) |
| VRAM | not measured (CPU; the GPU was taken by a queued GPU run) | not measured; Q8_0 weights are 0.64 GB vs 1.16 GB F16 | probably better |
| vector size / index size | 1024 × float32 = 4096 B; 135,168 B for 33 chunks | the same | equal |
| runtime | Ollama, managed by CarlEgid | a separate llama-server (CarlEgid does not start it); Ollama has no local qwen3-embedding, and a pull needs the owner's OK | worse |

\* Round 1 of bge-m3 ran at load 58 while Ollama reloaded its runner, which had been unloaded after the quality pass.
The two clean rounds agree, and the median is used. Even Qwen3's best round (443 s, at load 7–14) is 2.1× bge-m3's
208–212 s at loads 4–14.

† bge-m3's runner restarted between the quality pass and the timing, so the process lookup, made before the
warm-up, found nothing, and `results.json` has `null` there. This is fixed in the script, which now looks the
processes up after the warm-up. The figure is the runner's RSS read with `ps` right after the run (1,296,908 kB).
Its CPU seconds per 1000 chunks were not recorded for the same reason. Qwen3's server used 2,590 CPU s per 1000
chunks, about 3.7 busy cores on average.

The quality differences are 1 to 3 questions out of 30, near the ceiling, and none is significant. The cost
differences are large and the same in every round under matched load. Part of the gap is compute: Qwen3-0.6B has 28
decoder layers with a gated 3072 FFN, about 1.45× bge-m3's multiply-adds per token. The rest comes from Q8_0
against F16 and from the two llama.cpp builds (Ollama's runner against b13043). That is the build CarlEgid would
actually use.

The quoted baseline "MRR 0.897" is not reproduced here. This bench's bge-m3 hybrid MRR is 0.933 at 9fac5b3de, on
the same 30 headline questions and with no reranker.

## What would change the answer

- A GPU run (both models on the GPU, inside gpu.lock) could close the speed gap. On the CPU, which is where
  `embedding_device: auto` puts the embeddings while a chat model holds the VRAM, Qwen3 is about 3× slower.
- A larger Italian set: Qwen3 is better on the 6 Italian hybrid questions and worse on the same 6 dense.

Reproduce (inside `flock staging.lock`, with the server above on a free port in 8783–8785):

    python scripts/bench/rag_embedding_ab.py --a bge-m3=ollama:bge-m3 --ollama-device cpu \
        --b qwen3-embedding-0.6b=server:http://127.0.0.1:8784 --b-prompts qwen3 \
        --b-process Qwen3-Embedding-0.6B-Q8_0.gguf --rounds 3 --out-dir eval/results/embedding_ab/<date>_<label>
