"""Find out whether a piece of text belongs to a right-aligned column.

Pure geometry in unrotated page coordinates, without PDF or GUI dependencies.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass

_SAME_EDGE = 0.6  # points
_NUMBER = re.compile(r"[-+−–]?[\d.,'’\s]*\d[\d.,'’\s]*[-–]{0,2}\s*(?:€|\$|£|%|EUR|USD|CHF)?")
_AMOUNT = re.compile(r"[-+−–]?\d{1,3}(?:[.\s'’]?\d{3})*,\d{2}\s*(?:€|EUR|CHF)?")


@dataclass(frozen=True)
class Cell:
    """Continuous run of text on one baseline, e.g. a table cell or a line of a paragraph."""

    x0: float
    x1: float
    text: str


def is_right_aligned(cell: Cell, others: Iterable[Cell]) -> bool:
    """True if the right edge of ``cell`` is the one that lines up with other text.

    Lines of a justified paragraph share both edges and an indented first line shares only
    the right one. So text other than numbers must also have ragged left edges.
    """
    others = list(others)
    right = [other for other in others if abs(other.x1 - cell.x1) <= _SAME_EDGE]
    left = [other for other in others if abs(other.x0 - cell.x0) <= _SAME_EDGE]
    if not right:
        return False
    text = cell.text.strip()
    if _AMOUNT.fullmatch(text):
        return len(right) >= len(left)  # equally long amounts share both edges
    if len(right) <= len(left):
        return False
    if _NUMBER.fullmatch(text):
        return True
    return len({round(other.x0) for other in right}) > 1
