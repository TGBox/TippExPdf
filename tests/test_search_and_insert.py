"""Searching, replacing all matches, new text and changed styles."""

from pathlib import Path

import pymupdf
import pytest

from src.core import Box, PdfDocument, TextEditError
from src.core.fonts import SystemFontIndex


@pytest.fixture
def fonts(tmp_path: Path) -> SystemFontIndex:
    folder = tmp_path / "fonts"
    folder.mkdir()
    (folder / "test.ttf").write_bytes(pymupdf.Font("tibo").buffer)
    return SystemFontIndex([folder])


def make(path: Path, fonts: SystemFontIndex, *lines: str, rotation: int = 0) -> PdfDocument:
    doc = pymupdf.open()
    for _ in range(2):
        page = doc.new_page(width=595, height=842)
        for number, line in enumerate(lines):
            page.insert_text((72, 100 + 14 * number), line, fontsize=12)
        page.set_rotation(rotation)
    doc.save(path)
    doc.close()
    return PdfDocument(path, fonts)


def text(document: PdfDocument, index: int = 0) -> str:
    width, height = document.page_size(index)
    return document.text_in(index, Box(0, 0, width, height))


def span(document: PdfDocument, content: str) -> dict:
    with pymupdf.open("pdf", document._doc.tobytes()) as doc:
        return next(
            s
            for block in doc[0].get_text("dict")["blocks"]
            for line in block["lines"]
            for s in line["spans"]
            if content in s["text"]
        )


@pytest.mark.parametrize("rotation", [0, 90, 270])
def test_search_finds_parts_of_words(tmp_path: Path, fonts, rotation: int) -> None:
    document = make(tmp_path / "a.pdf", fonts, "Das Haus, haushoch", "Zeile", rotation=rotation)
    assert len(document.search_page(0, "haus")) == 2
    (match,) = document.search_page(1, "Haus", match_case=True)
    assert match.page == 1
    assert document.text_in(1, match.target) == "Haus,"
    assert document.search_page(0, "das haus")
    assert not document.search_page(0, "fehlt")
    assert not document.search_page(0, "")
    document.close()


def test_replace_match_keeps_neighboring_characters(tmp_path: Path, fonts) -> None:
    # Tightly set lines, so that the character boxes of the lines overlap.
    document = make(tmp_path / "a.pdf", fonts, "AVAVAV oben", "xAVx Haustür mitte", "Haus unten")
    (match, _) = document.search_page(0, "haus")
    document.replace_text(0, match.target, "Garten")
    assert text(document) == "AVAVAV oben xAVx Gartentür mitte Haus unten"
    # Edited text can be found again, also together with its unedited surroundings.
    assert document.search_page(0, "gartentür mitte")
    document.close()


@pytest.mark.parametrize("rotation", [0, 90])
def test_edits_in_tight_lines_keep_neighboring_lines(tmp_path: Path, fonts, rotation) -> None:
    lines = ("Zeile eins oben links", "Zeile zwei mitte Text", "Zeile drei unten rechts")
    document = make(tmp_path / "a.pdf", fonts, *lines, rotation=rotation)
    middle = next(b for b, w in document.words(0) if w == "zwei")
    before = sorted(text(document).split())

    def remaining() -> list[str]:
        return sorted(text(document).split())

    document.remove_text(0, middle)
    assert remaining() == sorted(w for w in before if w != "zwei")
    document.undo()
    document.move_text(0, middle, -100, 200)
    assert remaining() == before
    document.undo()
    document.replace_text(0, middle, "zweihundert")
    assert remaining() == sorted([w for w in before if w != "zwei"] + ["zweihundert"])
    document.close()


def test_footnote_number_moves_with_the_line(tmp_path: Path, fonts) -> None:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 100), "Wort Ende", fontsize=12)
    end = page.get_text("words")[-1][2]
    page.insert_text((end + 0.5, 95), "7", fontsize=7)
    doc.save(tmp_path / "f.pdf")
    document = PdfDocument(tmp_path / "f.pdf", fonts)

    def left(content: str) -> float:
        return document.search_page(0, content)[0].box.x0

    distance = left("7") - left("Ende")
    document.replace_text(0, document.search_page(0, "Wort")[0].target, "Wortgruppe")
    assert left("7") - left("Ende") == pytest.approx(distance, abs=0.1)
    document.close()


def test_replace_all_when_new_text_contains_the_query(tmp_path: Path, fonts) -> None:
    document = make(tmp_path / "a.pdf", fonts, "ab ab xaby", "ab")
    result = document.replace_all("ab", "abab")
    assert (result.replaced, result.skipped) == (8, 0)
    assert text(document, 0) == text(document, 1) == "abab abab xababy abab"
    document.undo()
    assert text(document, 0) == "ab ab xaby ab"
    assert not document.can_undo
    document.close()


def test_replace_all_without_match_is_no_change(tmp_path: Path, fonts) -> None:
    document = make(tmp_path / "a.pdf", fonts, "ab")
    assert document.replace_all("fehlt", "x").replaced == 0
    assert not document.is_modified
    document.close()


def test_vertical_text_is_found_but_not_replaced(tmp_path: Path, fonts) -> None:
    doc = pymupdf.open()
    doc.new_page().insert_text((200, 300), "senkrecht", rotate=90)
    doc.save(tmp_path / "v.pdf")
    document = PdfDocument(tmp_path / "v.pdf", fonts)
    assert len(document.search_page(0, "recht")) == 1
    result = document.replace_all("recht", "links")
    assert (result.replaced, result.skipped) == (0, 1)
    assert not document.is_modified
    document.close()


def test_replace_with_other_style(tmp_path: Path, fonts) -> None:
    document = make(tmp_path / "a.pdf", fonts, "Hallo Welt heute")
    box = next(b for b, w in document.words(0) if w == "Welt")
    result = document.replace_text(0, box, "Welt", font="Courier Fett", size=20, color=(1, 0, 0))
    assert result.font.source == "builtin"
    new = span(document, "Welt")
    assert new["size"] == pytest.approx(20)
    assert new["color"] == 0xFF0000
    assert new["origin"][1] == pytest.approx(100)
    assert "Mono" in new["font"] or "Cour" in new["font"]
    assert sorted(text(document).split()) == ["Hallo", "Welt", "heute"]
    document.close()


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_insert_text_is_upright_as_displayed(tmp_path: Path, fonts, rotation: int) -> None:
    document = make(tmp_path / "a.pdf", fonts, "Hallo", rotation=rotation)
    choice = document.insert_text(0, 100, 400, "Neu €\nZwei", "Helvetica", 12, (0, 0, 1))
    assert choice.source == "builtin"
    boxes = {w: b for b, w in document.words(0)}
    assert boxes["Neu"].x0 == pytest.approx(100, abs=1)
    assert boxes["Neu"].y0 < 400 < boxes["Neu"].y1
    assert boxes["Zwei"].y0 > boxes["Neu"].y0 + 10
    assert "€" in boxes
    document.undo()
    assert text(document) == "Hallo"
    document.close()


def test_insert_with_installed_font(tmp_path: Path, fonts) -> None:
    document = make(tmp_path / "a.pdf", fonts, "Hallo")
    (name,) = document.available_fonts()[12:]
    assert document.insert_text(0, 100, 400, "Neu", name, 12, (0, 0, 0)).source == "system"
    # Characters that the font does not have.
    assert document.insert_text(0, 100, 500, "漢字", name, 12, (0, 0, 0)).source == "fallback"
    assert "漢字" in text(document)
    with pytest.raises(TextEditError):
        document.insert_text(0, 100, 400, " ", name, 12, (0, 0, 0))
    document.close()
