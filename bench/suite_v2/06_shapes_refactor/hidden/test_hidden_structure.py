import inspect

import pytest

import shapes.circle
import shapes.rectangle
import shapes.triangle
from shapes import Circle, Rectangle, Triangle
from shapes.base import Shape
from shapes.validation import require_positive


def test_base_class():
    for cls in (Circle, Rectangle, Triangle):
        assert issubclass(cls, Shape)
    for name in ("describe", "__eq__", "__lt__", "__hash__"):
        assert name in Shape.__dict__, f"Shape should define {name}"
        for cls in (Circle, Rectangle, Triangle):
            assert name not in cls.__dict__, f"{cls.__name__} still defines {name}"


def test_validation_module():
    assert require_positive("x", 2) == 2.0
    with pytest.raises(ValueError, match="x must be positive, got -1"):
        require_positive("x", -1)
    with pytest.raises(TypeError, match="x must be a number"):
        require_positive("x", True)


def test_no_duplicated_helpers():
    for module in (shapes.circle, shapes.rectangle, shapes.triangle):
        source = inspect.getsource(module)
        assert "def _validate" not in source
        assert "must be positive" not in source
