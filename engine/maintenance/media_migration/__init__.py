"""
The media migration: every image, sound, video, document and model that CarlEgid or a person
made or was given, and that still lies in a shared folder, goes to the media folder of the person who made or used it,
or of CarlEgid (engine/storage/media_home.py).

    python -m engine.maintenance.media_migration --dry-run   the plan only (the default): nothing moved
    python -m engine.maintenance.media_migration --write     the moves, only with the owner's OK on the dry-run list

    sources.py      what is looked at: ComfyUI's input/ and output/, the shared folders of before under data/
                    (workspace/, files/, artifacts/, voices/, avatar_photo/, the routes' and the voices' caches), the
                    features' own folders (camera clips, FIT copies, meeting recordings, photo memories, wallpapers,
                    bench copies), CarlEgid's proposals and the media of its test runs, and any other file under
                    data/ that may hold media (listed, not moved: its feature still reads it there)
    evidence.py     what says whose a file is: copies of every chat database (never the live files), the file and
                    message records, the earlier layout's names and identity pictures, the PNG prompt metadata,
                    ComfyUI's history
    attribution.py  the owner of each file and the evidence used; CarlEgid's own test runs; else unattributed
    plan.py         the destination of each file (never over another file), with size and sha256
    report.py       the manifest (JSON) and the list grouped by destination (Markdown)
    moves.py        --write: a rename on the same device, else copy + verify + the source to CarlEgid's Trash; every
                    move recorded for the records that keep the old path (engine/storage/media_moves.py)
"""
