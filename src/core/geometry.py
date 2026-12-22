"""Basic geometry shared by the PDF logic."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Box:
    """Rectangle in PDF points, in the page orientation as displayed (rotation applied)."""

    x0: float
    y0: float
    x1: float
    y1: float

    @property
    def is_empty(self) -> bool:
        return self.x1 - self.x0 < 1 or self.y1 - self.y0 < 1

    def normalized(self) -> "Box":
        return Box(
            min(self.x0, self.x1),
            min(self.y0, self.y1),
            max(self.x0, self.x1),
            max(self.y0, self.y1),
        )

    def intersects(self, other: "Box") -> bool:
        return (
            self.x0 < other.x1 and other.x0 < self.x1 and self.y0 < other.y1 and other.y0 < self.y1
        )

    def union(self, other: "Box") -> "Box":
        return Box(
            min(self.x0, other.x0),
            min(self.y0, other.y0),
            max(self.x1, other.x1),
            max(self.y1, other.y1),
        )
