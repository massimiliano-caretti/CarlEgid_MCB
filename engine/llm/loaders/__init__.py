"""
Model folders that are not GGUF yet (UNS-27): Hugging Face safetensors folders and MLX folders in paths.models_dir.

    hf_folder.py   what a folder holds (config.json, the safetensors headers: exact parameters, dtype, bytes)
    folders.py     the scan of the models folder (cached per folder change) and its "convertible" model-list entries
    tools.py       the converter, its Python, llama-quantize and ollama found on this computer (never installed)
    plan.py        the plan of a one-time conversion: commands, output beside the source, size, disk, time
    jobs.py        running the plan the owner consented to: low priority, offline, partial files, stop, progress
    mlx.py         MLX on Apple silicon only (model_folders.mlx): detection, mlx_lm.server, the backend

Nothing here is imported at start-up unless model_folders.scan or model_folders.mlx is on; the routes
(engine/api/routes/system/model_folders.py) import it when the owner opens Settings > Models.
"""
