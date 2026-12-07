"""
FEAT-10: vision fine-tuning on image-text pairs, on the LoRA / QLoRA path. A vision-language base model (its
config.json has a vision_config: Qwen2-VL / Qwen2.5-VL / Qwen3-VL, Gemma 3, Llama 3.2 Vision, LLaVA, Idefics 3,
SmolVLM...) is recognised by itself; the adapter goes on the language model only (the vision tower and the projector
stay as they are, never quantized), the loss on the assistant's tokens.

Data (train.jsonl, validation.jsonl optional; the images are files INSIDE the data folder, named relative to it):
  {"messages": [{"role": "user", "content": [{"type": "image", "image": "cats/1.jpg"}, {"type": "text", "text": ".."}]},
                {"role": "assistant", "content": "A cat on a sofa."}]}
  {"image": "cats/1.jpg" (or a list), "prompt": "What is it?", "answer": "A cat on a sofa."}

Pure (the engine, the plan and the tests read them; the standard library only, Pillow when present):
  is_vision_folder(path)          a vision-language model's folder
  messages_of(row)                (messages with {"type": "image"} placeholders, the images' relative paths)
  images_in(line)                 how many images one train.jsonl line names (the dataset facts)
  check_data(data_dir)            the planner's check: rows, images, files missing or outside the folder
  image_tokens(path)              about how many tokens one image becomes (the plan's window)
  with_images(path, data)         the dataset facts with the images' tokens added to the lengths
  adjust(plan, hyper)             the plan (SFT with LoRA / QLoRA only): no packing, no chunked loss, no Liger, the Trainer's own path, QLoRA
                                  without an fp32 copy; LoRA on the language model only (TARGETS)
In the training Python: load, encode, collate.
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

# The language model's projections only: never a module of the vision tower or of the projector
SKIPPED = ("vision_tower", "visual", "vision_model", "vision_encoder", "multi_modal_projector", "mm_projector",
           "image_newline", "connector", "lm_head")
TARGETS = (r"^(?!.*(?:vision_tower|visual|vision_model|vision_encoder|multi_modal_projector|mm_projector|connector))"
           r".*\.(?:q_proj|k_proj|v_proj|o_proj|gate_proj|up_proj|down_proj)$")
MAX_IMAGE_TOKENS = 1024                    # dynamic-resolution models (Qwen-VL) are capped at this many per image
QWEN_PATCH = 28                            # Qwen-VL: one token per 28 x 28 pixels after the 2 x 2 merge
IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff")
MAX_PROBLEMS = 5
DEFAULT_IMAGE_TOKENS = 576


def _config(path: str | Path) -> dict:
    try:
        return json.loads((Path(path) / "config.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def is_vision_folder(path: str | Path) -> bool:
    return isinstance(_config(path).get("vision_config"), dict)


def image_tokens(path: str | Path) -> int:
    """About how many language-model tokens one image becomes."""
    config = _config(path)
    for key in ("image_seq_length", "mm_tokens_per_image", "num_image_tokens"):
        if isinstance(config.get(key), int) and config[key] > 0:
            return config[key]
    if str(config.get("model_type") or "").startswith("qwen"):
        return MAX_IMAGE_TOKENS
    vision = config.get("vision_config") or {}
    size, patch = vision.get("image_size"), vision.get("patch_size")
    if isinstance(size, int) and isinstance(patch, int) and patch > 0:
        return (size // patch) ** 2 + 1
    return DEFAULT_IMAGE_TOKENS


def _text(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, dict):
        return _text(value.get("content"))
    return ""


def messages_of(row: Any) -> tuple[list[dict], list[str]]:
    """(the messages, every image they show in order); ValueError with the reason."""
    if not isinstance(row, dict):
        raise ValueError("not a JSON object")
    if "messages" not in row:
        images = row.get("image", row.get("images"))
        images = [images] if isinstance(images, str) else images
        prompt, answer = _text(row.get("prompt")), _text(row.get("answer", row.get("completion")))
        if not isinstance(images, list) or not images or not answer:
            raise ValueError("image(s), prompt and answer are needed (or messages)")
        content = [{"type": "image", "image": str(item)} for item in images] + ([{"type": "text", "text": prompt}]
                                                                             if prompt else [])
        row = {"messages": [{"role": "user", "content": content}, {"role": "assistant", "content": answer}]}
    messages, images = [], []
    for message in row["messages"] if isinstance(row["messages"], list) else []:
        if not isinstance(message, dict) or message.get("role") not in ("system", "user", "assistant"):
            raise ValueError("every message needs a role: system, user or assistant")
        content = message.get("content")
        if isinstance(content, list):
            parts = []
            for part in content:
                kind = part.get("type") if isinstance(part, dict) else None
                if kind == "image":
                    source = part.get("image") or part.get("path") or part.get("url")
                    if not isinstance(source, str) or not source:
                        raise ValueError("an image part names no file")
                    images.append(source)
                    parts.append({"type": "image"})
                elif kind == "text":
                    parts.append({"type": "text", "text": str(part.get("text") or "")})
                else:
                    raise ValueError(f"a content part of type {kind!r}: image or text")
            content = parts
        elif not isinstance(content, str):
            raise ValueError("a message's content is a text or a list of parts")
        messages.append({"role": message["role"], "content": content})
    if not any(message["role"] == "assistant" for message in messages):
        raise ValueError("no assistant answer to learn")
    return messages, images


def images_in(line: str) -> int:
    try:
        return len(messages_of(json.loads(line))[1])
    except (ValueError, TypeError, KeyError):
        return 0


def image_path(data_dir: Path | str, name: str) -> Path:
    """The image's file inside the data folder; ValueError for an address, an absolute path or one outside."""
    if "://" in name or name.startswith("data:"):
        raise ValueError(f"{name[:60]}: only local files inside the data folder (nothing is downloaded)")
    root = Path(data_dir).resolve()
    path = (root / name).resolve()
    if not path.is_relative_to(root):
        raise ValueError(f"{name}: outside the data folder (copy the images into it)")
    if path.suffix.lower() not in IMAGE_SUFFIXES:
        raise ValueError(f"{name}: not an image file ({', '.join(IMAGE_SUFFIXES)})")
    return path


def check_data(data_dir: Path | str) -> dict[str, Any]:
    """{"rows", "images", "largest", "problems"} (problems empty = trainable)."""
    report: dict[str, Any] = {"rows": 0, "images": 0, "largest": "", "problems": []}
    largest = 0
    for name in ("train.jsonl", "validation.jsonl"):
        path = Path(data_dir) / name
        if not path.is_file():
            if name == "train.jsonl":
                report["problems"].append(f"{path} is missing")
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            try:
                _, images = messages_of(json.loads(line))
                for image in images:
                    file = image_path(data_dir, image)
                    if not file.is_file():
                        raise ValueError(f"{image}: no such file")
                    size = _pixels(file)
                    if size > largest:
                        largest, report["largest"] = size, image
            except (ValueError, json.JSONDecodeError) as exc:
                if len(report["problems"]) < MAX_PROBLEMS:
                    report["problems"].append(f"{name} line {number}: {exc}")
                continue
            report["rows"] += name == "train.jsonl"
            report["images"] += len(images)
    if not report["rows"] and not report["problems"]:
        report["problems"].append("no example with an assistant answer")
    return report


def _pixels(file: Path) -> int:
    try:
        from PIL import Image
    except ImportError:
        return file.stat().st_size
    try:
        with Image.open(file) as image:
            return image.width * image.height
    except OSError as exc:
        raise ValueError(f"{file.name}: not a readable image ({exc})") from None


def with_images(path: str | Path, data: Any) -> Any:
    """The dataset facts with the image tokens of the example with the most images added to its lengths."""
    extra = image_tokens(path) * int(getattr(data, "images", 0) or 0)
    return replace(data, p95_tokens=data.p95_tokens + extra, max_tokens=data.max_tokens + extra) if extra else data


def adjust(plan: Any, hyper: dict | None = None) -> None:
    hyper = hyper or {}
    if not getattr(plan, "ok", False):
        return
    if hyper.get("full_finetune") or (hyper.get("objective") or "sft") != "sft":
        plan.ok = False
        plan.reason = ("a vision-language model trains here with LoRA / QLoRA on image-text answers (objective sft): "
                       "full fine-tuning and the other objectives are for text models")
        return
    notes = list(getattr(plan, "notes", []))
    if plan.backend in ("unsloth", "carlegid_triton"):
        notes.append(f"vision: backend {plan.backend} is for text models here, CarlEgid's own path is used")
        plan.backend, plan.kernels = "carlegid", []
    plan.packing, plan.chunked_loss, plan.liger = False, False, False
    plan.vision = True
    if plan.method == "qlora":
        plan.base_dtype = "compute"            # no fp32 copy of the vision tower beside the 4-bit language model
    notes.append("vision: the adapter on the language model only (the vision tower and the projector unchanged); "
                 "each image is part of the window")
    plan.notes = notes


# ----------------------------------------------------------------------------------------- in the training Python

def _image_processor_limits(processor: Any, model_type: str) -> None:
    """Dynamic-resolution models: at most MAX_IMAGE_TOKENS per image (the plan counted that many)."""
    images = getattr(processor, "image_processor", None)
    if images is None or not model_type.startswith("qwen"):
        return
    pixels = MAX_IMAGE_TOKENS * QWEN_PATCH * QWEN_PATCH
    if hasattr(images, "max_pixels"):
        images.max_pixels = pixels
    size = getattr(images, "size", None)
    if isinstance(size, dict) and "longest_edge" in size:
        size["longest_edge"] = pixels


def vision_quantization(options: dict) -> dict:
    """The language model's BitsAndBytesConfig keywords (lora_worker.quantization_options, FEAT-16's variants too)
    with the vision tower and the projector left unquantized (llm_int8_skip_modules covers 4 and 8 bits)."""
    return {**options, "llm_int8_skip_modules": list(SKIPPED)}


def load(job: dict, plan: dict, torch: Any) -> tuple[Any, Any]:   # pragma: no cover - a model
    """(the model with its adapter on the language model, the processor)."""
    from peft import LoraConfig, get_peft_model
    from transformers import AutoProcessor

    try:
        from transformers import AutoModelForImageTextToText as Auto
    except ImportError:                                                  # transformers before 4.50
        from transformers import AutoModelForVision2Seq as Auto
    from lora_worker import lora_options, quantization_options, remote_code_kwargs

    hyper = job.get("hyper") or {}
    processor = AutoProcessor.from_pretrained(job["base_model"], local_files_only=True, **remote_code_kwargs(job))
    _image_processor_limits(processor, str(_config(job["base_model"]).get("model_type") or ""))
    dtype = {"bf16": torch.bfloat16, "fp16": torch.float16}.get(plan["dtype"], torch.float32)
    kwargs: dict[str, Any] = {"dtype": dtype, "local_files_only": True, **remote_code_kwargs(job)}   # UNS-23
    if plan["method"] == "qlora":
        from transformers import BitsAndBytesConfig
        kwargs["quantization_config"] = BitsAndBytesConfig(**vision_quantization(quantization_options(hyper, dtype)))
    if plan["device"] in ("cuda", "xpu"):
        from lora_ddp import device_index                          # FEAT-17: this process's GPU under DDP
        kwargs["device_map"] = {"": device_index() if plan["device"] == "cuda" else "xpu:0"}
    model = Auto.from_pretrained(job["base_model"], **kwargs)
    if plan["device"] == "mps":
        model = model.to("mps")
    model.requires_grad_(False)
    model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})
    model.enable_input_require_grads()
    options = lora_options(plan, hyper)
    if "target_modules" not in hyper:
        options["target_modules"] = TARGETS
    return get_peft_model(model, LoraConfig(**options)), processor


def _tokenizer(processor: Any) -> Any:
    return getattr(processor, "tokenizer", processor)


def _images(data_dir: Path | str, names: list[str]) -> list[Any]:
    from PIL import Image

    loaded = []
    for name in names:
        with Image.open(image_path(data_dir, name)) as image:
            loaded.append(image.convert("RGB"))
    return loaded


def _render(processor: Any, messages: list[dict], images: list[Any], generation: bool) -> list[int]:
    text = processor.apply_chat_template(messages, tokenize=False, add_generation_prompt=generation)
    shown = sum(1 for message in messages if isinstance(message["content"], list)
                for part in message["content"] if part["type"] == "image")
    out = processor(text=[text], images=images[:shown] or None, return_tensors=None)
    ids = out["input_ids"]
    return list(ids[0] if ids and isinstance(ids[0], list) else ids)


def encode(rows: list[dict], processor: Any, data_dir: Path | str, seq_len: int) -> list[dict]:
    """Per example: the messages, the images' names, the ids and the assistant mask (computed once)."""
    from lora_worker import assistant_mask

    image_token = getattr(processor, "image_token", None)
    image_id = _tokenizer(processor).convert_tokens_to_ids(image_token) if image_token else None
    items, skipped = [], 0
    for row in rows:
        try:
            messages, names = messages_of(row)
            images = _images(data_dir, names)
            ids, mask, _ = assistant_mask(messages, lambda msgs, gen, im=images: _render(processor, msgs, im, gen))
        except Exception as exc:                                   # one bad example never stops the run
            skipped += 1
            print(f"vision example skipped: {exc}", flush=True)
            continue
        last_image = max((index for index, token in enumerate(ids) if token == image_id), default=-1)
        if last_image >= seq_len or not any(mask[:seq_len]):
            skipped += 1                                           # its image tokens would be cut: never half an image
            continue
        items.append({"messages": messages, "images": names, "length": len(ids), "mask": mask[:seq_len]})
    if skipped:
        print(f"vision: {skipped} example(s) skipped (unreadable, or longer than {seq_len} tokens with their images)",
              flush=True)
    return items


def collate(batch: list[dict], processor: Any, data_dir: Path | str, seq_len: int, torch: Any) -> dict:
    """The processor's tensors for the batch (images loaded now, not kept in memory), labels from the masks."""
    texts = [processor.apply_chat_template(item["messages"], tokenize=False) for item in batch]
    images = [_images(data_dir, item["images"]) for item in batch]
    has_images = any(images)
    tokenizer = _tokenizer(processor)
    side = getattr(tokenizer, "padding_side", "right")
    tokenizer.padding_side = "right"
    try:
        out = processor(text=texts, images=images if has_images else None, padding=True, return_tensors="pt")
    finally:
        tokenizer.padding_side = side
    width = min(out["input_ids"].shape[1], seq_len)
    labels = torch.full((len(batch), width), -100, dtype=torch.long)
    for row, item in enumerate(batch):
        mask = torch.tensor(item["mask"][:width] + [0] * max(0, width - len(item["mask"])), dtype=torch.bool)
        labels[row] = torch.where(mask, out["input_ids"][row, :width], torch.tensor(-100))
    result = {key: value for key, value in out.items() if hasattr(value, "shape")}
    for key in ("input_ids", "attention_mask", "token_type_ids", "mm_token_type_ids"):
        if key in result:
            result[key] = result[key][:, :width]
    result["labels"] = labels
    return result


__all__ = ["TARGETS", "adjust", "check_data", "collate", "encode", "image_path", "image_tokens", "images_in",
           "is_vision_folder", "load", "messages_of", "with_images"]
