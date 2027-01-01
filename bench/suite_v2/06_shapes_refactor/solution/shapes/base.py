"""Base class of the shapes: description, equality and ordering by area."""

import math


class Shape:
    def area(self):
        raise NotImplementedError

    def perimeter(self):
        raise NotImplementedError

    def describe(self):
        return f"{type(self).__name__}(area={self.area():.2f}, perimeter={self.perimeter():.2f})"

    def __eq__(self, other):
        if not hasattr(other, "area"):
            return NotImplemented
        return math.isclose(self.area(), other.area())

    def __lt__(self, other):
        if not hasattr(other, "area"):
            return NotImplemented
        return self.area() < other.area()

    def __hash__(self):
        return hash(round(self.area(), 9))
