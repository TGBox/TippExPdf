"""Invisible text for redacted pages, so that their remaining text can still be copied.

The text layer is written from scratch, like the one of a scanned document. Nothing of the
original text objects is reused.

Only text that is demonstrably part of the picture is taken over. The OCR layer of a scan is not:
it may be out of place, exist twice or be misread, so parts of a blackened word could survive
next to the mark. In case of doubt a word is left out: it stays readable in the image of the
page, but cannot be copied.
"""

from dataclasses import dataclass

import pymupdf

from src.core.text_stamp import append_content

_FLAGS = pymupdf.TEXT_PRESERVE_WHITESPACE | pymupdf.TEXT_IGNORE_ACTUALTEXT
_LINE_OVERLAP = 0.15  # share of the box height that may reach into neighboring lines
_CORE_INSET = 0.25  # the core of a box contains ink of its own word, but of no other line
_PAINTED = 16 | 32  # character flags of filled and stroked text
_LAYER_FONT = "TxLayer"
_OWN_FONTS = (_LAYER_FONT, "TxE")  # resource names of all fonts this app adds


@dataclass(frozen=True)
class LayerWord:
    """A word in display coordinates."""

    text: str
    start: tuple[float, float]  # on the baseline
    direction: tuple[float, float]
    width: float
    size: float
    line: int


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


def remaining_words(
    page: pymupdf.Page, marks: list[pymupdf.Rect], picture: pymupdf.Pixmap, zoom: float
) -> tuple[list[LayerWord], bool]:
    """Words of a page that may be copied after the marked areas were blackened.

    ``picture`` is the blackened rendering of the page. The second value tells whether text
    outside of the marks was left out for safety.
    """
    words = _words(page)
    own_layer = _has_only_own_fonts(page)
    without_text = _picture_without_text(page, zoom)
    boxes = [_word_box(word) for word in words]
    texts = ["".join(char.text for char in word) for word in words]
    result, omitted = [], False
    for index, (word, box) in enumerate(zip(words, boxes, strict=True)):
        if any(_touches(word, mark) for mark in marks):
            continue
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
            other.intersects(core) and texts[number] != texts[index]
            for number, other in enumerate(boxes)
            if number != index
        )
        # Our own layer from an earlier redaction only holds text that was visible.
        if (visible and not ambiguous) or (own_layer and not word[0].painted):
            result.append(_layer_word(word, page.rotation_matrix))
        else:
            omitted = True
    return result, omitted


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


def _touches(word: list[_Char], mark: pymupdf.Rect) -> bool:
    # Not Rect.intersects(), which ignores characters without width.
    return any(
        rect.x0 <= mark.x1 and mark.x0 <= rect.x1 and rect.y0 <= mark.y1 and mark.y0 <= rect.y1
        for char in word
        for rect in (char.box, char.outline)
    )


def _word_box(word: list[_Char]) -> pymupdf.Rect:
    return pymupdf.Rect(
        min(char.box.x0 for char in word),
        min(char.box.y0 for char in word),
        max(char.box.x1 for char in word),
        max(char.box.y1 for char in word),
    )


def _core(word: list[_Char], box: pymupdf.Rect) -> pymupdf.Rect:
    """Middle of a word, across its writing direction."""
    direction = word[0].direction
    if abs(direction[0]) >= abs(direction[1]):
        inset = box.height * _CORE_INSET
        return box + (0, inset, 0, -inset)
    inset = box.width * _CORE_INSET
    return box + (inset, 0, -inset, 0)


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
    return LayerWord(
        "".join(char.text for char in word),
        (start.x, start.y),
        (ahead.x, ahead.y),
        width,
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
        text, width = word.text, word.width
        if index + 1 < len(words) and words[index + 1].line == word.line:
            text += " "  # so that programs do not have to guess where words end
        natural = font.text_length(word.text, word.size)
        if natural <= 0:
            continue
        glyphs = "".join(f"{font.has_glyph(ord(ch)):04x}" for ch in text)
        x, y = word.start[0], page.rect.height - word.start[1]
        dx, dy = word.direction
        content.append(
            f"/{_LAYER_FONT}{name} {word.size:.3f} Tf {100 * width / natural:.3f} Tz "
            f"{dx:.5f} {-dy:.5f} {dy:.5f} {dx:.5f} {x:.3f} {y:.3f} Tm <{glyphs}> Tj"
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
