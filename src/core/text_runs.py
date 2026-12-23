"""Read the text of a page as continuous runs of characters, for searching and editing."""

import itertools
from dataclasses import dataclass, field

import pymupdf

_SAME_ROW = 0.5  # max. baseline difference (points) within one run
_WORD_GAP = 0.15  # gap between words, relative to the font size
CELL_GAP = 1.0  # gap between table cells, relative to the font size


@dataclass(frozen=True)
class Char:
    text: str
    rect: pymupdf.Rect
    baseline: float
    size: float


@dataclass
class TextRun:
    """Characters in reading order. ``text`` has exactly one character per entry of ``chars``;
    spaces have no entry of their own rectangle (None)."""

    horizontal: bool
    chars: list[Char | None] = field(default_factory=list)

    @property
    def text(self) -> str:
        return "".join(" " if char is None else char.text for char in self.chars)

    @property
    def rect(self) -> pymupdf.Rect:
        return bounding_rect(self.chars)


def bounding_rect(chars: list[Char | None]) -> pymupdf.Rect:
    rects = [char.rect for char in chars if char is not None]
    result = pymupdf.Rect(rects[0])
    for rect in rects[1:]:
        result |= rect
    return result


def text_runs(page: pymupdf.Page) -> list[TextRun]:
    """All text of a page in unrotated coordinates, from top to bottom.

    Horizontal text is grouped by position and not by its order in the file, because edited
    text is stored at the end of the page.
    """
    rows: list[Char] = []
    spaces: list[Char] = []
    others: list[TextRun] = []
    for block in page.get_text("rawdict")["blocks"]:
        for line in block.get("lines", []):
            horizontal = abs(line["dir"][0] - 1) < 1e-3
            run = TextRun(horizontal=False)
            for span in line["spans"]:
                for raw in span["chars"]:
                    char = Char(raw["c"], pymupdf.Rect(raw["bbox"]), raw["origin"][1], span["size"])
                    if horizontal:
                        (spaces if char.text.isspace() else rows).append(char)
                    else:
                        run.chars.append(None if char.text.isspace() else char)
            if any(run.chars):
                others.append(run)
    return _horizontal_runs(rows, spaces) + others


def _horizontal_runs(chars: list[Char], spaces: list[Char]) -> list[TextRun]:
    grouped: list[list[Char]] = []
    for char in sorted(chars, key=lambda c: c.baseline):
        if grouped and char.baseline - grouped[-1][0].baseline <= _SAME_ROW:
            grouped[-1].append(char)
        else:
            grouped.append([char])

    runs: list[TextRun] = []
    for row in grouped:
        row.sort(key=lambda c: c.rect.x0)
        blanks = [s.rect for s in spaces if abs(s.baseline - row[0].baseline) <= _SAME_ROW]
        run = TextRun(horizontal=True, chars=[row[0]])
        for previous, char in itertools.pairwise(row):
            gap = char.rect.x0 - previous.rect.x1
            if gap > CELL_GAP * char.size:
                runs.append(run)
                run = TextRun(horizontal=True)
            elif gap > _WORD_GAP * char.size or any(
                previous.rect.x0 < (blank.x0 + blank.x1) / 2 < char.rect.x1
                and blank.x0 >= previous.rect.x1 - 0.2 * char.size
                and blank.x1 <= char.rect.x0 + 0.2 * char.size
                for blank in blanks
            ):
                run.chars.append(None)
            run.chars.append(char)
        runs.append(run)
    return runs


def find_in_run(run: TextRun, query: str, match_case: bool) -> list[list[Char | None]]:
    """Non-overlapping occurrences of ``query`` as slices of ``run.chars``."""
    text = run.text
    if not match_case:
        text, query = _fold(text), _fold(query)
    result = []
    start = text.find(query)
    while start >= 0 and query:
        result.append(run.chars[start : start + len(query)])
        start = text.find(query, start + len(query))
    return result


def _fold(text: str) -> str:
    """Lower case without changing the number of characters."""
    return "".join(low if len(low := char.lower()) == 1 else char for char in text)
