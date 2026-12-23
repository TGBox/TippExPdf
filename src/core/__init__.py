"""PDF business logic, independent of the GUI."""

from src.core.alignment import AlignmentContext, Guide
from src.core.fonts import FontChoice
from src.core.geometry import Box
from src.core.pdf_document import (
    Color,
    PageEditError,
    PdfDocument,
    PdfOpenError,
    PdfSaveError,
    RedactionResult,
    RenderedPage,
    ReplaceAllResult,
    TextEditError,
    TextMatch,
    TextReplacement,
    TextStyle,
)

__all__ = [
    "AlignmentContext",
    "Box",
    "Color",
    "FontChoice",
    "Guide",
    "PageEditError",
    "PdfDocument",
    "PdfOpenError",
    "PdfSaveError",
    "RedactionResult",
    "RenderedPage",
    "ReplaceAllResult",
    "TextEditError",
    "TextMatch",
    "TextReplacement",
    "TextStyle",
]
