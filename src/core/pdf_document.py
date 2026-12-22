"""Thin wrapper around PyMuPDF that hides the library from the rest of the app."""

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import pymupdf

from src.core.alignment import AlignmentContext, Glyph, group_lines, without_scripts
from src.core.font_reuse import append_text, load_encoder
from src.core.fonts import (
    FontChoice,
    SystemFontIndex,
    base14_font,
    covers_text,
    normalize_font_name,
    system_fonts,
)
from src.core.geometry import Box

MAX_UNDO_STEPS = 30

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
    moved_rest_of_line: bool  # text right of the selection was shifted to fit


def _int_to_color(value: int) -> Color:
    return ((value >> 16) & 255) / 255, ((value >> 8) & 255) / 255, (value & 255) / 255


_FAR = 1e5  # "infinitely" far, used for redaction areas around a rectangle


@contextmanager
def _unrotated(page: pymupdf.Page) -> Iterator[None]:
    """Temporarily remove page rotation so that all coordinates are unrotated."""
    rotation = page.rotation
    page.set_rotation(0)
    try:
        yield
    finally:
        page.set_rotation(rotation)


def _text_only_copy(data: bytes, index: int, area: pymupdf.Rect) -> pymupdf.Document:
    """One-page copy that contains nothing but the text inside ``area``.

    Used as a stamp to move text. Everything else is really removed, so no hidden
    copies of other content end up in the edited file.
    """
    copy = pymupdf.open("pdf", data)
    copy.select([index])
    page = copy[0]
    page.set_rotation(0)
    for outside in (
        pymupdf.Rect(-_FAR, -_FAR, _FAR, area.y0),
        pymupdf.Rect(-_FAR, area.y1, _FAR, _FAR),
        pymupdf.Rect(-_FAR, area.y0, area.x0, area.y1),
        pymupdf.Rect(area.x1, area.y0, _FAR, area.y1),
    ):
        page.add_redact_annot(outside)
    page.apply_redactions(**_REDACT_OPTIONS)
    page.add_redact_annot(pymupdf.Rect(-_FAR, -_FAR, _FAR, _FAR))
    page.apply_redactions(
        images=pymupdf.PDF_REDACT_IMAGE_REMOVE,
        graphics=pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_TOUCHED,
        text=pymupdf.PDF_REDACT_TEXT_NONE,
    )
    for annot in list(page.annots() or []):
        page.delete_annot(annot)
    return copy


class PdfDocument:
    """An opened PDF file with editing and undo/redo.

    All access to the underlying PyMuPDF document is serialized with a lock, so the
    document can be rendered from a worker thread while the GUI thread edits it.

    Undo works with snapshots: before every edit the whole document is serialized to
    bytes. This is lossless (streams are copied unchanged) and simple; for typical
    office documents the memory cost is small.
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
            if self._doc.is_closed:
                return None
            pixmap = self._doc[index].get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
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

    def snap_to_text(self, index: int, box: Box) -> Box | None:
        """Return the bounding box of all words touched by ``box``, or None if there are none."""
        box = box.normalized()
        snapped: Box | None = None
        for word_box, _ in self.words(index):
            if word_box.intersects(box):
                snapped = word_box if snapped is None else snapped.union(word_box)
        return snapped

    def text_in(self, index: int, box: Box) -> str:
        """Return the words touched by ``box``, separated by spaces."""
        box = box.normalized()
        return " ".join(text for word_box, text in self.words(index) if word_box.intersects(box))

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
                            (moving if bbox.intersects(selected) else others).append(glyph)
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

    def remove_text(self, index: int, box: Box) -> None:
        """Really remove all text in an area. Images and drawings stay unchanged."""
        with self._lock:
            self._push_undo_snapshot()
            page = self._doc[index]
            page.add_redact_annot(self._to_page_rect(page, box), fill=False)
            page.apply_redactions(**_REDACT_OPTIONS)

    def replace_text(self, index: int, box: Box, new_text: str) -> "TextReplacement":
        """Replace the text in ``box`` (one line) with ``new_text`` in a matching style.

        The original glyphs are removed like in :meth:`remove_text`; the new text is
        written on the same baseline with the same size and color. The font is, in this
        order: the font embedded in the PDF, the installed font with the same name, or
        the closest built-in PDF font.
        """
        with self._lock:
            page = self._doc[index]
            rect = self._to_page_rect(page, box)
            style = self._selected_text_style(page, rect)
            choice = self._choose_font(page, style, new_text)
            if choice.encoder is not None:
                new_width = choice.encoder.text_width(new_text, style.size)
            else:
                new_width = pymupdf.Font(fontbuffer=choice.buffer).text_length(new_text, style.size)
            shift = new_width - style.width if new_text.strip() else -style.width
            tail = self._line_tail(page, style)

            snapshot = self._push_undo_snapshot()
            tail_copy = None
            if tail is not None and abs(shift) > 0.1:
                tail_copy = _text_only_copy(snapshot, index, tail)
            with _unrotated(page):
                page.add_redact_annot(rect, fill=False)
                if tail_copy is not None:
                    page.add_redact_annot(tail, fill=False)
                page.apply_redactions(**_REDACT_OPTIONS)
                if new_text.strip():
                    self._write_text(page, choice, new_text, style)
                if tail_copy is not None:
                    page.show_pdf_page(tail + (shift, 0, shift, 0), tail_copy, 0, clip=tail)
            return TextReplacement(choice, tail_copy is not None)

    def move_text(self, index: int, box: Box, dx: float, dy: float) -> Box:
        """Move all text touched by ``box`` by (dx, dy) points in display orientation.

        The glyphs are moved unchanged, including their original (often subset) fonts:
        the text is cut out of the page and stamped back at the new place.
        Returns the new box of the moved text.
        """
        with self._lock:
            page = self._doc[index]
            rect = self._to_page_rect(page, box)
            chars = [
                c for c, _, _ in self._page_chars(page) if pymupdf.Rect(c["bbox"]).intersects(rect)
            ]
            chars = [c for c in chars if not c["c"].isspace()]
            if not chars:
                raise TextEditError("Im markierten Bereich ist kein Text.")
            area = pymupdf.Rect(chars[0]["bbox"])
            for char in chars[1:]:
                area |= pymupdf.Rect(char["bbox"])
            # Turn the display vector into an unrotated page vector.
            derot = page.derotation_matrix
            origin, moved = pymupdf.Point(0, 0) * derot, pymupdf.Point(dx, dy) * derot
            vx, vy = moved.x - origin.x, moved.y - origin.y

            snapshot = self._push_undo_snapshot()
            text_copy = _text_only_copy(snapshot, index, area)
            with _unrotated(page):
                page.add_redact_annot(area, fill=False)
                page.apply_redactions(**_REDACT_OPTIONS)
                page.show_pdf_page(area + (vx, vy, vx, vy), text_copy, 0, clip=area)
            new_area = (area + (vx, vy, vx, vy)) * page.rotation_matrix
            return Box(new_area.x0, new_area.y0, new_area.x1, new_area.y1)

    def _write_text(
        self, page: pymupdf.Page, choice: FontChoice, text: str, style: TextStyle
    ) -> None:
        if choice.encoder is not None and append_text(
            self._doc, page, choice.encoder, text, style.origin, style.size, style.color
        ):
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
        selected = []  # (char, span) pairs
        for char, span, horizontal in PdfDocument._page_chars(page):
            if pymupdf.Rect(char["bbox"]).intersects(rect):
                if not horizontal:
                    raise TextEditError("Schräger oder senkrechter Text wird nicht unterstützt.")
                selected.append((char, span))
        selected = [(c, s) for c, s in selected if not c["c"].isspace()] or selected
        if not selected:
            raise TextEditError("Im markierten Bereich ist kein Text.")
        first_char, span = min(selected, key=lambda pair: pair[0]["origin"][0])
        right_edge = max(char["bbox"][2] for char, _ in selected)
        baseline = first_char["origin"][1]
        if any(abs(c["origin"][1] - baseline) > span["size"] / 2 for c, _ in selected):
            raise TextEditError("Bitte nur Text aus einer einzigen Zeile markieren.")
        return TextStyle(
            font=span["font"],
            size=span["size"],
            color=_int_to_color(span["color"]),
            flags=span["flags"],
            origin=tuple(first_char["origin"]),
            width=right_edge - first_char["origin"][0],
        )

    @staticmethod
    def _page_chars(page: pymupdf.Page) -> list[tuple[dict, dict, bool]]:
        """All characters of a page as (char, span, is_horizontal), unrotated coordinates."""
        result = []
        for block in page.get_text("rawdict")["blocks"]:
            for line in block.get("lines", []):
                horizontal = abs(line["dir"][0] - 1) < 1e-3
                for span in line["spans"]:
                    for char in span["chars"]:
                        result.append((char, span, horizontal))
        return result

    @staticmethod
    def _line_tail(page: pymupdf.Page, style: TextStyle) -> pymupdf.Rect | None:
        """Area of the text right of the selection on the same line, if any.

        Stops at a wide gap so that a second column is not dragged along.
        """
        baseline = style.origin[1]
        right_edge = style.origin[0] + style.width
        candidates = sorted(
            (
                char
                for char, _, horizontal in PdfDocument._page_chars(page)
                if horizontal
                and not char["c"].isspace()
                and abs(char["origin"][1] - baseline) < style.size * 0.3
                and char["bbox"][0] >= right_edge - 0.5
            ),
            key=lambda char: char["bbox"][0],
        )
        tail: pymupdf.Rect | None = None
        last_x = right_edge
        for char in candidates:
            if char["bbox"][0] - last_x > style.size * 3:
                break
            bbox = pymupdf.Rect(char["bbox"])
            tail = bbox if tail is None else tail | bbox
            last_x = bbox.x1
        return tail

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

    def _push_undo_snapshot(self) -> bytes:
        data = self._doc.tobytes()
        self._undo_stack.append((self._state_id, data))
        del self._undo_stack[:-MAX_UNDO_STEPS]
        self._redo_stack.clear()
        self._state_id = self._next_state_id
        self._next_state_id += 1
        return data

    def _restore(self, state_id: int, data: bytes) -> None:
        self._doc.close()
        self._doc = pymupdf.open("pdf", data)
        self._state_id = state_id

    # ----- saving ----------------------------------------------------------------

    def save(self) -> None:
        """Save changes back into the original file (incremental update when possible)."""
        try:
            with self._lock:
                self._save_in_place()
                self._saved_state_id = self._state_id
        except PdfSaveError:
            raise
        except Exception as exc:  # PyMuPDF raises several unrelated exception types
            raise PdfSaveError(str(exc)) from exc

    def _save_in_place(self) -> None:
        is_file_backed = bool(self._doc.name) and Path(self._doc.name) == self.path
        if is_file_backed and self._doc.can_save_incrementally():
            self._doc.save(self.path, incremental=True, encryption=pymupdf.PDF_ENCRYPT_KEEP)
            return
        # A full rewrite cannot target an opened file directly, so go via a temp file.
        temp_path = self.path.with_name(self.path.name + ".tmp")
        self._doc.save(temp_path, garbage=3, deflate=True)
        self._doc.close()
        temp_path.replace(self.path)
        self._doc = pymupdf.open(self.path)

    def save_as(self, path: Path) -> None:
        """Write the document to a new file and continue working on that file.

        Existing image and font streams are copied unchanged; only uncompressed streams
        get compressed losslessly (deflate), so the visual result stays identical.
        """
        path = Path(path)
        with self._lock:
            if path.resolve() == self.path.resolve():
                self.save()
                return
            try:
                self._doc.save(path, garbage=3, deflate=True)
                self._doc.close()
                self._doc = pymupdf.open(path)
            except Exception as exc:  # PyMuPDF raises several unrelated exception types
                raise PdfSaveError(str(exc)) from exc
            self.path = path
            self._saved_state_id = self._state_id

    def close(self) -> None:
        with self._lock:
            if not self._doc.is_closed:
                self._doc.close()
