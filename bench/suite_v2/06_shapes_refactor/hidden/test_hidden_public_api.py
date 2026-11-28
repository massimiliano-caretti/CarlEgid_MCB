import math

import pytest

from shapes import Circle, Rectangle, Triangle, total_area


def test_constructors_and_errors():
    with pytest.raises(ValueError, match="radius must be positive, got 0"):
        Circle(0)
    with pytest.raises(TypeError, match="width must be a number"):
        Rectangle("2", 3)
    with pytest.raises(ValueError, match="height must be positive, got -1"):
        Rectangle(2, -1)
    with pytest.raises(ValueError, match="do not form a triangle"):
        Triangle(1, 2, 3)
    with pytest.raises(TypeError, match="c must be a number"):
        Triangle(1, 2, None)


def test_values():
    assert Circle(2).perimeter() == pytest.approx(4 * math.pi)
    assert Rectangle(2.5, 4).perimeter() == 13
    assert Triangle(3, 4, 5).perimeter() == 12
    assert isinstance(Rectangle(2, 3).width, float)


def test_describe():
    assert Rectangle(2, 3).describe() == "Rectangle(area=6.00, perimeter=10.00)"
    assert Circle(1).describe() == "Circle(area=3.14, perimeter=6.28)"
    assert Triangle(3, 4, 5).describe() == "Triangle(area=6.00, perimeter=12.00)"


def test_ordering_equality_hash():
    assert Rectangle(2, 3) == Triangle(3, 4, 5)
    assert Rectangle(1, 1) < Circle(1)
    assert len({Rectangle(2, 3), Rectangle(3, 2), Rectangle(1, 6)}) == 1
    assert sorted([Rectangle(3, 3), Circle(1), Triangle(3, 4, 5)])[0].describe().startswith("Circle")
    assert (Rectangle(1, 1) == "square") is False
    assert total_area([Rectangle(1, 2), Rectangle(2, 2)]) == 6
