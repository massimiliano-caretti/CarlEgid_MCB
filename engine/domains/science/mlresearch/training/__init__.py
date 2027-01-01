"""
Safety around every fine-tuning run of the ML Research agent (finetune_run start, scripts/training/train_lora.py).

Three processes share one run folder (data/training/lora/<handle>/, run_files.py names every file in it):

  the engine        lease_keeper.py holds a PREEMPTIBLE lease of the GPU coordinator for the run (chat requests keep
                    running beside it; a turn whose model needs the VRAM asks the run to give it back), waits for the
                    owner to be away, and writes lease.json
  the supervisor    supervisor.py, the `train_lora.py --train` process (the engine's Python): checks the disk before
                    the start, reads the heat (thermal_guard.py: against the chips' declared limits), integrates
                    the energy, composes control.json for the worker and (re)starts the worker from the last
                    checkpoint after a pause; run_record.py keeps run.json and the reproducibility record
  the worker        the trainer in the TRAINING Python (scripts/training/lora_worker.py): step_guard.py decides at
                    every step (pause / stop / duty cycle / caps / disk at each checkpoint), run_meter.py measures it

Every module the worker imports (run_files, step_guard, run_meter) uses the standard library only: the training Python
needs nothing of the engine's environment.
"""
