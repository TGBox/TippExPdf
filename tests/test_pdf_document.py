from pathlib import Path

import pymupdf
import pytest

from src.core import Box, PdfDocument, PdfOpenError
from tests.helpers import make_pdf


def test_open_reads_page_count_and_size(sample_pdf: Path) -> None:
    document = PdfDocument(sample_pdf)
    assert document.page_count == 3
    assert document.page_size(0) == (595, 842)
    document.close()


def test_render_page_scales_with_zoom(sample_pdf: Path) -> None:
    document = PdfDocument(sample_pdf)
    page = document.render_page(0, 0.5)
    assert page is not None
    assert (page.width, page.height) == (298, 421)
    assert len(page.samples) == page.stride * page.height
    document.close()


def test_render_after_close_returns_none(sample_pdf: Path) -> None:
    document = PdfDocument(sample_pdf)
    document.close()
    assert document.render_page(0, 1.0) is None


def test_open_rejects_non_pdf(tmp_path: Path) -> None:
    text_file = tmp_path / "note.txt"
    text_file.write_text("kein PDF")
    with pytest.raises(PdfOpenError):
        PdfDocument(text_file)


def test_open_rejects_missing_file(tmp_path: Path) -> None:
    with pytest.raises(PdfOpenError):
        PdfDocument(tmp_path / "missing.pdf")


def test_save_as_keeps_page_appearance(sample_pdf: Path, tmp_path: Path) -> None:
    target = tmp_path / "copy.pdf"
    document = PdfDocument(sample_pdf)
    document.save_as(target)
    document.close()

    original, copy = pymupdf.open(sample_pdf), pymupdf.open(target)
    assert copy.page_count == original.page_count
    for before, after in zip(original, copy, strict=True):
        assert before.get_pixmap().samples == after.get_pixmap().samples
        assert before.get_text() == after.get_text()


def test_save_as_same_path_saves_in_place(sample_pdf: Path) -> None:
    document = PdfDocument(sample_pdf)
    document.save_as(sample_pdf)
    assert document.page_count == 3
    document.close()


def test_save_in_place_keeps_document_usable(sample_pdf: Path) -> None:
    document = PdfDocument(sample_pdf)
    document.save()
    assert document.page_count == 3
    assert document.render_page(2, 0.25) is not None
    document.close()


def find_word(document: PdfDocument, page: int, text: str) -> Box:
    return next(box for box, word in document.words(page) if word == text)


def page_text(path: Path, page: int = 0) -> str:
    with pymupdf.open(path) as doc:
        return doc[page].get_text()


def test_remove_text_deletes_only_the_marked_word(tmp_path: Path) -> None:
    path = make_pdf(tmp_path / "words.pdf", pages=1, text="Hallo geheim Welt")
    document = PdfDocument(path)
    document.remove_text(0, find_word(document, 0, "geheim"))
    out = tmp_path / "out.pdf"
    document.save_as(out)
    document.close()
    assert page_text(out).split() == ["Hallo", "Welt"]


def test_cover_area_paints_over_but_keeps_text(tmp_path: Path) -> None:
    path = make_pdf(tmp_path / "words.pdf", pages=1, text="Hallo geheim Welt")
    document = PdfDocument(path)
    box = find_word(document, 0, "geheim")
    document.cover_area(0, box, (0.0, 0.0, 0.0))
    page = document.render_page(0, 1.0)
    center = (int((box.y0 + box.y1) / 2) * page.stride) + int((box.x0 + box.x1) / 2) * 3
    assert page.samples[center : center + 3] == b"\x00\x00\x00"
    assert "geheim" in document.text_in(0, Box(0, 0, 595, 842))
    document.close()


def test_edits_on_rotated_page_hit_the_displayed_word(tmp_path: Path) -> None:
    path = make_pdf(tmp_path / "rotated.pdf", pages=1, text="Hallo geheim Welt", rotation=90)
    document = PdfDocument(path)
    assert document.page_size(0) == (842, 595)
    box = find_word(document, 0, "geheim")
    assert box.x0 > 595 / 2  # on a 90 degree page, the text runs down the right side
    document.remove_text(0, box)
    assert document.text_in(0, Box(0, 0, 842, 595)).split() == ["Hallo", "Welt"]
    document.close()


def test_snap_to_text_returns_touched_words(tmp_path: Path) -> None:
    path = make_pdf(tmp_path / "words.pdf", pages=1, text="Hallo geheim Welt")
    document = PdfDocument(path)
    word = find_word(document, 0, "geheim")
    center = Box(
        (word.x0 + word.x1) / 2, (word.y0 + word.y1) / 2, (word.x0 + word.x1) / 2 + 1, word.y1
    )
    assert document.snap_to_text(0, center) == word
    assert document.snap_to_text(0, Box(0, 500, 10, 510)) is None
    document.close()


def test_undo_and_redo_restore_states(tmp_path: Path) -> None:
    path = make_pdf(tmp_path / "words.pdf", pages=1, text="Hallo geheim Welt")
    document = PdfDocument(path)
    everything = Box(0, 0, 595, 842)
    assert not document.is_modified and not document.can_undo

    document.remove_text(0, find_word(document, 0, "geheim"))
    document.remove_text(0, find_word(document, 0, "Welt"))
    assert document.is_modified
    assert document.text_in(0, everything) == "Hallo"

    document.undo()
    assert document.text_in(0, everything) == "Hallo Welt"
    document.undo()
    assert document.text_in(0, everything) == "Hallo geheim Welt"
    assert not document.is_modified and not document.can_undo

    document.redo()
    assert document.text_in(0, everything) == "Hallo Welt"
    assert document.can_redo
    document.close()


def test_new_edit_clears_redo(tmp_path: Path) -> None:
    path = make_pdf(tmp_path / "words.pdf", pages=1, text="Hallo geheim Welt")
    document = PdfDocument(path)
    document.remove_text(0, find_word(document, 0, "geheim"))
    document.undo()
    document.cover_area(0, Box(0, 0, 10, 10), (1.0, 1.0, 1.0))
    assert not document.can_redo
    document.close()


def test_save_after_undo_writes_original_file(tmp_path: Path) -> None:
    path = make_pdf(tmp_path / "words.pdf", pages=1, text="Hallo geheim Welt")
    document = PdfDocument(path)
    document.remove_text(0, find_word(document, 0, "geheim"))
    document.save()
    assert not document.is_modified
    assert "geheim" not in page_text(path)

    document.undo()
    assert document.is_modified
    document.save()
    document.close()
    assert "geheim" in page_text(path)


def test_remove_text_keeps_images(tmp_path: Path) -> None:
    path = make_pdf(tmp_path / "image.pdf", pages=1, text="Hallo geheim Welt")
    with pymupdf.open(path) as doc:
        pixmap = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 20, 20), False)
        pixmap.set_rect(pixmap.irect, (255, 0, 0))
        doc[0].insert_image(pymupdf.Rect(60, 60, 400, 120), pixmap=pixmap)
        doc.saveIncr()
    document = PdfDocument(path)
    document.remove_text(0, find_word(document, 0, "geheim"))
    out = tmp_path / "out.pdf"
    document.save_as(out)
    document.close()
    with pymupdf.open(out) as doc:
        assert len(doc[0].get_images()) == 1
