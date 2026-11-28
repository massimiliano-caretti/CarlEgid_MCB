"""
A temporary chat's ComfyUI run: since 2026-11-25 every run, temporary or not, leaves nothing in ComfyUI
(engine/integrations/comfyui/run_folders.py); a temporary chat's run writes its folders in the chat's own manifest and
says what could not be removed in the tool's result. Kept for the names its callers and tests import.
"""

from engine.integrations.comfyui.run_folders import REMOTE, ComfyRun, _remove_tree

TemporaryRun = ComfyRun

__all__ = ["REMOTE", "TemporaryRun", "_remove_tree"]
