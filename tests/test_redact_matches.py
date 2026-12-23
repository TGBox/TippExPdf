"""Redacting search results and parts of words, with bars or random symbols."""

from pathlib import Path

import pymupdf
import pytest

from src.core import Box, PdfDocument
from src.core.symbols import SYMBOLS
from tests.test_redaction import assert_gone, texts

LINES = ("Die Herausforderung der Zeit", "oder fjord kleiner Räder", "Ende")
BEFORE = ["Die", "Herausforderung", "der", "Zeit", "oder", "fjord", "kleiner", "Räder", "Ende"]
WITHOUT_DER = ["Die", "Herausfor", "ung", "Zeit", "o", "fjord", "kleiner", "Rä", "Ende"]


def make(path: Path, *lines: str, font: str = "helv", rotation: int = 0) -> PdfDocument:
    with pymupdf.open() as doc:
        page = doc.new_page(width=400, height=300)
        for number, line in enumerate(lines):
            # Tightly set, so that the character boxes of the lines overlap.
            page.insert_text((72, 100 + 12 * number), line, fontname=font, fontsize=12)
        page.set_rotation(rotation)
        doc.save(path)
    return PdfDocument(path)


def pixels(document: PdfDocument) -> bytes:
    return document.render_page(0, 300 / 72).samples


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize("font", ["helv", "tiit", "hebo", "cour"])
def test_bars_hide_the_match_and_keep_the_rest(tmp_path: Path, font: str, rotation: int) -> None:
    document = make(tmp_path / "a.pdf", *LINES, font=font, rotation=rotation)
    plain = pixels(document)
    assert document.redact_all("der").count == 4
    shown = pixels(document)
    # Without the characters, the picture is the same. So nothing of them sticks out.
    bare = make(tmp_path / "bare.pdf", *LINES, font=font, rotation=rotation)
    for _ in range(4):
        bare.remove_text(0, bare.search_page(0, "der")[0].target)
    empty = pixels(bare)
    bare.close()
    kept = changed = 0
    for old, new, without in zip(plain, shown, empty, strict=True):
        assert new == 0 or abs(new - without) <= 16  # rounding errors
        kept += new == old != 255
        changed += new != old
    assert kept and changed

    document.save_as(tmp_path / "out.pdf")
    assert sorted(texts(document, 0)) == sorted(WITHOUT_DER)
    document.close()


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize("font", ["helv", "tiit", "hebo", "cour"])
def test_symbols_replace_the_match(tmp_path: Path, font: str, rotation: int) -> None:
    document = make(tmp_path / "a.pdf", *LINES, font=font, rotation=rotation)
    result = document.redact_all("der", symbols=True)
    assert (result.count, result.bars) == (4, 0)
    assert document.has_pending_redactions
    document.save_as(tmp_path / "out.pdf")
    with pymupdf.open(tmp_path / "out.pdf") as doc:
        words = doc[0].get_text().split()  # in the order of the file, as programs copy it
    assert len(words) == len(BEFORE)
    for old, new in zip(BEFORE, words, strict=True):
        start, found, end = old.partition("der")
        assert new.startswith(start) and new.endswith(end)
        middle = new[len(start) : len(new) - len(end)]
        assert bool(middle) == bool(found)
        assert set(middle) <= set(SYMBOLS)
    document.close()


def test_symbols_on_both_sides_of_a_letter_stay_in_order(tmp_path: Path) -> None:
    document = make(tmp_path / "a.pdf", "Bitte wenden Sie sich")
    document.redact_all("en", symbols=True)
    document.save_as(tmp_path / "out.pdf")
    with pymupdf.open(tmp_path / "out.pdf") as doc:
        (_, word, *rest) = doc[0].get_text().split()
    assert word.strip(SYMBOLS)[0] == "w" and word.strip(SYMBOLS)[-1] == "d"
    assert word[-1] in SYMBOLS and rest == ["Sie", "sich"]
    document.close()


@pytest.mark.parametrize("symbols", [False, True])
def test_matches_are_gone_from_the_file(tmp_path: Path, symbols: bool) -> None:
    document = make(tmp_path / "a.pdf", "Der Geheimrat kommt", "Ungeheimratlich")
    document.redact_all("heimra", symbols=symbols)
    document.save_as(tmp_path / "out.pdf")
    assert_gone(tmp_path / "out.pdf", "heimra", "Geheimrat")
    assert not document.can_undo
    found = texts(document, 0)
    assert "Der" in found and "kommt" in found
    document.close()


@pytest.mark.parametrize("symbols", [False, True])
def test_redacted_matches_are_not_found_again(tmp_path: Path, symbols: bool) -> None:
    document = make(tmp_path / "a.pdf", *LINES)
    first, second, *_ = document.search_page(0, "der")
    document.redact_match(first, symbols)
    left = document.search_page(0, "der")
    assert len(left) == 3
    assert left[0].box.x0 == pytest.approx(second.box.x0, abs=0.01)
    assert document.redact_all("der", symbols=symbols).count == 3
    assert document.redact_all("der", symbols=symbols).count == 0
    document.undo()
    assert len(document.search_page(0, "der")) == 3
    document.undo()
    assert len(document.search_page(0, "der")) == 4
    assert not document.can_undo and not document.has_pending_redactions
    document.close()


@pytest.mark.parametrize("font", ["tiit", "cour"])
def test_parts_of_words_on_an_already_redacted_page(tmp_path: Path, font: str) -> None:
    """The text is part of the picture now, so its layer has to lie exactly on it."""
    document = make(tmp_path / "a.pdf", *LINES, font=font)
    places = [match.box for match in document.search_page(0, "der")]
    document.redact_all("Ende")
    document.save_as(tmp_path / "one.pdf")
    again = [match.box for match in document.search_page(0, "der")]
    for old, new in zip(places, again, strict=True):
        assert (new.x0, new.x1) == pytest.approx((old.x0, old.x1), abs=0.2)
    # Symbols would have to be drawn over the picture, so there are bars.
    result = document.redact_all("der", symbols=True)
    assert (result.count, result.bars) == (4, 4)
    document.save_as(tmp_path / "two.pdf")
    assert sorted(texts(document, 0)) == sorted(WITHOUT_DER[:-1])
    document.close()


def test_symbols_are_not_used_for_pictures(tmp_path: Path) -> None:
    source = tmp_path / "scan.pdf"
    with pymupdf.open() as printed, pymupdf.open() as doc:
        paper = printed.new_page()
        paper.insert_text((72, 100), "Geheimrat", fontsize=14)
        page = doc.new_page()
        page.insert_image(page.rect, pixmap=paper.get_pixmap(dpi=100))
        page.insert_text((72, 100), "Geheimrat", fontsize=14, render_mode=3)
        page.insert_text((72, 200), "Digital", fontsize=14)
        doc.save(source)
    document = PdfDocument(source)
    assert document.redact_all("heimr", symbols=True).bars == 1
    assert document.mark_for_redaction(0, Box(300, 300, 350, 350), symbols=True).bars == 1
    assert document.redact_all("Digital", symbols=True).bars == 0
    document.close()


def test_visible_text_on_a_picture_of_the_same_text(tmp_path: Path) -> None:
    source = tmp_path / "scan.pdf"
    with pymupdf.open() as printed, pymupdf.open() as doc:
        paper = printed.new_page()
        paper.insert_text((72, 100), "Geheimrat", fontsize=14)
        page = doc.new_page()
        page.insert_image(page.rect, pixmap=paper.get_pixmap(dpi=100))
        page.insert_text((72, 100), "Geheimrat", fontsize=14)
        doc.save(source)
    document = PdfDocument(source)
    assert document.redact_all("heimr", symbols=True).bars == 1
    document.close()


def test_symbols_in_vertical_text(tmp_path: Path) -> None:
    source, target = tmp_path / "v.pdf", tmp_path / "out.pdf"
    with pymupdf.open() as doc:
        for number, angle in enumerate((90, 180, 270)):
            doc.new_page().insert_text((200, 300), "Herausforderung", rotate=angle)
            assert doc[number].get_text().strip() == "Herausforderung"
        doc.save(source)
    document = PdfDocument(source)
    places = [document.search_page(page, "der")[0].box for page in range(3)]
    result = document.redact_all("der", symbols=True)
    assert (result.count, result.bars) == (3, 0)
    for page, old in enumerate(places):
        (new,) = (box for box, text in document.words(page) if set(text) & set(SYMBOLS))
        # The symbols may be joined with the rest of the word, but they are at its place.
        assert new.intersects(old)
    document.save_as(target)
    for page in range(3):
        (word,) = texts(document, page)
        assert word.startswith("Herausfor") and word.endswith("ung") and "der" not in word
    document.close()


def test_hidden_text_next_to_a_bar_is_not_kept(tmp_path: Path) -> None:
    source = tmp_path / "in.pdf"
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((72, 100), "Verdeckt", fontsize=14)
        page.draw_rect((60, 80, 300, 110), color=None, fill=(1, 1, 0))
        doc.save(source)
    document = PdfDocument(source)
    (match,) = document.search_page(0, "de")
    document.redact_match(match)
    document.save_as(tmp_path / "out.pdf")
    assert texts(document, 0) == []
    document.close()
