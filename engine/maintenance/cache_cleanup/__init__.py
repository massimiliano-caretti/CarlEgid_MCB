"""
The cache cleanup (UNS-25, the owner's More > Cache cleanup page): what CarlEgid's own caches and regenerable data
take on the disk, and freeing the ones the owner picks, ONLY through the Trash (engine/storage/trash.py).

  catalog.py   the closed list of what may be freed, from the backup manifest's "exclude" stores
               (engine/maintenance/backup_manifest.py, the source of truth) plus a few known caches outside the data
               folder; every other exclude store is named in NEVER_OFFERED with its reason (a test keeps the two in step)
  measure.py   the sizes: one item at a time, os.scandir without following links, hard links counted once; nothing runs
               at the engine's start, only when the page asks
  cleanup.py   plan (the exact list of moves, a one-time consent token) -> free (those moves into the Trash, each target
               checked again: inside its allowed place, never a link, never in a models folder); refused while a chat
               turn runs or a person is busy with her own free time
"""
