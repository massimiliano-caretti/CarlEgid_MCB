import math


def _validate(name, value):
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise TypeError(f"{name} must be a number")
    if value <= 0:
        raise ValueError(f"{name} must be positive, got {value}")
    return float(value)


class Triangle:
    def __init__(self, a, b, c):
        self.a = _validate("a", a)
        self.b = _validate("b", b)
        self.c = _validate("c", c)
        if self.a + self.b <= self.c or self.a + self.c <= self.b or self.b + self.c <= self.a:
            raise ValueError("the sides do not form a triangle")

    def area(self):
        s = self.perimeter() / 2
        return math.sqrt(s * (s - self.a) * (s - self.b) * (s - self.c))

    def perimeter(self):
        return self.a + self.b + self.c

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
