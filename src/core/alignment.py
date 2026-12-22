"""Alignment guides: find text that lines up with a piece of text being moved.

Pure geometry in display coordinates (PDF points), without PDF or GUI dependencies.
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass

from src.core.geometry import Box

_SAME_ROW = 0.5  # max. baseline difference (points) within one line of text
_SAME_POSITION = 0.1  # targets this close to the best match share its guide


@dataclass(frozen=True)
class Glyph:
    """A visible, horizontally displayed character."""

    box: Box
    baseline: float
    size: float


@dataclass(frozen=True)
class TextLine:
    """Continuous run of text on one baseline. Table columns are separate lines."""

    box: Box
    baseline: float


@dataclass(frozen=True)
class Guide:
    """Line that connects aligned texts.

    Horizontal guides have a y ``position`` and run from x ``start`` to ``end``;
    vertical guides have an x ``position`` and run from y ``start`` to ``end``.
    """

    horizontal: bool
    position: float
    start: float
    end: float


def group_lines(glyphs: Iterable[Glyph]) -> list[TextLine]:
    """Join glyphs into lines, split at gaps wider than the font size."""
    rows: list[list[Glyph]] = []
    for glyph in sorted(glyphs, key=lambda g: g.baseline):
        if rows and glyph.baseline - rows[-1][0].baseline <= _SAME_ROW:
            rows[-1].append(glyph)
        else:
            rows.append([glyph])

    lines: list[TextLine] = []
    for row in rows:
        row.sort(key=lambda g: g.box.x0)
        current = TextLine(row[0].box, row[0].baseline)
        for glyph in row[1:]:
            if glyph.box.x0 - current.box.x1 > glyph.size:
                lines.append(current)
                current = TextLine(glyph.box, glyph.baseline)
            else:
                current = TextLine(current.box.union(glyph.box), current.baseline)
        lines.append(current)
    return lines


@dataclass(frozen=True)
class AlignmentContext:
    """The selected text (``moving``) and all other text on the page (``others``)."""

    moving: list[TextLine]
    others: list[TextLine]

    def guides(self, dx: float, dy: float, tolerance: float) -> list[Guide]:
        """Guides for the selection moved by (dx, dy): baselines, left and right edges."""
        if not self.moving:
            return []
        area = self._moving_area()
        area = Box(area.x0 + dx, area.y0 + dy, area.x1 + dx, area.y1 + dy)

        candidates = [
            self._guide(True, line.baseline + dy, lambda other: other.baseline, area, tolerance)
            for line in self.moving
        ]
        candidates.append(self._guide(False, area.x0, lambda o: o.box.x0, area, tolerance))
        candidates.append(self._guide(False, area.x1, lambda o: o.box.x1, area, tolerance))
        return [guide for guide in candidates if guide is not None]

    def snap(self, dx: float, dy: float, distance: float) -> tuple[float, float]:
        """Adjust (dx, dy) to line up exactly with other text closer than ``distance``.

        Both directions snap independently, each to its closest target.
        """
        if not self.moving or not self.others:
            return dx, dy
        area = self._moving_area()
        shift_x = min(
            (
                shift
                for other in self.others
                for shift in (other.box.x0 - area.x0 - dx, other.box.x1 - area.x1 - dx)
            ),
            key=abs,
        )
        shift_y = min(
            (o.baseline - line.baseline - dy for o in self.others for line in self.moving),
            key=abs,
        )
        return (
            dx + shift_x if abs(shift_x) <= distance else dx,
            dy + shift_y if abs(shift_y) <= distance else dy,
        )

    def _moving_area(self) -> Box:
        area = self.moving[0].box
        for line in self.moving[1:]:
            area = area.union(line.box)
        return area

    def _guide(
        self,
        horizontal: bool,
        value: float,
        position_of: Callable[[TextLine], float],
        area: Box,
        tolerance: float,
    ) -> Guide | None:
        """Guide through the closest matching position, or None if nothing is close enough."""
        if not self.others:
            return None
        position = min((position_of(o) for o in self.others), key=lambda p: abs(p - value))
        if abs(position - value) > tolerance:
            return None
        extent = area
        for other in self.others:
            if abs(position_of(other) - position) <= _SAME_POSITION:
                extent = extent.union(other.box)
        if horizontal:
            return Guide(True, position, extent.x0, extent.x1)
        return Guide(False, position, extent.y0, extent.y1)
