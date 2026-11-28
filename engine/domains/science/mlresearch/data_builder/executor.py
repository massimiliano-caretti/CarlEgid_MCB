"""
One row of a recipe: its blocks in the run order, each value added to the row's context, the costly ones (model
calls, checks, tool calls) read from the block cache when nothing that decides them changed. The row ends kept (its
output record and provenance made), dropped (by a filter, a check, a dedupe, a reply that never became a valid
value, a template that cannot render: the reason says which block) or the run stops (RunStopped: the model server,
the sandbox or a tool is not usable; the row is made again on resume).

Provenance (the row's "meta", kept in the training file beside the messages): the recipe's name and version, the run,
the row's index, the blocks that made it in order, the model of each model block, every judge's score and reason and
every check's verdict.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol

from engine.domains.science.mlresearch.data_builder import blocks as kinds
from engine.domains.science.mlresearch.data_builder import cache as block_cache
from engine.domains.science.mlresearch.data_builder import checks, llm_blocks, output, samplers, templates
from engine.domains.science.mlresearch.data_builder.dedupe import StreamingDedupe
from engine.domains.science.mlresearch.data_builder.llm_blocks import Dropped, ModelFailed
from engine.domains.science.mlresearch.data_builder.recipe import fingerprint
from engine.domains.science.mlresearch.data_builder.seeds import SeedTable
from engine.domains.science.mlresearch.data_builder.validate import Checked

DROPPED = "__dropped__"                   # a cached model result that dropped its row
MODEL_SEED = 0x7FFFFFFF                   # a model call's seed in 31 bits (every server takes it: Ollama, llama-server)


class RunStopped(Exception):
    """The run cannot go on (a service is not usable): the reason is shown, the row is made again on resume."""


class ToolPort(Protocol):
    async def call(self, name: str, arguments: dict) -> tuple[bool, str]: ...


@dataclass
class Ports:
    models: Any = None                    # model_port.ModelPort
    checks: Any = None                    # sandbox_checks.CheckBatcher
    tools: ToolPort | None = None
    cache: block_cache.BlockCache | None = None


@dataclass
class RowResult:
    index: int
    kept: bool = False
    reason: str = ""
    values: dict = field(default_factory=dict)
    record: dict | None = None
    tokens: int = 0
    calls: int = 0
    hits: int = 0
    external_s: float = 0.0               # time inside model calls, sandboxed checks and tools
    wall_s: float = 0.0

    def to_dict(self) -> dict:
        return {"i": self.index, "kept": self.kept, "reason": self.reason, "values": self.values,
                "record": self.record}


class AdaptiveLimit:
    """At most capacity() calls at once; the capacity is read again at every entry (it follows the server)."""

    def __init__(self, capacity: Callable[[], int]) -> None:
        self.capacity, self.active = capacity, 0
        self._changed = asyncio.Condition()

    async def __aenter__(self) -> None:
        async with self._changed:
            await self._changed.wait_for(lambda: self.active < max(1, self.capacity()))
            self.active += 1

    async def __aexit__(self, *_: Any) -> None:
        async with self._changed:
            self.active -= 1
            self._changed.notify_all()


@dataclass
class Step:
    block: dict
    kind: kinds.Kind
    needs: tuple[str, ...]
    reads_row: bool
    config: dict
    model: str = ""


# --------------------------------------------------------------------------- #
# The recipe made ready to run
# --------------------------------------------------------------------------- #

class Runtime:
    def __init__(self, checked: Checked, ports: Ports, seed_tables: dict[str, SeedTable], run_id: str = "") -> None:
        recipe = checked.recipe
        self.recipe, self.ports, self.seed_tables, self.run_id = recipe, ports, seed_tables, run_id
        self.seed = int(recipe["seed"])
        self.version = fingerprint(recipe)[:12]
        by_id = {block["id"]: block for block in recipe["blocks"]}
        self.steps = [self._step(by_id[block_id], checked) for block_id in checked.order]
        self.kind_of = {step.block["id"]: step.kind.name for step in self.steps}
        self.dedupers = {s.block["id"]: StreamingDedupe(s.block["mode"], s.block["threshold"])
                         for s in self.steps if s.kind.ordered}
        self.limits: dict[str, AdaptiveLimit] = {}

    def _step(self, block: dict, checked: Checked) -> Step:
        kind = kinds.KINDS[block["kind"]]
        reads_row = False
        for name in kind.references():
            value = block.get(name)
            sources = value.values() if isinstance(value, dict) else [value]
            for source in sources:
                if isinstance(source, str):
                    reads_row |= "row" in templates.references(source, kind.fields[name].type == kinds.EXPR)[0]
        config = {key: value for key, value in block.items() if key not in ("note", "cache")}
        model = ""
        if kind.group == "model":
            model = self.ports.models.resolve(block.get("model") or self.recipe["model"],
                                              bool(self.recipe["allow_remote"]))
        return Step(block, kind, tuple(sorted(checked.needs.get(block["id"], ()))), reads_row, config, model)

    def models(self) -> dict[str, str]:
        return {step.block["id"]: step.model for step in self.steps if step.model}

    def total_rows(self) -> int:
        if self.recipe["rows"]:
            return int(self.recipe["rows"])
        first = next((s for s in self.steps if s.kind.name == "seed"), None)
        return len(self.seed_tables[first.block["id"]]) if first else 0

    def remember(self, journal_row: dict) -> None:
        """A row made before a resume: the dedupes learn the texts it passed them with."""
        for block_id, deduper in self.dedupers.items():
            text = journal_row.get("values", {}).get(block_id)
            if isinstance(text, str):
                deduper.offer(text)

    def limit(self, model: str) -> AdaptiveLimit:
        if model not in self.limits:
            self.limits[model] = AdaptiveLimit(lambda: self.ports.models.concurrency(model))
        return self.limits[model]

    # ------------------------------------------------------------------ one row
    async def row(self, index: int, ordered: dict | None = None) -> RowResult:
        """ordered: block id -> pipeline Turnstile, for the blocks rows pass in index order."""
        started = time.perf_counter()
        result = RowResult(index)
        context: dict[str, Any] = {"row": index}
        passed: set[str] = set()
        try:
            for step in self.steps:
                block_id = step.block["id"]
                gate = (ordered or {}).get(block_id)
                if gate is not None:
                    await gate.enter(index)
                try:
                    value = await self._run(step, context, result)
                finally:
                    if gate is not None:
                        gate.leave(index)
                        passed.add(block_id)
                result.values[block_id] = value
                if step.kind.output != kinds.NONE:
                    context[block_id] = value
            result.record = self._record(context, result)
            result.kept = True
        except Dropped as exc:
            result.reason = str(exc)
        finally:
            for block_id, gate in (ordered or {}).items():
                if block_id not in passed:
                    gate.leave(index)                       # a row that never reached it lets the next one pass
        result.wall_s = time.perf_counter() - started
        return result

    def _record(self, context: dict, result: RowResult) -> dict:
        try:
            record = output.record_of(self.recipe["output"], context)
        except Exception as exc:                            # noqa: BLE001 - a template that cannot render this row
            raise Dropped(f"output: {exc}") from None
        record["meta"] = self.provenance(result)
        return record

    def provenance(self, result: RowResult) -> dict:
        scores = {b: v for b, v in result.values.items() if self.kind_of[b] == "llm_judge"}
        verdicts = {b: v["ok"] for b, v in result.values.items() if self.kind_of[b].startswith("check_")}
        return {"recipe": self.recipe["name"], "version": self.version, "run": self.run_id, "row": result.index,
                "blocks": list(result.values), "models": self.models(), "scores": scores, "checks": verdicts}

    # ------------------------------------------------------------------ one block
    async def _run(self, step: Step, context: dict, result: RowResult) -> Any:
        block, name, index = step.block, step.kind.name, result.index
        try:
            if name == "seed":
                return self.seed_tables[block["id"]].row(index)
            if name == "category":
                return samplers.category(block["values"], self.seed, block["id"], index)
            if name == "number":
                return samplers.number(block["min"], block["max"], block["integer"], block["decimals"], self.seed,
                                       block["id"], index)
            if name == "pick":
                return samplers.pick(block["values"], block.get("weights"), block["count"], self.seed, block["id"],
                                     index)
            if name == "template":
                return templates.render(block["text"], context)
            if name == "filter":
                if not templates.evaluate(block["when"], context):
                    raise Dropped(f"{block['id']}: the condition is false")
                return True
            if name == "dedupe":
                text = llm_blocks.value_text(templates.evaluate(block["of"], context))
                reason = self.dedupers[block["id"]].offer(text)
                if reason:
                    raise Dropped(f"{block['id']}: {reason}")
                return text
        except Dropped:
            raise
        except Exception as exc:                            # noqa: BLE001 - a template or sampler that fails this row
            raise Dropped(f"{block['id']}: {type(exc).__name__}: {exc}") from None
        return await self._cached(step, context, result)

    async def _cached(self, step: Step, context: dict, result: RowResult) -> Any:
        block, cache = step.block, self.ports.cache
        inputs = {need: context[need] for need in step.needs}
        if step.reads_row:
            inputs["row"] = result.index
        seed = samplers.row_seed(self.seed, block["id"], result.index) & MODEL_SEED if step.model else None
        entry = block_cache.key(step.config, step.model, inputs, seed)
        use = cache is not None and block.get("cache", True)
        found, value = cache.get(entry) if use else (False, None)
        if found:
            result.hits += 1
        else:
            started = time.perf_counter()
            try:
                value = await self._compute(step, context, result, seed)
            except Dropped as exc:
                value = {DROPPED: str(exc)}
            finally:
                result.external_s += time.perf_counter() - started
            if use:
                cache.put(entry, block["id"], value)
        if isinstance(value, dict) and DROPPED in value:
            raise Dropped(value[DROPPED])
        if step.kind.group == "check" and not value["ok"] and block["drop_failed"]:
            raise Dropped(f"{block['id']}: {value['reason'] or 'the check failed'}")
        return value

    async def _compute(self, step: Step, context: dict, result: RowResult, seed: int | None) -> Any:
        block, name = step.block, step.kind.name
        try:
            if step.kind.group == "model":
                rendered = {key: templates.render(block[key], context) for key in ("prompt", "system", "rubric")
                            if isinstance(block.get(key), str)}
            elif step.kind.group == "check":
                subject = templates.evaluate(block["of"], context)
            else:
                arguments = {key: templates.render(source, context) for key, source in block["arguments"].items()}
        except Exception as exc:                            # noqa: BLE001 - the row's values do not fit the template
            raise Dropped(f"{block['id']}: {type(exc).__name__}: {exc}") from None
        if step.kind.group == "model":
            try:
                async with self.limit(step.model):
                    made = await llm_blocks.run(block, rendered, self.ports.models, step.model, seed)
            except ModelFailed as exc:
                raise RunStopped(f"{block['id']}: the model server failed: {exc}") from None
            result.tokens += made.tokens
            result.calls += made.calls
            return made.value
        if name == "check_schema":
            return checks.schema_check(subject, block["schema"])
        if name == "check_sql":
            return await checks.sql_check(llm_blocks.value_text(subject), block["setup"], block["expect_rows"])
        if name in ("check_python", "check_js"):
            return await self._sandboxed(step, subject, context)
        return await self._tool(block, arguments)

    async def _sandboxed(self, step: Step, subject: Any, context: dict) -> dict:
        from engine.domains.science.mlresearch.data_builder.sandbox_checks import CheckUnavailable

        if self.ports.checks is None:
            raise RunStopped(f"{step.block['id']}: no code sandbox in this run")
        language = "python" if step.kind.name == "check_python" else "javascript"
        row = {key: value for key, value in context.items() if key != "row"}
        try:
            return await self.ports.checks.check(language, step.block["code"], float(step.block["timeout_s"]),
                                                 subject, row)
        except CheckUnavailable as exc:
            raise RunStopped(f"{step.block['id']}: {exc}") from None

    async def _tool(self, block: dict, arguments: dict) -> str:
        if self.ports.tools is None:
            raise RunStopped(f"{block['id']}: no MCP tools in this run")
        ok, text = await self.ports.tools.call(block["tool"], arguments)
        if not ok:
            raise Dropped(f"{block['id']}: {text[:300]}")
        return text
