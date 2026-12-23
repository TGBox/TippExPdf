"""Thin wrapper around PyMuPDF that hides the library from the rest of the app."""

import math
import threading
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path

import pymupdf

from src.core.alignment import AlignmentContext, Glyph, group_lines, without_scripts
from src.core.columns import Cell, is_right_aligned
from src.core.font_reuse import append_text, load_encoder
from src.core.fonts import (
    BUILTIN_FONTS,
    FontChoice,
    SystemFontIndex,
    base14_font,
    covers_text,
    normalize_font_name,
    system_fonts,
)
from src.core.geometry import Box
from src.core.links import restore_links, saved_links
from src.core.redaction import (
    add_marks,
    blacken_marks,
    has_marks,
    page_marks,
    redacted_copy,
    set_has_symbols,
)
from src.core.symbols import Gap, fill_gap
from src.core.text_layer import chars_in, cover_differences, cover_glyphs, has_ink
from src.core.text_runs import CELL_GAP, TextRun, bounding_rect, find_in_run, text_runs
from src.core.text_stamp import capture_text, draw_stamp, drop_empty_forms

MAX_UNDO_STEPS = 30
MAX_UNDO_BYTES = 512 * 1024 * 1024  # snapshots are full copies of the file
MIN_UNDO_STEPS = 3  # always possible, even for huge files

_PAINTED = 16 | 32  # character flags of filled and stroked text
_OUTLINE_ZOOM = 300 / 72  # resolution for finding the outlines of characters
_INK_ZOOM = 2.0  # resolution for finding out what is left below removed text

# Keep images and vector graphics untouched when removing text.
_REDACT_OPTIONS = {
    "images": pymupdf.PDF_REDACT_IMAGE_NONE,
    "graphics": pymupdf.PDF_REDACT_LINE_ART_NONE,
}


class PdfOpenError(Exception):
    """Raised when a file cannot be opened as a PDF."""


class PdfSaveError(Exception):
    """Raised when a document cannot be written."""


class TextEditError(Exception):
    """Raised when text cannot be replaced; the message is meant for the user."""


class PageEditError(Exception):
    """Raised when pages cannot be changed; the message is meant for the user."""


@dataclass(frozen=True)
class RenderedPage:
    """Raw RGB pixel data of a rendered page."""

    width: int
    height: int
    stride: int
    samples: bytes


Color = tuple[float, float, float]  # RGB, each 0..1


@dataclass(frozen=True)
class TextStyle:
    """Appearance of the first selected character, in unrotated page coordinates."""

    font: str
    size: float
    color: Color
    flags: int
    origin: tuple[float, float]
    width: float  # width of the selected text


@dataclass(frozen=True)
class TextReplacement:
    """Result of :meth:`PdfDocument.replace_text`."""

    font: FontChoice
    moved_rest_of_line: bool  # other text of the line was shifted to fit
    right_aligned: bool = False  # the text grew to the left, its right edge stayed in place
    overlaps: bool = False  # the longer line now touches the text next to it


@dataclass(frozen=True)
class TextMatch:
    """A search result."""

    page: int
    box: Box  # for highlighting
    target: Box  # slightly smaller, so that it touches no neighboring characters


@dataclass(frozen=True)
class ReplaceAllResult:
    replaced: int
    skipped: int  # e.g. vertical text
    fallback_fonts: tuple[str, ...]  # substitutes for incomplete original fonts
    overlaps: int


@dataclass(frozen=True)
class RedactionResult:
    count: int  # redacted areas
    bars: int  # areas with a black bar, even if symbols were requested


def _int_to_color(value: int) -> Color:
    return ((value >> 16) & 255) / 255, ((value >> 8) & 255) / 255, (value & 255) / 255


def _to_box(rect: pymupdf.Rect) -> Box:
    return Box(rect.x0, rect.y0, rect.x1, rect.y1)


def _to_cell(run: TextRun) -> Cell:
    rect = run.rect
    return Cell(rect.x0, rect.x1, run.text)


def _baseline(run: TextRun) -> float:
    return next(char.baseline for char in run.chars if char is not None)


@dataclass(frozen=True)
class _PageChar:
    """A character as PyMuPDF reports it, in unrotated page coordinates."""

    text: str
    rect: pymupdf.Rect
    origin: tuple[float, float]
    direction: tuple[float, float]
    span: dict

    @property
    def size(self) -> float:
        return self.span["size"]

    @property
    def horizontal(self) -> bool:
        return abs(self.direction[0] - 1) < 1e-3

    @property
    def core(self) -> pymupdf.Rect:
        return _char_core(self.rect, self.direction)

    @property
    def painted(self) -> bool:
        """False for invisible text, e.g. of a scan."""
        return bool(self.span["char_flags"] & _PAINTED) and self.span["alpha"] > 0

    def position(self, point: pymupdf.Point) -> tuple[float, float]:
        """Coordinates of a point along and across the writing direction."""
        x, y = self.direction
        return point.x * x + point.y * y, point.y * x - point.x * y


def _page_chars(page: pymupdf.Page) -> list[_PageChar]:
    return [
        _PageChar(char["c"], pymupdf.Rect(char["bbox"]), tuple(char["origin"]), line["dir"], span)
        for block in page.get_text("rawdict")["blocks"]
        for line in block.get("lines", [])
        for span in line["spans"]
        for char in span["chars"]
    ]


def _char_core(rect: pymupdf.Rect, direction: tuple[float, float]) -> pymupdf.Rect:
    """Central part of a character box that never belongs to a neighboring character.

    The boxes themselves include the full font height, so they overlap in tightly set lines.
    """
    along, across = 0.15, 0.3
    x, y = (along, across) if abs(direction[0]) >= abs(direction[1]) else (across, along)
    return rect + (rect.width * x, rect.height * y, -rect.width * x, -rect.height * y)


def _word_core(box: Box, text: str, quarter_turn: bool) -> Box:
    """Same as :func:`_char_core` for a word in display coordinates."""
    width, height = box.x1 - box.x0, box.y1 - box.y0
    along, across = (height, width) if quarter_turn else (width, height)
    inset = 0.3 * across if along * 2 >= across or len(text) <= 2 else 0.0
    if quarter_turn:
        return Box(box.x0 + inset, box.y0, box.x1 - inset, box.y1)
    return Box(box.x0, box.y0 + inset, box.x1, box.y1 - inset)


def _chars_in(chars: list[_PageChar], rect: pymupdf.Rect) -> list[_PageChar]:
    return [char for char in chars if char.core.intersects(rect)]


def _center(rect: pymupdf.Rect) -> pymupdf.Point:
    return (rect.tl + rect.br) / 2


def _bounding_rect(chars: list[_PageChar]) -> pymupdf.Rect:
    result = pymupdf.Rect(chars[0].rect)
    for char in chars[1:]:
        result |= char.rect
    return result


def _rest_of_cell(
    chars: list[_PageChar], cell: TextRun | None, style: TextStyle, before: bool
) -> list[_PageChar]:
    """Characters of a cell before or after the selection, including e.g. footnote numbers."""
    if cell is None:
        return []
    row = cell.rect
    start, end = style.origin[0], style.origin[0] + style.width
    margin = 0.6 * style.size
    if before:
        area = pymupdf.Rect(row.x0 - margin, row.y0, start, row.y1)
    else:
        area = pymupdf.Rect(end, row.y0, row.x1 + margin, row.y1)
    result = []
    for char in chars:
        if not char.horizontal or _center(char.rect) not in area:
            continue
        in_row = row.x0 - 0.1 <= char.rect.x0 and char.rect.x1 <= row.x1 + 0.1
        same_baseline = abs(char.origin[1] - style.origin[1]) <= 0.5
        if (in_row and same_baseline) or (not same_baseline and char.size < 0.85 * style.size):
            result.append(char)
    return result


def _remove_chars(doc: pymupdf.Document, page: pymupdf.Page, chars: list[_PageChar]) -> None:
    """Really remove characters from an unrotated page, but none of their neighbors."""
    if not chars:
        return
    for char in chars:
        core = char.core
        if core.is_empty:  # e.g. zero-width characters
            core = char.rect + (-0.01, 0, 0.01, 0)
        page.add_redact_annot(core, fill=False)
    page.apply_redactions(**_REDACT_OPTIONS)
    drop_empty_forms(doc, page)


def _gaps(chars: list[_PageChar]) -> list[Gap]:
    """Where the given characters are, as one gap per line or table cell.

    Words are not told apart, because their lengths would say more than a black bar does.
    """
    lines: list[list[_PageChar]] = []
    for char in chars:
        _along, across = char.position(pymupdf.Point(char.origin))
        for line in lines:
            first = line[0]
            if math.dist(first.direction, char.direction) < 1e-3 and (
                abs(first.position(pymupdf.Point(first.origin))[1] - across) <= 0.5
            ):
                line.append(char)
                break
        else:
            lines.append([char])

    result = []
    for line in lines:
        line.sort(key=lambda c: c.position(pymupdf.Point(c.origin))[0])
        start: _PageChar | None = None
        begin = end = 0.0
        for char in [*line, None]:
            if char is not None:
                left = char.position(pymupdf.Point(char.origin))[0]
                corners = (char.rect.tl, char.rect.tr, char.rect.bl, char.rect.br)
                right = max(char.position(corner)[0] for corner in corners)
            if start is not None and (char is None or left - end > CELL_GAP * start.size):
                if end > begin:
                    result.append(
                        Gap(
                            start.origin,
                            start.direction,
                            end - begin,
                            start.size,
                            _int_to_color(start.span["color"]),
                            base14_font(start.span["font"], start.span["flags"]),
                        )
                    )
                start = None
            if char is None or (start is None and char.text.isspace()):
                continue
            if start is None:
                start, begin, end = char, left, right
            elif not char.text.isspace():
                end = max(end, right)
    return result


@contextmanager
def _unrotated(page: pymupdf.Page) -> Iterator[None]:
    """Temporarily remove page rotation so that all coordinates are unrotated."""
    rotation = page.rotation
    page.set_rotation(0)
    try:
        yield
    finally:
        page.set_rotation(rotation)


class PdfDocument:
    """An opened PDF file with editing and undo/redo.

    All access to the underlying PyMuPDF document is serialized with a lock, so the
    document can be rendered from a worker thread while the GUI thread edits it.

    Undo works with snapshots: before every edit the whole document is serialized to
    bytes. This is lossless (streams are copied unchanged) and simple; for typical
    office documents the memory cost is small. For large files, the oldest steps are
    dropped once all snapshots together exceed MAX_UNDO_BYTES.
    """

    def __init__(self, path: Path, font_index: SystemFontIndex | None = None) -> None:
        self._font_index = font_index or system_fonts
        self._lock = threading.RLock()
        self.path = Path(path)
        self._doc = self._open_file(self.path)
        self._undo_stack: list[tuple[int, bytes]] = []
        self._redo_stack: list[tuple[int, bytes]] = []
        self._state_id = 0
        self._next_state_id = 1
        self._saved_state_id = 0
        # Pages whose text could not be kept copyable safely by the last redaction.
        self.pages_with_lost_text: list[int] = []

    @staticmethod
    def _open_file(path: Path) -> pymupdf.Document:
        try:
            doc = pymupdf.open(path)
        except Exception as exc:  # PyMuPDF raises several unrelated exception types
            raise PdfOpenError(str(exc)) from exc
        if not doc.is_pdf:
            doc.close()
            raise PdfOpenError(f"{path} is not a PDF file")
        if doc.needs_pass:
            doc.close()
            raise PdfOpenError(f"{path} is password protected")
        return doc

    # ----- reading ---------------------------------------------------------------

    @property
    def page_count(self) -> int:
        with self._lock:
            return self._doc.page_count

    @property
    def is_closed(self) -> bool:
        return self._doc.is_closed

    def page_size(self, index: int) -> tuple[float, float]:
        """Return the displayed page size in PDF points (1/72 inch)."""
        with self._lock:
            rect = self._doc[index].rect
            return rect.width, rect.height

    def render_page(self, index: int, zoom: float) -> RenderedPage | None:
        """Render a page as RGB pixels. Returns None if the document was closed meanwhile."""
        with self._lock:
            if self._doc.is_closed or index >= self._doc.page_count:
                return None  # closed or page deleted in the meantime
            page = self._doc[index]
            pixmap = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
            blacken_marks(self._doc, page, pixmap, zoom)
            return RenderedPage(pixmap.width, pixmap.height, pixmap.stride, pixmap.samples)

    def words(self, index: int) -> list[tuple[Box, str]]:
        """Return all words of a page with their boxes in display coordinates."""
        with self._lock:
            page = self._doc[index]
            matrix = page.rotation_matrix
            result = []
            # Reading order: by line (unrotated baseline, 2 pt tolerance), then left to right.
            words = sorted(page.get_text("words"), key=lambda w: (round(w[3] / 2), w[0]))
            for x0, y0, x1, y1, text, *_ in words:
                rect = pymupdf.Rect(x0, y0, x1, y1) * matrix
                result.append((Box(rect.x0, rect.y0, rect.x1, rect.y1), text))
            return result

    def _touched_words(self, index: int, box: Box) -> list[tuple[Box, str]]:
        """Words touched by ``box``.

        In tightly set text the boxes of neighboring lines overlap. So words whose center area
        is touched come first; the others only count if there are none.
        """
        box = box.normalized()
        with self._lock:
            quarter_turn = self._doc[index].rotation % 180 == 90
        touched = [(b, text) for b, text in self.words(index) if b.intersects(box)]
        central = [
            (b, text) for b, text in touched if _word_core(b, text, quarter_turn).intersects(box)
        ]
        return central or touched

    def snap_to_text(self, index: int, box: Box) -> Box | None:
        """Return the bounding box of all words touched by ``box``, or None if there are none."""
        snapped: Box | None = None
        for word_box, _ in self._touched_words(index, box):
            snapped = word_box if snapped is None else snapped.union(word_box)
        return snapped

    def text_in(self, index: int, box: Box) -> str:
        """Return the words touched by ``box``, separated by spaces."""
        return " ".join(text for _, text in self._touched_words(index, box))

    def alignment_context(self, index: int, selection: Box) -> AlignmentContext:
        """Split the text of a page into the selection and the rest, for alignment guides.

        Only text that is displayed horizontally is considered, without footnote numbers.
        """
        moving: list[Glyph] = []
        others: list[Glyph] = []
        with self._lock:
            page = self._doc[index]
            matrix = page.rotation_matrix
            # Same hit test as in move_text, so the guides fit what will really be moved.
            selected = self._to_page_rect(page, selection)
            for block in page.get_text("rawdict")["blocks"]:
                for line in block.get("lines", []):
                    dir_x, dir_y = line["dir"]
                    if dir_x * matrix.a + dir_y * matrix.c < 0.999:
                        continue
                    for span in line["spans"]:
                        for char in span["chars"]:
                            if char["c"].isspace():
                                continue
                            bbox = pymupdf.Rect(char["bbox"])
                            shown = bbox * matrix
                            glyph = Glyph(
                                Box(shown.x0, shown.y0, shown.x1, shown.y1),
                                (pymupdf.Point(char["origin"]) * matrix).y,
                                span["size"],
                                char["c"],
                            )
                            hit = _char_core(bbox, line["dir"]).intersects(selected)
                            (moving if hit else others).append(glyph)
        moving_lines, other_lines = group_lines(moving), group_lines(others)
        return AlignmentContext(
            without_scripts(moving_lines), without_scripts(other_lines, moving_lines)
        )

    # ----- editing ---------------------------------------------------------------

    def cover_area(self, index: int, box: Box, color: Color) -> None:
        """Paint an opaque rectangle over an area. The content below stays in the file."""
        with self._lock:
            self._push_undo_snapshot()
            page = self._doc[index]
            page.draw_rect(self._to_page_rect(page, box), color=None, fill=color, overlay=True)

    def mark_for_redaction(self, index: int, box: Box, symbols: bool = False) -> RedactionResult:
        """Blacken an area. Its content is destroyed for good when the document is saved.

        Until then it can be undone, and further words of the page can still be selected.
        With ``symbols``, text is replaced by random symbols instead. Areas that contain
        anything else, e.g. a picture, are blackened nevertheless.
        """
        with self._lock:
            self._push_undo_snapshot()
            return self._redact(index, [(box, box)], symbols)

    def redact_match(self, match: TextMatch, symbols: bool = False) -> RedactionResult:
        """Same as :meth:`mark_for_redaction` for a search result."""
        with self._lock:
            self._push_undo_snapshot()
            return self._redact(match.page, [(match.target, match.box)], symbols)

    def redact_all(
        self, query: str, match_case: bool = False, symbols: bool = False
    ) -> RedactionResult:
        """Redact every occurrence in the document, as a single undo step."""
        count = bars = 0
        with self._lock:
            for index in range(self._doc.page_count):
                matches = self.search_page(index, query, match_case)
                if not matches:
                    continue
                if not count:
                    self._push_undo_snapshot()
                areas = [(match.target, match.box) for match in matches]
                result = self._redact(index, areas, symbols)
                count += result.count
                bars += result.bars
        return RedactionResult(count, bars)

    def _redact(self, index: int, boxes: list[tuple[Box, Box]], symbols: bool) -> RedactionResult:
        """Redact areas: first the part that decides which characters are meant, then all of it."""
        page = self._doc[index]
        areas = [
            (self._to_page_rect(page, target), self._to_page_rect(page, box))
            for target, box in boxes
        ]
        with _unrotated(page):
            bars = self._replace_by_symbols(page, areas) if symbols else areas
            if bars:
                add_marks(self._doc, page, self._cover_completely(page, bars))
        return RedactionResult(len(areas), len(bars))

    def _cover_completely(
        self, page: pymupdf.Page, areas: list[tuple[pymupdf.Rect, pymupdf.Rect]]
    ) -> list[pymupdf.Rect]:
        """Extend areas of an unrotated page, so that no part of their characters sticks out."""
        page_chars = _page_chars(page)
        found = chars_in([(char, char.rect) for char in page_chars], areas)
        result = cover_glyphs(page, areas)
        matrix = pymupdf.Matrix(_OUTLINE_ZOOM, _OUTLINE_ZOOM)
        before = page.get_pixmap(matrix=matrix, colorspace=pymupdf.csGRAY, alpha=False)
        with pymupdf.open("pdf", self._doc.tobytes()) as copy:
            blank = copy[page.number]
            _remove_chars(copy, blank, [char for chars in found for char in chars])
            after = blank.get_pixmap(matrix=matrix, colorspace=pymupdf.csGRAY, alpha=False)
        for number, chars in enumerate(found):
            if chars:
                size = max(char.size for char in chars)
                vertical = abs(chars[0].direction[0]) < abs(chars[0].direction[1])
                result[number] = cover_differences(
                    result[number], size, vertical, before, after, _OUTLINE_ZOOM
                )
        return result

    def _replace_by_symbols(
        self, page: pymupdf.Page, areas: list[tuple[pymupdf.Rect, pymupdf.Rect]]
    ) -> list[tuple[pymupdf.Rect, pymupdf.Rect]]:
        """Replace the text in areas of an unrotated page.

        Returns the areas that have to be blackened instead, because they do not only consist
        of visible text.
        """
        page_chars = _page_chars(page)
        found = chars_in([(char, char.rect) for char in page_chars], areas)
        bars, texts = [], []
        for area, chars in zip(areas, found, strict=True):
            if any(not c.text.isspace() for c in chars) and all(c.painted for c in chars):
                texts.append((area, chars))
            else:
                bars.append(area)
        if not texts:
            return bars
        with pymupdf.open("pdf", self._doc.tobytes()) as copy:
            # Only a look at what is left without the text, the page itself is changed below.
            blank = copy[page.number]
            _remove_chars(copy, blank, [char for _, chars in texts for char in chars])
            picture = blank.get_pixmap(matrix=pymupdf.Matrix(_INK_ZOOM, _INK_ZOOM), alpha=False)
        replaced = []
        for area, chars in texts:
            target = area[0]
            # Lines above and below and characters next to the area may reach into it.
            x = 0.1 * min(char.size for char in chars)
            y = 0.25 * min(char.rect.height for char in chars)
            if abs(chars[0].direction[0]) < abs(chars[0].direction[1]):
                x, y = 0.25 * min(char.rect.width for char in chars), x
            x, y = min(x, target.width / 4), min(y, target.height / 4)
            inner = pymupdf.IRect((target + (x, y, -x, -y)) * _INK_ZOOM)
            if has_ink(picture, inner):
                bars.append(area)
            else:
                replaced.append(chars)
        if replaced:
            _remove_chars(self._doc, page, [char for chars in replaced for char in chars])
            for chars in replaced:
                for gap in _gaps(chars):
                    fill_gap(page, gap)
            set_has_symbols(self._doc, page)
        return bars

    @property
    def has_pending_redactions(self) -> bool:
        with self._lock:
            return has_marks(self._doc)

    def remove_text(self, index: int, box: Box) -> None:
        """Really remove all text in an area. Images and drawings stay unchanged."""
        with self._lock:
            self._push_undo_snapshot()
            page = self._doc[index]
            rect = self._to_page_rect(page, box)
            with _unrotated(page):
                links = saved_links(self._doc, page)
                linked_text = [link.rect for link in links if self._has_text(page, link.rect)]
                _remove_chars(self._doc, page, _chars_in(_page_chars(page), rect))

                def keep(link: pymupdf.Rect) -> pymupdf.Rect | None:
                    # A link without its text is of no use; links on images stay.
                    return None if link in linked_text and not self._has_text(page, link) else link

                restore_links(self._doc, page, links, keep)

    def replace_text(
        self,
        index: int,
        box: Box,
        new_text: str,
        *,
        font: str | None = None,
        size: float | None = None,
        color: Color | None = None,
    ) -> TextReplacement:
        """Replace the text in ``box`` (one line) with ``new_text`` in a matching style.

        The original glyphs are removed like in :meth:`remove_text`; the new text is
        written on the same baseline. ``font`` (see :meth:`available_fonts`), ``size`` and
        ``color`` default to the original style. The original font is, in this order: the
        font embedded in the PDF, the installed font with the same name, or the closest
        built-in PDF font.

        The rest of the table cell or line moves to fit. In right-aligned columns the right
        edge stays in place and the text grows to the left.
        """
        with self._lock:
            page = self._doc[index]
            # Raises an error for unsuitable text before anything is changed.
            self._selected_text_style(page, self._to_page_rect(page, box))
            self._push_undo_snapshot()
            return self._replace(index, box, new_text, font, size, color)

    def _replace(
        self,
        index: int,
        box: Box,
        new_text: str,
        font: str | None = None,
        size: float | None = None,
        color: Color | None = None,
    ) -> TextReplacement:
        page = self._doc[index]
        rect = self._to_page_rect(page, box)
        old = self._selected_text_style(page, rect)
        choice = (
            self._choose_font(page, old, new_text)
            if font is None
            else self._choose_named_font(font, new_text)
        )
        style = replace(old, size=size or old.size, color=old.color if color is None else color)
        old_end = old.origin[0] + old.width
        growth = self._text_width(choice, new_text, style.size) - old.width

        cell, neighbors = self._cell_at(page, old)
        right_aligned = cell is not None and is_right_aligned(
            _to_cell(cell), [_to_cell(run) for run in neighbors]
        )
        shift = -growth if right_aligned else growth
        if right_aligned:
            style = replace(style, origin=(old.origin[0] - growth, old.origin[1]))
        page_chars = _page_chars(page)
        rest = _rest_of_cell(page_chars, cell, old, right_aligned) if abs(shift) > 0.1 else []
        moving = _bounding_rect(rest) if rest else None

        def new_link_rect(link: pymupdf.Rect) -> pymupdf.Rect | None:
            row = cell.rect if cell is not None else rect
            if min(link.y1, row.y1) - max(link.y0, row.y0) < (link.y1 - link.y0) / 2:
                return link  # another line
            if link.x1 <= min(row.x0, old.origin[0]) or link.x0 >= max(row.x1, old_end):
                return link  # another column
            if not new_text.strip() and link.x0 >= old.origin[0] - 2 and link.x1 <= old_end + 2:
                return None  # its text is gone

            def moved(x: float) -> float:
                part = min(max((x - old.origin[0]) / old.width, 0), 1) if old.width else 1
                return x + growth * (part - 1 if right_aligned else part)

            return pymupdf.Rect(moved(link.x0), link.y0, moved(link.x1), link.y1)

        with _unrotated(page):
            stamp = capture_text(self._doc, page, moving) if moving is not None else None
            links = saved_links(self._doc, page)
            _remove_chars(self._doc, page, [*_chars_in(page_chars, rect), *rest])
            if new_text.strip():
                self._write_text(page, choice, new_text, style)
            if stamp is not None:
                draw_stamp(self._doc, page, stamp, shift, 0)
            restore_links(self._doc, page, links, new_link_rect)

        overlaps = False
        if cell is not None and growth > 0:
            x0, x1 = cell.rect.x0, cell.rect.x1
            if right_aligned:
                x0, x1 = x0 - growth, x0
            else:
                x0, x1 = x1, x1 + growth
            x0, x1 = x0 - 1, x1 + 1  # almost touching is too close as well
            page_width = page.rect.height if page.rotation % 180 else page.rect.width
            overlaps = (
                x0 < 0
                or x1 > page_width
                or any(
                    abs(_baseline(run) - old.origin[1]) < old.size * 0.3
                    and run.rect.x0 < x1
                    and x0 < run.rect.x1
                    for run in neighbors
                )
            )
        return TextReplacement(choice, moving is not None, right_aligned, overlaps)

    @staticmethod
    def _text_width(choice: FontChoice, text: str, size: float) -> float:
        if not text.strip():
            return 0.0
        if choice.encoder is not None:
            return choice.encoder.text_width(text, size)
        return pymupdf.Font(fontbuffer=choice.buffer).text_length(text, size)

    @staticmethod
    def _cell_at(page: pymupdf.Page, style: TextStyle) -> tuple[TextRun | None, list[TextRun]]:
        """The horizontal run that contains the start of the selection, and all others."""
        runs = [run for run in text_runs(page) if run.horizontal]
        x, baseline = style.origin
        for run in runs:
            if (
                abs(_baseline(run) - baseline) < 0.5
                and run.rect.x0 - 1 <= x
                and x + style.width <= run.rect.x1 + CELL_GAP * style.size
                and x < run.rect.x1
            ):
                return run, [other for other in runs if other is not run]
        return None, runs

    @staticmethod
    def _has_text(page: pymupdf.Page, rect: pymupdf.Rect) -> bool:
        return any(
            pymupdf.Point((w[0] + w[2]) / 2, (w[1] + w[3]) / 2) in rect
            for w in page.get_text("words")
        )

    def available_fonts(self) -> list[str]:
        """Names for the ``font`` arguments: built-in PDF fonts, then installed fonts."""
        return [*BUILTIN_FONTS, *self._font_index.names()]

    def insert_text(
        self, index: int, x: float, y: float, text: str, font: str, size: float, color: Color
    ) -> FontChoice:
        """Write new text. (x, y) is the start of the first baseline in display coordinates."""
        if not text.strip():
            raise TextEditError("Bitte einen Text eingeben.")
        with self._lock:
            choice = self._choose_named_font(font, text)
            self._push_undo_snapshot()
            page = self._doc[index]
            page.insert_font(fontname=choice.refname, fontbuffer=choice.buffer)
            page.insert_text(
                pymupdf.Point(x, y) * page.derotation_matrix,
                text,
                fontname=choice.refname,
                fontsize=size,
                color=color,
                rotate=page.rotation,  # upright as displayed
            )
            return choice

    # ----- search ----------------------------------------------------------------

    def search_page(self, index: int, query: str, match_case: bool = False) -> list[TextMatch]:
        """Occurrences of ``query`` on a page. Text that wraps to the next line is not found.

        Blackened text is left out, although it is part of the document until it is saved.
        """
        with self._lock:
            if self._doc.is_closed or index >= self._doc.page_count:
                return []
            page = self._doc[index]
            matrix = page.rotation_matrix
            marks = [tuple(mark) for mark in page_marks(self._doc, page)]
            result = []
            for run in text_runs(page):
                for chars in find_in_run(run, query, match_case):
                    if not any(chars):
                        continue
                    rect = bounding_rect(chars)
                    centers = [_center(char.rect) for char in chars if char] if marks else []
                    if any(
                        x0 <= center.x < x1 and y0 <= center.y < y1
                        for center in centers
                        for x0, y0, x1, y1 in marks
                    ):
                        continue
                    size = next(char.size for char in chars if char is not None)
                    inset_x = min(rect.width * 0.2, size * 0.1)
                    inset_y = rect.height * 0.3
                    target = rect + (inset_x, inset_y, -inset_x, -inset_y)
                    result.append(
                        TextMatch(index, _to_box(rect * matrix), _to_box(target * matrix))
                    )
            return result

    def replace_all(self, query: str, new_text: str, match_case: bool = False) -> ReplaceAllResult:
        """Replace every occurrence in the document, as a single undo step."""
        replaced = skipped = overlaps = 0
        fallback_fonts: dict[str, None] = {}
        with self._lock:
            for index in range(self._doc.page_count):
                # From last to first: earlier matches keep their number, even if the new
                # text contains the query.
                for number in reversed(range(len(self.search_page(index, query, match_case)))):
                    target = self.search_page(index, query, match_case)[number].target
                    page = self._doc[index]
                    try:
                        self._selected_text_style(page, self._to_page_rect(page, target))
                    except TextEditError:
                        skipped += 1
                        continue
                    if not replaced:
                        self._push_undo_snapshot()
                    result = self._replace(index, target, new_text)
                    replaced += 1
                    overlaps += result.overlaps
                    if result.font.source == "fallback" and new_text.strip():
                        fallback_fonts[result.font.display_name] = None
        return ReplaceAllResult(replaced, skipped, tuple(fallback_fonts), overlaps)

    # ----- pages -----------------------------------------------------------------

    def rotate_pages(self, indices: Iterable[int], degrees: int) -> None:
        """Rotate pages clockwise by a multiple of 90 degrees."""
        with self._lock:
            self._push_undo_snapshot()
            for index in indices:
                page = self._doc[index]
                page.set_rotation((page.rotation + degrees) % 360)

    def delete_pages(self, indices: Iterable[int]) -> None:
        """Delete pages. Bookmarks and links to them are removed as well."""
        with self._lock:
            deleted = set(indices)
            remaining = [i for i in range(self._doc.page_count) if i not in deleted]
            if not remaining:
                raise PageEditError("Mindestens eine Seite muss übrig bleiben.")
            self._push_undo_snapshot()
            self._doc.select(remaining)

    def move_pages(self, indices: Iterable[int], target: int) -> list[int]:
        """Move pages in front of the page ``target`` (page count: to the end).

        Returns their new indices. Nothing happens if they are already there.
        """
        with self._lock:
            moving = sorted(set(indices))
            count = self._doc.page_count
            before = [i for i in range(target) if i not in moving]
            after = [i for i in range(target, count) if i not in moving]
            order = [*before, *moving, *after]
            if order != list(range(count)):
                self._push_undo_snapshot()
                self._doc.select(order)
            return list(range(len(before), len(before) + len(moving)))

    def insert_pdfs(self, paths: Iterable[Path], target: int) -> int:
        """Insert all pages of other PDFs in front of the page ``target``.

        Returns the number of new pages. Nothing is changed if a file cannot be opened.
        """
        sources: list[pymupdf.Document] = []
        try:
            for path in paths:
                sources.append(self._open_file(Path(path)))
            count = sum(source.page_count for source in sources)
            if count:
                with self._lock:
                    self._push_undo_snapshot()
                    position = target
                    for source in sources:
                        self._doc.insert_pdf(source, start_at=position)
                        position += source.page_count
            return count
        finally:
            for source in sources:
                source.close()

    def move_text(self, index: int, box: Box, dx: float, dy: float) -> Box:
        """Move all text touched by ``box`` by (dx, dy) points in display orientation.

        The glyphs are moved unchanged, including their original (often subset) fonts:
        the text is cut out of the page and stamped back at the new place.
        Returns the new box of the moved text.
        """
        with self._lock:
            page = self._doc[index]
            rect = self._to_page_rect(page, box)
            page_chars = _page_chars(page)
            chars = [c for c in _chars_in(page_chars, rect) if not c.text.isspace()]
            if not chars:
                raise TextEditError("Im markierten Bereich ist kein Text.")
            # Include e.g. footnote numbers between the selected characters.
            chars = [c for c in page_chars if _center(c.rect) in _bounding_rect(chars)] + chars
            area = _bounding_rect(chars)
            # Turn the display vector into an unrotated page vector.
            derot = page.derotation_matrix
            origin, moved = pymupdf.Point(0, 0) * derot, pymupdf.Point(dx, dy) * derot
            vx, vy = moved.x - origin.x, moved.y - origin.y

            def new_link_rect(link: pymupdf.Rect) -> pymupdf.Rect:
                # Links follow their text if most of it was moved.
                moved = abs(link & area) > abs(link) / 2 if link.intersects(area) else False
                return link + (vx, vy, vx, vy) if moved else link

            self._push_undo_snapshot()
            with _unrotated(page):
                stamp = capture_text(self._doc, page, area)
                links = saved_links(self._doc, page)
                _remove_chars(self._doc, page, chars)
                draw_stamp(self._doc, page, stamp, vx, vy)
                restore_links(self._doc, page, links, new_link_rect)
            new_area = (area + (vx, vy, vx, vy)) * page.rotation_matrix
            return Box(new_area.x0, new_area.y0, new_area.x1, new_area.y1)

    def _write_text(
        self, page: pymupdf.Page, choice: FontChoice, text: str, style: TextStyle
    ) -> None:
        if choice.encoder is not None:
            append_text(
                self._doc, page, choice.encoder, text, style.origin, style.size, style.color
            )
            return
        if choice.buffer is None:  # cannot happen: every other choice carries a font file
            raise TextEditError("Keine passende Schrift gefunden.")
        page.insert_font(fontname=choice.refname, fontbuffer=choice.buffer)
        page.insert_text(
            style.origin, text, fontname=choice.refname, fontsize=style.size, color=style.color
        )

    def text_style(self, index: int, box: Box) -> TextStyle:
        """Return the style of the first character inside ``box``."""
        with self._lock:
            page = self._doc[index]
            return self._selected_text_style(page, self._to_page_rect(page, box))

    @staticmethod
    def _selected_text_style(page: pymupdf.Page, rect: pymupdf.Rect) -> TextStyle:
        selected = _chars_in(_page_chars(page), rect)
        if any(not char.horizontal for char in selected):
            raise TextEditError("Schräger oder senkrechter Text wird nicht unterstützt.")
        selected = [char for char in selected if not char.text.isspace()] or selected
        if not selected:
            raise TextEditError("Im markierten Bereich ist kein Text.")
        first = min(selected, key=lambda char: char.origin[0])
        right_edge = max(char.rect.x1 for char in selected)
        baseline = first.origin[1]
        if any(abs(char.origin[1] - baseline) > first.size / 2 for char in selected):
            raise TextEditError("Bitte nur Text aus einer einzigen Zeile markieren.")
        return TextStyle(
            font=first.span["font"],
            size=first.size,
            color=_int_to_color(first.span["color"]),
            flags=first.span["flags"],
            origin=first.origin,
            width=right_edge - first.origin[0],
        )

    def _choose_font(self, page: pymupdf.Page, style: TextStyle, text: str) -> FontChoice:
        key = normalize_font_name(style.font)
        refname = "TxE" + "".join(ch for ch in key if ch.isalnum())[:20]

        matching = [f for f in page.get_fonts(full=True) if normalize_font_name(f[3]) == key]
        # 1. Reuse the embedded font object itself (works for subset fonts, exact look).
        for xref, *_ in matching:
            encoder = load_encoder(self._doc, xref)
            if encoder is not None and encoder.can_encode(text):
                return FontChoice("original", style.font, refname + "r", encoder=encoder)
        # 2. Embed a copy of a complete embedded font.
        for xref, *_ in matching:
            _name, ext, _subtype, buffer = self._doc.extract_font(xref)
            if (
                buffer
                and ext not in ("n/a", "")
                and covers_text(pymupdf.Font(fontbuffer=buffer), text)
            ):
                return FontChoice("original", style.font, refname + "o", buffer)
            break

        path = self._font_index.find(style.font)
        if path is not None:
            buffer = path.read_bytes()
            if covers_text(pymupdf.Font(fontbuffer=buffer), text):
                return FontChoice(
                    "system", pymupdf.Font(fontbuffer=buffer).name, refname + "s", buffer
                )

        builtin = pymupdf.Font(base14_font(style.font, style.flags))
        if not covers_text(builtin, text):
            builtin = pymupdf.Font("cjk")  # wide Unicode coverage
        return FontChoice("fallback", builtin.name, refname + "f", builtin.buffer)

    def _choose_named_font(self, name: str, text: str) -> FontChoice:
        """Font picked by the user, or a built-in one if it lacks characters."""
        refname = "TxE" + "".join(ch for ch in name if ch.isascii() and ch.isalnum())[:20]
        code = BUILTIN_FONTS.get(name)
        path = None if code else self._font_index.find(name)
        if path is not None:
            buffer = path.read_bytes()
            if covers_text(pymupdf.Font(fontbuffer=buffer), text):
                return FontChoice("system", name, refname + "u", buffer)
        builtin = pymupdf.Font(code or base14_font(name, 0))
        complete = covers_text(builtin, text)
        if not complete:
            builtin = pymupdf.Font("cjk")  # wide Unicode coverage
        source = "builtin" if code and complete else "fallback"
        return FontChoice(
            source, name if source == "builtin" else builtin.name, refname + "b", builtin.buffer
        )

    @staticmethod
    def _to_page_rect(page: pymupdf.Page, box: Box) -> pymupdf.Rect:
        box = box.normalized()
        return pymupdf.Rect(box.x0, box.y0, box.x1, box.y1) * page.derotation_matrix

    # ----- undo / redo -----------------------------------------------------------

    @property
    def can_undo(self) -> bool:
        return bool(self._undo_stack)

    @property
    def can_redo(self) -> bool:
        return bool(self._redo_stack)

    @property
    def is_modified(self) -> bool:
        return self._state_id != self._saved_state_id

    def undo(self) -> None:
        with self._lock:
            if not self._undo_stack:
                return
            self._redo_stack.append((self._state_id, self._doc.tobytes()))
            self._restore(*self._undo_stack.pop())

    def redo(self) -> None:
        with self._lock:
            if not self._redo_stack:
                return
            self._undo_stack.append((self._state_id, self._doc.tobytes()))
            self._restore(*self._redo_stack.pop())

    def _push_undo_snapshot(self) -> None:
        data = self._doc.tobytes()
        self._undo_stack.append((self._state_id, data))
        while len(self._undo_stack) > MIN_UNDO_STEPS and (
            len(self._undo_stack) > MAX_UNDO_STEPS
            or sum(len(entry) for _, entry in self._undo_stack) > MAX_UNDO_BYTES
        ):
            del self._undo_stack[0]
        self._redo_stack.clear()
        self._state_id = self._next_state_id
        self._next_state_id += 1

    def _restore(self, state_id: int, data: bytes) -> None:
        self._doc.close()
        self._doc = pymupdf.open("pdf", data)
        self._state_id = state_id

    # ----- saving ----------------------------------------------------------------

    def save(self) -> None:
        """Save changes back into the original file (incremental update when possible).

        Saving carries out all pending redactions, also in the opened document, and clears
        the undo history, so that the redacted content cannot come back.
        """
        try:
            with self._lock:
                self._save_in_place()
                self._saved_state_id = self._state_id
        except PdfSaveError:
            raise
        except Exception as exc:  # PyMuPDF raises several unrelated exception types
            raise PdfSaveError(str(exc)) from exc

    def _save_in_place(self) -> None:
        if has_marks(self._doc):
            redacted, self.pages_with_lost_text = redacted_copy(self._doc)
            self._rewrite_in_place(redacted)
            self._clear_history()
            return
        is_file_backed = bool(self._doc.name) and Path(self._doc.name) == self.path
        if is_file_backed and self._doc.can_save_incrementally():
            self._doc.save(self.path, incremental=True, encryption=pymupdf.PDF_ENCRYPT_KEEP)
            return
        self._rewrite_in_place(self._doc)

    def _rewrite_in_place(self, source: pymupdf.Document) -> None:
        # A full rewrite cannot target an opened file directly, so go via a temp file.
        temp_path = self.path.with_name(self.path.name + ".tmp")
        source.save(temp_path, garbage=3, deflate=True)
        if source is not self._doc:
            source.close()
        self._doc.close()
        temp_path.replace(self.path)
        self._doc = pymupdf.open(self.path)

    def _clear_history(self) -> None:
        self._undo_stack.clear()
        self._redo_stack.clear()

    def save_as(self, path: Path) -> None:
        """Write the document to a new file and continue working on that file.

        Existing image and font streams are copied unchanged; only uncompressed streams
        get compressed losslessly (deflate), so the visual result stays identical.
        Pending redactions are carried out as in :meth:`save`.
        """
        path = Path(path)
        with self._lock:
            if path.resolve() == self.path.resolve():
                self.save()
                return
            try:
                redacting = has_marks(self._doc)
                source, lost_text = redacted_copy(self._doc) if redacting else (self._doc, [])
                source.save(path, garbage=3, deflate=True)
                self._doc.close()
                if redacting:
                    source.close()
                self._doc = pymupdf.open(path)
                if redacting:
                    self.pages_with_lost_text = lost_text
                    self._clear_history()
            except Exception as exc:  # PyMuPDF raises several unrelated exception types
                raise PdfSaveError(str(exc)) from exc
            self.path = path
            self._saved_state_id = self._state_id

    def close(self) -> None:
        with self._lock:
            if not self._doc.is_closed:
                self._doc.close()
