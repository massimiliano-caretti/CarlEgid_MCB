"""
Entry point kept for `python -m engine.launch` (start scripts, autostart entries): the code is in engine.app.launch.
Run as a program it runs engine.app.launch as __main__ (same exit code); imported, it IS that module.
"""
import sys

if __name__ == "__main__":
    import runpy

    runpy.run_module("engine.app.launch", run_name="__main__", alter_sys=True)
else:
    from engine.app import launch as _moved

    sys.modules[__name__] = _moved
