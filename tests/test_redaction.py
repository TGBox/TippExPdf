"""Redacted content must not be recoverable from the saved file."""

import re
from pathlib import Path

import pymupdf
import pytest

from src.core import Box, PdfDocument, PdfSaveError

SECRET = "Geheimrat"
DATA = Path(__file__).parent / "data"


def everything_in(path: Path) -> bytes:
    """The raw file plus every object and decoded stream, including unreferenced ones."""
    raw = path.read_bytes()
    parts = [raw]
    with pymupdf.open(path) as doc:
        for xref in range(1, doc.xref_length()):
            parts.append(doc.xref_object(xref).encode())
            if doc.xref_is_stream(xref):
                parts.append(doc.xref_stream(xref) or b"")
        for page in doc:
            parts.append(page.get_text().encode())
    return b"\n".join(parts)


def assert_gone(path: Path, *secrets: str) -> None:
    content = everything_in(path).lower()
    for secret in secrets:
        for encoding in ("utf-8", "utf-16-be", "utf-16-le"):
            encoded = secret.lower().encode(encoding)
            assert encoded not in content, f"{secret} ({encoding})"
            assert encoded.hex().encode() not in content, f"{secret} ({encoding}, hex)"


def word_box(document: PdfDocument, page: int, word: str) -> Box:
    return next(box for box, text in document.words(page) if text == word)


def texts(document: PdfDocument, page: int) -> list[str]:
    return [text for _, text in document.words(page)]


def is_black(path: Path, page: int, box: Box, tolerance: int = 0) -> bool:
    with pymupdf.open(path) as doc:
        clip = pymupdf.Rect(box.x0, box.y0, box.x1, box.y1)
        pixmap = doc[page].get_pixmap(dpi=300, clip=clip, alpha=False)
        return max(pixmap.samples) <= tolerance


@pytest.fixture
def leaky_pdf(tmp_path: Path) -> Path:
    """The secret in every place we know of, with an old revision of the file on top."""
    path = tmp_path / "leaky.pdf"
    doc = pymupdf.open()
    doc.new_page()
    doc.new_page()
    first, second = doc[0], doc[1]
    first.insert_text((72, 100), f"Name {SECRET} Ende", fontsize=14)
    first.insert_text((72, 100), f"Name {SECRET} Ende", fontsize=14, render_mode=3)  # OCR layer
    second.insert_text((72, 100), "Zweite Seite", fontsize=14)
    first.add_text_annot((300, 300), f"Notiz {SECRET}")
    first.insert_link(
        {
            "kind": pymupdf.LINK_URI,
            "from": pymupdf.Rect(70, 85, 200, 105),
            "uri": f"mailto:{SECRET}@example.org",
        }
    )
    second.insert_link(
        {"kind": pymupdf.LINK_GOTO, "from": pymupdf.Rect(70, 85, 200, 105), "page": 0}
    )
    second.add_file_annot((400, 400), SECRET.encode(), f"{SECRET}.txt")
    for page, name, value in ((first, "a", SECRET), (second, "b", "Sichtbar")):
        widget = pymupdf.Widget()
        widget.field_name, widget.field_value = name, value
        widget.field_label = f"Feld {SECRET}"
        widget.field_type = pymupdf.PDF_WIDGET_TYPE_TEXT
        widget.rect = pymupdf.Rect(72, 200, 250, 220)
        page.add_widget(widget)
    doc.set_metadata({"title": SECRET, "author": SECRET})
    doc.set_xml_metadata(f"<x>{SECRET}</x>")
    doc.set_toc([[1, f"Befund {SECRET}", 1]])
    doc.embfile_add(SECRET, SECRET.encode(), filename=f"{SECRET}.txt")
    catalog = doc.pdf_catalog()
    doc.xref_set_key(catalog, "OpenAction", f"<</S/JavaScript/JS(alert\\('{SECRET}'\\))>>")
    doc.xref_set_key(catalog, "StructTreeRoot", f"<</Type/StructTreeRoot/Alt({SECRET})>>")
    doc.xref_set_key(second.xref, "PieceInfo", f"<</App<</Private({SECRET})>>>>")
    doc.save(path)
    doc.close()
    with pymupdf.open(path) as doc:
        doc[0].insert_text((72, 500), "Neuer Stand")
        doc.saveIncr()
    assert everything_in(path).count(SECRET.encode()) > 10
    return path


def redact_word(document: PdfDocument, page: int, word: str) -> Box:
    box = word_box(document, page, word)
    document.mark_for_redaction(page, box)
    return box


@pytest.mark.parametrize("in_place", [False, True])
def test_nothing_is_left_in_the_saved_file(leaky_pdf: Path, tmp_path: Path, in_place: bool) -> None:
    document = PdfDocument(leaky_pdf)
    box = redact_word(document, 0, SECRET)
    target = leaky_pdf if in_place else tmp_path / "out.pdf"
    if in_place:
        document.save()
    else:
        document.save_as(target)
    assert_gone(target, SECRET)
    assert target.read_bytes().count(b"%%EOF") == 1  # no old revisions
    assert is_black(target, 0, box)
    # Visible words can still be copied, also on the redacted page.
    assert set(texts(document, 0)) == {"Name", "Ende", "Neuer", "Stand"}
    # The other page keeps its text, its visible form value and its link.
    assert [text for _, text in document.words(1)] == ["Zweite", "Seite", "Sichtbar"]
    with pymupdf.open(target) as doc:
        assert [link["page"] for link in doc[1].get_links()] == [0]
        assert not list(doc[1].annots())
    assert not list(target.parent.glob("*.tmp"))
    document.close()


def test_open_document_forgets_the_content_after_saving(leaky_pdf: Path, tmp_path: Path) -> None:
    document = PdfDocument(leaky_pdf)
    redact_word(document, 0, SECRET)
    assert document.has_pending_redactions
    document.save_as(tmp_path / "out.pdf")
    assert not document.has_pending_redactions and not document.is_modified
    assert not document.can_undo and not document.can_redo
    # Later edits and incremental saves must not bring anything back.
    document.cover_area(1, Box(10, 10, 20, 20), (1, 0, 0))
    document.save()
    document.undo()
    document.save()
    assert_gone(tmp_path / "out.pdf", SECRET)
    document.close()


def test_file_is_untouched_until_saved_and_marks_can_be_undone(leaky_pdf: Path) -> None:
    before = leaky_pdf.read_bytes()
    document = PdfDocument(leaky_pdf)
    redact_word(document, 0, SECRET)
    document.undo()
    assert not document.has_pending_redactions
    document.redo()
    assert document.has_pending_redactions
    assert leaky_pdf.read_bytes() == before
    document.close()


def test_failed_save_keeps_document_and_history(leaky_pdf: Path, tmp_path: Path) -> None:
    document = PdfDocument(leaky_pdf)
    redact_word(document, 0, SECRET)
    with pytest.raises(PdfSaveError):
        document.save_as(tmp_path / "missing" / "out.pdf")
    assert document.has_pending_redactions and document.can_undo and document.is_modified
    document.save_as(tmp_path / "out.pdf")
    assert_gone(tmp_path / "out.pdf", SECRET)
    document.close()


def test_marks_follow_their_page_and_survive_other_edits(tmp_path: Path) -> None:
    source, target = tmp_path / "in.pdf", tmp_path / "out.pdf"
    with pymupdf.open() as doc:
        for number in range(3):
            page = doc.new_page()
            page.insert_text((72, 100), f"Seite{number} {SECRET}{number} weg")
            page.set_rotation(90 * number)
        doc.save(source)
    document = PdfDocument(source)
    for number in range(3):
        redact_word(document, number, f"{SECRET}{number}")
    document.remove_text(0, word_box(document, 0, "weg"))  # uses PDF redactions itself
    document.rotate_pages([0], 270)
    document.move_pages([0], 3)
    boxes = [word_box(document, page, f"{SECRET}{n}") for page, n in enumerate((1, 2, 0))]
    sizes = [document.page_size(page) for page in range(3)]
    document.save_as(target)
    assert_gone(target, SECRET)
    for page, box in enumerate(boxes):
        assert is_black(target, page, box)
        assert document.page_size(page) == pytest.approx(sizes[page], abs=0.01)
    document.close()


def test_image_pixels_are_destroyed(tmp_path: Path) -> None:
    source, target = tmp_path / "scan.pdf", tmp_path / "out.pdf"
    pixmap = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 200, 100))
    pixmap.set_rect(pixmap.irect, (255, 255, 255))
    pixmap.set_rect(pymupdf.IRect(50, 20, 100, 60), (255, 0, 0))  # the secret
    with pymupdf.open() as doc:
        doc.new_page(width=200, height=100).insert_image((0, 0, 200, 100), pixmap=pixmap)
        doc.save(source)
    document = PdfDocument(source)
    document.mark_for_redaction(0, Box(45, 15, 105, 65))
    document.save_as(target)
    document.close()
    with pymupdf.open(target) as doc:
        images = [
            pymupdf.Pixmap(doc, xref)
            for xref in range(1, doc.xref_length())
            if doc.xref_get_key(xref, "Subtype")[1] == "/Image"
        ]
        assert len(images) == 1
        assert set(images[0].color_count(colors=True)) == {b"\0\0\0", b"\xff\xff\xff"}


@pytest.mark.parametrize("name", ["brief.pdf", "brief_quer.pdf", "rechnung.pdf"])
def test_real_files(name: str, tmp_path: Path) -> None:
    target = tmp_path / name
    document = PdfDocument(DATA / name)
    words = document.words(0)
    box, word = next((box, text) for box, text in words if re.fullmatch(r"\w{7,}", text))
    document.mark_for_redaction(0, box)
    before = document.render_page(0, 300 / 72)
    document.save_as(target)
    after = document.render_page(0, 300 / 72)
    assert_gone(target, word)
    assert is_black(target, 0, box)
    assert before == after  # the preview shows exactly what is saved

    assert document.pages_with_lost_text == []
    # All other words can be copied, at the same place as before.
    kept = [(b, text) for b, text in words if text != word]
    assert sorted(texts(document, 0)) == sorted(text for _, text in kept)
    for old, text in kept:
        assert any(
            text == new_text and new.x0 == pytest.approx(old.x0, abs=4) and new.intersects(old)
            for new, new_text in document.words(0)
        )

    # Redacting the page again degrades neither picture nor text.
    document.mark_for_redaction(0, Box(0, 0, 5, 5))
    expected = document.render_page(0, 300 / 72)
    document.save()
    assert document.render_page(0, 300 / 72) == expected
    assert sorted(texts(document, 0)) == sorted(text for _, text in kept)
    document.close()


def test_large_images_are_stored_as_jpeg(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("src.core.redaction._MAX_LOSSLESS_BYTES", 0)
    document = PdfDocument(DATA / "brief.pdf")
    box = Box(100, 100, 200, 150)
    document.mark_for_redaction(0, box)
    document.save_as(tmp_path / "out.pdf")
    document.close()
    with pymupdf.open(tmp_path / "out.pdf") as doc:
        assert doc.extract_image(doc.get_page_images(0)[0][0])["ext"] == "jpeg"
    # JPEG noise from the white surroundings; the content was blackened before compression.
    assert is_black(tmp_path / "out.pdf", 0, box, tolerance=40)


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_scan_with_text_layer(tmp_path: Path, rotation: int) -> None:
    """The OCR text may be out of place, exist twice or be misread, so none of it is kept."""
    source, target = tmp_path / "scan.pdf", tmp_path / "out.pdf"
    with pymupdf.open() as printed, pymupdf.open() as doc:
        paper = printed.new_page()
        paper.insert_text((72, 100), f"Name {SECRET} Ende", fontsize=14)
        paper.insert_text((72, 200), "Weiterer lesbarer Text", fontsize=14)
        page = doc.new_page()
        page.insert_image(page.rect, pixmap=paper.get_pixmap(dpi=200))
        page.insert_text((72, 100), f"Name {SECRET} Ende", fontsize=14, render_mode=3)
        page.insert_text((72, 200), "Weiterer lesbarer Text", fontsize=14, render_mode=3)
        page.insert_text((80, 203), SECRET, fontsize=14, render_mode=3)
        page.insert_text((200, 104), "Gehelmrat", fontsize=14, render_mode=3)
        page.set_rotation(rotation)
        doc.save(source)
    document = PdfDocument(source)
    redact_word(document, 0, SECRET)
    document.save_as(target)
    assert_gone(target, SECRET, "Gehelmrat", "Weiterer")
    assert texts(document, 0) == []
    assert document.pages_with_lost_text == [0]
    document.close()


def test_hidden_text_is_not_kept(tmp_path: Path) -> None:
    source, target = tmp_path / "in.pdf", tmp_path / "out.pdf"
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((72, 100), "Sichtbar weg", fontsize=14)
        page.insert_text((72, 200), "Weissertext", fontsize=14, color=(1, 1, 1))
        page.insert_text((72, 300), "Unsichtbar", fontsize=14, render_mode=3)
        page.insert_text((72, 400), "Verdeckt", fontsize=14)
        page.draw_rect((60, 380, 300, 410), color=None, fill=(1, 1, 0))
        doc.save(source)
    document = PdfDocument(source)
    redact_word(document, 0, "weg")
    document.save_as(target)
    assert texts(document, 0) == ["Sichtbar"]
    assert_gone(target, "Weissertext", "Unsichtbar", "Verdeckt")
    document.close()


def test_rest_of_a_partly_covered_word_stays_copyable(tmp_path: Path) -> None:
    source, target = tmp_path / "in.pdf", tmp_path / "out.pdf"
    with pymupdf.open() as doc:
        doc.new_page().insert_text((72, 100), f"Name {SECRET} Ende", fontsize=14)
        doc.save(source)
    document = PdfDocument(source)
    box = word_box(document, 0, SECRET)
    document.mark_for_redaction(0, Box(box.x0 + 30, box.y0, box.x0 + 35, box.y1))
    document.save_as(target)
    # Characters that are blackened only in part are not copied.
    assert texts(document, 0) == ["Name", "Geh", "imrat", "Ende"]
    document.close()


def test_ocr_text_drawn_below_the_scan_is_not_kept(tmp_path: Path) -> None:
    """Visible text next to it, e.g. a stamp, must not make it look visible."""
    source, target = tmp_path / "scan.pdf", tmp_path / "out.pdf"
    with pymupdf.open() as printed, pymupdf.open() as doc:
        paper = printed.new_page()
        paper.insert_text((72, 100), f"Name {SECRET} Ende", fontsize=14)
        page = doc.new_page()
        page.insert_text((72, 100), f"Name {SECRET} Ende", fontsize=14)
        page.insert_text((75, 303), "Gehelmrat", fontsize=14)
        page.insert_image(page.rect, pixmap=paper.get_pixmap(dpi=200))
        page.insert_text((72, 300), "Eingangsstempel", fontsize=14)
        page.insert_text((72, 400), "Digital", fontsize=14)
        doc.save(source)
    document = PdfDocument(source)
    redact_word(document, 0, SECRET)
    document.save_as(target)
    assert_gone(target, SECRET, "Gehelmrat")
    assert texts(document, 0) == ["Digital"]
    assert document.pages_with_lost_text == [0]
    document.close()
