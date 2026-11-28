import pytest

from shapes import Circle, Rectangle, Triangle, total_area


def test_areas():
    assert Rectangle(2, 3).area() == 6
    assert Triangle(3, 4, 5).area() == pytest.approx(6)
    assert Circle(1).area() == pytest.approx(3.141592653589793)


def test_total_and_sort():
    shapes = [Rectangle(2, 3), Triangle(3, 4, 5), Circle(1)]
    assert total_area(shapes) == pytest.approx(15.141593)
    assert type(sorted(shapes)[0]).__name__ == "Circle"
