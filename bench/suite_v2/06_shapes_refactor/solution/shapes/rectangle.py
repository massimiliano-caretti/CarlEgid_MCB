from shapes.base import Shape
from shapes.validation import require_positive


class Rectangle(Shape):
    def __init__(self, width, height):
        self.width = require_positive("width", width)
        self.height = require_positive("height", height)

    def area(self):
        return self.width * self.height

    def perimeter(self):
        return 2 * (self.width + self.height)
