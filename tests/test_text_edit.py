from pathlib import Path

import pymupdf
import pytest

from src.core import Box, PdfDocument, TextEditError
from src.core.fonts import SystemFontIndex, base14_font, normalize_font_name


def make_font_pdf(path: Path, *, rotation: int = 0) -> Path:
    """PDF with 'Betrag 120 Euro' in an embedded Times font, blue, 14 pt."""
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_font(fontname="T", fontbuffer=pymupdf.Font("tiro").buffer)
    page.insert_text((72, 100), "Betrag 120 Euro", fontname="T", fontsize=14, color=(0, 0, 1))
    page.insert_text((72, 140), "Zweite Zeile", fontname="T", fontsize=14)
    page.set_rotation(rotation)
    doc.save(path)
    doc.close()
    return path


def word(document: PdfDocument, text: str) -> Box:
    return next(box for box, w in document.words(0) if w == text)


def spans(document: PdfDocument, text: str) -> list[dict]:
    with pymupdf.open("pdf", document._doc.tobytes()) as doc:
        return [
            span
            for block in doc[0].get_text("dict")["blocks"]
            for line in block["lines"]
            for span in line["spans"]
            if text in span["text"]
        ]


@pytest.fixture
def no_system_fonts(tmp_path: Path) -> SystemFontIndex:
    empty = tmp_path / "no-fonts"
    empty.mkdir()
    return SystemFontIndex([empty])


def test_replace_uses_embedded_font_size_color_and_baseline(
    tmp_path: Path, no_system_fonts: SystemFontIndex
) -> None:
    document = PdfDocument(make_font_pdf(tmp_path / "a.pdf"), no_system_fonts)
    result = document.replace_text(0, word(document, "120"), "250")
    assert result.font.source == "original"
    assert document.text_in(0, Box(0, 0, 595, 120)) == "Betrag 250 Euro"
    (span,) = spans(document, "250")
    assert span["size"] == pytest.approx(14)
    assert span["color"] == 0x0000FF
    assert span["origin"][1] == pytest.approx(100)
    document.close()


def test_missing_glyphs_use_installed_font_with_same_name(tmp_path: Path) -> None:
    # The embedded font (NimbusRoman) has no CJK glyphs; the "installed" one here does.
    fonts = tmp_path / "fonts"
    fonts.mkdir()
    (fonts / "NimbusRoman-Regular.ttf").write_bytes(pymupdf.Font("cjk").buffer)
    document = PdfDocument(make_font_pdf(tmp_path / "a.pdf"), SystemFontIndex([fonts]))
    result = document.replace_text(0, word(document, "120"), "漢字")
    assert result.font.source == "system"
    assert "漢字" in document.text_in(0, Box(0, 0, 595, 120))
    document.close()


def test_missing_glyphs_without_installed_font_use_builtin_fallback(
    tmp_path: Path, no_system_fonts: SystemFontIndex
) -> None:
    document = PdfDocument(make_font_pdf(tmp_path / "a.pdf"), no_system_fonts)
    result = document.replace_text(0, word(document, "120"), "漢字")
    assert result.font.source == "fallback"
    assert "漢字" in document.text_in(0, Box(0, 0, 595, 120))
    document.close()


def char_x(document: PdfDocument, text: str) -> float:
    return word(document, text).x0


def test_longer_text_moves_rest_of_line_right(
    tmp_path: Path, no_system_fonts: SystemFontIndex
) -> None:
    document = PdfDocument(make_font_pdf(tmp_path / "a.pdf"), no_system_fonts)
    gap_before = char_x(document, "Euro") - word(document, "120").x1
    result = document.replace_text(0, word(document, "120"), "1.250,99 €")
    assert result.moved_rest_of_line
    assert document.text_in(0, Box(0, 0, 595, 120)) == "Betrag 1.250,99 € Euro"
    gap_after = char_x(document, "Euro") - word(document, "€").x1
    assert gap_after == pytest.approx(gap_before, abs=0.5)
    document.close()


def test_shorter_text_moves_rest_of_line_left(
    tmp_path: Path, no_system_fonts: SystemFontIndex
) -> None:
    document = PdfDocument(make_font_pdf(tmp_path / "a.pdf"), no_system_fonts)
    gap_before = char_x(document, "120") - word(document, "Betrag").x1
    document.replace_text(0, word(document, "Betrag"), "Summe")
    gap_after = char_x(document, "120") - word(document, "Summe").x1
    assert gap_after == pytest.approx(gap_before, abs=0.5)
    assert document.text_in(0, Box(0, 0, 595, 120)) == "Summe 120 Euro"
    # The second line is untouched.
    assert char_x(document, "Zweite") == pytest.approx(72, abs=0.5)
    document.close()


def test_move_text_keeps_glyphs_and_moves_position(
    tmp_path: Path, no_system_fonts: SystemFontIndex
) -> None:
    document = PdfDocument(make_font_pdf(tmp_path / "a.pdf"), no_system_fonts)
    before = word(document, "Euro")
    moved = document.move_text(0, before, 30, 200)
    after = word(document, "Euro")
    assert after.x0 == pytest.approx(before.x0 + 30, abs=0.5)
    assert after.y0 == pytest.approx(before.y0 + 200, abs=0.5)
    assert moved.x0 == pytest.approx(after.x0, abs=1)
    assert document.text_in(0, Box(0, 0, 595, 120)) == "Betrag 120"
    document.close()


def test_moved_copy_contains_no_hidden_text(
    tmp_path: Path, no_system_fonts: SystemFontIndex
) -> None:
    document = PdfDocument(make_font_pdf(tmp_path / "a.pdf"), no_system_fonts)
    document.move_text(0, word(document, "Euro"), 0, 300)
    out = tmp_path / "out.pdf"
    document.save_as(out)
    document.close()
    with pymupdf.open(out) as doc:
        # Extract every content stream including form XObjects: "Betrag" must exist once.
        doc[0].clean_contents()
        assert doc[0].get_text().split().count("Betrag") == 1
        streams = b"".join(
            doc.xref_stream(xref) or b""
            for xref in range(1, doc.xref_length())
            if doc.xref_is_stream(xref)
        )
    # The text-only stamp must not carry the other words or images along.
    assert streams.count(b"Zweite") == 0  # text is hex/CID encoded, but never in plain form
    with pymupdf.open(out) as doc:
        forms = [
            x for x in range(1, doc.xref_length()) if doc.xref_get_key(x, "Subtype")[1] == "/Form"
        ]
        assert forms
        for xref in forms:
            assert len(doc.xref_stream(xref)) < 400


def test_moved_text_can_still_be_deleted(tmp_path: Path, no_system_fonts: SystemFontIndex) -> None:
    document = PdfDocument(make_font_pdf(tmp_path / "a.pdf"), no_system_fonts)
    document.move_text(0, word(document, "Euro"), 0, 300)
    document.remove_text(0, word(document, "Euro"))
    assert "Euro" not in document.text_in(0, Box(0, 0, 595, 842))
    document.close()


def test_move_on_rotated_page(tmp_path: Path, no_system_fonts: SystemFontIndex) -> None:
    document = PdfDocument(make_font_pdf(tmp_path / "a.pdf", rotation=90), no_system_fonts)
    before = word(document, "Euro")
    document.move_text(0, before, -100, 50)  # display coordinates
    after = word(document, "Euro")
    assert after.x0 == pytest.approx(before.x0 - 100, abs=0.5)
    assert after.y0 == pytest.approx(before.y0 + 50, abs=0.5)
    document.close()


def test_replace_on_rotated_page(tmp_path: Path, no_system_fonts: SystemFontIndex) -> None:
    document = PdfDocument(make_font_pdf(tmp_path / "a.pdf", rotation=90), no_system_fonts)
    document.replace_text(0, word(document, "120"), "250")
    assert document.text_in(0, Box(0, 0, 842, 595)) == "Betrag 250 Euro Zweite Zeile"
    document.close()


def test_replace_with_empty_text_removes(tmp_path: Path, no_system_fonts: SystemFontIndex) -> None:
    document = PdfDocument(make_font_pdf(tmp_path / "a.pdf"), no_system_fonts)
    document.replace_text(0, word(document, "120"), "")
    assert document.text_in(0, Box(0, 0, 595, 120)) == "Betrag Euro"
    document.close()


def test_replace_across_lines_is_rejected(tmp_path: Path, no_system_fonts: SystemFontIndex) -> None:
    document = PdfDocument(make_font_pdf(tmp_path / "a.pdf"), no_system_fonts)
    two_lines = word(document, "120").union(word(document, "Zeile"))
    with pytest.raises(TextEditError):
        document.replace_text(0, two_lines, "x")
    assert not document.is_modified
    document.close()


def test_replace_can_be_undone(tmp_path: Path, no_system_fonts: SystemFontIndex) -> None:
    document = PdfDocument(make_font_pdf(tmp_path / "a.pdf"), no_system_fonts)
    document.replace_text(0, word(document, "120"), "250")
    document.undo()
    assert document.text_in(0, Box(0, 0, 595, 120)) == "Betrag 120 Euro"
    document.close()


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("ABCDEF+Arial-BoldMT", "arialbold"),
        ("TimesNewRomanPSMT", "timesnewroman"),
        ("Carlito Regular", "carlito"),
        ("Calibri,Bold", "calibribold"),
    ],
)
def test_normalize_font_name(name: str, expected: str) -> None:
    assert normalize_font_name(name) == expected


def test_base14_font_choice() -> None:
    assert base14_font("Arial-BoldMT", 0) == "hebo"
    assert base14_font("TimesNewRomanPS-ItalicMT", 0) == "tiit"
    assert base14_font("CourierNew", 0) == "cour"
    assert base14_font("Unknown", 4) == "tiro"


def test_parse_to_unicode_handles_chars_ranges_and_ligatures() -> None:
    from src.core.font_reuse import parse_to_unicode

    cmap = """
    1 begincodespacerange <0000> <FFFF> endcodespacerange
    2 beginbfchar <0003> <0041> <0004> <00660069> endbfchar
    2 beginbfrange <0010> <0012> <0030> <0020> <0021> [<20AC> <00E4>] endbfrange
    """
    code_bytes, codes = parse_to_unicode(cmap)
    assert code_bytes == 2
    assert codes["A"] == 3
    assert "fi" not in codes  # ligature is skipped
    assert (codes["0"], codes["1"], codes["2"]) == (0x10, 0x11, 0x12)
    assert codes["€"] == 0x20 and codes["ä"] == 0x21


def test_repeated_edits_do_not_blow_up_the_file(
    tmp_path: Path, no_system_fonts: SystemFontIndex
) -> None:
    document = PdfDocument(make_font_pdf(tmp_path / "a.pdf"), no_system_fonts)

    def saved_size() -> int:
        return len(document._doc.tobytes(garbage=3, deflate=True))

    document.move_text(0, word(document, "Euro"), 0, 1)
    before = saved_size()
    for number in range(12):
        document.move_text(0, word(document, "Euro"), 1, 0)
        document.replace_text(
            0,
            word(document, "Betrag" if number % 2 == 0 else "Summe"),
            "Summe" if number % 2 == 0 else "Betrag",
        )
    assert saved_size() < before + 5000
    assert sorted(document.text_in(0, Box(0, 0, 595, 125)).split()) == ["120", "Betrag", "Euro"]
    document.close()
