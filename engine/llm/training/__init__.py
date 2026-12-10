"""
The training core shared by the Training page (PC-5.2): how a fine-tuning run's worker is started on one process,
on every GPU of this computer, or on several computers. It holds no model code and imports neither torch nor any
domain package, so the Training page, the supervisor (engine/domains/science/mlresearch/training/supervisor.py) and
the worker's helpers (scripts/training/lora_ddp.py) read the same rules.

  launcher.py   the worker's command (the script itself, torchrun on one computer, torchrun as one node of several),
                its GPU and rendezvous variables, the group's exit code (rank 0's, read back from worker_exit.json)
  devices.py    the Devices choice of the Training page (This GPU / All GPUs on this computer, DDP or FSDP / Several
                computers): what this computer has (nvidia-smi, never torch), what each choice needs, the run's layout

Nothing here is imported at the engine's start: the Training page's routes and the supervisor import it when used.
It moved here from the domain folder (training/ddp_launch.py, FEAT-17), whose agents are switched off.
"""
