"""Alignment guides: find text that lines up with a piece of text being moved.

Pure geometry in display coordinates (PDF points), without PDF or GUI dependencies.
"""

from collections.abc import Iterable
from dataclasses import dataclass

from src.core.geometry import Box

_SAME_ROW = 0.5  # max. baseline difference (points) within one line of text
_SAME_POSITION = 0.1  # targets this close to the best match are equally good
_WORD_GAP = 0.15  # gap between words, relative to the font size
_SCRIPT_HEIGHT = 0.8  # superscripts are at most this high, relative to the text next to them
_SCRIPT_GAP = 0.5  # max. distance of a superscript from its text, relative to the text height


@dataclass(frozen=True)
class Glyph:
    """A visible, horizontally displayed character."""

    box: Box
    baseline: float
    size: float
    text: str = ""


@dataclass(frozen=True)
class TextLine:
    """Continuous run of text on one baseline. Table columns are separate lines."""

    box: Box
    baseline: float
    text: str = ""


@dataclass(frozen=True)
class Guide:
    """Line that connects the moved text with the ``reference`` it lines up with.

    Horizontal guides have a y ``position`` and run from x ``start`` to ``end``;
    vertical guides have an x ``position`` and run from y ``start`` to ``end``.
    """

    horizontal: bool
    position: float
    start: float
    end: float
    reference: TextLine
    reference_visible: bool = True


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
        current = TextLine(row[0].box, row[0].baseline, row[0].text)
        for glyph in row[1:]:
            gap = glyph.box.x0 - current.box.x1
            if gap > glyph.size:
                lines.append(current)
                current = TextLine(glyph.box, glyph.baseline, glyph.text)
            else:
                space = " " if gap > _WORD_GAP * glyph.size else ""
                text = current.text + space + glyph.text
                current = TextLine(current.box.union(glyph.box), current.baseline, text)
        lines.append(current)
    return lines


def without_scripts(lines: list[TextLine], context: Iterable[TextLine] = ()) -> list[TextLine]:
    """Drop superscripts and subscripts, e.g. footnote numbers.

    They belong to a text in ``lines`` or ``context`` and are no useful targets themselves.
    """
    neighbors = [*lines, *context]
    return [line for line in lines if not any(_is_script_of(line, n) for n in neighbors)]


def _is_script_of(line: TextLine, text: TextLine) -> bool:
    a, b = line.box, text.box
    height = b.y1 - b.y0
    return (
        a.y1 - a.y0 <= _SCRIPT_HEIGHT * height
        and abs(line.baseline - text.baseline) > _SAME_ROW
        and a.y0 < b.y1
        and b.y0 < a.y1
        and _gap(a.x0, a.x1, b.x0, b.x1) <= _SCRIPT_GAP * height
    )


def _gap(a0: float, a1: float, b0: float, b1: float) -> float:
    """Distance between two intervals, 0 if they overlap."""
    return max(b0 - a1, a0 - b1, 0.0)


@dataclass(frozen=True)
class _Match:
    """A text line that could line up with the moved text after a small shift."""

    shift: float
    position: float
    distance: float  # between both texts, along the guide
    line: TextLine


@dataclass(frozen=True)
class AlignmentContext:
    """The selected text (``moving``) and all other text on the page (``others``)."""

    moving: list[TextLine]
    others: list[TextLine]

    def guides(
        self, dx: float, dy: float, tolerance: float, visible: Box | None = None
    ) -> list[Guide]:
        """Guides for the selection moved by (dx, dy): baselines, left and right edges.

        Every guide leads to a single text, the closest one at that position. Text outside
        of the ``visible`` area only counts if no visible text lines up in that direction.
        """
        if not self.moving:
            return []
        area = self._moving_area(dx, dy)
        result: list[Guide] = []
        for horizontal, edges in (
            (True, self._baseline_matches(dx, dy)),
            (False, self._edge_matches(dx, dy)),
        ):
            for in_view in (True, False):
                found = [
                    match
                    for matches in edges
                    if (match := _best(matches, tolerance, visible, in_view)) is not None
                ]
                for match in found:
                    extent = area.union(match.line.box)
                    start, end = (extent.x0, extent.x1) if horizontal else (extent.y0, extent.y1)
                    result.append(
                        Guide(horizontal, match.position, start, end, match.line, in_view)
                    )
                if found:
                    break
        return result

    def snap(
        self, dx: float, dy: float, distance: float, visible: Box | None = None
    ) -> tuple[float, float]:
        """Adjust (dx, dy) to line up exactly with other text closer than ``distance``.

        Both directions snap independently, each to its closest target. Text outside of the
        ``visible`` area is only a target if there is no visible one within ``distance``.
        """
        if not self.moving:
            return dx, dy
        shifts = []
        for edges in (self._edge_matches(dx, dy), self._baseline_matches(dx, dy)):
            matches = [match for edge in edges for match in edge]
            best = _best(matches, distance, visible, True) or _best(
                matches, distance, visible, False
            )
            shifts.append(best.shift if best is not None else 0.0)
        return dx + shifts[0], dy + shifts[1]

    def _moving_area(self, dx: float, dy: float) -> Box:
        area = self.moving[0].box
        for line in self.moving[1:]:
            area = area.union(line.box)
        return Box(area.x0 + dx, area.y0 + dy, area.x1 + dx, area.y1 + dy)

    def _edge_matches(self, dx: float, dy: float) -> list[list[_Match]]:
        """All other lines, compared by left edge and by right edge."""
        area = self._moving_area(dx, dy)
        left, right = [], []
        for line in self.others:
            box = line.box
            distance = _gap(area.y0, area.y1, box.y0, box.y1)
            left.append(_Match(box.x0 - area.x0, box.x0, distance, line))
            right.append(_Match(box.x1 - area.x1, box.x1, distance, line))
        return [left, right]

    def _baseline_matches(self, dx: float, dy: float) -> list[list[_Match]]:
        """All other lines, compared by baseline with each moving line."""
        area = self._moving_area(dx, dy)
        return [
            [
                _Match(
                    line.baseline - moving.baseline - dy,
                    line.baseline,
                    _gap(area.x0, area.x1, line.box.x0, line.box.x1),
                    line,
                )
                for line in self.others
            ]
            for moving in self.moving
        ]


def _best(matches: list[_Match], limit: float, visible: Box | None, in_view: bool) -> _Match | None:
    """Match with the smallest shift up to ``limit``. The closest text wins a tie."""
    candidates = [
        match
        for match in matches
        if abs(match.shift) <= limit
        and (visible is None or match.line.box.intersects(visible)) == in_view
    ]
    if not candidates:
        return None
    smallest = min(abs(match.shift) for match in candidates)
    return min(
        (match for match in candidates if abs(match.shift) <= smallest + _SAME_POSITION),
        key=lambda match: match.distance,
    )
