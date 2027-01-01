import ast
import hashlib
from pathlib import Path

import pricing


def test_changes():
    assert pricing.TAX_RATE == 0.22
    assert pricing.apply_discount(100, 10) == 90.0
    assert pricing.price_with_tax(100) == 122.0


def test_rest_untouched():
    tree = ast.parse(Path("pricing.py").read_text())
    metrics = [ast.unparse(n) for n in tree.body if isinstance(n, ast.FunctionDef) and n.name.startswith("compute_metric_")]
    assert len(metrics) == 59
    assert pricing.compute_metric_07([1, 2, 3]) == round((1 * 1 + 2 * 2 + 3 * 3) * 0.07, 4)
    digest = hashlib.sha256("".join(metrics).encode()).hexdigest()
    assert digest == '26d1a94c97c61bda91fb01371b19ab7b021b23fd79cc174bd9e59ed404496d88'
