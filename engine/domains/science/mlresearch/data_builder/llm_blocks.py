"""
The four model blocks: what each sends and how its reply becomes the row's value.

  llm_text   the reply, trimmed
  llm_code   the first fenced code block of the reply (else the whole reply), in the block's language
  llm_json   the schema sent as the server's structured-output `format` (the tokens follow it), the reply read with the
             review findings' JSON repair (fenced blocks, trailing commas, single quotes) and validated (jsonschema);
             up to `repairs` more calls with the errors when it does not follow the schema
  llm_judge  a score inside the block's scale and a short reason, against the block's rubric, as JSON the same way
A reply that never becomes a valid value drops the row with the reason (Dropped); a failing server stops the run
(ModelFailed: the row is made again on resume).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from engine.domains.science.mlresearch.data_builder.model_port import ModelPort

FENCE = re.compile(r"```[\w+.-]*[ \t]*\n(.*?)```", re.S)
CODE_SYSTEM = ("You write {language} code. Answer with the code only, in one fenced code block, without any "
               "explanation before or after it.")
JUDGE_SYSTEM = ("You grade one item against a rubric. Read the rubric, read the item, then give a score from {low:g} "
                "(worst) to {high:g} (best) and a reason of one or two sentences. Answer only with JSON: "
                '{{"score": <number>, "reason": "<text>"}}.\n\nRubric:\n{rubric}')
REPAIR = ("Your answer did not follow the required JSON schema: {errors}. Write the corrected JSON only, nothing "
          "before or after it.")


class Dropped(Exception):
    """The row is dropped: the reason says by which block and why."""


class ModelFailed(Exception):
    """The model server failed (not the content of a reply): the run stops, the row is made again on resume."""


@dataclass
class ModelResult:
    value: object
    tokens: int = 0
    seconds: float = 0.0
    calls: int = 0
    notes: list[str] = field(default_factory=list)


def options_of(block: dict, seed: int) -> dict:
    return {"temperature": float(block["temperature"]), "num_predict": int(block["max_tokens"]), "seed": seed}


def _messages(system: str, prompt: str) -> list[dict]:
    return ([{"role": "system", "content": system}] if system.strip() else []) + [{"role": "user", "content": prompt}]


def code_of(text: str) -> str:
    found = FENCE.search(text)
    return (found.group(1) if found else text).strip()


def judge_schema(low: float, high: float) -> dict:
    return {"type": "object", "properties": {"score": {"type": "number", "minimum": low, "maximum": high},
                                             "reason": {"type": "string"}},
            "required": ["score", "reason"]}


# --------------------------------------------------------------------------- #
# Running one block
# --------------------------------------------------------------------------- #

async def _call(port: ModelPort, model: str, messages: list[dict], options: dict, schema: dict | None,
                result: ModelResult) -> str:
    try:
        reply = await port.chat(model, messages, options, schema)
    except Exception as exc:                          # the server, not the reply: stop the run, keep the row
        raise ModelFailed(f"{model}: {exc}") from exc
    result.tokens += reply.prompt_tokens + reply.reply_tokens
    result.seconds += reply.seconds
    result.calls += 1
    return reply.text


async def _json_value(port: ModelPort, model: str, messages: list[dict], options: dict, schema: dict, repairs: int,
                      result: ModelResult, block_id: str) -> object:
    from engine.agents.chat.structured_output import read_json, validation_errors

    errors: list[str] = []
    for attempt in range(repairs + 1):
        text = await _call(port, model, messages, options, schema, result)
        found, value = read_json(text)
        errors = validation_errors(value, schema) if found else ["no JSON value in the answer"]
        if not errors:
            return value
        if attempt < repairs:
            messages = [*messages, {"role": "assistant", "content": text},
                        {"role": "user", "content": REPAIR.format(errors="; ".join(errors))}]
    raise Dropped(f"{block_id}: the answer did not follow the schema after {repairs + 1} call(s): {'; '.join(errors)}")


async def run(block: dict, rendered: dict, port: ModelPort, model: str, seed: int) -> ModelResult:
    """The block's value for one row; rendered: its prompt / system / rubric with the row's values."""
    kind, result = block["kind"], ModelResult(None)
    options = options_of(block, seed)
    prompt, system = rendered["prompt"], rendered.get("system", "")
    if kind == "llm_text":
        text = (await _call(port, model, _messages(system, prompt), options, None, result)).strip()
        if not text:
            raise Dropped(f"{block['id']}: empty answer")
        result.value = text
    elif kind == "llm_code":
        system = system or CODE_SYSTEM.format(language=block.get("language") or "python")
        result.value = code_of(await _call(port, model, _messages(system, prompt), options, None, result))
        if not result.value:
            raise Dropped(f"{block['id']}: no code in the answer")
    elif kind == "llm_json":
        result.value = await _json_value(port, model, _messages(system, prompt), options, block["schema"],
                                         int(block["repairs"]), result, block["id"])
    else:                                             # llm_judge
        low, high = (float(x) for x in block["scale"])
        judge = JUDGE_SYSTEM.format(low=low, high=high, rubric=rendered["rubric"])
        value = await _json_value(port, model, _messages(judge + (f"\n\n{system}" if system.strip() else ""), prompt),
                                  {**options, "temperature": min(options["temperature"], 0.2)},
                                  judge_schema(low, high), int(block["repairs"]), result, block["id"])
        result.value = {"score": value["score"], "reason": str(value.get("reason") or "").strip()}
    return result


def value_text(value: object) -> str:
    """A value as the text a check or a dedupe reads."""
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
