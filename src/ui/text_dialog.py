"""Dialogs for changing text and for entering new text."""

from collections.abc import Callable
from dataclasses import dataclass

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QIcon
from PySide6.QtWidgets import (
    QColorDialog,
    QComboBox,
    QCompleter,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

ORIGINAL_FONT = "Wie im Original"


@dataclass(frozen=True)
class TextFormat:
    """Content and style of a text. None keeps the original style."""

    text: str
    font: str | None = None
    size: float | None = None
    color: QColor | None = None


class TextDialog(QDialog):
    """Asks for a text and its style.

    With ``original_font`` (a description of it), an existing text is changed: keeping its
    font is possible, and only settings that differ from ``initial`` are returned.
    """

    def __init__(
        self,
        parent: QWidget | None,
        title: str,
        initial: TextFormat,
        fonts: list[str],
        swatch: Callable[[QColor], QIcon],
        original_font: str | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self._initial = initial
        self._keeps_original = original_font is not None
        self._swatch = swatch
        self._color = QColor(initial.color or QColor("#000000"))

        if self._keeps_original:
            self.text_edit = QLineEdit(initial.text)
            self.text_edit.selectAll()
            self.text_edit.setMinimumWidth(380)
        else:
            self.text_edit = QPlainTextEdit(initial.text)
            self.text_edit.setMinimumSize(380, 90)
            self.text_edit.setTabChangesFocus(True)

        self.font_box = QComboBox()
        self.font_box.setEditable(True)  # typing filters the long list
        self.font_box.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        if self._keeps_original:
            self.font_box.addItem(f"{ORIGINAL_FONT} ({original_font})")
        self.font_box.addItems(fonts)
        completer = self.font_box.completer()
        completer.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        completer.setFilterMode(Qt.MatchFlag.MatchContains)
        if initial.font in fonts:
            self.font_box.setCurrentText(initial.font)

        self.size_box = QDoubleSpinBox(minimum=1, maximum=500, decimals=1, singleStep=0.5)
        self.size_box.setSuffix(" pt")
        self.size_box.setValue(initial.size or 11)
        self._initial_size = self.size_box.value()  # rounded

        self.color_button = QPushButton()
        self.color_button.clicked.connect(self._choose_color)
        self.set_color(self._color)

        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)

        form = QFormLayout()
        form.addRow("Text:", self.text_edit)
        form.addRow("Schrift:", self.font_box)
        form.addRow("Größe:", self.size_box)
        form.addRow("Farbe:", self.color_button)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.buttons)
        self.text_edit.setFocus()

    def set_color(self, color: QColor) -> None:
        self._color = color
        self.color_button.setIcon(self._swatch(color))
        self.color_button.setText(color.name())

    def _choose_color(self) -> None:
        color = QColorDialog.getColor(self._color, self, "Textfarbe")
        if color.isValid():
            self.set_color(color)

    def result_format(self) -> TextFormat:
        if self._keeps_original:
            text = self.text_edit.text()
        else:
            text = self.text_edit.toPlainText()
        # Typed names that are not in the list count as the last valid choice.
        index = self.font_box.findText(self.font_box.currentText(), Qt.MatchFlag.MatchFixedString)
        if index < 0:
            index = self.font_box.currentIndex()
        font = self.font_box.itemText(index)
        size = self.size_box.value()
        if not self._keeps_original:
            return TextFormat(text, font, size, self._color)
        return TextFormat(
            text,
            None if index == 0 else font,
            None if size == self._initial_size else size,
            None if self._color.rgb() == QColor(self._initial.color).rgb() else self._color,
        )
