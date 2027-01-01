"""`python -m carlegid_sdk ...`: the carlegid-sdk command (cli.py) without installing the package."""

import sys

from carlegid_sdk.cli import main

sys.exit(main())
