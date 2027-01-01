import math


def _validate(name, value):
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise TypeError(f"{name} must be a number")
    if value <= 0:
        raise ValueError(f"{name} must be positive, got {value}")
    return float(value)


class Circle:
    def __init__(self, radius):
        self.radius = _validate("radius", radius)

    def area(self):
        return math.pi * self.radius ** 2

    def perimeter(self):
        return 2 * math.pi * self.radius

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
