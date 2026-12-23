"""Secure redaction: mark areas first, destroy their content when the file is written.

Deleting only the marked objects is not safe enough: the same data may exist again as hidden
OCR text, alternative text, vector outlines, form values and so on. So a page with marks is
rendered, the marked pixels are blackened, and the page is rebuilt from that image. The words
outside of the marks are written again as an invisible layer, so that they can be copied (see
``text_layer``). Document-wide data that may repeat page content, e.g. metadata and bookmarks,
is dropped as well.

Instead of being blackened, text can be replaced by random symbols (see ``symbols``). Its page is
rebuilt in the same way, so that nothing but the picture of the symbols is left.
"""

import math
import re

import pymupdf

from src.core.text_layer import blacken, remaining_words, write_layer

# Private page entry with the marked areas in unrotated page coordinates. Being part of the
# document, the marks follow their page when it is moved, and undo/redo covers them.
_MARKS_KEY = "TippExRedactions"
# Private page entry of pages on which text was replaced by random symbols.
_SYMBOLS_KEY = "TippExSymbols"

_DPI = 300
_MAX_PIXELS = 40_000_000  # lowers the resolution of poster-sized pages
_MAX_LOSSLESS_BYTES = 2_000_000  # larger images, e.g. scans, are stored as JPEG

# Everything else in the catalog is dropped: metadata, bookmarks, attachments, form data,
# scripts, tagged text, signatures and entries unknown to us.
_KEPT_CATALOG_KEYS = {
    "Type",
    "Pages",
    "Version",
    "Lang",
    "PageLayout",
    "ViewerPreferences",
    "OCProperties",  # without it, hidden layers of other pages would show up
}
_DROPPED_PAGE_KEYS = ("PieceInfo", "Metadata", "AF", "AA", "B")


def add_marks(doc: pymupdf.Document, page: pymupdf.Page, areas: list[pymupdf.Rect]) -> None:
    """Mark areas, given in unrotated page coordinates."""
    marks = [*page_marks(doc, page), *areas]
    values = [value for mark in marks for value in mark]
    doc.xref_set_key(page.xref, _MARKS_KEY, f"[{' '.join(f'{v:.3f}' for v in values)}]")


def set_has_symbols(doc: pymupdf.Document, page: pymupdf.Page) -> None:
    """Remember that the page has to be rebuilt, because text was replaced by symbols."""
    doc.xref_set_key(page.xref, _SYMBOLS_KEY, "true")


def has_marks(doc: pymupdf.Document) -> bool:
    return any(_is_redacted(doc, page) for page in doc)


def _is_redacted(doc: pymupdf.Document, page: pymupdf.Page) -> bool:
    has_symbols = doc.xref_get_key(page.xref, _SYMBOLS_KEY)[1] == "true"
    return has_symbols or bool(page_marks(doc, page))


def page_marks(doc: pymupdf.Document, page: pymupdf.Page) -> list[pymupdf.Rect]:
    kind, source = doc.xref_get_key(page.xref, _MARKS_KEY)
    if kind != "array":
        return []
    values = [float(number) for number in re.findall(r"-?\d*\.?\d+", source)]
    return [pymupdf.Rect(values[i : i + 4]) for i in range(0, len(values), 4)]


def blacken_marks(
    doc: pymupdf.Document, page: pymupdf.Page, pixmap: pymupdf.Pixmap, zoom: float
) -> None:
    """Overwrite the pixels of all marked areas in a rendering of the page."""
    blacken(page, page_marks(doc, page), pixmap, zoom)


def redacted_copy(doc: pymupdf.Document) -> tuple[pymupdf.Document, list[int]]:
    """Return a copy in which the content of all marked areas no longer exists.

    The second value lists the pages that lost further copyable text for safety.

    The copy still contains unreferenced objects. It has to be saved with ``garbage=3``.
    """
    copy = pymupdf.open("pdf", doc.tobytes())
    incomplete = []
    try:
        for index in range(copy.page_count):
            if _is_redacted(copy, copy[index]) and _replace_by_image(copy, index):
                incomplete.append(index)
        _drop_document_data(copy)
    except Exception:
        copy.close()
        raise
    return copy, incomplete


def _replace_by_image(doc: pymupdf.Document, index: int) -> bool:
    """Rebuild a page. Returns True if text outside of the marks cannot be copied anymore."""
    page = doc[index]
    size = page.rect
    zoom = min(_DPI / 72, math.sqrt(_MAX_PIXELS / (size.width * size.height)))
    pixmap = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
    blacken_marks(doc, page, pixmap, zoom)
    words, omitted = remaining_words(page, page_marks(doc, page), pixmap, zoom)
    image = pixmap.tobytes("png")
    if len(image) > _MAX_LOSSLESS_BYTES:
        image = pixmap.tobytes("jpg", jpg_quality=90)

    # The page object itself stays, because links on other pages may point to it.
    for key in doc.xref_get_keys(page.xref):
        if key not in ("Type", "Parent"):
            doc.xref_set_key(page.xref, key, "null")
    # Set explicitly what could otherwise be inherited from the page tree.
    box = f"[0 0 {size.width:.4f} {size.height:.4f}]"
    for key, value in (
        ("MediaBox", box),
        ("CropBox", box),
        ("Rotate", "0"),
        ("Resources", "<<>>"),
    ):
        doc.xref_set_key(page.xref, key, value)
    page = doc.reload_page(page)
    # One image pixel per rendered pixel, so that redacting the page again loses no quality.
    area = pymupdf.Rect(0, 0, pixmap.width / zoom, pixmap.height / zoom)
    page.insert_image(area, stream=image, keep_proportion=False)
    write_layer(page, words)
    return omitted


def _drop_document_data(doc: pymupdf.Document) -> None:
    if doc.is_form_pdf:
        doc.bake(annots=False, widgets=True)  # keeps the visible values on other pages
    for page in doc:
        for annot in list(page.annots(types=[pymupdf.PDF_ANNOT_FILE_ATTACHMENT])):
            page.delete_annot(annot)
        for key in set(doc.xref_get_keys(page.xref)).intersection(_DROPPED_PAGE_KEYS):
            doc.xref_set_key(page.xref, key, "null")
    catalog = doc.pdf_catalog()
    for key in set(doc.xref_get_keys(catalog)) - _KEPT_CATALOG_KEYS:
        doc.xref_set_key(catalog, key, "null")
    doc.xref_set_key(-1, "Info", "null")
