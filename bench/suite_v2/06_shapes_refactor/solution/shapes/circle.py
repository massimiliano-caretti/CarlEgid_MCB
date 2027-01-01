import math

from shapes.base import Shape
from shapes.validation import require_positive


class Circle(Shape):
    def __init__(self, radius):
        self.radius = require_positive("radius", radius)

    def area(self):
        return math.pi * self.radius ** 2

    def perimeter(self):
        return 2 * math.pi * self.radius
