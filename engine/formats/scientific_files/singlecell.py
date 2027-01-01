"""
Moved to engine/domains/science/bioinformatics/formats/singlecell.py (the Bioinformatics agent's package). This name stays an
alias of that module so existing imports keep working (same module object: monkeypatching either name patches both).
"""

from engine.core import moved_module
from engine.domains.science.bioinformatics.formats import singlecell as _module

moved_module.stands_for(__name__, _module)
