"""
I213 M2: fine-tuning of the ML Research agent (D115: one owner per concept, here) as TWO outcome-shaped tools of the
canonical model, because MCP annotations are per tool:

  finetune_read  plan / status / list / compare /    read-only, closed world: nothing starts, nothing is written
                 checkpoints                          (UNS-7: a run's export sources, tools/export_sources.py)
  finetune_run   start / resume / stop / export      writes NEW run folders (additive: stop keeps the checkpoint),
                                                     never downloads (downloads stay with ml_hub's consent); export
                                                     (I213 E2, tools/lora_export.py) plans a run's Ollama import and
                                                     runs it only with run: true

Every success returns structuredContent checked against its operation's output schema (and the tool's, which covers
every operation: an object keyed by "operation"); failures are execution errors with the reason. The work itself is
engine/domains/science/mlresearch/tools/lora.py (plan, supervised start, resume, stop, status) and its safety: owner
only, one GPU job at a time, the VRAM kept for the chat model, the disk margin, the export's sample read (I213 F1).

I213 M3 / M4 (long-running work the MCP way): start / resume return at once with an OPAQUE job handle
(training/job_handles.py: high entropy, valid TTL_S, expired / unknown = an execution error) and the job record;
status (by the run's name or the job handle) gives step, loss, tokens/s, memory, temperature, ETA, energy so far
(training/job_status.py) and the run's results as resource links (training/run_results.py, ToolResult.resources).
mcp_note is what an MCP client reads beside the description; mcp_job tells `carlegid mcp-serve` which operations
answer a 2026-07-28 task (carlegid_cli/mcp_tasks.py) and which calls serve tasks/get and tasks/cancel.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from engine.core.i18n import msg
from engine.domains.framework.domain_tool import DomainTool
from engine.domains.framework.operation_specs import obj
from engine.domains.science.mlresearch.tools.common import ERRORS, _args, _nested, _result
from engine.domains.science.mlresearch.tools.specs import LORA, integer, text
from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import OperationSpec, operations_input_schema

HANDLE = {"handle": text("The run's name (finetune_read list) or the job handle start / resume returned")}
ANY = {}                                                  # a value whose shape the run files decide


def _out(operation: str, properties: dict, required: tuple[str, ...]) -> dict:
    return {"type": "object", "properties": {"operation": {"const": operation}, **properties},
            "required": ["operation", *required], "additionalProperties": True}


LINK = {"type": "object", "properties": {"kind": {"type": "string"}, "uri": {"type": "string"},
                                         "name": {"type": "string"}, "mimeType": {"type": "string"},
                                         "size": {"type": "integer"}}, "required": ["kind", "uri", "mimeType", "size"]}
STATUS_FIELDS = {"handle": {"type": "string"}, "status": {"type": "string"}, "reason": {"type": "string"},
                 "stop_requested": {"type": "boolean"}, "step": ANY, "total_steps": ANY, "loss": ANY, "tokens": ANY,
                 "tokens_per_s": ANY, "train_wall_s": ANY, "eta_s": ANY, "energy_wh": ANY, "memory_mb": ANY,
                 "temperature_c": ANY, "progress": {"type": "string"},
                 "checkpoints": {"type": "array", "items": {"type": "string"}}, "latest_checkpoint": ANY,
                 "lease": ANY, "measures": ANY, "results": {"type": "array", "items": LINK}, "job_issued_at": ANY,
                 "job_expires_at": ANY, "export": ANY}
JOB_FIELDS = {"job": {"type": "string", "pattern": "^ftj_"}, "expires_at": {"type": "string"},
              "ttl_s": {"type": "integer"}}
# What an MCP client reads next to the description (engine/integrations/mcp_server.py describe; the model's schema is
# unchanged: the AR-23 ratchet counts tool.schema())
JOB_NOTE = ("Long-running: start / resume return at once with an opaque job handle (ftj_..., valid 30 days from its "
            "start / resume; expired or unknown = a tool error) and the job record; finetune_read status gives step, "
            "loss, tokens/s, memory, temperature, ETA, energy and the results as resource links; stop checkpoints and "
            "frees the GPU.")
CHECKPOINT_ROW = {"type": "object", "properties": {"name": {"type": "string"}, "step": ANY, "train_loss": ANY,
                                                   "eval_loss": ANY, "size_mb": ANY, "time": ANY},
                  "required": ["name", "step"]}
QUANTIZE_TYPES = ["Q4_K_M", "Q5_K_M", "Q6_K", "Q8_0", "Q3_K_M", "Q4_K_S", "Q5_K_S", "IQ3_XXS", "IQ3_M", "IQ4_XS",
                  "IQ4_NL"]                                # scripts/training/lora_imatrix.py OFFERED
RUN_ROW = {"type": "object", "properties": {"handle": {"type": "string"}, "status": {"type": "string"},
                                            "reason": {"type": "string"}, "last_checkpoint": ANY,
                                            "resumable": {"type": "boolean"}}, "required": ["handle", "status"]}

READ_SPECS = {
    "plan": OperationSpec(
        "The LoRA / QLoRA plan for this hardware and data (method, batch, memory, disk, why it cannot run)",
        obj(LORA, ("base_model", "data")), path_arguments=("base_model", "data", "config"),
        output_schema=_out("plan", {"plan": {"type": "object"}, "hardware": {"type": "object"},
                                    "limits": {"type": "object"}, "sample_unread": {"type": "string"},
                                    "report": {"type": "object"}},
                           ("plan", "hardware", "limits", "report"))),
    "status": OperationSpec("A run's state, step, loss, tokens/s, memory, temperature, ETA, energy, checkpoints, "
                            "results", obj(HANDLE, ("handle",)),
                            output_schema=_out("status", STATUS_FIELDS, ("handle", "status", "progress", "results"))),
    "list": OperationSpec("Every fine-tuning run, newest first, and whether it can resume", obj({}),
                          output_schema=_out("list", {"runs": {"type": "array", "items": RUN_ROW}}, ("runs",))),
    "compare": OperationSpec("Side by side status and measures of two or more runs", obj({
        "handles": {"type": "array", "items": {"type": "string"}, "minItems": 2, "description": "Run handles"}},
        ("handles",)), output_schema=_out("compare", {"runs": {"type": "array", "items": {"type": "object"}}},
                                          ("runs",))),
    "checkpoints": OperationSpec(
        "A run's export sources (checkpoints, final adapter: step, losses, size, time), the best, the GGUF types",
        obj(HANDLE, ("handle",)),
        output_schema=_out("checkpoints", {"handle": {"type": "string"},
                                           "checkpoints": {"type": "array", "items": CHECKPOINT_ROW}, "best": ANY,
                                           "best_reason": {"type": "string"}, "export": {"type": "object"}},
                           ("handle", "checkpoints", "export"))),
}
RUN_SPECS = {
    "start": OperationSpec("Runs the plan as a supervised background run in a NEW folder (asks the user)", obj({
        **LORA, "name": text("Run name (absent: lora_<model folder>)"), "seed": integer("Seed", default=42)},
        ("base_model", "data")), path_arguments=("base_model", "data", "config"),
        output_schema=_out("start", {"handle": {"type": "string"}, **JOB_FIELDS, "run_dir": {"type": "string"},
                                     "estimated_mb": ANY, "estimated_disk_mb": ANY, "record": {"type": "object"}},
                           ("handle", "job", "expires_at", "run_dir", "record"))),
    "resume": OperationSpec("Continues a stopped or interrupted run from its last checkpoint (asks the user)",
                            obj(HANDLE, ("handle",)),
                            output_schema=_out("resume", {"handle": {"type": "string"}, **JOB_FIELDS,
                                                          "from_checkpoint": ANY}, ("handle", "job", "expires_at"))),
    "stop": OperationSpec("Stops a run: a checkpoint first, the GPU freed; resume continues it", obj(HANDLE, ("handle",)),
                          output_schema=_out("stop", {"handle": {"type": "string"}, "requested": {"type": "boolean"}},
                                             ("handle", "requested"))),
    "export": OperationSpec(
        "A finished run into Ollama: the Modelfile and the commands (adapter on its Ollama base, or merged into the "
        "base and converted to GGUF); run: true runs them, ending with ollama create (asks)", obj({
            **HANDLE, "route": text("adapter (default), merged (GGUF) or nvfp4 (merged, an NVFP4 folder for vLLM, no "
                                    "Ollama model)", enum=["adapter", "merged", "nvfp4"]),
            "ollama_base": text("adapter route: the Ollama model built from the same base weights"),
            "name": text("Name of the new Ollama model"),
            "quantize": text("merged route: GGUF quantisation", enum=QUANTIZE_TYPES),
            "checkpoint": text("final (default), latest, best (lowest eval loss) or a checkpoint's name"),
            "imatrix": {"type": "boolean", "description": "merged route: importance-matrix quantisation"},
            "calibration": text("imatrix: a local text file (absent: the run's train.jsonl)"),
            "base_model": text("Local base model folder (absent: the run's)"),
            "run": {"type": "boolean", "description": "Run the commands (otherwise only planned)"}}, ("handle",)),
        path_arguments=("base_model", "calibration"),
        output_schema=_out("export", {"route": {"type": "string"}, "name": {"type": "string"},
                                      "modelfile": {"type": "string"}, "commands": {"type": "array",
                                                                                    "items": {"type": "string"}},
                                      "disk_mb": {"type": "integer"}, "ran": {"type": "boolean"}},
                           ("route", "name", "modelfile", "commands", "ran"))),
}


def _covering(specs: dict) -> dict:
    """The tool's outputSchema: an object keyed by the operation (MCP: type object at the root, never a oneOf)."""
    return {"type": "object", "properties": {"operation": {"enum": list(specs)}}, "required": ["operation"],
            "additionalProperties": True}


def _with_operation(result: ToolResult, operation: str, data: dict) -> ToolResult:
    if result.ok and result.structured is None:
        result.structured = {"operation": operation, **data}
    return result


class FinetuneReadTool(DomainTool):
    name = "finetune_read"
    group = "science"
    requires_feature = "finetuning"              # engine/core/features.py: offered only while that feature runs
    read_only = True
    path_scope = "read"
    description = ("LoRA / QLoRA fine-tuning, read only: plan (for a local model folder and train.jsonl), status, "
                   "list, compare, checkpoints. Arguments: find_tools.")      # the args property names the query
    operation_key = "operation"
    operations = READ_SPECS
    input_schema = operations_input_schema(operations, tool_name="finetune_read")
    output_schema = _covering(READ_SPECS)
    annotations = ToolAnnotations(read_only_hint=True, open_world_hint=False)
    mcp_note = JOB_NOTE

    def target_paths(self, arguments: dict, context: ToolContext) -> list[Path]:
        return _nested(self, arguments, context, ("base_model", "data", "config"))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.science.mlresearch import MlHelperError
        from engine.domains.science.mlresearch.tools import lora

        operation, args = str(arguments.get("operation") or ""), dict(_args(arguments))
        try:
            if operation == "plan":
                return await lora.plan(args, context)
            if operation == "status":
                return await self._status(str(args.get("handle") or ""), context)
            if operation == "list":
                runs = await asyncio.to_thread(lora.runs_list, context)
                return _with_operation(_result("finetune_read list", runs), "list", {"runs": runs})
            if operation == "compare":
                handles = [str(h) for h in args.get("handles") or []]
                rows = [await self._row(handle, context) for handle in handles]
                missing = [handle for handle, row in zip(handles, rows) if row is None]
                if missing:
                    return ToolResult.failure(f"no fine-tuning run named {', '.join(missing)} (finetune_read list)")
                return _with_operation(_result("finetune_read compare", rows), "compare", {"runs": rows})
            if operation == "checkpoints":
                from engine.domains.science.mlresearch.tools.export_sources import checkpoints

                return await checkpoints(str(args.get("handle") or ""), context)
        except (MlHelperError, *ERRORS) as exc:
            return ToolResult.failure(f"not done: {exc}")
        return ToolResult.failure("operation: plan, status, list, compare or checkpoints")

    async def _row(self, handle: str, context: ToolContext) -> dict | None:
        row, _ = await self._found(handle, context)
        return row

    async def _found(self, handle: str, context: ToolContext) -> tuple[dict | None, str]:
        """(the run's status row, "") or (None, why the handle names nothing: unknown or expired)."""
        from engine.domains.science.mlresearch.tools import lora
        from engine.domains.science.mlresearch.training import job_handles

        run_dir, refusal = lora.run_dir_of(handle, context)
        if run_dir is None:
            return None, refusal
        row = {"handle": run_dir.name, **await asyncio.to_thread(lora.run_status, run_dir)}
        row.update(job_handles.times(run_dir, handle) or {})
        return row, ""

    async def _status(self, handle: str, context: ToolContext) -> ToolResult:
        from engine.domains.science.mlresearch.training.run_results import results

        row, refusal = await self._found(handle, context)
        if row is None:
            return ToolResult.failure(refusal)
        result = _with_operation(_result(f"finetune_read status {handle}", row), "status", row)
        result.resources = await asyncio.to_thread(results, self._run_dir(row, context), True)   # I213 M4
        return result

    @staticmethod
    def _run_dir(row: dict, context: ToolContext) -> Path:
        from engine.domains.science.mlresearch.tools import lora
        from engine.domains.science.mlresearch.training import run_record

        return run_record.runs_root(lora._sandbox(context).settings) / row["handle"]


class FinetuneRunTool(DomainTool):
    name = "finetune_run"
    group = "science"
    requires_feature = "finetuning"              # engine/core/features.py: offered only while that feature runs
    read_only = False
    path_scope = "read"
    description = ("LoRA / QLoRA fine-tuning: start (finetune_read plan, background), resume, stop (checkpoint, GPU "
                   "freed), export (into Ollama). Asks before start, resume, export run. Arguments: find_tools "
                   "'finetune_run <operation>'.")
    operation_key = "operation"
    operations = RUN_SPECS
    input_schema = operations_input_schema(operations, tool_name="finetune_run")
    output_schema = _covering(RUN_SPECS)
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False,
                                  open_world_hint=False)
    mcp_note = JOB_NOTE
    # The 2026-07-28 tasks extension (carlegid_cli/mcp_tasks.py): these operations' "job" is a task id
    mcp_job = {"operations": ("start", "resume"), "prefix": "ftj_", "status": ("finetune_read", "status"),
               "cancel": ("finetune_run", "stop")}

    def target_paths(self, arguments: dict, context: ToolContext) -> list[Path]:
        return _nested(self, arguments, context, ("base_model", "data", "config", "calibration"))

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        operation = str(arguments.get("operation"))
        return operation in ("start", "resume") or (operation == "export" and bool(_args(arguments).get("run")))

    def permission_summary(self, arguments: dict) -> str:
        args = _args(arguments)
        return msg("Fine-tuning: {operation} {what}", operation=str(arguments.get("operation") or ""),
                   what=str(args.get("handle") or args.get("base_model") or ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.science.mlresearch import MlHelperError
        from engine.domains.science.mlresearch.tools import lora
        from engine.domains.science.mlresearch.tools.train import MlTrainTool

        operation, args = str(arguments.get("operation") or ""), dict(_args(arguments))
        try:
            if operation == "start":
                return await lora.start(MlTrainTool(), args, context)     # its VRAM check, shared with ml_train
            if operation == "resume":
                refusal = lora._owner_refusal(context)
                return ToolResult.failure(f"not resumed: {refusal}") if refusal else \
                    await lora.resume(str(args.get("handle") or ""), context)
            if operation == "stop":
                return await lora.stop(str(args.get("handle") or ""), context)
            if operation == "export":
                from engine.domains.science.mlresearch.tools.lora_export import export

                return await export(args, context)
        except (MlHelperError, *ERRORS) as exc:
            return ToolResult.failure(f"not done: {exc}")
        return ToolResult.failure("operation: start, resume, stop or export")
