"""Invisible text for redacted pages, so that their remaining text can still be copied.

The text layer is written from scratch, like the one of a scanned document. Nothing of the
original text objects is reused. In case of doubt a word is left out: it stays readable in
the image of the page, but cannot be copied.
"""

from dataclasses import dataclass

import pymupdf

from src.core.text_stamp import append_content

_FLAGS = pymupdf.TEXT_PRESERVE_WHITESPACE | pymupdf.TEXT_IGNORE_ACTUALTEXT
_LINE_OVERLAP = 0.15  # share of the box height that may reach into neighboring lines
_MIN_SECRET_LENGTH = 4  # shorter words are too common to be left out everywhere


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


def remaining_words(
    page: pymupdf.Page, marks: list[pymupdf.Rect], picture: pymupdf.Pixmap, zoom: float
) -> list[LayerWord]:
    """Words of a page that may be copied after the marked areas were blackened.

    ``picture`` is the blackened rendering of the page.
    """
    words = _words(page)
    touched = [any(_touches(word, mark) for mark in marks) for word in words]
    secrets = {
        key
        for word, hit in zip(words, touched, strict=True)
        if hit and (len(key := _key(word)) >= _MIN_SECRET_LENGTH or any(map(str.isdigit, key)))
    }
    without_text = _picture_without_text(page, zoom)
    result = []
    for word, hit in zip(words, touched, strict=True):
        if hit:
            continue
        shown = _word_box(word) * page.rotation_matrix * zoom
        area = pymupdf.IRect(shown) & picture.irect
        rows = _rows(picture, area)
        if not _has_ink(rows):
            continue  # hidden, e.g. white or covered text
        # Text that does not contribute to the picture, e.g. the OCR layer of a scan, may be
        # out of place or exist twice. So it must not repeat anything that was blackened.
        if rows == _rows(without_text, area) and _repeats(_key(word), secrets):
            continue
        result.append(_layer_word(word, page.rotation_matrix))
    return result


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


def _key(word: list[_Char]) -> str:
    return "".join(char.text for char in word if char.text.isalnum()).casefold()


def _repeats(key: str, secrets: set[str]) -> bool:
    return any(
        secret in key or (key in secret and len(key) >= _MIN_SECRET_LENGTH) for secret in secrets
    )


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
            f"/TxLayer{name} {word.size:.3f} Tf {100 * width / natural:.3f} Tz "
            f"{dx:.5f} {-dy:.5f} {dy:.5f} {dx:.5f} {x:.3f} {y:.3f} Tm <{glyphs}> Tj"
        )
    if not content:
        return
    for name, font in fonts.items():
        if any(line.startswith(f"/TxLayer{name} ") for line in content):
            page.insert_font(fontname=f"TxLayer{name}", fontbuffer=font.buffer)
    stream = "q BT 3 Tr\n" + "\n".join(content) + "\nET Q\n"
    append_content(page.parent, page, stream.encode())


def _covers(fonts: dict[str, pymupdf.Font], name: str, text: str) -> bool:
    if name not in fonts:
        fonts[name] = pymupdf.Font(name)
    return all(fonts[name].has_glyph(ord(ch)) for ch in text)
