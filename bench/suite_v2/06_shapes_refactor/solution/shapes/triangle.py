import math

from shapes.base import Shape
from shapes.validation import require_positive


class Triangle(Shape):
    def __init__(self, a, b, c):
        self.a = require_positive("a", a)
        self.b = require_positive("b", b)
        self.c = require_positive("c", c)
        if self.a + self.b <= self.c or self.a + self.c <= self.b or self.b + self.c <= self.a:
            raise ValueError("the sides do not form a triangle")

    def area(self):
        s = self.perimeter() / 2
        return math.sqrt(s * (s - self.a) * (s - self.b) * (s - self.c))

    def perimeter(self):
        return self.a + self.b + self.c
