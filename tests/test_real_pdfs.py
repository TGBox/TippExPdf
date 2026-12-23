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


def positions(document: PdfDocument) -> dict[str, list[tuple[float, float]]]:
    """Left and right edges of every word, by text."""
    result: dict[str, list[tuple[float, float]]] = {}
    for box, text in document.words(0):
        result.setdefault(text, []).append((box.x0, box.x1))
    return result


@pytest.mark.parametrize(
    ("old", "new"),
    [("95,00", "2.395,00"), ("380,00", "1.380,00"), ("1.050,00", "50,00"), ("250,00", "9,00")],
)
def test_amounts_in_tables_stay_right_aligned(
    tmp_path: Path, no_system_fonts, old: str, new: str
) -> None:
    document = open_copy("rechnung.pdf", tmp_path, no_system_fonts)
    before = positions(document)
    right_edge = before[old][0][1]
    result = document.replace_text(0, find(document, old), new)
    assert result.font.source == "original"
    assert result.right_aligned and not result.overlaps
    after = positions(document)
    assert after[new][0][1] == pytest.approx(right_edge, abs=0.3)
    # Currency signs and the other columns do not move at all.
    before[old].pop(0)
    after[new].pop(0)
    for word, edges in before.items():
        for edge, other in zip(sorted(edges), sorted(after.get(word, [])), strict=True):
            assert edge == pytest.approx(other, abs=0.05), word
    document.close()


def test_currency_after_right_aligned_amount_grows_left(tmp_path: Path, no_system_fonts) -> None:
    document = open_copy("rechnung.pdf", tmp_path, no_system_fonts)
    amount = find(document, "1.050,00")
    euro = max(box.x1 for box, text in document.words(0) if text == "€")
    sign = next(b for b, t in document.words(0) if t == "€" and abs(b.y0 - amount.y0) < 1)
    result = document.replace_text(0, sign, "€ €")
    assert result.right_aligned and result.moved_rest_of_line
    moved = find(document, "1.050,00")
    assert moved.x0 < amount.x0 - 3
    ends = [b.x1 for b, t in document.words(0) if t == "€" and abs(b.y0 - amount.y0) < 1]
    assert max(ends) == pytest.approx(euro, abs=0.3)
    document.close()


def test_running_text_still_grows_to_the_right(tmp_path: Path, no_system_fonts) -> None:
    document = open_copy("rechnung.pdf", tmp_path, no_system_fonts)
    start = find(document, "innerhalb").x0
    result = document.replace_text(0, find(document, "14"), "300")
    assert result.moved_rest_of_line and not result.right_aligned
    assert find(document, "innerhalb").x0 == pytest.approx(start, abs=0.05)
    document.close()


def test_replace_all_in_office_pdf(tmp_path: Path, no_system_fonts) -> None:
    document = open_copy("rechnung.pdf", tmp_path, no_system_fonts)
    count = len(document.search_page(0, "rechnung"))
    result = document.replace_all("rechnung", "Rechnung")
    assert result.replaced == count >= 3 and result.skipped == 0
    assert document.search_page(0, "Rechnungsdatum", match_case=True)
    out = tmp_path / "out.pdf"
    document.save_as(out)
    # Moving the rest of a line must not store the fonts again and again.
    assert out.stat().st_size < 2 * (DATA / "rechnung.pdf").stat().st_size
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
