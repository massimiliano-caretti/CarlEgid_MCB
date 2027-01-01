"""Entry point: python -m carlegid_cli ..."""

import os
import sys

from carlegid_cli.app import main

try:
    code = main()
    sys.stdout.flush()
except BrokenPipeError:
    # Output closed early (e.g. `carlegid ask ... | head`): no traceback
    os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    code = 1
sys.exit(code)
