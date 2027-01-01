"""Plane shapes with area and perimeter."""

from shapes.circle import Circle
from shapes.rectangle import Rectangle
from shapes.triangle import Triangle


def total_area(shapes) -> float:
    return round(sum(s.area() for s in shapes), 6)


__all__ = ["Circle", "Rectangle", "Triangle", "total_area"]
