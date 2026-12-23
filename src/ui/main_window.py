"""Main editor window: page list on the left, page preview in the center."""

import sys
from collections.abc import Callable, Iterable
from pathlib import Path

from PySide6.QtCore import QByteArray, QPoint, QPointF, QSettings, QSize, Qt, QThread, Signal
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
    QLabel,
    QMainWindow,
    QMessageBox,
    QToolBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from src.core import (
    Box,
    FontChoice,
    PageEditError,
    PdfDocument,
    PdfOpenError,
    PdfSaveError,
    RedactionResult,
    TextEditError,
    TextMatch,
    TextStyle,
)
from src.ui.icons import line_icon, swatch_icon
from src.ui.page_list import THUMBNAIL_WIDTH, PageList
from src.ui.page_view import PageView
from src.ui.render_worker import RenderWorker
from src.ui.search_bar import SearchBar
from src.ui.text_dialog import TextDialog, TextFormat
from src.ui.themes import Theme, color, stylesheet, tool_color

APP_TITLE = "TippExPdf"
OVERLAP_WARNING = " Achtung: Der Text stößt an den Nachbartext oder den Seitenrand."
ZOOM_LEVELS = (0.25, 0.5, 0.75, 1.0, 1.25, 1.5, 2.0, 3.0, 4.0)
PDF_FILTER = "PDF-Dateien (*.pdf)"
TOOL_SELECT = "select"
TOOL_COVER = "cover"
TOOL_REMOVE = "remove"
TOOL_REDACT = "redact"
TOOL_EDIT = "edit"
TOOL_MOVE = "move"
TOOL_INSERT = "insert"


class MainWindow(QMainWindow):
    # Signals to the render worker (queued across threads).
    _request_page = Signal(object, int, int, float)
    _request_thumbnails = Signal(object, int, float)
    _request_thumbnail = Signal(object, int, int, float)
    _request_search = Signal(object, int, str, bool)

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
        self._zoom_anchor: tuple[QPointF, QPointF] | None = None  # page point, viewport position
        self._search_request_id = 0
        self._matches: list[TextMatch] = []
        self._current_match: int | None = None
        self._preferred_match: int | None = None  # match to activate after the next search
        self._scroll_to_match = False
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
        self._request_search.connect(self._worker.search)
        self._worker.search_finished.connect(self._on_search_finished)
        self._worker.page_rendered.connect(self._on_page_rendered)
        self._worker.thumbnail_rendered.connect(self._on_thumbnail_rendered)
        self._render_thread.finished.connect(self._worker.deleteLater)
        self._render_thread.start()

    def _setup_widgets(self) -> None:
        self._page_list = PageList()
        self._page_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._page_list.customContextMenuRequested.connect(self._show_page_menu)
        self._page_list.pages_dropped.connect(self.move_pages_to)
        self._page_list.itemSelectionChanged.connect(self._update_page_actions)
        self._page_list.currentRowChanged.connect(self._on_page_selected)

        self._page_view = PageView()
        self._page_view.canvas.area_selected.connect(self._on_area_selected)
        self._page_view.canvas.move_requested.connect(self.move_selection)
        self._page_view.zoom_requested.connect(self.zoom_at)

        self._search_bar = SearchBar()
        self._search_bar.hide()
        self._search_bar.query_changed.connect(self._on_query_changed)
        self._search_bar.step_requested.connect(self.step_match)
        self._search_bar.replace_requested.connect(self.replace_match)
        self._search_bar.replace_all_requested.connect(self.replace_all)
        self._search_bar.redact_requested.connect(self.redact_match)
        self._search_bar.redact_all_requested.connect(self.redact_all)
        self._search_bar.closed.connect(self.close_search)

        # The page list is a dock: it can be moved to the other side, floated or hidden.
        self._pages_dock = QDockWidget("Seiten", self)
        self._pages_dock.setObjectName("pagesDock")
        self._pages_dock.setWidget(self._page_list)
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, self._pages_dock)
        center = QWidget()
        layout = QVBoxLayout(center)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._search_bar)
        layout.addWidget(self._page_view)
        self.setCentralWidget(center)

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
            (
                TOOL_INSERT,
                "Text einfügen",
                "Ctrl+5",
                "Auf die Stelle klicken, an der neuer Text auf der Grundlinie beginnen soll.",
            ),
            (
                TOOL_REDACT,
                "Schwärzen",
                "Ctrl+6",
                "Wort oder Bereich markieren. Der Inhalt wird beim Speichern endgültig entfernt.",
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

        self._symbols_action = action("Mit zufälligen Symbolen schwärzen", lambda: None)
        self._symbols_action.setCheckable(True)
        self._symbols_action.setStatusTip(
            "Text beim Schwärzen durch zufällige Symbole statt durch einen Balken ersetzen"
        )
        self._symbols_action.toggled.connect(self._on_symbols_toggled)
        self._search_bar.symbols_toggled.connect(self._symbols_action.setChecked)
        self._symbols_action.setChecked(self._settings.value("redact_symbols", "false") == "true")

        self._search_action = action(
            "Suchen und ersetzen …", self.open_search, QKeySequence(S.Find)
        )
        self._search_action.setIconText("Suchen")
        self._find_next_action = action("Nächster Treffer", lambda: self.step_match(1), "F3")
        self._find_previous_action = action(
            "Vorheriger Treffer", lambda: self.step_match(-1), "Shift+F3"
        )

        self._rotate_left_action = action(
            "Nach links drehen", lambda: self.rotate_pages(-90), "Ctrl+Shift+R"
        )
        self._rotate_right_action = action(
            "Nach rechts drehen", lambda: self.rotate_pages(90), "Ctrl+R"
        )
        self._page_up_action = action(
            "Nach vorne schieben", lambda: self.shift_pages(-1), "Ctrl+Shift+Up"
        )
        self._page_down_action = action(
            "Nach hinten schieben", lambda: self.shift_pages(1), "Ctrl+Shift+Down"
        )
        self._delete_pages_action = action("Seiten löschen", self.delete_pages, "Del")
        # Only while the page list has the focus, so that the key is harmless elsewhere.
        self._delete_pages_action.setShortcutContext(Qt.ShortcutContext.WidgetShortcut)
        self._page_list.addAction(self._delete_pages_action)
        self._insert_pdf_action = action("PDF einfügen …", self.insert_pdf_dialog, "Ctrl+Shift+I")
        self._page_actions = [
            self._rotate_left_action,
            self._rotate_right_action,
            self._page_up_action,
            self._page_down_action,
            self._delete_pages_action,
            self._insert_pdf_action,
        ]
        for act, tip in zip(
            self._page_actions,
            (
                "Ausgewählte Seiten gegen den Uhrzeigersinn drehen",
                "Ausgewählte Seiten im Uhrzeigersinn drehen",
                "Ausgewählte Seiten eine Position nach vorne schieben",
                "Ausgewählte Seiten eine Position nach hinten schieben",
                "Ausgewählte Seiten aus dem Dokument löschen",
                "Alle Seiten anderer PDF-Dateien nach der aktuellen Seite einfügen",
            ),
            strict=True,
        ):
            act.setStatusTip(tip)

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
            "symbols": self._symbols_action,
            "search": self._search_action,
            "find_next": self._find_next_action,
            "find_previous": self._find_previous_action,
            "rotate_left": self._rotate_left_action,
            "rotate_right": self._rotate_right_action,
            "page_up": self._page_up_action,
            "page_down": self._page_down_action,
            "delete_pages": self._delete_pages_action,
            "insert_pdf": self._insert_pdf_action,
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
        edit_menu.addActions(
            [self._search_action, self._find_next_action, self._find_previous_action]
        )
        edit_menu.addSeparator()
        edit_menu.addActions(list(self._tool_actions.values()))
        edit_menu.addSeparator()
        edit_menu.addActions([self._color_action, self._snap_action, self._symbols_action])

        self._pages_menu = self.menuBar().addMenu("&Seiten")
        self._pages_menu.addActions([self._rotate_left_action, self._rotate_right_action])
        self._pages_menu.addSeparator()
        self._pages_menu.addActions([self._page_up_action, self._page_down_action])
        self._pages_menu.addSeparator()
        self._pages_menu.addActions([self._insert_pdf_action, self._delete_pages_action])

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

    def _show_page_menu(self, position: QPoint) -> None:
        if self._page_list.itemAt(position) is not None:
            self._pages_menu.popup(self._page_list.viewport().mapToGlobal(position))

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
            [self._search_action],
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

        self._current_page = 0
        self._sync_page_list([0], 0)
        self._render_current_page()
        self._request_all_thumbnails()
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
        self.close_search()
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
        return self._write(self._document.save, "Gespeichert")

    def _write(self, write: Callable[[], None], message: str) -> bool:
        """Save with ``write``. This also carries out pending redactions."""
        assert self._document is not None
        redacting = self._document.has_pending_redactions
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            write()
        except PdfSaveError as exc:
            QApplication.restoreOverrideCursor()
            QMessageBox.critical(self, APP_TITLE, f"Speichern fehlgeschlagen:\n{exc}")
            return False
        QApplication.restoreOverrideCursor()
        if redacting:
            self._page_view.canvas.set_selection(None)
            self._refresh_all_pages()
            message += ". Die geschwärzten Inhalte sind endgültig entfernt."
            lost = self._document.pages_with_lost_text
            if lost:
                numbers = ", ".join(str(index + 1) for index in lost)
                message += (
                    f" Auf Seite {numbers} ist Text zur Sicherheit nicht mehr kopierbar"
                    " (z. B. Texterkennung eines Scans)."
                )
        self.statusBar().showMessage(message, 20000 if redacting else 3000)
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
        document = self._document
        if not self._write(lambda: document.save_as(path), f"Gespeichert als {path.name}"):
            return False
        self._saved_as_in_session = True
        self._settings.setValue("last_dir", str(path.parent))
        return True

    # ----- editing ---------------------------------------------------------------

    @property
    def tool(self) -> str:
        return self._tool

    def set_tool(self, tool: str) -> None:
        self._tool = tool
        self._tool_actions[tool].setChecked(True)
        self._page_view.canvas.set_selecting_enabled(tool != TOOL_SELECT)
        if tool in (TOOL_INSERT, TOOL_REDACT):
            self.statusBar().showMessage(self._tool_actions[tool].statusTip(), 6000)

    def _on_symbols_toggled(self, on: bool) -> None:
        self._settings.setValue("redact_symbols", "true" if on else "false")
        self._search_bar.set_symbols(on)

    def choose_cover_color(self) -> None:
        color = QColorDialog.getColor(self._cover_color, self, "Farbe zum Überdecken")
        if color.isValid():
            self.set_cover_color(color)

    def set_cover_color(self, color: QColor) -> None:
        self._cover_color = color
        self._settings.setValue("cover_color", color.name())
        self._update_color_icon()

    def _update_color_icon(self) -> None:
        self._color_action.setIcon(self._swatch(self._cover_color))

    def _swatch(self, fill: QColor) -> QIcon:
        return swatch_icon(fill, color(self._theme, "muted"), color(self._theme, "disabled"))

    def _update_icons(self) -> None:
        disabled = color(self._theme, "disabled")
        for name, act in self._icon_actions.items():
            act.setIcon(line_icon(name, color(self._theme, "text"), disabled))
        for tool, act in self._tool_actions.items():
            act.setIcon(line_icon(tool, tool_color(self._theme, tool), disabled))
        self._update_color_icon()
        for name, button in (
            ("find_previous", self._search_bar.previous_button),
            ("find_next", self._search_bar.next_button),
            ("close", self._search_bar.close_button),
        ):
            button.setIcon(line_icon(name, color(self._theme, "text"), disabled))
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
        if self._tool == TOOL_INSERT:
            return self._insert_text(page, target.x0, target.y1)
        if self._tool == TOOL_REDACT:
            return self._redact(page, target)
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

    def _redact(self, page: int, box: Box) -> bool:
        assert self._document is not None
        if self._snap_action.isChecked() or box.is_empty:
            snapped = self._document.snap_to_text(page, box)
            if snapped is not None:
                # Whole words, but never less than what was marked, e.g. a picture next to them.
                box = box.union(snapped)
        if box.is_empty:
            self.statusBar().showMessage(
                "Hier ist kein Text. Ziehe mit der Maus einen Bereich auf.", 4000
            )
            return False
        result = self._document.mark_for_redaction(page, box, self._symbols_action.isChecked())
        self._show_redaction_result("Geschwärzt.", result)
        self._refresh_after_edit([page])
        return True

    def _show_redaction_result(self, done: str, result: RedactionResult) -> None:
        message = f"{done} Der Inhalt wird beim Speichern endgültig entfernt."
        if self._symbols_action.isChecked() and result.bars:
            bars = "Mit Balken" if result.count == 1 else f"{result.bars} davon mit Balken"
            message += f" {bars}, weil dort nicht nur sichtbarer Text ist (z. B. ein Bild)."
        self.statusBar().showMessage(message, 10000)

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
        change = self._ask_text_change(current, style)
        if change is None or change == TextFormat(current):
            return False
        try:
            result = self._document.replace_text(
                page,
                target,
                change.text,
                font=change.font,
                size=change.size,
                color=_rgb(change.color) if change.color is not None else None,
            )
        except TextEditError as exc:
            self.statusBar().showMessage(str(exc), 6000)
            return False

        if change.text.strip():
            message = _font_message("Text geändert", result.font)
        else:
            message = "Text gelöscht."
        if result.right_aligned:
            message += " Die Spalte bleibt rechtsbündig."
        elif result.moved_rest_of_line:
            message += " Der Rest der Zeile wurde passend verschoben."
        if result.overlaps:
            message += OVERLAP_WARNING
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

    def _ask_text_change(self, current: str, style: TextStyle) -> TextFormat | None:
        dialog = TextDialog(
            self,
            "Text ändern",
            TextFormat(current, None, style.size, QColor.fromRgbF(*style.color)),
            self._available_fonts(),
            self._swatch,
            original_font=style.font,
        )
        return dialog.result_format() if dialog.exec() else None

    def _insert_text(self, page: int, x: float, y: float) -> bool:
        assert self._document is not None
        new = self._ask_new_text()
        if new is None or not new.text.strip():
            return False
        self._settings.setValue("insert_font", new.font)
        self._settings.setValue("insert_size", new.size)
        self._settings.setValue("insert_color", new.color.name())
        font = self._document.insert_text(page, x, y, new.text, new.font, new.size, _rgb(new.color))
        self.statusBar().showMessage(
            _font_message("Text eingefügt", font)
            + " Mit „Verschieben“ (Strg+4) lässt er sich ausrichten.",
            10000,
        )
        self._refresh_after_edit([page])
        return True

    def _ask_new_text(self) -> TextFormat | None:
        """Ask for text to insert. The style defaults to the one used last."""
        initial = TextFormat(
            "",
            str(self._settings.value("insert_font", "Helvetica")),
            float(self._settings.value("insert_size", 11)),
            QColor(str(self._settings.value("insert_color", "#000000"))),
        )
        dialog = TextDialog(self, "Text einfügen", initial, self._available_fonts(), self._swatch)
        return dialog.result_format() if dialog.exec() else None

    def _available_fonts(self) -> list[str]:
        assert self._document is not None
        # Right after the start, the list of installed fonts may still be in progress.
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            return self._document.available_fonts()
        finally:
            QApplication.restoreOverrideCursor()

    def undo(self) -> None:
        if self._document is not None and self._document.can_undo:
            self._document.undo()
            self._refresh_all_pages()

    def redo(self) -> None:
        if self._document is not None and self._document.can_redo:
            self._document.redo()
            self._refresh_all_pages()

    def _on_area_selected(self, box: Box) -> None:
        self.apply_tool(box)

    def _refresh_after_edit(self, pages: Iterable[int]) -> None:
        """Update everything after the content of some pages changed."""
        assert self._document is not None
        self._render_current_page()
        for index in pages:
            self._request_thumbnail.emit(
                self._document, self._document_id, index, self._thumbnail_zoom()
            )
        self._start_search()
        self._update_ui_state()

    def _refresh_all_pages(self, selected: list[int] | None = None) -> None:
        """Update everything after pages may have been added, removed or moved.

        The first page of ``selected`` is shown; by default, the page number stays the same.
        """
        assert self._document is not None
        selected = selected or [min(self._current_page, self._document.page_count - 1)]
        self._current_page = selected[0]
        self._sync_page_list(selected, self._current_page)
        self._render_current_page()
        self._request_all_thumbnails()
        self._start_search()
        self._update_ui_state()

    def _sync_page_list(self, selected: list[int], current: int) -> None:
        assert self._document is not None
        self._page_list.blockSignals(True)
        self._page_list.set_page_count(self._document.page_count)
        self._page_list.select_pages(selected, current)
        self._page_list.blockSignals(False)

    def _thumbnail_zoom(self) -> float:
        assert self._document is not None
        return THUMBNAIL_WIDTH / self._document.page_size(0)[0]

    def _request_all_thumbnails(self) -> None:
        self._request_thumbnails.emit(self._document, self._document_id, self._thumbnail_zoom())

    # ----- pages -----------------------------------------------------------------

    def selected_pages(self) -> list[int]:
        if self._document is None:
            return []
        return self._page_list.selected_pages() or [self._current_page]

    def rotate_pages(self, degrees: int) -> None:
        pages = self.selected_pages()
        if self._document is None:
            return
        self._page_view.canvas.set_selection(None)
        self._document.rotate_pages(pages, degrees)
        shown = self._current_page if self._current_page in pages else pages[0]
        self._refresh_all_pages([shown, *(page for page in pages if page != shown)])
        self.statusBar().showMessage(f"{_page_count_text(len(pages))} gedreht", 3000)

    def delete_pages(self) -> None:
        pages = self.selected_pages()
        if self._document is None:
            return
        try:
            self._document.delete_pages(pages)
        except PageEditError as exc:
            self.statusBar().showMessage(str(exc), 6000)
            return
        self._page_view.canvas.set_selection(None)
        self._refresh_all_pages([min(pages[0], self._document.page_count - 1)])
        self.statusBar().showMessage(
            f"{_page_count_text(len(pages))} gelöscht. Rückgängig mit Strg+Z.", 6000
        )

    def shift_pages(self, step: int) -> None:
        """Move the selected pages one position up (-1) or down (+1)."""
        pages = self.selected_pages()
        if self._document is None:
            return
        target = pages[0] - 1 if step < 0 else pages[-1] + 2
        if 0 <= target <= self._document.page_count:
            self.move_pages_to(target)

    def move_pages_to(self, target: int) -> None:
        """Move the selected pages in front of the page ``target``."""
        if self._document is None:
            return
        pages = self.selected_pages()
        new_pages = self._document.move_pages(pages, target)
        if new_pages != pages:
            self._page_view.canvas.set_selection(None)
            self._refresh_all_pages(new_pages)
            self.statusBar().showMessage(f"{_page_count_text(len(pages))} verschoben", 3000)

    def insert_pdf_dialog(self) -> None:
        start_dir = str(self._settings.value("last_dir", str(Path.home())))
        paths, _ = QFileDialog.getOpenFileNames(self, "PDF einfügen", start_dir, PDF_FILTER)
        if paths:
            self.insert_pdfs([Path(path) for path in paths])

    def insert_pdfs(self, paths: list[Path]) -> bool:
        """Insert all pages of other files after the current page."""
        if self._document is None:
            return False
        target = self._current_page + 1
        try:
            count = self._document.insert_pdfs(paths, target)
        except PdfOpenError as exc:
            QMessageBox.warning(self, APP_TITLE, f"Die Datei konnte nicht eingefügt werden:\n{exc}")
            return False
        if not count:
            return False
        self._page_view.canvas.set_selection(None)
        self._refresh_all_pages(list(range(target, target + count)))
        self.statusBar().showMessage(f"{_page_count_text(count)} eingefügt", 4000)
        return True

    # ----- search ----------------------------------------------------------------

    def open_search(self) -> None:
        if self._document is None:
            return
        if self._search_bar.isHidden():
            self._search_bar.show()
            self._start_search()
        self._search_bar.focus()

    def close_search(self) -> None:
        self._search_bar.hide()
        self._search_request_id += 1  # ignores results still in flight
        self._matches = []
        self._current_match = None
        self._show_matches()
        self._page_view.canvas.setFocus()

    def _on_query_changed(self) -> None:
        self._current_match = None  # start again at the current page
        self._start_search()

    def _start_search(self) -> None:
        """Search in the background, e.g. for a new query or again after an edit."""
        if self._document is None or self._search_bar.isHidden():
            return
        self._search_request_id += 1
        self._matches = []
        self._show_matches()
        query = self._search_bar.query
        self._search_bar.set_result(None, 0, searching=bool(query))
        if query:
            self._request_search.emit(
                self._document, self._search_request_id, query, self._search_bar.match_case
            )

    def _on_search_finished(self, request_id: int, matches: list[TextMatch]) -> None:
        if request_id != self._search_request_id:
            return
        self._matches = matches
        preferred, self._preferred_match = self._preferred_match, None
        if not matches:
            self._current_match = None
        elif preferred is not None:
            self._activate_match(preferred % len(matches))
        elif self._current_match is None:
            following = (i for i, m in enumerate(matches) if m.page >= self._current_page)
            self._activate_match(next(following, 0))
        else:  # after another edit: do not jump away from it
            self._current_match = min(self._current_match, len(matches) - 1)
        self._search_bar.set_result(self._current_match, len(matches))
        self._show_matches()

    def step_match(self, step: int) -> None:
        if self._matches and self._current_match is not None:
            self._activate_match((self._current_match + step) % len(self._matches))
        elif self._search_bar.isHidden():
            self.open_search()

    def _activate_match(self, number: int) -> None:
        self._current_match = number
        match = self._matches[number]
        self._search_bar.set_result(number, len(self._matches))
        if match.page != self._current_page:
            self._scroll_to_match = True  # as soon as the page is rendered
            self.go_to_page(match.page)
        else:
            self._page_view.show_box(match.box)
        self._show_matches()

    def _active_match(self) -> TextMatch | None:
        if self._current_match is None or self._current_match >= len(self._matches):
            return None
        return self._matches[self._current_match]

    def _show_matches(self) -> None:
        """Highlight the matches on the current page."""
        active = self._active_match()
        self._page_view.canvas.set_matches(
            [match.box for match in self._matches if match.page == self._current_page],
            active.box if active is not None and active.page == self._current_page else None,
        )

    def replace_match(self) -> None:
        """Replace the active match and go on to the next one."""
        match = self._active_match()
        if self._document is None or match is None:
            return
        new_text = self._search_bar.replacement
        try:
            result = self._document.replace_text(match.page, match.target, new_text)
        except TextEditError as exc:
            self.step_match(1)
            self.statusBar().showMessage(str(exc), 6000)
            return
        message = _font_message("Ersetzt", result.font) if new_text.strip() else "Gelöscht."
        if result.overlaps:
            message += OVERLAP_WARNING
        self.statusBar().showMessage(message, 8000)
        # Do not offer the new text itself if it contains the search text.
        query = self._search_bar.query
        if not self._search_bar.match_case:
            query, new_text = query.lower(), new_text.lower()
        self._preferred_match = self._current_match + new_text.count(query)
        self._refresh_after_edit([match.page])

    def replace_all(self) -> None:
        if self._document is None or not self._matches:
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            result = self._document.replace_all(
                self._search_bar.query, self._search_bar.replacement, self._search_bar.match_case
            )
        finally:
            QApplication.restoreOverrideCursor()
        message = f"{result.replaced} Treffer ersetzt."
        if result.skipped:
            message += f" {result.skipped} schräge oder senkrechte Treffer übersprungen."
        if result.fallback_fonts:
            message += f" Teils mit Ersatzschrift „{', '.join(result.fallback_fonts)}“."
        if result.overlaps:
            message += f" Achtung: {result.overlaps} davon stoßen an Nachbartext oder Seitenrand."
        if result.replaced:
            self._refresh_all_pages()
        self.statusBar().showMessage(message, 15000)

    def redact_match(self) -> None:
        """Redact the active match and go on to the next one."""
        match = self._active_match()
        if self._document is None or match is None:
            return
        result = self._document.redact_match(match, self._symbols_action.isChecked())
        self._show_redaction_result("Geschwärzt.", result)
        self._preferred_match = self._current_match  # redacted matches are not found anymore
        self._refresh_after_edit([match.page])

    def redact_all(self) -> None:
        if self._document is None or not self._matches:
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            result = self._document.redact_all(
                self._search_bar.query,
                self._search_bar.match_case,
                self._symbols_action.isChecked(),
            )
        finally:
            QApplication.restoreOverrideCursor()
        if result.count:
            self._refresh_all_pages()
        self._show_redaction_result(f"{result.count} Treffer geschwärzt.", result)

    # ----- navigation and zoom ---------------------------------------------------

    def go_to_page(self, index: int) -> None:
        if self._document is None:
            return
        index = max(0, min(index, self._document.page_count - 1))
        if index != self._page_list.currentRow():
            self._page_list.select_pages([index], index)  # triggers _on_page_selected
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

    def zoom_at(self, factor: float, position: QPointF) -> None:
        """Zoom while the page point below ``position`` (in the viewport) stays in place."""
        if self._document is None:
            return
        self._zoom_anchor = (self._page_view.page_point(position), position)
        self.set_zoom(self._zoom * factor)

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
        self._show_matches()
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
        if self._zoom_anchor is not None:
            self._page_view.scroll_to_point(*self._zoom_anchor)
            self._zoom_anchor = None
        if self._scroll_to_match:
            self._scroll_to_match = False
            match = self._active_match()
            if match is not None and match.page == self._current_page:
                self._page_view.show_box(match.box)
        if self._tool == TOOL_MOVE and selection is not None:
            self._show_move_selection(selection)
        if self._last_edit_box is not None:
            self._page_view.canvas.flash_box(self._last_edit_box)
            self._last_edit_box = None

    def _on_thumbnail_rendered(self, document_id: int, index: int, image: QImage) -> None:
        if document_id == self._document_id:
            self._page_list.set_thumbnail(index, QPixmap.fromImage(image))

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
            self._search_action,
            self._find_next_action,
            self._find_previous_action,
        ):
            act.setEnabled(has_doc)
        for act in [
            *self._tool_actions.values(),
            self._color_action,
            self._snap_action,
            self._symbols_action,
        ]:
            act.setEnabled(has_doc)
        self._undo_action.setEnabled(has_doc and self._document.can_undo)
        self._redo_action.setEnabled(has_doc and self._document.can_redo)
        page_count = self._document.page_count if has_doc else 0
        self._prev_action.setEnabled(has_doc and self._current_page > 0)
        self._next_action.setEnabled(has_doc and self._current_page < page_count - 1)
        self._update_page_actions()
        self._page_label.setText(
            f"Seite {self._current_page + 1} / {page_count}" if has_doc else ""
        )
        self._zoom_label.setText(f"{round(self._zoom * 100)} %" if has_doc else "")
        if has_doc:
            marker = "*" if self._document.is_modified else ""
            self.setWindowTitle(f"{self._document.path.name}{marker} – {APP_TITLE}")
        else:
            self.setWindowTitle(APP_TITLE)

    def _update_page_actions(self) -> None:
        pages = self.selected_pages()
        count = self._document.page_count if self._document is not None else 0
        for act in self._page_actions:
            act.setEnabled(count > 0)
        self._delete_pages_action.setEnabled(0 < len(pages) < count)
        self._page_up_action.setEnabled(bool(pages) and pages[0] > 0)
        self._page_down_action.setEnabled(bool(pages) and pages[-1] < count - 1)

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


def _rgb(value: QColor) -> tuple[float, float, float]:
    return value.redF(), value.greenF(), value.blueF()


def _page_count_text(count: int) -> str:
    return "1 Seite" if count == 1 else f"{count} Seiten"


def _font_message(done: str, font: FontChoice) -> str:
    """Tell which font was used for new text."""
    if font.source == "original":
        return f"{done} (Originalschrift)."
    if font.source == "system":
        return f"{done} mit der Schrift „{font.display_name}“ von deinem System."
    if font.source == "builtin":
        return f"{done} mit der Schrift „{font.display_name}“."
    return f"{done} mit Ersatzschrift „{font.display_name}“."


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
