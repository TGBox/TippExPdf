"""Bar for searching and replacing text."""

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, Signal
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QToolButton,
    QWidget,
)

SEARCH_DELAY_MS = 250  # wait for a pause while typing


class SearchBar(QWidget):
    query_changed = Signal()
    step_requested = Signal(int)  # +1: next match, -1: previous match
    replace_requested = Signal()
    replace_all_requested = Signal()
    closed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("searchBar")
        self.query_edit = QLineEdit(placeholderText="Suchen")
        self.query_edit.setClearButtonEnabled(True)
        self.replace_edit = QLineEdit(placeholderText="Ersetzen durch (leer: löschen)")
        self.case_box = QCheckBox("Groß-/Kleinschreibung")
        self.count_label = QLabel()
        self.count_label.setMinimumWidth(110)
        self.previous_button = QToolButton()
        self.previous_button.setToolTip("Vorheriger Treffer (Umschalt+F3)")
        self.next_button = QToolButton()
        self.next_button.setToolTip("Nächster Treffer (F3 oder Eingabe)")
        self.close_button = QToolButton()
        self.close_button.setToolTip("Suche schließen (Esc)")
        self.replace_button = QPushButton("Ersetzen")
        self.replace_all_button = QPushButton("Alle ersetzen")

        search_row = QHBoxLayout()
        for widget in (
            self.previous_button,
            self.next_button,
            self.count_label,
            self.case_box,
        ):
            search_row.addWidget(widget)
        search_row.addStretch()
        search_row.addWidget(self.close_button)
        replace_row = QHBoxLayout()
        replace_row.addWidget(self.replace_button)
        replace_row.addWidget(self.replace_all_button)
        replace_row.addStretch()
        layout = QGridLayout(self)
        layout.setContentsMargins(8, 6, 8, 6)
        layout.addWidget(self.query_edit, 0, 0)
        layout.addLayout(search_row, 0, 1)
        layout.addWidget(self.replace_edit, 1, 0)
        layout.addLayout(replace_row, 1, 1)
        layout.setColumnStretch(0, 1)
        layout.setColumnStretch(1, 2)

        self._timer = QTimer(self, singleShot=True, interval=SEARCH_DELAY_MS)
        self._timer.timeout.connect(self.query_changed)
        self.query_edit.textChanged.connect(lambda: self._timer.start())
        self.case_box.toggled.connect(self.query_changed)
        self.previous_button.clicked.connect(lambda: self.step_requested.emit(-1))
        self.next_button.clicked.connect(lambda: self.step_requested.emit(1))
        self.replace_button.clicked.connect(self.replace_requested)
        self.replace_all_button.clicked.connect(self.replace_all_requested)
        self.close_button.clicked.connect(self.closed)
        self.query_edit.installEventFilter(self)
        self.replace_edit.installEventFilter(self)
        self.set_result(None, 0)

    @property
    def query(self) -> str:
        return self.query_edit.text()

    @property
    def replacement(self) -> str:
        return self.replace_edit.text()

    @property
    def match_case(self) -> bool:
        return self.case_box.isChecked()

    def focus(self) -> None:
        self.query_edit.setFocus()
        self.query_edit.selectAll()

    def set_result(self, current: int | None, count: int, searching: bool = False) -> None:
        """Show which match is active; ``current`` starts at 0."""
        if searching:
            text = "Suche läuft …"
        elif count and current is not None:
            text = f"{current + 1} von {count}"
        else:
            text = "Keine Treffer" if self.query else ""
        self.count_label.setText(text)
        for button in (
            self.previous_button,
            self.next_button,
            self.replace_button,
            self.replace_all_button,
        ):
            button.setEnabled(count > 0 and not searching)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if isinstance(event, QKeyEvent):
            key = event.key()
            # Esc is also a shortcut of the window; the input fields take precedence.
            if key == Qt.Key.Key_Escape:
                if event.type() == QEvent.Type.ShortcutOverride:
                    event.accept()
                    return True
                if event.type() == QEvent.Type.KeyPress:
                    self.closed.emit()
                    return True
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and (
                event.type() == QEvent.Type.KeyPress
            ):
                if watched is self.replace_edit:
                    self.replace_requested.emit()
                elif self._timer.isActive():
                    self._timer.stop()
                    self.query_changed.emit()
                else:
                    shift = event.modifiers() & Qt.KeyboardModifier.ShiftModifier
                    self.step_requested.emit(-1 if shift else 1)
                return True
        return super().eventFilter(watched, event)
