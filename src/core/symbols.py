"""Random symbols that take the place of redacted text.

They are chosen independently of the text. Like a black bar, they only reveal its width.
"""

import secrets
from dataclasses import dataclass

import pymupdf

SYMBOLS = "#$%&*+=?@§"
_AVERAGE_WIDTH = 0.5  # of a symbol, relative to the font size


@dataclass(frozen=True)
class Gap:
    """Place of removed text, in unrotated page coordinates."""

    origin: tuple[float, float]  # on the baseline
    direction: tuple[float, float]
    width: float
    size: float
    color: tuple[float, float, float]
    font: str  # code of a built-in PDF font


def fill_gap(page: pymupdf.Page, gap: Gap) -> None:
    """Write random symbols that fill the gap exactly."""
    count = max(1, round(gap.width / (_AVERAGE_WIDTH * gap.size)))
    text = "".join(secrets.choice(SYMBOLS) for _ in range(count))
    font = pymupdf.Font(gap.font)
    stretch = gap.width / font.text_length(text, gap.size)
    cos, sin = gap.direction
    name = f"TxE{gap.font}y"
    page.insert_font(fontname=name, fontbuffer=font.buffer)
    page.insert_text(
        gap.origin,
        text,
        fontname=name,
        fontsize=gap.size,
        color=gap.color,
        morph=(pymupdf.Point(gap.origin), pymupdf.Matrix(stretch, 1) * _rotation(cos, sin)),
    )


def _rotation(cos: float, sin: float) -> pymupdf.Matrix:
    return pymupdf.Matrix(cos, -sin, sin, cos, 0, 0)
