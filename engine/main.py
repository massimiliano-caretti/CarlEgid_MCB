"""
Entry point kept for `python -m engine.main` (start scripts, autostart entries): the code is in engine.app.main.
Run as a program it runs engine.app.main as __main__ (same exit code); imported, it IS that module.
"""
import sys

if __name__ == "__main__":
    import runpy

    runpy.run_module("engine.app.main", run_name="__main__", alter_sys=True)
else:
    from engine.app import main as _moved

    sys.modules[__name__] = _moved
