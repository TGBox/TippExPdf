"""Keep links alive when the text below them is edited.

PyMuPDF drops every link that touches a redacted area. The link objects themselves stay in
the file, so they can be put back unchanged, except for their position.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass

import pymupdf

RectMap = Callable[[pymupdf.Rect], pymupdf.Rect | None]


@dataclass(frozen=True)
class SavedLink:
    xref: int
    rect: pymupdf.Rect  # unrotated page coordinates


def _annots_target(doc: pymupdf.Document, page: pymupdf.Page) -> tuple[int, str, str]:
    """Object, key and source of the annotation list, which may be an indirect object."""
    kind, value = doc.xref_get_key(page.xref, "Annots")
    if kind == "xref":
        xref = int(value.split()[0])
        return xref, "", doc.xref_object(xref, compressed=True)
    return page.xref, "Annots", value if kind == "array" else "[]"


def saved_links(doc: pymupdf.Document, page: pymupdf.Page) -> list[SavedLink]:
    """All links of an unrotated page."""
    result = []
    for xref, kind, _ in page.annot_xrefs():
        if kind != pymupdf.PDF_ANNOT_LINK or xref <= 0:
            continue
        numbers = re.findall(r"-?\d*\.?\d+", doc.xref_get_key(xref, "Rect")[1])
        if len(numbers) == 4:
            rect = pymupdf.Rect(*map(float, numbers)) * page.transformation_matrix
            result.append(SavedLink(xref, rect.normalize()))
    return result


def restore_links(
    doc: pymupdf.Document, page: pymupdf.Page, links: list[SavedLink], new_rect: RectMap
) -> None:
    """Put lost links back and move all links to ``new_rect``; None drops a lost link."""
    present = {xref for xref, _, _ in page.annot_xrefs()}
    lost = []
    for link in links:
        rect = new_rect(link.rect)
        if rect is None:
            continue
        if any(abs(a - b) > 0.01 for a, b in zip(rect, link.rect, strict=True)):
            pdf_rect = (rect * ~page.transformation_matrix).normalize()
            values = " ".join(f"{value:.3f}" for value in pdf_rect)
            doc.xref_set_key(link.xref, "Rect", f"[{values}]")
            doc.xref_set_key(link.xref, "QuadPoints", "null")  # optional, would be outdated
        if link.xref not in present:
            lost.append(f"{link.xref} 0 R")
    if not lost:
        return
    xref, key, source = _annots_target(doc, page)
    array = f"{source.strip()[:-1]} {' '.join(lost)}]"
    if key:
        doc.xref_set_key(xref, key, array)
    else:
        doc.update_object(xref, array)
