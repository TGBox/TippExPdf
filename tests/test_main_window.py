from pathlib import Path

import pymupdf
import pytest

from src.core import Box
from src.ui.main_window import (
    TOOL_COVER,
    TOOL_EDIT,
    TOOL_MOVE,
    TOOL_REDACT,
    TOOL_REMOVE,
    TOOL_SELECT,
    MainWindow,
)
from src.ui.text_dialog import TextFormat
from tests.helpers import make_pdf, wait_until


def test_open_file_shows_pages_and_preview(window: MainWindow, sample_pdf: Path) -> None:
    assert window.open_file(sample_pdf)
    assert window._page_list.count() == 3
    wait_until(window._page_view.has_image)
    assert "sample.pdf" in window.windowTitle()


def test_navigation_stays_in_bounds(window: MainWindow, sample_pdf: Path) -> None:
    window.open_file(sample_pdf)
    window.previous_page()
    assert window.current_page == 0
    window.next_page()
    window.next_page()
    window.next_page()
    assert window.current_page == 2
    assert not window._next_action.isEnabled()


def test_zoom_steps_and_limits(window: MainWindow, sample_pdf: Path) -> None:
    window.open_file(sample_pdf)
    window.zoom_in()
    assert window.zoom == 1.25
    for _ in range(20):
        window.zoom_out()
    assert window.zoom == 0.25
    window.zoom_reset()
    assert window.zoom == 1.0


def test_close_document_resets_ui(window: MainWindow, sample_pdf: Path) -> None:
    window.open_file(sample_pdf)
    window.close_document()
    assert window.document is None
    assert window._page_list.count() == 0
    assert not window._save_action.isEnabled()


def test_save_as_writes_file(window: MainWindow, sample_pdf: Path, tmp_path: Path) -> None:
    window.open_file(sample_pdf)
    target = tmp_path / "out.pdf"
    assert window.save_as(target)
    assert target.exists()


def test_theme_toggle_is_persisted(window: MainWindow) -> None:
    window.toggle_theme()
    assert window._settings.value("theme") == "dark"


@pytest.fixture
def words_pdf(tmp_path: Path) -> Path:
    return make_pdf(tmp_path / "words.pdf", pages=2, text="Hallo geheim Welt")


def word_box(window: MainWindow, text: str) -> Box:
    return next(box for box, word in window.document.words(0) if word == text)


def all_text(window: MainWindow) -> str:
    return window.document.text_in(0, Box(0, 0, 595, 842))


def test_remove_tool_deletes_word_and_marks_modified(window: MainWindow, words_pdf: Path) -> None:
    window.open_file(words_pdf)
    window.set_tool(TOOL_REMOVE)
    box = word_box(window, "geheim")
    # A click in the middle of the word is enough thanks to snapping.
    cx, cy = (box.x0 + box.x1) / 2, (box.y0 + box.y1) / 2
    assert window.apply_tool(Box(cx, cy, cx + 0.5, cy + 0.5))
    assert all_text(window) == "Hallo Welt"
    assert window.windowTitle().startswith("words.pdf*")
    assert window._undo_action.isEnabled()


def test_remove_tool_ignores_area_without_text(window: MainWindow, words_pdf: Path) -> None:
    window.open_file(words_pdf)
    window.set_tool(TOOL_REMOVE)
    assert not window.apply_tool(Box(300, 500, 400, 600))
    assert not window.document.is_modified


def test_cover_tool_works_without_text(window: MainWindow, words_pdf: Path) -> None:
    window.open_file(words_pdf)
    window.set_tool(TOOL_COVER)
    assert window.apply_tool(Box(300, 500, 400, 600))
    assert window.document.is_modified


def test_select_tool_does_not_edit(window: MainWindow, words_pdf: Path) -> None:
    window.open_file(words_pdf)
    window.set_tool(TOOL_SELECT)
    assert not window.apply_tool(word_box(window, "geheim"))


def test_undo_redo_actions(window: MainWindow, words_pdf: Path) -> None:
    window.open_file(words_pdf)
    window.set_tool(TOOL_REMOVE)
    window.apply_tool(word_box(window, "geheim"))
    window.undo()
    assert all_text(window) == "Hallo geheim Welt"
    assert not window._undo_action.isEnabled()
    window.redo()
    assert all_text(window) == "Hallo Welt"


def test_closing_modified_document_can_be_cancelled(window: MainWindow, words_pdf: Path) -> None:
    window.open_file(words_pdf)
    window.set_tool(TOOL_COVER)
    window.apply_tool(Box(10, 10, 50, 50))
    window._confirm_discard = lambda: False
    assert not window.close_document()
    assert window.document is not None
    window._confirm_discard = lambda: True
    assert window.close_document()


def test_cover_color_is_persisted(window: MainWindow) -> None:
    from PySide6.QtGui import QColor

    window.set_cover_color(QColor("#ff0000"))
    assert window._settings.value("cover_color") == "#ff0000"


def test_edit_tool_replaces_word(window: MainWindow, words_pdf: Path) -> None:
    window.open_file(words_pdf)
    window.set_tool(TOOL_EDIT)
    asked = []
    window._ask_text_change = lambda current, _style: asked.append(current) or TextFormat("offen")
    assert window.apply_tool(word_box(window, "geheim"))
    assert asked == ["geheim"]
    assert all_text(window) == "Hallo offen Welt"
    assert "Text geändert" in window.statusBar().currentMessage()


def test_edit_tool_cancel_changes_nothing(window: MainWindow, words_pdf: Path) -> None:
    window.open_file(words_pdf)
    window.set_tool(TOOL_EDIT)
    window._ask_text_change = lambda current, _style: None
    assert not window.apply_tool(word_box(window, "geheim"))
    assert not window.document.is_modified


def test_move_tool_selects_then_moves_text(window: MainWindow, words_pdf: Path) -> None:
    window.open_file(words_pdf)
    window.set_tool(TOOL_MOVE)
    before = word_box(window, "geheim")
    assert not window.apply_tool(before)  # first step only selects
    assert window._page_view.canvas.selection == before
    assert window.move_selection(0, 50)
    after = word_box(window, "geheim")
    assert after.y0 == pytest.approx(before.y0 + 50, abs=0.5)
    # The selection follows the moved text, so it can be moved again.
    wait_until(lambda: window._pending_selection is None)
    selection = window._page_view.canvas.selection
    assert selection is not None and selection.y0 == pytest.approx(after.y0, abs=1)


def test_move_tool_arrow_keys(window: MainWindow, words_pdf: Path) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    window.open_file(words_pdf)
    window.set_tool(TOOL_MOVE)
    before = word_box(window, "geheim")
    window.apply_tool(before)
    QTest.keyClick(window._page_view.canvas, Qt.Key.Key_Right, Qt.KeyboardModifier.ShiftModifier)
    assert word_box(window, "geheim").x0 == pytest.approx(before.x0 + 10, abs=0.5)


def test_page_list_is_a_movable_dock(window: MainWindow) -> None:
    from PySide6.QtWidgets import QDockWidget

    dock = window.findChild(QDockWidget, "pagesDock")
    assert dock is not None
    assert dock.features() & QDockWidget.DockWidgetFeature.DockWidgetMovable


def test_qt_dialog_buttons_are_german(qapp) -> None:
    from PySide6.QtWidgets import QDialogButtonBox

    from src.ui.translation import install_german_translation

    assert install_german_translation(qapp)
    box = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
    assert box.buttons()[0].text() == "Abbrechen"


def test_first_save_asks_for_new_name_and_keeps_original(
    window: MainWindow, words_pdf: Path, tmp_path: Path
) -> None:
    window.open_file(words_pdf)
    original = words_pdf.read_bytes()
    window.set_tool(TOOL_REMOVE)
    window.apply_tool(word_box(window, "geheim"))

    target = tmp_path / "words-angepasst.pdf"
    asked = []
    window._ask_save_path = lambda: asked.append(True) or target
    assert window.save()
    assert asked and target.exists()
    assert words_pdf.read_bytes() == original  # original untouched

    # Further saves go to the new file without asking again.
    window.apply_tool(word_box(window, "Welt"))
    window._ask_save_path = lambda: pytest.fail("should not ask again")
    assert window.save()
    assert not window.document.is_modified


def test_cancelled_save_dialog_saves_nothing(window: MainWindow, words_pdf: Path) -> None:
    window.open_file(words_pdf)
    window.set_tool(TOOL_COVER)
    window.apply_tool(Box(10, 10, 50, 50))
    window._ask_save_path = lambda: None
    assert not window.save()
    assert window.document.is_modified


def test_toolbar_has_separate_save_as_button(window: MainWindow) -> None:
    from PySide6.QtWidgets import QToolBar

    toolbar = window.findChild(QToolBar, "mainToolbar")
    assert window._save_as_action in toolbar.actions()
    assert window._save_action in toolbar.actions()


def test_menu_entries_have_distinct_icons(window: MainWindow) -> None:
    actions = [*window._icon_actions.values(), *window._tool_actions.values()]
    images = [act.icon().pixmap(32, 32).toImage() for act in actions]
    for index, image in enumerate(images):
        assert not image.isNull()
        assert all(image != other for other in images[index + 1 :])


def test_icons_follow_theme(window: MainWindow) -> None:
    before = window._save_action.icon().pixmap(32, 32).toImage()
    window.toggle_theme()
    assert window._save_action.icon().pixmap(32, 32).toImage() != before


def test_tooltips_name_action_and_shortcut(window: MainWindow) -> None:
    assert window._undo_action.toolTip().startswith("Rückgängig (")
    assert "Text im Bereich" in window._tool_actions[TOOL_REMOVE].toolTip()


def test_window_has_app_icon(window: MainWindow) -> None:
    icon = window.windowIcon()
    assert not icon.isNull()
    assert bool(icon.availableSizes())


def test_resource_path_uses_meipass_when_frozen(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import sys

    from src.ui.main_window import resource_path

    assert resource_path(Path("assets") / "TippEx.ico").is_file()
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    assert resource_path("assets/TippEx.ico") == tmp_path / "assets" / "TippEx.ico"


def test_redact_tool_blackens_and_saves(
    window: MainWindow, sample_pdf: Path, tmp_path: Path
) -> None:
    window.open_file(sample_pdf)
    window.set_tool(TOOL_REDACT)
    assert not window.apply_tool(Box(300, 500, 300.5, 500.5))  # click on empty space
    box = window.document.words(0)[0][0]
    x, y = (box.x0 + box.x1) / 2, (box.y0 + box.y1) / 2
    assert window.apply_tool(Box(x, y, x + 1, y + 1))  # click on a word
    assert window._undo_action.isEnabled()
    # Further words can still be clicked before saving.
    assert window.document.words(0)
    assert window.save_as(tmp_path / "out.pdf")
    assert "endgültig entfernt" in window.statusBar().currentMessage()
    assert not window._undo_action.isEnabled()
    assert [text for _, text in window.document.words(0)] == ["1"]  # of "Testseite 1"


def test_redact_tool_covers_everything_marked(window: MainWindow, sample_pdf: Path) -> None:
    window.open_file(sample_pdf)
    window.set_tool(TOOL_REDACT)
    window.apply_tool(Box(60, 90, 400, 400))  # larger than the text in it
    page = window.document.render_page(0, 1)
    offset = 390 * page.stride + 390 * 3
    assert page.samples[offset : offset + 3] == b"\0\0\0"


def test_saving_tells_which_pages_lost_their_ocr_text(window: MainWindow, tmp_path: Path) -> None:
    source = tmp_path / "scan.pdf"
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.draw_rect((70, 80, 90, 110), fill=(0, 0, 0))
        page.insert_text((72, 100), "Erkannt", fontsize=14, render_mode=3)
        doc.save(source)
    window.open_file(source)
    window.set_tool(TOOL_REDACT)
    window.apply_tool(Box(300, 300, 350, 350))
    assert window.save_as(tmp_path / "out.pdf")
    assert "Auf Seite 1 ist Text" in window.statusBar().currentMessage()
