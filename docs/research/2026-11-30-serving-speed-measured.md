# Chat serving speed, measured (2026-11-30)

The same model, prompts and machine on four servers:

- **ollama:** Ollama's `/api/chat`.
- **raw:** a plain `llama-server` b12359 (CUDA), `-ngl 99 -fa on --jinja`. This is the floor any layer adds to.
- **carlegid:** CarlEgid's llama.cpp backend, serving the same GGUF as a `llamacpp.local_models` entry. It runs with
  its own flags, its GPU plan and its Python layer.

- **unsloth:** Unsloth Studio, its own instance (`unsloth studio run --model <the same GGUF> --api-only`, port 8785),
  with its own flags. It runs the same llama.cpp build, b12359.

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

## Unsloth Studio, same afternoon (second run)

Unsloth Studio was measured in the afternoon. The plain server and CarlEgid were measured again right after it, so
that the four rows share the same heat. The card stayed at 66-72 °C and 1,290 MHz. Ollama was not run again: its
morning figures are above.

| model | server | decode tok/s, short | decode tok/s, after 5.3k-token prompt | first token, short | read 5.3k tokens | tool calls right | prompt re-read after a tool call | first token after the tool's answer |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 9B | unsloth | 55.1 | 53.2 | 0.106 s | 2.70 s | 8/8 | 372 tokens (all) | 0.257 s |
| 9B | raw | 57.0 | 54.4 | 0.091 s | 2.72 s | 8/8 | 41 tokens | 0.087 s |
| 9B | carlegid | 58.1 | 56.3 | 0.087 s | 2.72 s | 8/8 | 41 tokens | 0.089 s |
| 4B | unsloth | 65.4 | 80.4 | 0.085 s | 1.79 s | 8/8 | 372 tokens (all) | 0.190 s |
| 4B | raw | 85.5 | 80.6 | 0.080 s | 1.73 s | 8/8 | 41 tokens | 0.078 s |
| 4B | carlegid | 80.8 | 78.9 | 0.081 s | 1.79 s | 8/8 | 41 tokens | 0.077 s |

What it says:

- **After a tool call, Unsloth Studio reads the whole prompt again.** Its server log shows why: it erases the context
  checkpoints of the hybrid model ("erased invalidated context checkpoint") and processes all 372 tokens. CarlEgid
  and the plain server read 41. The first token after the tool's answer comes 2.5-3 times sooner on CarlEgid. This is
  Unsloth issue #17015, measured on Unsloth Studio itself. In an agent that calls tools many times, it grows with
  every step and with the length of the conversation.
- **Unsloth turns on MTP by default** (`--spec-default`: the draft heads inside the Qwen3.5 GGUF, two tokens ahead).
  - On ordinary prose few drafts are accepted (about 26%), and decode slows down. On the 4B it fell to 65.4 tok/s,
    against 80.8 on CarlEgid and 85.5 on the plain server. On the 9B it was 55.1 against 58.1.
  - On structured answers such as a tool call's JSON, it accepts about 77% and goes faster. The whole tool-call
    answer took 0.43 s on Unsloth against 0.54 s on CarlEgid (4B) and 0.75 s against 0.72 s (9B).
- **Unsloth's own layer adds little to the first token here:** 15 ms on the 9B and 5 ms on the 4B over the plain
  server. The 1.2 s per request that users report (issue #12364) did not show in this API-only run.
- **Reading a long prompt costs the same** on all three, and the tool calls are right 8/8 everywhere.
- **CarlEgid against the plain server:** on the 9B CarlEgid was 1-3% faster; on the 4B short answers it was 5.5%
  slower (80.8 against 85.5 tok/s). In the morning the same 4B gap was 0.1%. The afternoon gap is not explained yet:
  to check whether CarlEgid's own speculation (INF-6) costs something on short prose on a small model.

## Next

- **MTP only where it pays.** Unsloth's numbers show that MTP drafts help structured output and hurt prose. CarlEgid
  could switch them on per request (tool calls, JSON) or per measured acceptance, keeping the prose speed. To measure
  before deciding.
- **The 4B short-answer gap** against the plain server (above).
