"""Move text without touching its glyphs.

The text is captured as a form XObject that uses the original font resources of the page, and
drawn again at its new place. Nothing is embedded twice, and text that is moved repeatedly
reuses the content of its previous form instead of nesting forms ever deeper.
"""

import re
from collections.abc import Iterator
from dataclasses import dataclass

import pymupdf

_FAR = 1e5  # "infinitely" far, used for redaction areas around a rectangle

_TOKEN = re.compile(
    rb"%[^\r\n]*|<<|>>|<[^>]*>|\((?:\\.|[^\\()])*\)|[\[\]{}]|/[^\s\[\]{}()<>/%]*|[^\s\[\]{}()<>/%]+",
    re.DOTALL,
)
_OPERATOR = re.compile(rb"[A-Za-z'\"][A-Za-z0-9*'\"]*")
_TEXT_OPERATORS = {b"Tj", b"TJ", b"'", b'"'}
_PAINT_OPERATORS = {b"f", b"F", b"f*", b"B", b"B*", b"b", b"b*", b"S", b"s", b"sh", b"BI"}
# Operators without influence on what is drawn later.
_NEUTRAL_OPERATORS = {b"BMC", b"BDC", b"EMC", b"MP", b"DP", b"n", b"re", b"m", b"l", b"h"} | {
    b"true",
    b"false",
    b"null",
}


@dataclass(frozen=True)
class TextStamp:
    """Text of a page in PDF coordinates, ready to be drawn elsewhere."""

    content: bytes
    resources: str  # PDF source of the resource dictionary, or a reference to it
    bbox: str
    matrix: pymupdf.Matrix


def capture_text(doc: pymupdf.Document, page: pymupdf.Page, area: pymupdf.Rect) -> TextStamp:
    """Capture the text that lies completely inside ``area`` of an unrotated page.

    Everything else is really left out, so no hidden copies of other content end up in the
    edited file. The page itself stays unchanged.
    """
    own_resources(doc, page)
    keys = ("Contents", "Resources", "Annots")
    original = {key: doc.xref_get_key(page.xref, key)[1] for key in keys}
    scratch = _new_stream(doc, page.read_contents())
    try:
        # Work on a copy of the content, then switch the page back.
        doc.xref_set_key(page.xref, "Contents", f"{scratch} 0 R")
        doc.xref_set_key(page.xref, "Annots", "null")
        for outside in (
            pymupdf.Rect(-_FAR, -_FAR, _FAR, area.y0),
            pymupdf.Rect(-_FAR, area.y1, _FAR, _FAR),
            pymupdf.Rect(-_FAR, area.y0, area.x0, area.y1),
            pymupdf.Rect(area.x1, area.y0, _FAR, area.y1),
        ):
            page.add_redact_annot(outside)
        page.apply_redactions(
            images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE
        )
        page.add_redact_annot(pymupdf.Rect(-_FAR, -_FAR, _FAR, _FAR))
        page.apply_redactions(
            images=pymupdf.PDF_REDACT_IMAGE_REMOVE,
            graphics=pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_TOUCHED,
            text=pymupdf.PDF_REDACT_TEXT_NONE,
        )
        content = page.read_contents()
        resources = doc.xref_get_key(page.xref, "Resources")[1]
    finally:
        for key, value in original.items():
            doc.xref_set_key(page.xref, key, value)

    content = _without_empty_forms(doc, content, resources)
    inner = _only_form(doc, content, resources)
    if inner is not None:
        return inner
    margin = area.height / 2  # some glyphs are drawn a little outside of their box
    box = (area + (-margin, -margin, margin, margin)) * ~page.transformation_matrix
    bbox = " ".join(f"{value:.3f}" for value in box.normalize())
    return TextStamp(content, resources, f"[{bbox}]", pymupdf.Matrix(1, 1))


def drop_empty_forms(doc: pymupdf.Document, page: pymupdf.Page) -> None:
    """Tidy up after text was removed from a page."""
    contents = page.get_contents()
    if len(contents) == 1:  # always the case after a redaction
        content = doc.xref_stream(contents[0]) or b""
        cleaned = _without_empty_forms(doc, content, doc.xref_get_key(page.xref, "Resources")[1])
        if cleaned != content:
            doc.xref_set_key(page.xref, "Contents", f"{_new_stream(doc, cleaned)} 0 R")


def draw_stamp(
    doc: pymupdf.Document, page: pymupdf.Page, stamp: TextStamp, dx: float, dy: float
) -> None:
    """Draw captured text on an unrotated page, moved by (dx, dy) in page coordinates."""
    to_pdf = ~page.transformation_matrix
    start, end = pymupdf.Point(0, 0) * to_pdf, pymupdf.Point(dx, dy) * to_pdf
    matrix = stamp.matrix * pymupdf.Matrix(1, 0, 0, 1, end.x - start.x, end.y - start.y)
    form = _new_stream(
        doc,
        stamp.content,
        f"<</Type/XObject/Subtype/Form/BBox{stamp.bbox}"
        f"/Matrix[{' '.join(f'{value:.6f}' for value in matrix)}]/Resources {stamp.resources}>>",
    )
    name = add_resource(doc, page, "XObject", f"TxS{form}", form)
    append_content(doc, page, f"q /{name} Do Q".encode())


# ----- page content and resources ------------------------------------------------


def own_resources(doc: pymupdf.Document, page: pymupdf.Page) -> None:
    """Give the page its own resource entry if it inherits one from the page tree."""
    xref = page.xref
    for _ in range(64):  # protects against loops in broken files
        kind, value = doc.xref_get_key(xref, "Resources")
        if kind in ("xref", "dict"):
            if xref != page.xref:
                doc.xref_set_key(page.xref, "Resources", value)
            return
        kind, value = doc.xref_get_key(xref, "Parent")
        if kind != "xref":
            break
        xref = int(value.split()[0])
    doc.xref_set_key(page.xref, "Resources", "<<>>")


def add_resource(
    doc: pymupdf.Document, page: pymupdf.Page, category: str, name: str, xref: int
) -> str:
    """Make object ``xref`` available on the page as ``name`` and return that name."""
    own_resources(doc, page)
    kind, value = doc.xref_get_key(page.xref, "Resources")
    target, path = (
        (int(value.split()[0]), category)
        if kind == "xref"
        else (page.xref, f"Resources/{category}")
    )
    kind, value = doc.xref_get_key(target, path)
    if kind == "xref":  # the category itself is an indirect object
        target, path = int(value.split()[0]), name
    else:
        path = f"{path}/{name}"
    doc.xref_set_key(target, path, f"{xref} 0 R")
    return name


def append_content(doc: pymupdf.Document, page: pymupdf.Page, content: bytes) -> None:
    """Add drawing commands on top of the page."""
    page.wrap_contents()  # isolate the existing content's graphics state
    contents = [*page.get_contents(), _new_stream(doc, content)]
    doc.xref_set_key(page.xref, "Contents", f"[{' '.join(f'{x} 0 R' for x in contents)}]")


def _new_stream(doc: pymupdf.Document, content: bytes, dictionary: str = "<<>>") -> int:
    xref = doc.get_new_xref()
    doc.update_object(xref, dictionary)
    doc.update_stream(xref, content)
    return xref


# ----- reading content streams ---------------------------------------------------


def _operators(content: bytes) -> Iterator[tuple[bytes, bytes, slice]]:
    """All operators with the token in front of them and the position of both.

    Ends at inline images, because binary data follows.
    """
    previous, start = b"", 0
    for match in _TOKEN.finditer(content):
        token = match.group()
        if _OPERATOR.fullmatch(token):
            yield token, previous, slice(start, match.end())
            if token == b"BI":
                return
        previous, start = token, match.start()


def _form_xref(doc: pymupdf.Document, resources: str, name: str) -> int | None:
    """Object number of a form or image in a resource dictionary given as PDF source."""
    match = re.fullmatch(r"\s*(\d+) 0 R\s*", resources)
    if match:
        holder = int(match.group(1))
    else:
        holder = doc.get_new_xref()
        doc.update_object(holder, resources)
    kind, value = doc.xref_get_key(holder, f"XObject/{name}")
    return int(value.split()[0]) if kind == "xref" else None


def _draws_something(doc: pymupdf.Document, xref: int, depth: int = 0) -> bool:
    if doc.xref_get_key(xref, "Subtype")[1] != "/Form" or depth > 20:
        return True
    resources = doc.xref_get_key(xref, "Resources")[1]
    for operator, operand, _ in _operators(doc.xref_stream(xref) or b""):
        if operator in _TEXT_OPERATORS or operator in _PAINT_OPERATORS:
            return True
        if operator == b"Do":
            inner = _form_xref(doc, resources, operand[1:].decode("latin-1"))
            if inner is not None and _draws_something(doc, inner, depth + 1):
                return True
    return False


def _without_empty_forms(doc: pymupdf.Document, content: bytes, resources: str) -> bytes:
    """Drop calls of forms that draw nothing.

    Redaction empties a form but still calls it. Without this, every later edit would copy
    all emptied forms of the page, and the file would double in size each time.
    """
    result, position = b"", 0
    for operator, operand, place in _operators(content):
        if operator != b"Do":
            continue
        xref = _form_xref(doc, resources, operand[1:].decode("latin-1"))
        if xref is not None and not _draws_something(doc, xref):
            result += content[position : place.start]
            position = place.stop
    return result + content[position:]


def _only_form(doc: pymupdf.Document, content: bytes, resources: str) -> TextStamp | None:
    """The form drawn by ``content``, if there is nothing else and no state is set for it."""
    found: int | None = None
    changed = False  # graphics state differs from the default
    stack: list[bool] = []
    for operator, operand, _ in _operators(content):
        if operator == b"q":
            stack.append(changed)
        elif operator == b"Q":
            changed = stack.pop() if stack else changed
        elif operator in _TEXT_OPERATORS or operator in _PAINT_OPERATORS:
            return None
        elif operator == b"Do":
            xref = _form_xref(doc, resources, operand[1:].decode("latin-1"))
            if xref is None:
                return None
            if found is not None or changed:
                return None
            found = xref
        elif operator not in _NEUTRAL_OPERATORS:
            changed = True
    if found is None or doc.xref_get_key(found, "Resources")[0] not in ("dict", "xref"):
        return None
    if doc.xref_get_key(found, "Group")[0] != "null":
        return None
    kind, value = doc.xref_get_key(found, "Matrix")
    numbers = [float(n) for n in re.findall(r"-?\d*\.?\d+", value)] if kind == "array" else []
    return TextStamp(
        doc.xref_stream(found),
        doc.xref_get_key(found, "Resources")[1],
        doc.xref_get_key(found, "BBox")[1],
        pymupdf.Matrix(*numbers) if len(numbers) == 6 else pymupdf.Matrix(1, 1),
    )
