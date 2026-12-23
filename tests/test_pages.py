"""Rotating, deleting, moving and inserting pages."""

from pathlib import Path

import pymupdf
import pytest

from src.core import PageEditError, PdfDocument, PdfOpenError
from tests.helpers import make_pdf


@pytest.fixture
def document(tmp_path: Path):
    path = tmp_path / "pages.pdf"
    doc = pymupdf.open()
    for number in range(1, 6):
        doc.new_page(width=595, height=842).insert_text((72, 100), f"S{number}")
    doc.set_toc([[1, f"Kapitel {number}", number] for number in range(1, 6)])
    doc.save(path)
    doc.close()
    document = PdfDocument(path)
    yield document
    document.close()


def order(document: PdfDocument) -> str:
    return "".join(document.words(i)[0][1].removeprefix("S") for i in range(document.page_count))


def test_rotate_pages_adds_to_existing_rotation(document: PdfDocument) -> None:
    document.rotate_pages([1, 2], 90)
    document.rotate_pages([2], 90)
    assert [document.page_size(i)[0] for i in range(4)] == [595, 842, 595, 595]
    document.rotate_pages([1], -90)
    assert document.page_size(1) == (595, 842)
    document.undo()
    assert document.page_size(1) == (842, 595)


def test_delete_pages(document: PdfDocument) -> None:
    document.delete_pages([0, 3])
    assert order(document) == "235"
    document.undo()
    assert order(document) == "12345"
    with pytest.raises(PageEditError):
        document.delete_pages(range(5))
    assert document.page_count == 5


@pytest.mark.parametrize(
    ("indices", "target", "expected", "new_indices"),
    [
        ([0], 2, "21345", [1]),
        ([3, 1], 0, "24135", [0, 1]),
        ([0, 2], 5, "24513", [3, 4]),
        ([1, 2], 2, "12345", [1, 2]),
    ],
)
def test_move_pages(document: PdfDocument, indices, target, expected, new_indices) -> None:
    assert document.move_pages(indices, target) == new_indices
    assert order(document) == expected
    assert document.is_modified == (expected != "12345")


def test_bookmarks_follow_their_pages(document: PdfDocument, tmp_path: Path) -> None:
    document.move_pages([4], 0)
    out = tmp_path / "out.pdf"
    document.save_as(out)
    with pymupdf.open(out) as doc:
        assert [(title, page) for _, title, page in doc.get_toc()] == [
            ("Kapitel 1", 2),
            ("Kapitel 2", 3),
            ("Kapitel 3", 4),
            ("Kapitel 4", 5),
            ("Kapitel 5", 1),
        ]


def test_insert_several_pdfs_is_one_undo_step(document: PdfDocument, tmp_path: Path) -> None:
    a = make_pdf(tmp_path / "a.pdf", pages=2, text="SA")
    b = make_pdf(tmp_path / "b.pdf", pages=1, text="SB")
    assert document.insert_pdfs([a, b], 1) == 3
    assert order(document) == "1AAB2345"
    document.undo()
    assert order(document) == "12345"


def test_insert_keeps_appearance(document: PdfDocument) -> None:
    source_path = Path(__file__).parent / "data" / "rechnung.pdf"
    source = PdfDocument(source_path)
    document.insert_pdfs([source_path], 5)
    assert document.render_page(5, 1.0) == source.render_page(0, 1.0)
    source.close()


def test_insert_broken_file_changes_nothing(document: PdfDocument, tmp_path: Path) -> None:
    good = make_pdf(tmp_path / "a.pdf")
    bad = tmp_path / "bad.pdf"
    bad.write_text("kein PDF")
    with pytest.raises(PdfOpenError):
        document.insert_pdfs([good, bad], 0)
    assert document.page_count == 5 and not document.is_modified


def test_rendering_a_deleted_page_returns_none(document: PdfDocument) -> None:
    document.delete_pages([4])
    assert document.render_page(4, 1.0) is None


def test_undo_memory_is_limited(document: PdfDocument, monkeypatch) -> None:
    from src.core import pdf_document

    size = len(document._doc.tobytes())
    monkeypatch.setattr(pdf_document, "MAX_UNDO_BYTES", int(size * 5.5))
    for _ in range(10):
        document.rotate_pages([0], 90)
    assert len(document._undo_stack) == 5
    # Even for huge files a few steps are always possible.
    monkeypatch.setattr(pdf_document, "MAX_UNDO_BYTES", 1)
    document.rotate_pages([0], 90)
    assert len(document._undo_stack) == pdf_document.MIN_UNDO_STEPS
