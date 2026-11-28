"""
Moved to engine/domains/science/bioinformatics/formats/structures.py (the Bioinformatics agent's package). This name stays an
alias of that module so existing imports keep working (same module object: monkeypatching either name patches both).
"""

import sys

from engine.domains.science.bioinformatics.formats import structures as _module

sys.modules[__name__] = _module
