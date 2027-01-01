"""
Command line tools of the directional steering (run with the worker's Python: torch + transformers).

Build a direction from a target and a contrast prompt file (one prompt per line, '#' = comment):

    python -m engine.llm.activation_steering.cli build --model ~/models/Qwen3-4B \
        --target engine/llm/activation_steering/examples/verbosity_succinct.txt \
        --contrast engine/llm/activation_steering/examples/verbosity_verbose.txt \
        --out data/steering/verbosity-qwen3-4b.f32 --component ffn

Try several scales on fixed prompts (greedy decoding) before choosing one:

    python -m engine.llm.activation_steering.cli sweep --model ~/models/Qwen3-4B \
        --direction data/steering/verbosity-qwen3-4b.f32 \
        --prompts engine/llm/activation_steering/examples/verbosity_eval.txt --scales=-1,-0.5,0,0.5,1,2 --layers 8-20

The built file is ds4-compatible (flat float32, layers x hidden); sweep also reads .npy and
.safetensors direction files. The same two tools are in Settings > Steering (research lab). Positive scale removes the direction,
negative amplifies it; start between -1 and 2. Meant for style and behaviour (verbosity, tone,
formality); refusal ablation is not a supported use.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

DEFAULT_SYSTEM = "You are a helpful assistant."


def read_prompt_file(path: str) -> list[str]:
    prompts = [line.strip() for line in Path(path).read_text(encoding="utf-8").splitlines()]
    prompts = [p for p in prompts if p and not p.startswith("#")]
    if not prompts:
        raise SystemExit(f"{path}: no prompts found")
    return prompts


def _load(model_path: str, device: str, dtype: str):
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer
    if device == "auto":
        device = "cuda" if torch.cuda.is_available() else "cpu"
    torch_dtype = getattr(torch, dtype) if dtype != "auto" else (torch.bfloat16 if device.startswith("cuda") else torch.float32)
    tokenizer = AutoTokenizer.from_pretrained(model_path)
    try:
        model = AutoModelForCausalLM.from_pretrained(model_path, dtype=torch_dtype)
    except TypeError:
        model = AutoModelForCausalLM.from_pretrained(model_path, torch_dtype=torch_dtype)
    return model.to(device).eval(), tokenizer


def cmd_build(args) -> None:
    from engine.llm.activation_steering import directions, steer_core
    model, tokenizer = _load(args.model, args.device, args.dtype)
    think = True if args.think else False

    def encode(prompt: str) -> list[int]:
        messages = ([{"role": "system", "content": args.system}] if args.system else []) + [{"role": "user", "content": prompt}]
        return steer_core.render_prompt(tokenizer, messages, enable_thinking=think)[0]

    targets, contrasts = read_prompt_file(args.target), read_prompt_file(args.contrast)
    direction = steer_core.build_direction(
        model, encode, targets, contrasts, component=args.component, pair_normalize=args.pair_normalize,
        orthogonalize=not args.no_orthogonalize, progress=lambda i, n: print(f"pair {i}/{n}", flush=True))
    out = Path(args.out).with_suffix(".f32")
    directions.write_rows(out, direction.tolist(), metadata={
        "component": f"{args.component}_out", "thinking": think, "pair_normalize": args.pair_normalize,
        "orthogonalize_control_mean": not args.no_orthogonalize, "good_file": args.target, "bad_file": args.contrast,
        "model": args.model, "system": args.system,
        "note": "runtime positive scale suppresses this direction; negative scale amplifies it",
    })
    print(f"wrote {out} and {out.with_suffix('.json')} ({direction.shape[0]} x {direction.shape[1]})")


def cmd_sweep(args) -> None:
    from engine.llm.activation_steering import directions, steer_core
    model, tokenizer = _load(args.model, args.device, args.dtype)
    layers, hidden = steer_core.model_shape(model)
    try:
        selected = directions.parse_layers(args.layers, layers)
    except directions.LayerSpecError as exc:
        raise SystemExit(str(exc)) from exc
    device = next(model.parameters()).device
    vectors = steer_core.load_directions(args.direction, layers, hidden, device)
    scales = [float(x) for x in args.scales.split(",") if x.strip()]
    current = None
    for result in steer_core.sweep(model, tokenizer, vectors, read_prompt_file(args.prompts), scales, args.tokens,
                                   args.attn_scale, args.system, enable_thinking=bool(args.think), layers=selected):
        if result["prompt"] != current:
            current = result["prompt"]
            print("=" * 80 + f"\nPROMPT: {current}")
        print("-" * 80 + f"\nFFN scale {result['scale']:g} ({result['words']} words)\n{result['text']}", flush=True)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("build", "sweep"):
        command = commands.add_parser(name)
        command.add_argument("--model", required=True, help="Hugging Face model folder (safetensors)")
        command.add_argument("--device", default="auto", help="auto | cpu | cuda")
        command.add_argument("--dtype", default="auto", help="auto | float32 | bfloat16 | float16")
        command.add_argument("--system", default=DEFAULT_SYSTEM)
        command.add_argument("--think", action="store_true", help="enable thinking in the chat template (Qwen3)")
    build = commands.choices["build"]
    build.add_argument("--target", required=True, help="prompts of the target style, one per line")
    build.add_argument("--contrast", required=True, help="contrast prompts, one per line (paired with --target)")
    build.add_argument("--out", required=True, help="output .f32 file (a .json with the metadata is written next to it)")
    build.add_argument("--component", default="ffn", choices=("ffn", "attn"))
    build.add_argument("--pair-normalize", action="store_true", help="average normalized per-pair differences")
    build.add_argument("--no-orthogonalize", action="store_true",
                       help="keep the component parallel to the contrast mean")
    sweep = commands.choices["sweep"]
    sweep.add_argument("--direction", required=True, help=".f32 (ds4), .npy or .safetensors [layers, hidden]")
    sweep.add_argument("--prompts", required=True)
    sweep.add_argument("--scales", default="-1,-0.5,0,0.5,1,2")
    sweep.add_argument("--tokens", type=int, default=160)
    sweep.add_argument("--attn-scale", type=float, default=0.0)
    sweep.add_argument("--layers", default="all", help='decoder layers to steer, 0-based: "all" or e.g. "8-20,24"')
    args = parser.parse_args(argv)
    try:
        {"build": cmd_build, "sweep": cmd_sweep}[args.command](args)
    except ImportError as exc:
        sys.exit(f"torch and transformers are needed (run this with the steering worker's Python): {exc}")


if __name__ == "__main__":
    main()
