# Chat serving speed, measured (2026-11-30)

The same model, prompts and machine on three servers:

- **ollama:** Ollama's `/api/chat`.
- **raw:** a plain `llama-server` b12359 (CUDA), `-ngl 99 -fa on --jinja`. This is the floor any layer adds to.
- **carlegid:** CarlEgid's llama.cpp backend, serving the same GGUF as a `llamacpp.local_models` entry. It runs with
  its own flags, its GPU plan and its Python layer.

Unsloth Studio is not measured yet. It is the next row (`--targets openai`).

The tool is `scripts/bench/serve_speed_bench.py`; the raw results are in `data/bench/serve_speed/`.

## Method

- **Hardware:** RTX 3070 Laptop with 8 GB.
- **Models:** qwen3.5 9B and 4B, Q4_K_M, the Ollama blobs.
- **Settings:** 16,384-token context, thinking off, temperature 0.
- **Repeats:** 2 passes, the second in reverse order, with 4 requests per scenario and pass. Each figure is the median
  of 8.
- **Every request differs.** No prompt cache is reused between requests, and no n-gram draft can replay an earlier
  answer.
- **Before each request,** the card was let cool down to 72 °C.
- **Decode tok/s** is what the server measured itself.

Two results were thrown away:

- **A first run** was spoilt by heat and by another program on the GPU. The card was at 89 °C and 585 MHz, and decode
  fell from 41.7 to 29.6 tok/s during the run.
- **CarlEgid's first numbers** came from repeating the same prompt: the n-gram draft copied the previous answer
  (acceptance 1.00) and showed a false 214 tok/s.

## Results

| model | server | decode tok/s, short | decode tok/s, after 5.3k-token prompt | first token, short | read 5.3k tokens | tool calls right | prompt re-read after a tool call |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 9B | ollama | 53.3 | 45.1 | 0.123 s | 2.99 s | 8/8 | 367 tokens (all) |
| 9B | raw | 55.9 | 51.5 | 0.091 s | 3.02 s | 8/8 | 41 tokens |
| 9B | carlegid | 54.5 | 51.7 | 0.110 s | 3.02 s | 8/8 | 41 tokens |
| 4B | ollama | 81.9 | 79.3 | 0.113 s | 1.72 s | 8/8 | 367 tokens (all) |
| 4B | raw | 89.3 | 85.8 | 0.074 s | 1.65 s | 8/8 | 41 tokens |
| 4B | carlegid | 89.4 | 88.8 | 0.074 s | 1.64 s | 8/8 | 41 tokens |

## What it says

- **CarlEgid adds nothing measurable to llama-server.**
  - Decode on the 4B is within 1% of the plain server, and on the 9B within 2.5%.
  - The first token on a short prompt is the same on the 4B. On the 9B it is 19 ms later.
  - Unsloth's users report about 1.2 s of overhead per request in Studio over a plain llama-server (issue #12364).
    Against that, CarlEgid's overhead here is noise.
- **CarlEgid on llama-server beats Ollama.**
  - Decode is 2-15% faster: the gap is largest after a long prompt (9B: 51.7 against 45.1 tok/s).
  - The first token comes 13-40 ms sooner.
- **After a tool call, CarlEgid re-reads 41 tokens where Ollama re-reads 367.** llama-server keeps the conversation in
  its cache and reads only the tool's answer. Ollama reads the whole prompt again. This is the second Unsloth complaint
  (issue #17015, the full prompt re-processed after tool use): on llama-server, CarlEgid does not have it.
- **Tool calls are equally right** on all three servers: 8 out of 8 with the right tool and the right city, both with
  Ollama's template and with `--jinja`.
- **Reading a long prompt** costs the same everywhere: about 1,780 tokens per second on the 9B and 3,250 on the 4B.

The first-token column of the `tool` scenario in the raw report is not comparable. CarlEgid's backend passes a tool
call on whole at the end of the stream, and llama-server streams it in pieces. The whole answer takes the same time on
both (0.75 s against 0.71 s on the 9B).

## Next

- **Unsloth Studio, same rows.** Start its own instance on port 8785 with `unsloth studio run --model <the same GGUF>
  --api-only`, keep the key it prints, and run `--targets openai --openai-url http://127.0.0.1:8785`.
- **The 9B on CarlEgid's llama-server.** This was OWN-1 and INF-4: the owner switched it on the same day
  (G:001.0612). Since G:001.0615 the OpenAI-compatible `/v1` route serves it from llama-server too, so editors and
  agents that use `/v1` get the same speed, and Ollama no longer loads a second copy beside the server.
