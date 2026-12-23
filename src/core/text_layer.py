"""Invisible text for redacted pages, so that their remaining text can still be copied.

The text layer is written from scratch, like the one of a scanned document. Nothing of the
original text objects is reused.

Only text that is demonstrably part of the picture is taken over. The OCR layer of a scan is not:
it may be out of place, exist twice or be misread, so parts of a blackened word could survive
next to the mark. In case of doubt a word is left out: it stays readable in the image of the
page, but cannot be copied.
"""

import itertools
import math
from dataclasses import dataclass, replace
from typing import TypeVar

import pymupdf

from src.core.text_stamp import append_content

_T = TypeVar("_T")

_FLAGS = pymupdf.TEXT_PRESERVE_WHITESPACE | pymupdf.TEXT_IGNORE_ACTUALTEXT
_LINE_OVERLAP = 0.15  # share of the box height that may reach into neighboring lines
_CORE_INSET = 0.25  # the core of a box contains ink of its own word, but of no other line
_CORE_SIDE_INSET = 0.1  # relative to the font size, for text that adjoins without a space
_MAX_COVERED = 0.25  # share of a glyph that may be blackened while it still counts as readable
_ADJOINING = 0.08  # largest gap within a word, relative to the font size
_MAX_GAP = 1.0  # largest gap between neighbors in a line, relative to the font size
_OVERHANG = 0.3  # how far a glyph may exceed its box, relative to the font size
_NOTICEABLE = 16  # smaller differences of the brightness are rounding errors
_PADDING = 1.0  # points, where the exact outline of a glyph is unknown
_PAINTED = 16 | 32  # character flags of filled and stroked text
_LAYER_FONT = "TxLayer"
_OWN_FONTS = (_LAYER_FONT, "TxE")  # resource names of all fonts this app adds


@dataclass(frozen=True)
class LayerWord:
    """A word in display coordinates."""

    text: str
    start: tuple[float, float]  # on the baseline
    direction: tuple[float, float]
    advances: tuple[float, ...]  # distance from each character to the next one
    size: float
    line: int

    @property
    def width(self) -> float:
        return sum(self.advances)

    def offset(self, other: "LayerWord") -> tuple[float, float]:
        """Distance to the start of another word, along and across the writing direction."""
        dx, dy = other.start[0] - self.start[0], other.start[1] - self.start[1]
        ahead_x, ahead_y = self.direction
        return dx * ahead_x + dy * ahead_y, dy * ahead_x - dx * ahead_y


@dataclass(frozen=True)
class _Char:
    text: str
    origin: pymupdf.Point
    box: pymupdf.Rect  # from the font metrics, without the overlap with other lines
    outline: pymupdf.Rect  # of the drawn glyph, may be empty
    direction: tuple[float, float]
    size: float
    line: int
    painted: bool  # False for invisible text

    @property
    def extent(self) -> pymupdf.Rect:
        """Everything that may show the character."""
        if self.painted and not self.outline.is_empty:
            return self.box | self.outline
        # The glyph belongs to an image, so its outline is only known roughly.
        return self.box + (-_PADDING, -_PADDING, _PADDING, _PADDING)


def blacken(
    page: pymupdf.Page, marks: list[pymupdf.Rect], pixmap: pymupdf.Pixmap, zoom: float
) -> None:
    """Overwrite the pixels of all marked areas in a rendering of the page."""
    for mark in marks:
        shown = mark * page.rotation_matrix * zoom
        area = pymupdf.IRect(
            math.floor(shown.x0), math.floor(shown.y0), math.ceil(shown.x1), math.ceil(shown.y1)
        )
        area &= pixmap.irect
        if not area.is_empty:
            pixmap.set_rect(area, (0, 0, 0))


def chars_in(
    chars: list[tuple[_T, pymupdf.Rect]], areas: list[tuple[pymupdf.Rect, pymupdf.Rect]]
) -> list[list[_T]]:
    """For each area, the characters whose center lies in its first rectangle."""
    # Plain numbers, because operations of pymupdf.Rect are too slow for so many pairs.
    centers = [((box.x0 + box.x1) / 2, (box.y0 + box.y1) / 2, char) for char, box in chars]
    result = []
    for (x0, y0, x1, y1), _ in areas:
        result.append([char for x, y, char in centers if x0 <= x < x1 and y0 <= y < y1])
    return result


def cover_glyphs(
    page: pymupdf.Page, areas: list[tuple[pymupdf.Rect, pymupdf.Rect]]
) -> list[pymupdf.Rect]:
    """Extend areas so that no part of a character whose center they contain sticks out.

    If there is no readable character, the second rectangle of the area is used as it is.
    """
    chars = [(char, char.box) for word in _words(page) for char in word]
    result = []
    for (target, whole), found in zip(areas, chars_in(chars, areas), strict=True):
        extents = [char.extent for char in found]
        covered = pymupdf.Rect(target if extents else whole)
        for extent in extents:
            covered |= extent
        result.append(covered)
    return result


def remaining_words(
    page: pymupdf.Page, marks: list[pymupdf.Rect], picture: pymupdf.Pixmap, zoom: float
) -> tuple[list[LayerWord], bool]:
    """Words of a page that may be copied after the marked areas were blackened.

    ``picture`` is the blackened rendering of the page. The second value tells whether text
    outside of the marks was left out for safety.
    """
    words = [part for word in _words(page) for part in _unmarked_parts(word, marks)]
    own_layer = _has_only_own_fonts(page)
    without_text = _picture_without_text(page, zoom)
    # Otherwise, a mark that reaches into the box of a hidden word would make it look visible.
    blacken(page, marks, without_text, zoom)
    boxes = [_word_box(word) for word in words]
    corners = [tuple(box) for box in boxes]
    texts = ["".join(char.text for char in word) for word in words]
    result, omitted = [], False
    for index, (word, box) in enumerate(zip(words, boxes, strict=True)):
        area = pymupdf.IRect(box * page.rotation_matrix * zoom) & picture.irect
        if not _has_ink(_rows(picture, area)):
            continue  # hidden, e.g. white or covered text
        core = _core(word, box)
        core_area = pymupdf.IRect(core * page.rotation_matrix * zoom) & picture.irect
        visible = all(char.painted for char in word) and _rows(picture, core_area) != _rows(
            without_text, core_area
        )
        # Where different texts overlap, the picture does not tell which one is visible.
        ambiguous = any(
            x0 < core.x1 and core.x0 < x1 and y0 < core.y1 and core.y0 < y1
            for number, (x0, y0, x1, y1) in enumerate(corners)
            if texts[number] != texts[index]
        )
        # Our own layer from an earlier redaction only holds text that was visible.
        if (visible and not ambiguous) or (own_layer and not word[0].painted):
            result.append(_layer_word(word, page.rotation_matrix))
        else:
            omitted = True
    return _in_reading_order(result), omitted


def _in_reading_order(words: list[LayerWord]) -> list[LayerWord]:
    """Put text that was written later, e.g. random symbols, next to its neighbors in the line."""
    result: list[LayerWord] = []
    rows: dict[int, list[LayerWord]] = {}  # placed words by the rounded height of their baseline
    previous: LayerWord | None = None
    line = None  # number of the line in which the previous word was found
    for word in words:
        if word.line != line:
            previous, line = None, word.line
        x, y = word.direction
        height = round(word.start[1] * x - word.start[0] * y)
        row = [other for key in range(height - 1, height + 2) for other in rows.get(key, [])]
        position, number = _place_in_line(result, row, word, previous)
        previous = replace(word, line=number)
        result.insert(position, previous)
        rows.setdefault(height, []).append(previous)
    return result


def _place_in_line(
    placed: list[LayerWord], row: list[LayerWord], word: LayerWord, previous: LayerWord | None
) -> tuple[int, int]:
    """Index at which to insert a word, and the number of the line it belongs to."""
    limit = _MAX_GAP * word.size
    before: tuple[float, LayerWord] | None = None
    after: tuple[float, LayerWord] | None = None
    if previous is not None:  # also if it is e.g. a footnote number with another baseline
        before = abs(previous.offset(word)[0] - previous.width), previous
    for other in row:
        along, across = other.offset(word)
        if abs(across) > 0.5 or math.dist(other.direction, word.direction) > 1e-3:
            continue
        gap = along - other.width
        if -limit / 4 <= gap <= limit and (before is None or abs(gap) < before[0]):
            before = abs(gap), other
        gap = -along - word.width
        if -limit / 4 <= gap <= limit and (after is None or abs(gap) < after[0]):
            after = abs(gap), other
    if before is None and after is None:
        return len(placed), word.line
    neighbor = before[1] if before is not None else after[1]
    index = next(i for i, other in enumerate(placed) if other is neighbor)
    return index + (before is not None), neighbor.line


def _has_only_own_fonts(page: pymupdf.Page) -> bool:
    names = [font[4] for font in page.get_fonts(full=True)]
    return bool(names) and all(name.startswith(_OWN_FONTS) for name in names)


def _words(page: pymupdf.Page) -> list[list[_Char]]:
    plain = _raw_chars(page, _FLAGS)
    # Spaces are left out, because the number of guessed ones may differ.
    exact = [
        char
        for *_, char in _raw_chars(page, _FLAGS | pymupdf.TEXT_ACCURATE_BBOXES)
        if not char["c"].isspace()
    ]
    if [char["c"] for *_, char in plain if not char["c"].isspace()] != [c["c"] for c in exact]:
        return []  # positions are not reliable
    outlines = iter(exact)
    words: list[list[_Char]] = [[]]
    for number, line, span, char in plain:
        if words[-1] and words[-1][-1].line != number:
            words.append([])
        if char["c"].isspace():
            words.append([])
            continue
        outline = pymupdf.Rect(next(outlines)["bbox"])
        if char["c"] == "\ufffd":  # unknown character
            words.append([])
            continue
        box = pymupdf.Rect(char["bbox"])
        if abs(line["dir"][0]) >= abs(line["dir"][1]):
            inset = box.height * _LINE_OVERLAP
            box += (0, inset, 0, -inset)
        else:
            inset = box.width * _LINE_OVERLAP
            box += (inset, 0, -inset, 0)
        words[-1].append(
            _Char(
                char["c"],
                pymupdf.Point(char["origin"]),
                box,
                outline,
                line["dir"],
                span["size"],
                number,
                bool(span["char_flags"] & _PAINTED) and span["alpha"] > 0,
            )
        )
    return [word for word in words if word]


def _raw_chars(page: pymupdf.Page, flags: int) -> list[tuple[int, dict, dict, dict]]:
    lines = [
        line
        for block in page.get_text("rawdict", flags=flags)["blocks"]
        for line in block.get("lines", [])
    ]
    return [
        (number, line, span, char)
        for number, line in enumerate(lines)
        for span in line["spans"]
        for char in span["chars"]
    ]


def cover_differences(
    area: pymupdf.Rect,
    size: float,
    vertical: bool,
    before: pymupdf.Pixmap,
    after: pymupdf.Pixmap,
    zoom: float,
) -> pymupdf.Rect:
    """Extend an area by the ink next to it that disappears together with its characters.

    Along the writing direction, the boxes of characters do not tell how far e.g. an italic "f"
    reaches into its neighbors. The gray pictures show the unrotated page with and without the
    characters. ``size`` is their font size.
    """
    margin = _OVERHANG * size
    x, y = (0, margin) if vertical else (margin, 0)
    window = pymupdf.IRect((area + (-x, -y, x, y)) * zoom) & before.irect
    inner = pymupdf.IRect(area * zoom)
    result = pymupdf.Rect(area)
    for row in range(window.y0, window.y1):
        # Inside of the area, everything is covered anyway.
        if not vertical:
            spans = [(window.x0, inner.x0 + 1), (inner.x1 - 1, window.x1)]
        elif inner.y0 < row < inner.y1 - 1:
            continue
        else:
            spans = [(window.x0, window.x1)]
        for x0, x1 in spans:
            start = row * before.stride
            old = before.samples_mv[start + x0 : start + x1]
            new = after.samples_mv[start + x0 : start + x1]
            if old == new:
                continue
            for column, (a, b) in enumerate(zip(old, new, strict=True), start=x0):
                if abs(a - b) <= _NOTICEABLE:
                    continue
                if vertical:
                    result.y0 = min(result.y0, row / zoom)
                    result.y1 = max(result.y1, (row + 1) / zoom)
                else:
                    result.x0 = min(result.x0, column / zoom)
                    result.x1 = max(result.x1, (column + 1) / zoom)
    return result


def _unmarked_parts(word: list[_Char], marks: list[pymupdf.Rect]) -> list[list[_Char]]:
    """What is left of a word on both sides of the marked characters."""
    parts: list[list[_Char]] = [[]]
    for char in word:
        if _is_covered(char, marks):
            parts.append([])
        else:
            parts[-1].append(char)
    return [part for part in parts if part]


def _is_covered(char: _Char, marks: list[pymupdf.Rect]) -> bool:
    """Whether a character is blackened so far that it must not be copied anymore."""
    shape = char.box if char.outline.is_empty or not char.painted else char.outline
    area = shape.width * shape.height
    if area <= 0:  # e.g. zero-width characters
        return any(
            shape.x0 <= mark.x1
            and mark.x0 <= shape.x1
            and shape.y0 <= mark.y1
            and mark.y0 <= shape.y1
            for mark in marks
        )
    x0, y0, x1, y1 = shape
    covered = 0.0
    for left, top, right, bottom in marks:
        if left < x1 and x0 < right and top < y1 and y0 < bottom:
            covered += (min(x1, right) - max(x0, left)) * (min(y1, bottom) - max(y0, top))
    return covered > _MAX_COVERED * area


def _word_box(word: list[_Char]) -> pymupdf.Rect:
    return pymupdf.Rect(
        min(char.box.x0 for char in word),
        min(char.box.y0 for char in word),
        max(char.box.x1 for char in word),
        max(char.box.y1 for char in word),
    )


def _core(word: list[_Char], box: pymupdf.Rect) -> pymupdf.Rect:
    """Middle of a word that contains no ink of its neighbors."""
    direction = word[0].direction
    horizontal = abs(direction[0]) >= abs(direction[1])
    length, height = (box.width, box.height) if horizontal else (box.height, box.width)
    along = min(length * _CORE_INSET, word[0].size * _CORE_SIDE_INSET)
    across = height * _CORE_INSET
    x, y = (along, across) if horizontal else (across, along)
    return box + (x, y, -x, -y)


def _picture_without_text(page: pymupdf.Page, zoom: float) -> pymupdf.Pixmap:
    """The page as it would look without its text."""
    with pymupdf.open("pdf", page.parent.tobytes()) as doc:
        copy = doc[page.number]
        rotation = copy.rotation
        copy.set_rotation(0)
        copy.add_redact_annot(copy.rect, fill=False)
        copy.apply_redactions(
            images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE
        )
        copy.set_rotation(rotation)
        return copy.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)


def _rows(picture: pymupdf.Pixmap, area: pymupdf.IRect) -> list[bytes]:
    if area.is_empty:
        return []
    samples, stride, n = picture.samples_mv, picture.stride, picture.n
    return [
        bytes(samples[y * stride + area.x0 * n : y * stride + area.x1 * n])
        for y in range(area.y0, area.y1)
    ]


def has_ink(picture: pymupdf.Pixmap, area: pymupdf.IRect) -> bool:
    """Whether an area of a picture shows anything but a plain background."""
    return _has_ink(_rows(picture, area & picture.irect))


def _has_ink(rows: list[bytes]) -> bool:
    if not rows:
        return False
    blank = rows[0][:3] * (len(rows[0]) // 3)
    return any(row != blank for row in rows)


def _layer_word(word: list[_Char], matrix: pymupdf.Matrix) -> LayerWord:
    first = word[0]
    start, zero = first.origin * matrix, pymupdf.Point(0, 0) * matrix
    ahead = pymupdf.Point(first.direction) * matrix - zero
    # Extent of the word along its direction.
    corners = [
        (corner * matrix - start)
        for char in word
        for corner in (char.box.tl, char.box.tr, char.box.bl, char.box.br)
    ]
    width = max(corner.x * ahead.x + corner.y * ahead.y for corner in corners)
    offsets = [char.origin * matrix - start for char in word]
    stops = [offset.x * ahead.x + offset.y * ahead.y for offset in offsets] + [width]
    advances = [end - begin for begin, end in itertools.pairwise(stops)]
    if min(advances) <= 0:  # e.g. combining characters: only the whole word fits
        advances = [width / len(word)] * len(word)
    return LayerWord(
        "".join(char.text for char in word),
        (start.x, start.y),
        (ahead.x, ahead.y),
        tuple(advances),
        first.size,
        first.line,
    )


def write_layer(page: pymupdf.Page, words: list[LayerWord]) -> None:
    """Write invisible words on an unrotated page whose origin is its lower left corner."""
    fonts: dict[str, pymupdf.Font] = {}
    content = []
    for index, word in enumerate(words):
        name = next((n for n in ("helv", "cjk") if _covers(fonts, n, word.text)), None)
        if name is None or word.width <= 0:
            continue
        font = fonts[name]
        # Every character is stretched to its original width. So it lies exactly on its picture,
        # and parts of a word can still be marked precisely later on.
        glyphs = []
        for ch, advance in zip(word.text, word.advances, strict=True):
            natural = font.text_length(ch, word.size)
            stretch = f"{100 * advance / natural:.3f} Tz " if natural > 0 else ""
            glyphs.append(f"{stretch}<{font.has_glyph(ord(ch)):04x}> Tj")
        if index + 1 < len(words) and words[index + 1].line == word.line:
            gap = word.offset(words[index + 1])[0] - word.width
            if gap > _ADJOINING * word.size:
                # So that programs do not have to guess where words end.
                glyphs.append(f"100 Tz <{font.has_glyph(ord(' ')):04x}> Tj")
        x, y = word.start[0], page.rect.height - word.start[1]
        dx, dy = word.direction
        content.append(
            f"/{_LAYER_FONT}{name} {word.size:.3f} Tf "
            f"{dx:.5f} {-dy:.5f} {dy:.5f} {dx:.5f} {x:.3f} {y:.3f} Tm {' '.join(glyphs)}"
        )
    if not content:
        return
    for name, font in fonts.items():
        if any(line.startswith(f"/{_LAYER_FONT}{name} ") for line in content):
            page.insert_font(fontname=f"{_LAYER_FONT}{name}", fontbuffer=font.buffer)
    stream = "q BT 3 Tr\n" + "\n".join(content) + "\nET Q\n"
    append_content(page.parent, page, stream.encode())


def _covers(fonts: dict[str, pymupdf.Font], name: str, text: str) -> bool:
    if name not in fonts:
        fonts[name] = pymupdf.Font(name)
    return all(fonts[name].has_glyph(ord(ch)) for ch in text)
