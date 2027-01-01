"""
Parallel headless coding sessions, `carlegid batch` (PC-3.2): the engine's side.

The CLI (integrations/cli/carlegid_cli/batch.py) runs the items: for each one a new chat on the project, its own git
worktree on a branch carlegid/batch-<batch>-<n>-<slug> (engine/coding/workspace/chat_worktree.py, from the last
commit), a headless turn with the permission rules of `carlegid run` (nothing more is approved), then one local commit
and, only with --open-prs, a draft pull request (engine/integrations/forge/batch_items.py). With
sandbox.session_container on, each item's chat gets its own container like any coding chat (PC-3.1); off, its
commands run in bubblewrap. The engine does not drive the items; it answers two questions:

  capacity.py   how many items may run at once: the measured free RAM against what one session may take, the batch
                model's server slots, the engine's free turn slots (the VRAM is reported)
  registry.py   the batches running now and their items' states, reported by the CLI and kept in memory for
                `carlegid monitor`; a batch whose CLI stops reporting shows "no news", never running forever

Routes: engine/api/routes/chat/coding_batches.py (owner only).
"""
