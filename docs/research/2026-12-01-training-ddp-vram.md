# FEAT-17: the VRAM checks and the GPU lease count every GPU of a run (2026-12-01)

## What was left

FEAT-17 (DDP through torchrun, commit 5afc72c0f) planned a run over several GPUs, but every check around it still
read the VRAM as one number:

- the engine's start check (`ml_train` / `finetune_run start`, `MlTrainTool._vram_refusal`) compared the plan with
  the free VRAM of all GPUs **summed** (`query_gpu_memory`);
- the supervisor's check before a start or a resume did the same;
- the preemptible lease did not know which GPUs the run used, so a chat turn always paused the run, even when
  another GPU was free.

## A bug found on the way

`train_lora.py` writes the plan with `asdict(plan)`, and `lora_ddp.choose` set `world_size` as an attribute that was
not a field of `Plan`. `asdict` drops such attributes, so `plan.json` never had `world_size`: the supervisor always
started **one** process, with the gradient accumulation already divided by N (a smaller effective batch than asked).
The CPU torchrun check of 5afc72c0f wrote its job file by hand, so it did not see it. `Plan` now has
`world_size: int = 1` and `devices: list[int] = []` as fields (a test checks they reach `asdict`). Old `plan.json`
files still read: no `devices` means the first `world_size` GPUs.

## What changed

| Piece | Before | After |
|---|---|---|
| `gpu_memory` | summed VRAM only | also `query_gpu_devices` (one row per GPU, nvidia-smi index) and `devices_shortfall` |
| plan (`lora_ddp.choose`) | `world_size` lost on write | `world_size` and `devices` (the roomiest GPUs that fit; for one GPU on a multi-GPU computer, the GPU the budget was read on) |
| worker launch | always the first N GPUs (`cuda:0`..) | `CUDA_DEVICE_ORDER=PCI_BUS_ID` and `CUDA_VISIBLE_DEVICES` = the plan's GPUs when they are not the first ones |
| hardware probe | the driver's default order | PCI bus order (nvidia-smi's), so plan positions and nvidia-smi indices agree |
| engine start check | plan + chat room <= summed free x share | plan on **each** GPU of the run; the chat model's room in what the run leaves on all GPUs |
| supervisor start / resume | plan <= summed free | plan on each GPU of the run |
| lease | no GPUs | `BackgroundLease.devices` read from `plan.json`; `GpuCoordinator.leased_devices()` |
| chat turn (`yield_background`) | always pauses the run when its model is not whole in VRAM | a model not loaded that fits whole on a GPU **no** run uses lets the run go on |

With one GPU (this computer) `plan.devices` stays empty, so every check takes the path it took before: the same
numbers, the same messages, no extra nvidia-smi call on a chat turn.

## Checked

- Unit tests with mocked device lists, `tests/unit/domains/science/mlresearch/training/test_ddp_vram.py` (17 tests):
  1 GPU (the old check, to the MB), 2 GPUs free, 2 GPUs with one full (the summed check would have let the run
  start: 6000 MB needed, 7500 MB free in all, 500 MB on GPU 1), a missing GPU, an existing `CUDA_VISIBLE_DEVICES`,
  a UUID `CUDA_VISIBLE_DEVICES` (falls back to the summed check), the lease naming its GPUs, the chat turn with a
  free second GPU, a full second GPU, a split model.
- On this computer, read only (nvidia-smi, no CUDA context, no GPU load): `query_gpu_devices` gives one row
  (RTX 3070 Laptop, index 0) in a median of 56 ms over 5 calls (`query_gpu_memory`: 75 ms); `lora_ddp.choose` with
  the real hardware leaves `devices` and `world_size` unset: nothing changes for the owner.
- The existing tests of DDP, the lease, the supervisor, the chat priority, the LoRA tools and the hardware facts:
  57 passed before, 57 passed after.

## Still blocked

- A real run over two GPUs: this computer has one GPU (nvidia-smi lists one RTX 3070 Laptop).
- FSDP / DeepSpeed (models that do not fit on one GPU): packages not installed; installing needs the owner's OK.
- Several computers: I214, the owner's Windows PC with an NVIDIA GPU on the home network.
