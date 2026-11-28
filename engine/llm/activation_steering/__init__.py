"""
Optional directional steering backend (activation editing) for Hugging Face models.

Off by default. Torch and transformers live ONLY in the worker process (worker.py,
steer_core.py, cli.py); the engine side (backend.py, directions.py, chat_format.py,
model_files.py) never imports them.
"""
