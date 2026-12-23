"""Page functions, search bar, text dialogs and zooming in the main window."""

from pathlib import Path

import pymupdf
import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from src.core import Box
from src.ui.main_window import TOOL_INSERT, MainWindow
from src.ui.text_dialog import TextDialog, TextFormat
from tests.helpers import make_pdf, wait_until


@pytest.fixture
def pages_pdf(tmp_path: Path) -> Path:
    path = tmp_path / "pages.pdf"
    doc = pymupdf.open()
    for number in range(1, 5):
        page = doc.new_page(width=595, height=842)
        page.insert_text((72, 100), f"S{number} Wort und wort", fontsize=14)
        page.insert_text((72, 780), f"Ende{number}", fontsize=14)
    doc.save(path)
    doc.close()
    return path


@pytest.fixture
def win(window: MainWindow, pages_pdf: Path) -> MainWindow:
    window.resize(900, 600)
    window.show()
    window.open_file(pages_pdf)
    wait_until(window._page_view.has_image)
    return window


def order(window: MainWindow) -> str:
    document = window.document
    return "".join(document.words(i)[0][1].removeprefix("S") for i in range(document.page_count))


def select(window: MainWindow, *rows: int) -> None:
    window._page_list.clearSelection()
    window._page_list.select_pages(list(rows), rows[0])


def search(window: MainWindow, query: str, count: int) -> None:
    window.open_search()
    window._search_bar.query_edit.setText(query)
    wait_until(lambda: window._matches and window._search_bar.query == query)
    assert len(window._matches) == count


# ----- pages ---------------------------------------------------------------------


def test_rotate_selected_pages(win: MainWindow) -> None:
    select(win, 1, 2)
    win._rotate_right_action.trigger()
    assert [win.document.page_size(i)[0] for i in range(4)] == [595, 842, 842, 595]
    assert win.selected_pages() == [1, 2] and win.current_page == 1
    win.undo()
    assert win.document.page_size(1)[0] == 595


def test_delete_pages_updates_list_and_can_be_undone(win: MainWindow) -> None:
    select(win, 2, 3)
    win._delete_pages_action.trigger()
    assert order(win) == "12"
    assert win._page_list.count() == 2 and win.current_page == 1
    win.undo()
    assert order(win) == "1234" and win._page_list.count() == 4


def test_all_pages_cannot_be_deleted(win: MainWindow) -> None:
    win._page_list.selectAll()
    assert not win._delete_pages_action.isEnabled()
    win.delete_pages()
    assert win.document.page_count == 4 and not win.document.is_modified


def test_delete_key_only_works_in_the_page_list(win: MainWindow) -> None:
    win.activateWindow()
    win._page_view.canvas.setFocus()
    QTest.keyClick(win._page_view.canvas, Qt.Key.Key_Delete)
    assert win.document.page_count == 4
    win._page_list.setFocus()
    QTest.keyClick(win._page_list, Qt.Key.Key_Delete)
    assert win.document.page_count == 3


def test_paging_selects_only_the_shown_page(win: MainWindow) -> None:
    win.next_page()
    win.next_page()
    assert win.selected_pages() == [2]


def test_shift_and_drop_pages(win: MainWindow) -> None:
    select(win, 0)
    assert not win._page_up_action.isEnabled()
    win._page_down_action.trigger()
    assert order(win) == "2134" and win.selected_pages() == [1]
    win._page_up_action.trigger()
    assert order(win) == "1234"
    select(win, 0, 1)
    win._page_list.pages_dropped.emit(4)
    assert order(win) == "3412" and win.selected_pages() == [2, 3]


def test_drop_position(win: MainWindow) -> None:
    pages = win._page_list
    first = pages.visualItemRect(pages.item(0))
    assert pages.drop_row(QPoint(20, first.top() + 5)) == 0
    assert pages.drop_row(QPoint(20, first.bottom() - 5)) == 1
    assert pages.drop_row(QPoint(20, 100000)) == 4


def test_insert_pdfs_after_current_page(win: MainWindow, tmp_path: Path) -> None:
    other = make_pdf(tmp_path / "other.pdf", pages=2, text="SX")
    win.go_to_page(1)
    assert win.insert_pdfs([other])
    assert order(win) == "12XX34"
    assert win.selected_pages() == [2, 3] and win.current_page == 2
    assert win._page_list.item(5).text() == "Seite 6"


# ----- search --------------------------------------------------------------------


def test_search_steps_through_all_pages(win: MainWindow) -> None:
    win.go_to_page(1)
    search(win, "wort", 8)
    assert win._current_match == 2  # first match from the current page on
    assert win._search_bar.count_label.text() == "3 von 8"
    win._find_next_action.trigger()
    win._find_next_action.trigger()
    assert win.current_page == 2
    win._search_bar.case_box.setChecked(True)
    wait_until(lambda: len(win._matches) == 4)


def test_search_scrolls_to_match_on_other_page(win: MainWindow) -> None:
    win.set_zoom(2.0)
    search(win, "Ende3", 1)
    assert win.current_page == 2
    wait_until(lambda: win._page_view.verticalScrollBar().value() > 500)


def test_replace_goes_on_to_the_next_match(win: MainWindow) -> None:
    search(win, "wort", 8)
    win._search_bar.replace_edit.setText("Wortwort")
    win.replace_match()
    wait_until(lambda: win._matches)
    # The new text contains two matches, which are skipped.
    assert len(win._matches) == 9 and win._current_match == 2
    win._search_bar.replace_edit.setText("Text")
    win.replace_match()
    assert win.document.text_in(0, Box(0, 0, 595, 200)) == "S1 Wortwort und Text"


def test_replace_all_is_one_undo_step(win: MainWindow) -> None:
    search(win, "wort", 8)
    win._search_bar.replace_edit.setText("Text")
    win._search_bar.replace_all_button.click()
    assert win.statusBar().currentMessage().startswith("8 Treffer ersetzt.")
    assert win.document.text_in(3, Box(0, 0, 595, 200)) == "S4 Text und Text"
    wait_until(lambda: win._search_bar.count_label.text() == "Keine Treffer")
    win.undo()
    assert not win.document.is_modified


def test_escape_closes_search(win: MainWindow) -> None:
    win.activateWindow()
    search(win, "wort", 8)
    QTest.keyClick(win._search_bar.query_edit, Qt.Key.Key_Escape)
    assert win._search_bar.isHidden()
    assert not win._page_view.canvas._matches


# ----- text dialogs --------------------------------------------------------------


def test_insert_tool_writes_text_and_remembers_style(win: MainWindow) -> None:
    win.set_tool(TOOL_INSERT)
    asked = TextFormat("Neu", "Times Fett", 18.0, QColor("#ff0000"))
    win._ask_new_text = lambda: asked
    assert win.apply_tool(Box(100, 399, 101, 400))
    box = next(b for b, w in win.document.words(0) if w == "Neu")
    assert box.x0 == pytest.approx(100, abs=1)
    assert win._settings.value("insert_font") == "Times Fett"
    win.undo()
    assert not win.document.is_modified


def make_dialog(win: MainWindow, original: str | None) -> TextDialog:
    initial = TextFormat("Alt", None, 11.04, QColor("#102030"))
    fonts = ["Helvetica", "Times"]
    return TextDialog(win, "Test", initial, fonts, win._swatch, original_font=original)


def test_dialog_returns_only_changed_settings(win: MainWindow) -> None:
    dialog = make_dialog(win, "Carlito")
    assert dialog.result_format() == TextFormat("Alt")
    dialog.text_edit.setText("Neu")
    dialog.size_box.setValue(14)
    dialog.font_box.setCurrentText("times")
    dialog.set_color(QColor("#ff0000"))
    assert dialog.result_format() == TextFormat("Neu", "Times", 14.0, QColor("#ff0000"))


def test_dialog_ignores_unknown_font_names(win: MainWindow) -> None:
    dialog = make_dialog(win, None)
    dialog.font_box.setCurrentText("Gibt es nicht")
    dialog.text_edit.setPlainText("Eins\nZwei")
    result = dialog.result_format()
    assert result.font == "Helvetica" and result.text == "Eins\nZwei"


# ----- zoom ----------------------------------------------------------------------


def wheel(win: MainWindow, position: QPointF, delta: int, modifiers) -> None:
    viewport = win._page_view.viewport()
    event = QWheelEvent(
        position,
        QPointF(viewport.mapToGlobal(position)),
        QPoint(),
        QPoint(0, delta),
        Qt.MouseButton.NoButton,
        modifiers,
        Qt.ScrollPhase.NoScrollPhase,
        False,
    )
    assert event.type() == QEvent.Type.Wheel
    QApplication.sendEvent(viewport, event)


def test_ctrl_wheel_zooms_around_the_mouse(win: MainWindow) -> None:
    win.set_zoom(2.0)
    wait_until(lambda: win._page_view.canvas.zoom == 2.0)
    win._page_view.verticalScrollBar().setValue(400)
    position = QPointF(300, 200)
    before = win._page_view.page_point(position)
    wheel(win, position, 120, Qt.KeyboardModifier.ControlModifier)
    assert win.zoom == pytest.approx(2.4)
    wait_until(lambda: win._page_view.canvas.zoom == win.zoom)
    after = win._page_view.page_point(position)
    assert after.x() == pytest.approx(before.x(), abs=1)
    assert after.y() == pytest.approx(before.y(), abs=1)


def test_wheel_without_ctrl_scrolls(win: MainWindow) -> None:
    win.set_zoom(2.0)
    wait_until(lambda: win._page_view.canvas.zoom == 2.0)
    wheel(win, QPointF(300, 200), -120, Qt.KeyboardModifier.NoModifier)
    assert win.zoom == 2.0
    assert win._page_view.verticalScrollBar().value() > 0


# ----- redacting matches ---------------------------------------------------------


def test_redact_matches_from_the_search_bar(win: MainWindow, tmp_path: Path) -> None:
    search(win, "wort", 8)
    win._search_bar.redact_button.click()
    wait_until(lambda: len(win._matches) == 7)
    assert win._current_match == 0  # the next one
    assert win.document.has_pending_redactions
    win._search_bar.redact_style_box.setCurrentIndex(1)
    assert win._symbols_action.isChecked()
    win._search_bar.redact_all_button.click()
    assert "7 Treffer" in win.statusBar().currentMessage()
    wait_until(lambda: win._search_bar.count_label.text() == "Keine Treffer")
    assert not win._search_bar.redact_all_button.isEnabled()
    win.undo()
    wait_until(lambda: len(win._matches) == 7)
    win.redo()
    assert win.save_as(tmp_path / "out.pdf")
    assert "endgültig" in win.statusBar().currentMessage()
    with pymupdf.open(tmp_path / "out.pdf") as doc:
        assert all("wort" not in page.get_text().lower() for page in doc)
        assert all("und" in page.get_text() for page in doc)


def test_redaction_style_is_remembered(win: MainWindow) -> None:
    win._symbols_action.trigger()
    assert win._search_bar.redact_style_box.currentIndex() == 1
    again = MainWindow(win._settings)
    assert again._symbols_action.isChecked()
    assert again._search_bar.redact_style_box.currentIndex() == 1
    again.close()
