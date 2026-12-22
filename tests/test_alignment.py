from pathlib import Path

import pymupdf
import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest

from src.core import AlignmentContext, Box, PdfDocument
from src.core.alignment import TextLine, without_scripts
from src.ui.main_window import TOOL_MOVE
from tests.helpers import wait_until


def make_layout_pdf(path: Path, rotation: int = 0) -> Path:
    """'Links' and 'Rechts' differ in height (3 pt) and size, 'Oben' is above 'Links'."""
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((72, 100), "Oben", fontsize=12)
    page.insert_text((72, 200), "Links", fontsize=12)
    page.insert_text((300, 203), "Rechts", fontsize=20)
    page.set_rotation(rotation)
    doc.save(path)
    doc.close()
    return path


def word(document: PdfDocument, text: str) -> Box:
    return next(box for box, w in document.words(0) if w == text)


def horizontal(guides) -> list[float]:
    return [g.position for g in guides if g.horizontal]


def vertical(guides) -> list[float]:
    return [g.position for g in guides if not g.horizontal]


def test_baselines_match_despite_different_font_sizes(tmp_path: Path) -> None:
    document = PdfDocument(make_layout_pdf(tmp_path / "a.pdf"))
    context = document.alignment_context(0, word(document, "Rechts"))
    assert horizontal(context.guides(0, 0, 0.5)) == []
    (guide,) = context.guides(0, -3, 0.5)
    assert guide.horizontal
    assert guide.position == pytest.approx(200)
    # The guide connects both texts.
    assert guide.start == pytest.approx(72, abs=0.5)
    assert guide.end == pytest.approx(word(document, "Rechts").x1, abs=0.5)
    document.close()


def test_left_edge_matches_text_above(tmp_path: Path) -> None:
    document = PdfDocument(make_layout_pdf(tmp_path / "a.pdf"))
    context = document.alignment_context(0, word(document, "Links"))
    assert vertical(context.guides(0, 0, 0.5)) == [pytest.approx(72)]
    assert vertical(context.guides(2, 0, 0.5)) == []
    document.close()


def test_right_edges_match() -> None:
    context = AlignmentContext(
        [TextLine(Box(50, 10, 80, 20), 18)], [TextLine(Box(20, 40, 100, 50), 48)]
    )
    assert vertical(context.guides(20, 0, 0.5)) == [100]


def test_words_of_a_line_are_one_target_but_columns_are_not(tmp_path: Path) -> None:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 100), "Ein ganzer Satz", fontsize=12)
    page.insert_text((300, 100), "Spalte", fontsize=12)
    page.insert_text((72, 200), "Auswahl", fontsize=12)
    doc.save(tmp_path / "a.pdf")
    doc.close()
    document = PdfDocument(tmp_path / "a.pdf")
    context = document.alignment_context(0, word(document, "Auswahl"))
    assert [line.box.x0 for line in context.others] == [pytest.approx(72), pytest.approx(300)]
    document.close()


def test_rotated_pages(tmp_path: Path) -> None:
    # Upside down or sideways text has no guides, upright text on a rotated page does.
    document = PdfDocument(make_layout_pdf(tmp_path / "a.pdf", rotation=90))
    assert document.alignment_context(0, word(document, "Rechts")).guides(0, 0, 5) == []
    document.close()

    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((100, 700), "Eins", fontsize=12, rotate=90)
    page.insert_text((100, 400), "Zwei", fontsize=20, rotate=90)
    page.set_rotation(90)
    doc.save(tmp_path / "b.pdf")
    doc.close()
    document = PdfDocument(tmp_path / "b.pdf")
    context = document.alignment_context(0, word(document, "Zwei"))
    assert horizontal(context.guides(0, 0, 0.1)) == [pytest.approx(100, abs=0.1)]
    document.close()


def test_guides_while_dragging_and_after_move(window, tmp_path: Path) -> None:
    window.open_file(make_layout_pdf(tmp_path / "a.pdf"))
    window.set_tool(TOOL_MOVE)
    wait_until(window._page_view.has_image)
    canvas = window._page_view.canvas
    box = word(window.document, "Rechts")
    window.apply_tool(box)
    assert horizontal(canvas.alignment_guides()) == []

    start = QPoint(int((box.x0 + box.x1) / 2), int((box.y0 + box.y1) / 2))
    QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=start)
    QTest.mouseMove(canvas, start + QPoint(0, -3))
    assert horizontal(canvas.alignment_guides()) == [pytest.approx(200)]
    assert not window.document.is_modified
    QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=start + QPoint(0, -3))

    # The guide stays visible at the new position and disappears with the next key step.
    wait_until(lambda: window._pending_selection is None)
    assert horizontal(canvas.alignment_guides()) == [pytest.approx(200)]
    QTest.keyClick(canvas, Qt.Key.Key_Down)
    wait_until(lambda: window._pending_selection is None)
    assert horizontal(canvas.alignment_guides()) == []

    window.set_tool("select")
    assert canvas.alignment_guides() == []


def test_snap_directions_are_independent() -> None:
    context = AlignmentContext(
        [TextLine(Box(50, 10, 80, 20), 18)], [TextLine(Box(20, 40, 100, 50), 48)]
    )
    assert context.snap(18, 100, 5) == (20, 100)  # right edge
    assert context.snap(-28, 27, 5) == (-30, 30)  # left edge and baseline
    assert context.snap(10, 10, 5) == (10, 10)
    assert AlignmentContext(context.moving, []).snap(1, 2, 5) == (1, 2)


def drag(canvas, box: Box, offset: QPoint, modifiers=Qt.KeyboardModifier.NoModifier) -> None:
    z = canvas._zoom
    start = QPoint(int((box.x0 + box.x1) / 2 * z), int((box.y0 + box.y1) / 2 * z))
    QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=start)
    for event_type in (QEvent.Type.MouseMove, QEvent.Type.MouseButtonRelease):
        position = QPointF(start + offset)
        button = Qt.MouseButton.LeftButton
        event = QMouseEvent(
            event_type, position, canvas.mapToGlobal(position), button, button, modifiers
        )
        canvas.event(event)


@pytest.mark.parametrize("zoom", [1.0, 2.0])
@pytest.mark.parametrize("ctrl", [False, True])
def test_drag_snaps_unless_ctrl_is_held(window, tmp_path: Path, zoom, ctrl) -> None:
    window.open_file(make_layout_pdf(tmp_path / "a.pdf"))
    window.set_tool(TOOL_MOVE)
    window.set_zoom(zoom)
    canvas = window._page_view.canvas
    wait_until(lambda: window._page_view.has_image() and canvas._zoom == zoom)
    before = word(window.document, "Rechts")
    window.apply_tool(before)
    modifiers = Qt.KeyboardModifier.ControlModifier if ctrl else Qt.KeyboardModifier.NoModifier
    # The baseline of "Links" is 3 pt above, "Rechts" has no x neighbor.
    drag(canvas, before, QPoint(20, -2), modifiers)
    after = word(window.document, "Rechts")
    assert after.x0 - before.x0 == pytest.approx(20 / zoom, abs=0.01)
    assert after.y0 - before.y0 == pytest.approx(-2 / zoom if ctrl else -3, abs=0.01)


def test_drag_snapping_back_to_start_changes_nothing(window, tmp_path: Path) -> None:
    window.open_file(make_layout_pdf(tmp_path / "a.pdf"))
    window.set_tool(TOOL_MOVE)
    wait_until(window._page_view.has_image)
    # "Oben" is left-aligned with "Links"; a tiny sideways drag snaps back.
    box = word(window.document, "Oben")
    window.apply_tool(box)
    drag(window._page_view.canvas, box, QPoint(3, 0))
    assert not window.document.is_modified


def test_guide_leads_to_the_closest_text_only(tmp_path: Path) -> None:
    doc = pymupdf.open()
    page = doc.new_page()
    for y, text in ((100, "Weit weg"), (200, "Turn 1"), (230, "Auswahl"), (400, "Unten")):
        page.insert_text((72, y), text, fontsize=12)
    doc.save(tmp_path / "a.pdf")
    doc.close()
    document = PdfDocument(tmp_path / "a.pdf")
    selection = word(document, "Auswahl")
    (guide,) = document.alignment_context(0, selection).guides(0, 0, 0.5)
    assert guide.reference.text == "Turn 1"
    assert guide.start == pytest.approx(guide.reference.box.y0)
    assert guide.end == pytest.approx(selection.y1, abs=0.5)
    document.close()


def test_visible_text_wins_over_closer_match_outside() -> None:
    inside = TextLine(Box(54, 100, 90, 110), 108, "sichtbar")
    outside = TextLine(Box(51, 900, 95, 910), 908, "außerhalb")
    context = AlignmentContext([TextLine(Box(50, 150, 80, 160), 158)], [inside, outside])
    view = Box(0, 0, 500, 500)
    assert context.snap(0, 0, 5) == (1, 0)
    assert context.snap(0, 0, 5, view) == (4, 0)
    (guide,) = context.guides(4, 0, 0.5, view)
    assert (guide.reference, guide.reference_visible) == (inside, True)
    # Nothing visible is within reach, so text outside of the view counts.
    assert context.snap(-3, 0, 5, view) == (1, 0)
    (guide,) = context.guides(1, 0, 0.5, view)
    assert (guide.reference, guide.reference_visible) == (outside, False)


def test_footnote_numbers_are_no_targets(tmp_path: Path) -> None:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 100), "Wort", fontsize=11)
    end = 72 + pymupdf.get_text_length("Wort", fontsize=11)
    page.insert_text((end, 96), "9", fontsize=6.5)
    page.insert_text((300, 96), "klein", fontsize=6.5)  # small, but not a footnote number
    page.insert_text((200, 300), "Auswahl", fontsize=11)
    doc.save(tmp_path / "a.pdf")
    doc.close()
    document = PdfDocument(tmp_path / "a.pdf")
    context = document.alignment_context(0, word(document, "Auswahl"))
    assert sorted(line.text for line in context.others) == ["Wort", "klein"]
    document.close()


def test_footnote_number_of_the_moved_text_is_no_target() -> None:
    text = TextLine(Box(72, 90, 100, 102), 100, "Wort")
    number = TextLine(Box(100, 89, 104, 97), 95, "9")
    assert without_scripts([number], [text]) == []
    assert without_scripts([text, number]) == [text]
    assert without_scripts([number]) == [number]


def test_scrolling_changes_the_reference(window, tmp_path: Path) -> None:
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((72, 60), "Ganz oben", fontsize=12)
    page.insert_text((72, 700), "Auswahl", fontsize=12)
    doc.save(tmp_path / "a.pdf")
    doc.close()
    window.resize(900, 500)
    window.show()
    window.open_file(tmp_path / "a.pdf")
    window.set_tool(TOOL_MOVE)
    window.set_zoom(2.0)
    canvas = window._page_view.canvas
    wait_until(lambda: window._page_view.has_image() and canvas._zoom == 2.0)
    window.apply_tool(word(window.document, "Auswahl"))
    bar = window._page_view.verticalScrollBar()
    wait_until(lambda: bar.maximum() > 0)
    for value, visible in ((0, True), (bar.maximum(), False)):
        bar.setValue(value)
        (guide,) = canvas.alignment_guides()
        assert guide.reference.text == "Ganz oben"
        assert guide.reference_visible is visible
        assert not canvas.grab().isNull()  # paints the outline or the label
