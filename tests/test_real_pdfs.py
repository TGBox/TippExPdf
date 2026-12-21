"""Edits on PDFs produced by an office suite (subset fonts with private encodings)."""

from pathlib import Path

import pymupdf
import pytest

from src.core import Box, PdfDocument
from src.core.fonts import SystemFontIndex

DATA = Path(__file__).parent / "data"


@pytest.fixture
def no_system_fonts(tmp_path: Path) -> SystemFontIndex:
    empty = tmp_path / "no-fonts"
    empty.mkdir()
    return SystemFontIndex([empty])


def open_copy(name: str, tmp_path: Path, fonts: SystemFontIndex) -> PdfDocument:
    path = tmp_path / name
    path.write_bytes((DATA / name).read_bytes())
    return PdfDocument(path, fonts)


def find(document: PdfDocument, *texts: str) -> Box:
    boxes = [next(b for b, w in document.words(0) if w == text) for text in texts]
    result = boxes[0]
    for box in boxes[1:]:
        result = result.union(box)
    return result


def page_words(document: PdfDocument) -> list[str]:
    width, height = document.page_size(0)
    return document.text_in(0, Box(0, 0, width, height)).split()


def pixels(document: PdfDocument) -> tuple[int, int, bytes]:
    page = document.render_page(0, 1.0)
    return page.width, page.stride, page.samples


def changed_rows(before: tuple[int, int, bytes], after: tuple[int, int, bytes]) -> list[int]:
    _, stride, a = before
    _, _, b = after
    return [
        y
        for y in range(len(a) // stride)
        if a[y * stride : (y + 1) * stride] != b[y * stride : (y + 1) * stride]
    ]


def test_replace_reuses_subset_font_exactly(tmp_path: Path, no_system_fonts) -> None:
    document = open_copy("rechnung.pdf", tmp_path, no_system_fonts)
    before = pixels(document)
    line = find(document, "Bitte", "unten")
    result = document.replace_text(0, find(document, "14"), "30")
    # Digits 3 and 0 already exist in the embedded Carlito subset.
    assert result.font.source == "original"
    assert result.font.encoder is not None
    assert "30" in page_words(document) and "14" not in page_words(document)
    # Only the edited line changed on the page.
    rows = changed_rows(before, pixels(document))
    assert rows and line.y0 - 2 <= min(rows) and max(rows) <= line.y1 + 2
    document.close()


def test_replace_in_table_moves_currency_sign(tmp_path: Path, no_system_fonts) -> None:
    document = open_copy("rechnung.pdf", tmp_path, no_system_fonts)
    euro_before = find(document, "380,00").x1
    result = document.replace_text(0, find(document, "380,00"), "1.380,00")
    assert result.font.source == "original"
    assert result.moved_rest_of_line
    words = page_words(document)
    assert words[words.index("1.380,00") + 1] == "€"
    assert find(document, "1.380,00").x1 > euro_before
    document.close()


def test_missing_glyphs_fall_back_to_similar_builtin_font(tmp_path: Path, no_system_fonts) -> None:
    document = open_copy("rechnung.pdf", tmp_path, no_system_fonts)
    result = document.replace_text(0, find(document, "Mustermann"), "Musterfrau-Schmidt")
    assert result.font.source == "fallback"
    assert result.font.display_name == "Helvetica-Bold"  # Carlito Bold is a bold sans font
    assert "Musterfrau-Schmidt" in page_words(document)
    document.close()


def test_remove_iban_keeps_logo_and_other_text(tmp_path: Path, no_system_fonts) -> None:
    document = open_copy("rechnung.pdf", tmp_path, no_system_fonts)
    document.remove_text(0, find(document, "DE12", "90"))
    out = tmp_path / "out.pdf"
    document.save_as(out)
    document.close()
    with pymupdf.open(out) as doc:
        text = doc[0].get_text()
        assert "DE12" not in text and "5678" not in text
        assert "BIC: MUSTDEBBXXX" in text
        assert len(doc[0].get_images()) == 1


def test_move_line_in_office_pdf(tmp_path: Path, no_system_fonts) -> None:
    document = open_copy("rechnung.pdf", tmp_path, no_system_fonts)
    before = find(document, "Kundennummer:")
    document.move_text(0, find(document, "Kundennummer:", "K-4711"), -150, 20)
    after = find(document, "Kundennummer:")
    assert after.x0 == pytest.approx(before.x0 - 150, abs=0.5)
    assert after.y0 == pytest.approx(before.y0 + 20, abs=0.5)
    document.close()


def test_rotated_letter_replace_several_words(tmp_path: Path, no_system_fonts) -> None:
    document = open_copy("brief_quer.pdf", tmp_path, no_system_fonts)
    document.replace_text(0, find(document, "31.", "März", "2027."), "30. Juni 2027.")
    words = page_words(document)
    assert "März" not in words
    assert {"30.", "Juni", "2027."} <= set(words)
    document.close()


def test_saved_office_pdf_reopens_with_same_look(tmp_path: Path, no_system_fonts) -> None:
    document = open_copy("brief.pdf", tmp_path, no_system_fonts)
    document.replace_text(0, find(document, "12345"), "54321")
    edited = pixels(document)
    out = tmp_path / "out.pdf"
    document.save_as(out)
    document.close()
    reopened = PdfDocument(out, no_system_fonts)
    assert pixels(reopened) == edited
    assert "54321" in page_words(reopened)
    reopened.close()
