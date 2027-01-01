"""
Helper run in the "carlegid_media" environment: a page image read by Granite-Docling v2 500M (IBM, Apache-2.0) into
DocLang, then into Markdown by docling-core (MIT): headings, paragraphs, tables with their cells, LaTeX formulas.

    python granite_docling.py --serve <cpu|cuda> <model folder> [max_new_tokens]

Keeps the model loaded and answers the requests that arrive on stdin, one JSON object per line ({"image": path,
"max_new_tokens"?}), with a line "@@RESULT {json}" each: {"ok": true, "markdown", "fine_route", "tokens", "truncated",
"seconds"} or {"ok": false, "error"}. The first line is "@@RESULT {"ready": true, "device"}" (or {"ready": false,
"error"}); it exits when stdin is closed. "cuda" falls back to the CPU when torch sees no GPU.

On the GPU it shares the card with the chat model (engine/llm/residency/helper_gpu.py): with the engine's budget in
CARLEGID_GPU_BUDGET_MB the CUDA caching allocator is capped at it before the model loads and given back after every
page (voice_clone.cap_gpu_memory / free_gpu_cache, shared with the voice helpers); a model that does not load within
it answers {"ready": false, "out_of_memory": true} (the engine starts it again on the CPU), a page out of it
{"ok": false, "out_of_memory": true} (the engine reads that page with its usual path).

On the CPU: at most CPU_THREADS threads (OMP_NUM_THREADS wins when set): on a CPU shared with a model server, more
threads only wait for each other; and no density router (it costs one more pass of the vision encoder, the slowest
part there): every page takes the 64-token route, as the model card allows ("To force a route...").

The recipe of the model card: the chat template with the image and the prompt "<doclang>", the density router
(predict_fine_route: 64 or 256 vision tokens per tile), greedy decoding, decoded WITH the special tokens (DocLang tags
and location tokens are special tokens), DocLangDocDeserializer -> export_to_markdown. Offline: the model is read from
its folder only (HF_HUB_OFFLINE=1).
"""

import json
import os
import re
import sys
import time

try:                                   # run as a script: the helpers folder is on sys.path
    from voice_clone import cap_gpu_memory, failure, free_gpu_cache, prepare_gpu_budget
except ImportError:                    # imported by the engine's tests
    from engine.sandbox.helpers.voice_clone import cap_gpu_memory, failure, free_gpu_cache, prepare_gpu_budget

RESULT_PREFIX = "@@RESULT "
PROMPT = "<doclang>"
DEFAULT_MAX_NEW_TOKENS = 4096
CPU_THREADS = 8
RESULTS = sys.stdout                   # only answers go here: the libraries' own output goes to stderr


def answer(data: dict) -> None:
    RESULTS.write("\n" + RESULT_PREFIX + json.dumps(data) + "\n")   # on a line of its own, whatever came before
    RESULTS.flush()


_TAG = re.compile(r"<[^<>]{1,80}>")
_ROW_END = re.compile(r"<nl/>|</(?:text|title|heading|section_header|list_item|caption|footnote|page_header|page_footer"
                      r"|formula|code)>")


def plain_text(doclang: str) -> str:
    """The text of a DocLang page that docling-core could not read (cut by max_new_tokens): tags and location tokens
    dropped, a line per element or table row."""
    text = _ROW_END.sub("\n", doclang)
    text = re.sub(r"<(?:fcel|ecel|ched|rhed|srow|lcel|ucel|xcel)/>", " | ", text)
    text = _TAG.sub("", text)
    lines = [re.sub(r"[ \t]+", " ", line).strip(" |") for line in text.splitlines()]
    return "\n".join(line for line in lines if line).strip()


def to_markdown(doclang: str) -> str:
    """Markdown of a DocLang page (tables as Markdown tables); its plain text when the page cannot be read."""
    try:
        from docling_core.transforms.deserializer.doclang import DocLangDocDeserializer

        markdown = DocLangDocDeserializer().deserialize_str(doclang).export_to_markdown()
    except Exception:                                    # an unclosed page (cut short), a tag the version lacks
        return plain_text(doclang)
    lines = [line for line in markdown.splitlines() if line.strip() != "<!-- image -->"]
    return "\n".join(lines).strip()


def serve(device: str, model_dir: str, max_new_tokens: int) -> None:
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
    if device == "cuda":
        prepare_gpu_budget()                             # before torch starts CUDA
    try:
        import torch
        from PIL import Image
        from transformers import AutoModelForImageTextToText, AutoProcessor

        if device == "cuda" and not torch.cuda.is_available():
            device = "cpu"
        cap_gpu_memory(device, torch)                    # the engine's budget, before the model loads
        if device == "cpu" and not os.environ.get("OMP_NUM_THREADS"):
            torch.set_num_threads(max(1, min(CPU_THREADS, (os.cpu_count() or 2) // 2)))
        dtype = torch.bfloat16 if device == "cuda" else torch.float32
        processor = AutoProcessor.from_pretrained(model_dir)
        model = AutoModelForImageTextToText.from_pretrained(model_dir, dtype=dtype).to(device).eval()
    except Exception as exc:                             # not installed, model missing, out of the budget
        answer(failure(exc, "ready"))
        return
    answer({"ready": True, "device": device})
    eos = processor.tokenizer.eos_token or ""
    for line in sys.stdin:
        if not line.strip():
            continue
        started = time.monotonic()
        try:
            request = json.loads(line)
            image = Image.open(str(request["image"])).convert("RGB")
            limit = max(64, int(request.get("max_new_tokens") or max_new_tokens))
            messages = [{"role": "user", "content": [{"type": "image", "image": image},
                                                     {"type": "text", "text": PROMPT}]}]

            def prepare(fine: bool):
                inputs = processor.apply_chat_template(messages, add_generation_prompt=True, tokenize=True,
                                                       return_dict=True, return_tensors="pt",
                                                       processor_kwargs={"fine_route": fine})
                return inputs.to(model.device, dtype=dtype)

            with torch.inference_mode():
                inputs = prepare(False)
                fine = device == "cuda" and bool(model.model.predict_fine_route(inputs["pixel_values"],
                                                                                inputs["pixel_attention_mask"])[0])
                if fine:
                    inputs = prepare(True)
                output = model.generate(**inputs, max_new_tokens=limit, do_sample=False)
            new = output[0, inputs["input_ids"].shape[1]:]
            doclang = processor.decode(new, skip_special_tokens=False).removesuffix(eos)
            result = {"ok": True, "markdown": to_markdown(doclang), "fine_route": fine, "tokens": int(new.shape[0]),
                      "truncated": int(new.shape[0]) >= limit, "seconds": round(time.monotonic() - started, 2)}
        except Exception as exc:                         # one bad page never stops the worker
            result = failure(exc)
        inputs = output = new = None                     # the page's tensors, before their blocks go back
        if device == "cuda":
            free_gpu_cache()                             # before the answer ends the page's GPU use
        answer(result)


if __name__ == "__main__":
    if len(sys.argv) >= 4 and sys.argv[1] == "--serve":
        serve(sys.argv[2], sys.argv[3], int(sys.argv[4]) if len(sys.argv) > 4 else DEFAULT_MAX_NEW_TOKENS)
    else:
        sys.exit("usage: granite_docling.py --serve <cpu|cuda> <model folder> [max_new_tokens]")
