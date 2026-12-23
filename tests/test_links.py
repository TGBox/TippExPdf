"""Links must survive edits of the text around and below them."""

from pathlib import Path

import pymupdf
import pytest

from src.core import Box, PdfDocument

URI = "https://www.example.com"


@pytest.fixture(params=[0, 90])
def document(request, tmp_path: Path):
    path = tmp_path / "links.pdf"
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((72, 100), "Siehe example.com sowie Anhang heute", fontsize=12)
    page.insert_text((72, 200), "Andere Zeile", fontsize=12)
    for text, uri in (("example.com", URI), ("Anhang", URI + "/a"), ("Andere", URI + "/z")):
        rect = next(pymupdf.Rect(w[:4]) for w in page.get_text("words") if w[4] == text)
        page.insert_link({"kind": pymupdf.LINK_URI, "from": rect, "uri": uri})
    page.set_rotation(request.param)
    doc.save(path)
    doc.close()
    document = PdfDocument(path)
    yield document
    document.close()


def links(document: PdfDocument) -> dict[str, pymupdf.Rect]:
    """Link areas in unrotated coordinates, read back from the saved data."""
    with pymupdf.open("pdf", document._doc.tobytes()) as doc:
        doc[0].set_rotation(0)
        return {link["uri"]: link["from"] for link in doc[0].get_links()}


def text_rect(document: PdfDocument, text: str) -> pymupdf.Rect:
    with pymupdf.open("pdf", document._doc.tobytes()) as doc:
        doc[0].set_rotation(0)
        return next(pymupdf.Rect(w[:4]) for w in doc[0].get_text("words") if w[4] == text)


def word(document: PdfDocument, text: str) -> Box:
    return next(box for box, w in document.words(0) if w == text)


def assert_covers(link: pymupdf.Rect, text: pymupdf.Rect) -> None:
    assert link.x0 == pytest.approx(text.x0, abs=1.5)
    assert link.x1 == pytest.approx(text.x1, abs=1.5)
    assert link.y0 == pytest.approx(text.y0, abs=4)


def test_replacing_linked_text_resizes_its_link(document: PdfDocument) -> None:
    other = links(document)[URI + "/z"]
    document.replace_text(0, word(document, "example.com"), "www.beispielseite.example")
    after = links(document)
    assert len(after) == 3
    assert_covers(after[URI], text_rect(document, "www.beispielseite.example"))
    # The rest of the line moved, together with its link.
    assert_covers(after[URI + "/a"], text_rect(document, "Anhang"))
    assert after[URI + "/z"] == other


def test_link_follows_when_text_before_it_changes(document: PdfDocument) -> None:
    document.replace_text(0, word(document, "Siehe"), "Bitte beachte")
    after = links(document)
    assert_covers(after[URI], text_rect(document, "example.com"))
    assert_covers(after[URI + "/a"], text_rect(document, "Anhang"))


def test_moved_text_takes_its_link_along(document: PdfDocument) -> None:
    before = links(document)
    document.move_text(0, word(document, "example.com"), 30, 50)
    after = links(document)
    assert_covers(after[URI], text_rect(document, "example.com"))
    assert after[URI] != before[URI]
    assert after[URI + "/a"] == before[URI + "/a"]


def test_removing_text_removes_only_its_own_link(document: PdfDocument) -> None:
    document.remove_text(0, word(document, "Siehe").union(word(document, "example.com")))
    assert set(links(document)) == {URI + "/a", URI + "/z"}
    document.undo()
    assert len(links(document)) == 3


def test_link_keeps_target_after_saving(document: PdfDocument, tmp_path: Path) -> None:
    document.replace_text(0, word(document, "Anhang"), "Anlage")
    out = tmp_path / "out.pdf"
    document.save_as(out)
    with pymupdf.open(out) as doc:
        assert sorted(link["uri"] for link in doc[0].get_links()) == sorted(
            [URI, URI + "/a", URI + "/z"]
        )
