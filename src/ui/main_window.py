"""Main editor window: page list on the left, page preview in the center."""

import sys
from pathlib import Path

from PySide6.QtCore import QByteArray, QSettings, QSize, Qt, QThread, Signal
from PySide6.QtGui import (
    QAction,
    QActionGroup,
    QCloseEvent,
    QColor,
    QDragEnterEvent,
    QDropEvent,
    QIcon,
    QImage,
    QKeySequence,
    QPixmap,
)
from PySide6.QtWidgets import (
    QApplication,
    QColorDialog,
    QDockWidget,
    QFileDialog,
    QInputDialog,
    QLabel,
    QListView,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QToolBar,
    QToolButton,
)

from src.core import Box, PdfDocument, PdfOpenError, PdfSaveError, TextEditError
from src.ui.icons import line_icon, swatch_icon
from src.ui.page_view import PageView
from src.ui.render_worker import RenderWorker
from src.ui.themes import Theme, color, stylesheet, tool_color

APP_TITLE = "TippExPdf"
ZOOM_LEVELS = (0.25, 0.5, 0.75, 1.0, 1.25, 1.5, 2.0, 3.0, 4.0)
THUMBNAIL_WIDTH = 120
PDF_FILTER = "PDF-Dateien (*.pdf)"
TOOL_SELECT = "select"
TOOL_COVER = "cover"
TOOL_REMOVE = "remove"
TOOL_EDIT = "edit"
TOOL_MOVE = "move"


class MainWindow(QMainWindow):
    # Signals to the render worker (queued across threads).
    _request_page = Signal(object, int, int, float)
    _request_thumbnails = Signal(object, int, float)
    _request_thumbnail = Signal(object, int, int, float)

    def __init__(self, settings: QSettings | None = None) -> None:
        super().__init__()
        icon = QApplication.windowIcon()
        if icon.isNull():
            icon = app_icon()
        if not icon.isNull():
            self.setWindowIcon(icon)
        self._settings = settings or QSettings()
        self._document: PdfDocument | None = None
        self._document_id = 0
        self._page_request_id = 0
        self._current_page = 0
        self._zoom = 1.0
        self._theme = Theme(self._settings.value("theme", Theme.LIGHT.value))
        self._tool = TOOL_SELECT
        self._last_edit_box: Box | None = None
        self._pending_selection: Box | None = None
        self._saved_as_in_session = False  # False: "Speichern" asks for a file name first
        self._cover_color = QColor(str(self._settings.value("cover_color", "#ffffff")))

        self._setup_worker()
        self._setup_widgets()
        self._setup_actions()
        self.setAcceptDrops(True)
        self._apply_theme()
        self._restore_geometry()
        self._update_ui_state()

    # ----- setup -----------------------------------------------------------------

    def _setup_worker(self) -> None:
        self._render_thread = QThread(self)
        self._worker = RenderWorker()
        self._worker.moveToThread(self._render_thread)
        self._request_page.connect(self._worker.render_page)
        self._request_thumbnails.connect(self._worker.render_thumbnails)
        self._request_thumbnail.connect(self._worker.render_thumbnail)
        self._worker.page_rendered.connect(self._on_page_rendered)
        self._worker.thumbnail_rendered.connect(self._on_thumbnail_rendered)
        self._render_thread.finished.connect(self._worker.deleteLater)
        self._render_thread.start()

    def _setup_widgets(self) -> None:
        self._page_list = QListWidget()
        self._page_list.setIconSize(QSize(THUMBNAIL_WIDTH, int(THUMBNAIL_WIDTH * 1.42)))
        self._page_list.setViewMode(QListView.ViewMode.IconMode)
        self._page_list.setFlow(QListView.Flow.TopToBottom)
        self._page_list.setWrapping(False)
        self._page_list.setMovement(QListView.Movement.Static)
        self._page_list.setSpacing(6)
        self._page_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._page_list.setMinimumWidth(THUMBNAIL_WIDTH + 48)
        self._page_list.currentRowChanged.connect(self._on_page_selected)

        self._page_view = PageView()
        self._page_view.canvas.area_selected.connect(self._on_area_selected)
        self._page_view.canvas.move_requested.connect(self.move_selection)

        # The page list is a dock: it can be moved to the other side, floated or hidden.
        self._pages_dock = QDockWidget("Seiten", self)
        self._pages_dock.setObjectName("pagesDock")
        self._pages_dock.setWidget(self._page_list)
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, self._pages_dock)
        self.setCentralWidget(self._page_view)

        self._page_label = QLabel()
        self._zoom_label = QLabel()
        self.statusBar().addPermanentWidget(self._page_label)
        self.statusBar().addPermanentWidget(self._zoom_label)

    def _setup_actions(self) -> None:
        def action(text: str, slot, shortcut=None) -> QAction:
            act = QAction(text, self)
            act.triggered.connect(slot)
            if shortcut is not None:
                act.setShortcuts(shortcut if isinstance(shortcut, list) else [shortcut])
            return act

        S = QKeySequence.StandardKey
        self._open_action = action("Öffnen …", self.open_dialog, QKeySequence(S.Open))
        self._save_action = action("Speichern", self.save, QKeySequence(S.Save))
        self._save_as_action = action(
            "Speichern unter …", self.save_as_dialog, QKeySequence(S.SaveAs)
        )
        self._close_action = action("Schließen", self.close_document, QKeySequence(S.Close))
        quit_action = action("Beenden", self.close, QKeySequence(S.Quit))

        self._zoom_in_action = action(
            "Vergrößern", self.zoom_in, [QKeySequence(S.ZoomIn), QKeySequence("Ctrl+=")]
        )
        self._zoom_out_action = action("Verkleinern", self.zoom_out, QKeySequence(S.ZoomOut))
        self._zoom_reset_action = action("Originalgröße", self.zoom_reset, QKeySequence("Ctrl+0"))
        self._zoom_fit_action = action(
            "An Breite anpassen", self.zoom_fit_width, QKeySequence("Ctrl+9")
        )
        self._prev_action = action("Vorherige Seite", self.previous_page, QKeySequence("PgUp"))
        self._next_action = action("Nächste Seite", self.next_page, QKeySequence("PgDown"))

        self._undo_action = action("Rückgängig", self.undo, QKeySequence(S.Undo))
        self._redo_action = action(
            "Wiederholen", self.redo, [QKeySequence(S.Redo), QKeySequence("Ctrl+Y")]
        )

        self._tool_group = QActionGroup(self)
        self._tool_actions: dict[str, QAction] = {}
        for tool, text, key, tip in (
            (TOOL_SELECT, "Ansehen", "Esc", "Nur ansehen, nichts bearbeiten"),
            (
                TOOL_COVER,
                "Überdecken",
                "Ctrl+1",
                "Bereich mit Farbe überdecken. Der Text darunter bleibt in der Datei erhalten.",
            ),
            (
                TOOL_REMOVE,
                "Text löschen",
                "Ctrl+2",
                "Text im Bereich endgültig aus der Datei entfernen. Bilder bleiben erhalten.",
            ),
            (
                TOOL_EDIT,
                "Text ändern",
                "Ctrl+3",
                "Wort oder Zeile anklicken und durch neuen Text im gleichen Stil ersetzen.",
            ),
            (
                TOOL_MOVE,
                "Verschieben",
                "Ctrl+4",
                "Text ziehen (Strg: ohne Einrasten) oder mit Pfeiltasten schieben (Umschalt: 10 pt).",
            ),
        ):
            act = action(text, lambda _=False, t=tool: self.set_tool(t), QKeySequence(key))
            act.setCheckable(True)
            act.setStatusTip(tip)
            self._tool_group.addAction(act)
            self._tool_actions[tool] = act
        self._tool_actions[TOOL_SELECT].setChecked(True)

        self._color_action = action("Farbe …", self.choose_cover_color)
        self._color_action.setStatusTip("Farbe zum Überdecken wählen")
        self._snap_action = action("Am Text ausrichten", lambda: None)
        self._snap_action.setCheckable(True)
        self._snap_action.setChecked(self._settings.value("snap_to_text", "true") == "true")
        self._snap_action.toggled.connect(
            lambda on: self._settings.setValue("snap_to_text", "true" if on else "false")
        )
        self._snap_action.setIconText("Ausrichten")
        self._snap_action.setStatusTip("Markierung auf die berührten Wörter anpassen")

        self._fullscreen_action = action("Vollbild", self.toggle_fullscreen, QKeySequence("F11"))
        self._fullscreen_action.setCheckable(True)
        self._dark_action = action("Dunkles Design", self.toggle_theme)
        self._dark_action.setCheckable(True)
        self._dark_action.setChecked(self._theme is Theme.DARK)

        self._icon_actions = {
            "open": self._open_action,
            "save": self._save_action,
            "save_as": self._save_as_action,
            "close": self._close_action,
            "quit": quit_action,
            "undo": self._undo_action,
            "redo": self._redo_action,
            "snap": self._snap_action,
            "previous": self._prev_action,
            "next": self._next_action,
            "zoom_in": self._zoom_in_action,
            "zoom_out": self._zoom_out_action,
            "zoom_reset": self._zoom_reset_action,
            "zoom_fit": self._zoom_fit_action,
            "fullscreen": self._fullscreen_action,
            "dark": self._dark_action,
        }
        for act in [
            *self._icon_actions.values(),
            *self._tool_actions.values(),
            self._color_action,
        ]:
            act.setToolTip(_tooltip(act))

        file_menu = self.menuBar().addMenu("&Datei")
        file_menu.addActions([self._open_action, self._save_action, self._save_as_action])
        file_menu.addSeparator()
        file_menu.addActions([self._close_action, quit_action])

        edit_menu = self.menuBar().addMenu("&Bearbeiten")
        edit_menu.addActions([self._undo_action, self._redo_action])
        edit_menu.addSeparator()
        edit_menu.addActions(list(self._tool_actions.values()))
        edit_menu.addSeparator()
        edit_menu.addActions([self._color_action, self._snap_action])

        view_menu = self.menuBar().addMenu("&Ansicht")
        view_menu.addActions(
            [
                self._zoom_in_action,
                self._zoom_out_action,
                self._zoom_reset_action,
                self._zoom_fit_action,
            ]
        )
        view_menu.addSeparator()
        view_menu.addActions([self._prev_action, self._next_action])
        view_menu.addSeparator()
        view_menu.addActions([self._fullscreen_action, self._dark_action])

        toolbar = self._create_toolbar()

        view_menu.addSeparator()
        pages_toggle = self._pages_dock.toggleViewAction()
        pages_toggle.setText("Seitenleiste")
        view_menu.addAction(pages_toggle)
        toolbar_toggle = toolbar.toggleViewAction()
        toolbar_toggle.setText("Werkzeugleiste")
        view_menu.addAction(toolbar_toggle)

    def _create_toolbar(self) -> QToolBar:
        toolbar = self.addToolBar("Werkzeuge")
        toolbar.setObjectName("mainToolbar")
        toolbar.setMovable(True)
        toolbar.setIconSize(QSize(22, 22))
        toolbar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
        history = [self._undo_action, self._redo_action]
        navigation = [self._prev_action, self._next_action]
        zoom = [self._zoom_out_action, self._zoom_in_action, self._zoom_fit_action]
        groups = (
            [self._open_action, self._save_action, self._save_as_action],
            history,
            list(self._tool_actions.values()),
            [self._color_action, self._snap_action],
            navigation,
            zoom,
        )
        for index, group in enumerate(groups):
            if index:
                toolbar.addSeparator()
            toolbar.addActions(group)

        # Well-known symbols need no label. This leaves the labels to files and tools.
        for act in [*history, *navigation, *zoom]:
            toolbar.widgetForAction(act).setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        # The stylesheet gives every active tool its own color.
        for tool, act in self._tool_actions.items():
            toolbar.widgetForAction(act).setProperty("tool", tool)
        return toolbar

    # ----- document handling -----------------------------------------------------

    @property
    def document(self) -> PdfDocument | None:
        return self._document

    @property
    def current_page(self) -> int:
        return self._current_page

    @property
    def zoom(self) -> float:
        return self._zoom

    def open_dialog(self) -> None:
        start_dir = str(self._settings.value("last_dir", str(Path.home())))
        path, _ = QFileDialog.getOpenFileName(self, "PDF öffnen", start_dir, PDF_FILTER)
        if path:
            self.open_file(Path(path))

    def open_file(self, path: Path) -> bool:
        try:
            document = PdfDocument(path)
        except PdfOpenError as exc:
            QMessageBox.warning(self, APP_TITLE, f"Die Datei konnte nicht geöffnet werden:\n{exc}")
            return False

        if not self.close_document():
            document.close()
            return False
        self._document = document
        self._saved_as_in_session = False
        self._document_id += 1
        self._settings.setValue("last_dir", str(path.parent))

        self._page_list.blockSignals(True)
        placeholder = QPixmap(THUMBNAIL_WIDTH, int(THUMBNAIL_WIDTH * 1.42))
        placeholder.fill(Qt.GlobalColor.white)
        for index in range(document.page_count):
            item = QListWidgetItem(_thumbnail_icon(placeholder), f"Seite {index + 1}")
            item.setTextAlignment(Qt.AlignmentFlag.AlignHCenter)
            self._page_list.addItem(item)
        self._page_list.blockSignals(False)

        width, _ = document.page_size(0)
        self._request_thumbnails.emit(document, self._document_id, THUMBNAIL_WIDTH / width)
        self._current_page = 0
        self._page_list.setCurrentRow(0)
        self._render_current_page()
        self._update_ui_state()
        return True

    def close_document(self) -> bool:
        """Close the current document. Returns False if the user cancelled."""
        if self._document is None:
            return True
        if self._document.is_modified and not self._confirm_discard():
            return False
        self._document.close()
        self._document = None
        self._document_id += 1  # invalidates thumbnails still in flight
        self._page_list.clear()
        self._page_view.show_placeholder()
        self._update_ui_state()
        return True

    def _confirm_discard(self) -> bool:
        """Ask what to do with unsaved changes. Returns True if it is fine to continue."""
        answer = QMessageBox.question(
            self,
            APP_TITLE,
            f"„{self._document.path.name}“ enthält ungespeicherte Änderungen.\n"
            "Möchtest du sie speichern?",
            QMessageBox.StandardButton.Save
            | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Save,
        )
        if answer == QMessageBox.StandardButton.Save:
            return self.save()
        return answer == QMessageBox.StandardButton.Discard

    def save(self) -> bool:
        """Save the document. The originally opened file is never overwritten silently:
        the first save asks for a file name (suggesting a new one)."""
        if self._document is None:
            return False
        if not self._saved_as_in_session:
            return self.save_as_dialog()
        try:
            self._document.save()
        except PdfSaveError as exc:
            QMessageBox.critical(self, APP_TITLE, f"Speichern fehlgeschlagen:\n{exc}")
            return False
        self.statusBar().showMessage("Gespeichert", 3000)
        self._update_ui_state()
        return True

    def save_as_dialog(self) -> bool:
        if self._document is None:
            return False
        path = self._ask_save_path()
        return path is not None and self.save_as(path)

    def _ask_save_path(self) -> Path | None:
        """Ask for a target file. The dialog asks before overwriting an existing file."""
        assert self._document is not None
        current = self._document.path
        if self._saved_as_in_session:
            suggestion = current
        else:
            suggestion = current.with_name(current.stem + "-angepasst.pdf")
        path, _ = QFileDialog.getSaveFileName(self, "Speichern unter", str(suggestion), PDF_FILTER)
        return Path(path) if path else None

    def save_as(self, path: Path) -> bool:
        if self._document is None:
            return False
        try:
            self._document.save_as(path)
        except PdfSaveError as exc:
            QMessageBox.critical(self, APP_TITLE, f"Speichern fehlgeschlagen:\n{exc}")
            return False
        self._saved_as_in_session = True
        self.statusBar().showMessage(f"Gespeichert als {path.name}", 3000)
        self._settings.setValue("last_dir", str(path.parent))
        self._update_ui_state()
        return True

    # ----- editing ---------------------------------------------------------------

    @property
    def tool(self) -> str:
        return self._tool

    def set_tool(self, tool: str) -> None:
        self._tool = tool
        self._tool_actions[tool].setChecked(True)
        self._page_view.canvas.set_selecting_enabled(tool != TOOL_SELECT)

    def choose_cover_color(self) -> None:
        color = QColorDialog.getColor(self._cover_color, self, "Farbe zum Überdecken")
        if color.isValid():
            self.set_cover_color(color)

    def set_cover_color(self, color: QColor) -> None:
        self._cover_color = color
        self._settings.setValue("cover_color", color.name())
        self._update_color_icon()

    def _update_color_icon(self) -> None:
        self._color_action.setIcon(
            swatch_icon(
                self._cover_color, color(self._theme, "muted"), color(self._theme, "disabled")
            )
        )

    def _update_icons(self) -> None:
        disabled = color(self._theme, "disabled")
        for name, act in self._icon_actions.items():
            act.setIcon(line_icon(name, color(self._theme, "text"), disabled))
        for tool, act in self._tool_actions.items():
            act.setIcon(line_icon(tool, tool_color(self._theme, tool), disabled))
        self._update_color_icon()
        # Qt's own arrow for hidden toolbar entries is hard to see on the dark theme.
        overflow = self.findChild(QToolButton, "qt_toolbar_ext_button")
        if overflow is not None:
            overflow.setIcon(line_icon("more", color(self._theme, "text"), disabled))

    def apply_tool(self, box: Box) -> bool:
        """Apply the active tool to an area of the current page. Returns True on change."""
        if self._document is None or self._tool == TOOL_SELECT:
            return False
        page = self._current_page
        target = box.normalized()
        if self._tool == TOOL_EDIT:
            return self._edit_text(page, target)
        if self._tool == TOOL_MOVE:
            return self._select_for_move(page, target)
        if self._snap_action.isChecked():
            snapped = self._document.snap_to_text(page, target)
            if snapped is not None:
                target = snapped
            elif self._tool == TOOL_REMOVE or target.is_empty:
                self.statusBar().showMessage("Im markierten Bereich ist kein Text.", 4000)
                return False
        if target.is_empty:
            return False
        if self._tool == TOOL_REMOVE and not self._document.text_in(page, target):
            self.statusBar().showMessage("Im markierten Bereich ist kein Text.", 4000)
            return False

        if self._tool == TOOL_COVER:
            color = self._cover_color
            self._document.cover_area(page, target, (color.redF(), color.greenF(), color.blueF()))
            self.statusBar().showMessage("Bereich überdeckt", 3000)
        else:
            self._document.remove_text(page, target)
            self.statusBar().showMessage("Text gelöscht", 3000)
        self._last_edit_box = target
        self._refresh_after_edit([page])
        return True

    def _edit_text(self, page: int, box: Box) -> bool:
        assert self._document is not None
        target = self._document.snap_to_text(page, box)
        if target is None:
            self.statusBar().showMessage("Hier ist kein Text. Klicke auf ein Wort.", 4000)
            return False
        try:
            style = self._document.text_style(page, target)
        except TextEditError as exc:
            self.statusBar().showMessage(str(exc), 6000)
            return False
        current = self._document.text_in(page, target)
        new_text = self._ask_new_text(current, f"{style.font}, {style.size:.1f} pt")
        if new_text is None or new_text == current:
            return False
        try:
            result = self._document.replace_text(page, target, new_text)
        except TextEditError as exc:
            self.statusBar().showMessage(str(exc), 6000)
            return False

        font = result.font
        if font.source == "original":
            message = "Text geändert (Originalschrift)."
        elif font.source == "system":
            message = (
                "Text geändert. Die eingebettete Schrift war unvollständig, "
                f"verwendet wurde „{font.display_name}“ von deinem System."
            )
        else:
            message = f"Text geändert mit Ersatzschrift „{font.display_name}“."
        if result.moved_rest_of_line:
            message += " Der Rest der Zeile wurde passend verschoben."
        self.statusBar().showMessage(message, 10000)
        self._last_edit_box = target
        self._refresh_after_edit([page])
        return True

    def _select_for_move(self, page: int, box: Box) -> bool:
        assert self._document is not None
        snapped = self._document.snap_to_text(page, box)
        self._show_move_selection(snapped)
        if snapped is None:
            self.statusBar().showMessage("Hier ist kein Text. Klicke auf ein Wort.", 4000)
            return False
        self.statusBar().showMessage(
            "Markierung ziehen (Strg = ohne Einrasten) oder mit den Pfeiltasten verschieben "
            "(Umschalt = 10 pt).",
            6000,
        )
        self._page_view.canvas.setFocus()
        return False  # nothing changed yet

    def _show_move_selection(self, box: Box | None) -> None:
        alignment = None
        if self._document is not None and box is not None:
            alignment = self._document.alignment_context(self._current_page, box)
        self._page_view.canvas.set_selection(box, alignment)

    def move_selection(self, dx: float, dy: float) -> bool:
        """Move the text selected with the move tool by (dx, dy) points."""
        selection = self._page_view.canvas.selection
        if self._document is None or selection is None:
            return False
        try:
            new_box = self._document.move_text(self._current_page, selection, dx, dy)
        except TextEditError as exc:
            self.statusBar().showMessage(str(exc), 6000)
            return False
        self._pending_selection = new_box
        self._refresh_after_edit([self._current_page])
        return True

    def _ask_new_text(self, current: str, style_description: str) -> str | None:
        text, ok = QInputDialog.getText(
            self, "Text ändern", f"Neuer Text ({style_description}):", text=current
        )
        return text if ok else None

    def undo(self) -> None:
        if self._document is not None and self._document.can_undo:
            self._document.undo()
            self._refresh_after_edit(range(self._document.page_count))

    def redo(self) -> None:
        if self._document is not None and self._document.can_redo:
            self._document.redo()
            self._refresh_after_edit(range(self._document.page_count))

    def _on_area_selected(self, box: Box) -> None:
        self.apply_tool(box)

    def _refresh_after_edit(self, pages) -> None:
        assert self._document is not None
        width, _ = self._document.page_size(0)
        for index in pages:
            self._request_thumbnail.emit(
                self._document, self._document_id, index, THUMBNAIL_WIDTH / width
            )
        self._render_current_page()
        self._update_ui_state()

    # ----- navigation and zoom ---------------------------------------------------

    def go_to_page(self, index: int) -> None:
        if self._document is None:
            return
        index = max(0, min(index, self._document.page_count - 1))
        if index != self._page_list.currentRow():
            self._page_list.setCurrentRow(index)  # triggers _on_page_selected
        elif index != self._current_page:
            self._on_page_selected(index)

    def next_page(self) -> None:
        self.go_to_page(self._current_page + 1)

    def previous_page(self) -> None:
        self.go_to_page(self._current_page - 1)

    def set_zoom(self, zoom: float) -> None:
        self._zoom = max(ZOOM_LEVELS[0], min(zoom, ZOOM_LEVELS[-1]))
        self._render_current_page()
        self._update_ui_state()

    def zoom_in(self) -> None:
        self.set_zoom(next((z for z in ZOOM_LEVELS if z > self._zoom + 1e-6), ZOOM_LEVELS[-1]))

    def zoom_out(self) -> None:
        smaller = [z for z in ZOOM_LEVELS if z < self._zoom - 1e-6]
        self.set_zoom(smaller[-1] if smaller else ZOOM_LEVELS[0])

    def zoom_reset(self) -> None:
        self.set_zoom(1.0)

    def zoom_fit_width(self) -> None:
        if self._document is None:
            return
        width, _ = self._document.page_size(self._current_page)
        available = self._page_view.viewport().width() - 24
        self.set_zoom(available / width)

    def _on_page_selected(self, row: int) -> None:
        if self._document is None or row < 0:
            return
        if row != self._current_page:
            self._page_view.canvas.set_selection(None)
        self._current_page = row
        self._render_current_page()
        self._update_ui_state()

    def _render_current_page(self) -> None:
        if self._document is None:
            return
        self._page_request_id += 1
        ratio = self.devicePixelRatioF()
        self._request_page.emit(
            self._document, self._page_request_id, self._current_page, self._zoom * ratio
        )

    def _on_page_rendered(self, request_id: int, _index: int, image: QImage) -> None:
        if request_id != self._page_request_id:
            return  # a newer request is already on its way
        image.setDevicePixelRatio(self.devicePixelRatioF())
        selection = self._pending_selection or self._page_view.canvas.selection
        self._pending_selection = None
        self._page_view.show_image(image, self._zoom)
        if self._tool == TOOL_MOVE and selection is not None:
            self._show_move_selection(selection)
        if self._last_edit_box is not None:
            self._page_view.canvas.flash_box(self._last_edit_box)
            self._last_edit_box = None

    def _on_thumbnail_rendered(self, document_id: int, index: int, image: QImage) -> None:
        if document_id != self._document_id or index >= self._page_list.count():
            return
        self._page_list.item(index).setIcon(_thumbnail_icon(QPixmap.fromImage(image)))

    # ----- window state, theme ---------------------------------------------------

    def toggle_fullscreen(self) -> None:
        if self.isFullScreen():
            self.showNormal()
        else:
            self.showFullScreen()
        self._fullscreen_action.setChecked(self.isFullScreen())

    def toggle_theme(self) -> None:
        self._theme = Theme.LIGHT if self._theme is Theme.DARK else Theme.DARK
        self._settings.setValue("theme", self._theme.value)
        self._apply_theme()

    def _apply_theme(self) -> None:
        self.setStyleSheet(stylesheet(self._theme))
        self._update_icons()
        self._dark_action.setChecked(self._theme is Theme.DARK)

    def _update_ui_state(self) -> None:
        has_doc = self._document is not None
        for act in (
            self._save_action,
            self._save_as_action,
            self._close_action,
            self._zoom_in_action,
            self._zoom_out_action,
            self._zoom_reset_action,
            self._zoom_fit_action,
        ):
            act.setEnabled(has_doc)
        for act in [*self._tool_actions.values(), self._color_action, self._snap_action]:
            act.setEnabled(has_doc)
        self._undo_action.setEnabled(has_doc and self._document.can_undo)
        self._redo_action.setEnabled(has_doc and self._document.can_redo)
        page_count = self._document.page_count if has_doc else 0
        self._prev_action.setEnabled(has_doc and self._current_page > 0)
        self._next_action.setEnabled(has_doc and self._current_page < page_count - 1)
        self._page_label.setText(
            f"Seite {self._current_page + 1} / {page_count}" if has_doc else ""
        )
        self._zoom_label.setText(f"{round(self._zoom * 100)} %" if has_doc else "")
        if has_doc:
            marker = "*" if self._document.is_modified else ""
            self.setWindowTitle(f"{self._document.path.name}{marker} – {APP_TITLE}")
        else:
            self.setWindowTitle(APP_TITLE)

    def _restore_geometry(self) -> None:
        state = self._settings.value("window_state")
        if isinstance(state, QByteArray):
            self.restoreState(state)
        geometry = self._settings.value("geometry")
        if isinstance(geometry, QByteArray) and self.restoreGeometry(geometry):
            return
        self.resize(1200, 800)

    # ----- Qt events -------------------------------------------------------------

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        urls = event.mimeData().urls()
        if urls and urls[0].toLocalFile().lower().endswith(".pdf"):
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:
        self.open_file(Path(event.mimeData().urls()[0].toLocalFile()))

    def closeEvent(self, event: QCloseEvent) -> None:
        if not self.close_document():
            event.ignore()
            return
        self._settings.setValue("geometry", self.saveGeometry())
        self._settings.setValue("window_state", self.saveState())
        self._render_thread.quit()
        self._render_thread.wait()
        super().closeEvent(event)


def _tooltip(action: QAction) -> str:
    """Name, shortcut and explanation of an action."""
    text = action.text().removesuffix(" …")
    if not action.shortcut().isEmpty():
        text += f" ({action.shortcut().toString(QKeySequence.SequenceFormat.NativeText)})"
    return f"{text}\n{action.statusTip()}" if action.statusTip() else text


def _thumbnail_icon(pixmap: QPixmap) -> QIcon:
    """Icon that is not tinted when its item is selected."""
    icon = QIcon()
    icon.addPixmap(pixmap, QIcon.Mode.Normal)
    icon.addPixmap(pixmap, QIcon.Mode.Selected)
    return icon


def resource_path(relative: str | Path) -> Path:
    """Resolve a resource path for source runs and PyInstaller builds."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2]))
    return base / relative


def app_icon() -> QIcon:
    """Return the application icon, or an empty QIcon if missing."""
    path = resource_path(Path("assets") / "TippEx.ico")
    return QIcon(str(path)) if path.is_file() else QIcon()


def application_settings() -> QSettings:
    QApplication.setOrganizationName(APP_TITLE)
    QApplication.setApplicationName(APP_TITLE)
    return QSettings()
