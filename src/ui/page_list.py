"""Page thumbnails that can be selected, and dragged into a new order."""

from PySide6.QtCore import QPoint, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QDragEnterEvent,
    QDragLeaveEvent,
    QDragMoveEvent,
    QDropEvent,
    QIcon,
    QPainter,
    QPaintEvent,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import QAbstractItemView, QListView, QListWidget, QListWidgetItem

THUMBNAIL_WIDTH = 120
_ICON_SIZE = QSize(THUMBNAIL_WIDTH, int(THUMBNAIL_WIDTH * 1.42))


class PageList(QListWidget):
    pages_dropped = Signal(int)  # the selected pages were dropped in front of this page

    def __init__(self) -> None:
        super().__init__()
        self._drop_row: int | None = None
        self.setIconSize(_ICON_SIZE)
        self.setViewMode(QListView.ViewMode.IconMode)
        self.setFlow(QListView.Flow.TopToBottom)
        self.setWrapping(False)
        self.setMovement(QListView.Movement.Static)
        self.setSpacing(6)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setMinimumWidth(THUMBNAIL_WIDTH + 48)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        # Static movement turns dragging off, so this has to come afterwards.
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)

    def set_page_count(self, count: int) -> None:
        """Add or remove entries at the end; thumbnails are updated separately."""
        while self.count() > count:
            self.takeItem(self.count() - 1)
        if self.count() == count:
            return
        placeholder = QPixmap(_ICON_SIZE)
        placeholder.fill(Qt.GlobalColor.white)
        icon = _thumbnail_icon(placeholder)
        for index in range(self.count(), count):
            item = QListWidgetItem(icon, f"Seite {index + 1}")
            item.setTextAlignment(Qt.AlignmentFlag.AlignHCenter)
            self.addItem(item)

    def set_thumbnail(self, index: int, pixmap: QPixmap) -> None:
        if index < self.count():
            self.item(index).setIcon(_thumbnail_icon(pixmap))

    def selected_pages(self) -> list[int]:
        return sorted(index.row() for index in self.selectedIndexes())

    def select_pages(self, rows: list[int], current: int) -> None:
        self.setCurrentRow(current)
        self.clearSelection()  # setCurrentRow only adds to an existing selection
        for row in rows:
            self.item(row).setSelected(True)

    def drop_row(self, position: QPoint) -> int:
        """Page in front of which something dropped at ``position`` is inserted."""
        for row in range(self.count()):
            if position.y() < self.visualItemRect(self.item(row)).center().y():
                return row
        return self.count()

    # Drops from outside are left to the window, which opens the file.

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.source() is self:
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:
        if event.source() is not self:
            event.ignore()
            return
        super().dragMoveEvent(event)  # scrolls near the edges
        self._drop_row = self.drop_row(event.position().toPoint())
        event.acceptProposedAction()
        self.viewport().update()

    def dragLeaveEvent(self, event: QDragLeaveEvent) -> None:
        super().dragLeaveEvent(event)
        self._drop_row = None
        self.viewport().update()

    def dropEvent(self, event: QDropEvent) -> None:
        if event.source() is not self:
            event.ignore()
            return
        self._drop_row = None
        self.viewport().update()
        # "Copy" keeps Qt from removing the dragged entries on its own.
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()
        self.pages_dropped.emit(self.drop_row(event.position().toPoint()))

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        if self._drop_row is None or not self.count():
            return
        if self._drop_row < self.count():
            y = self.visualItemRect(self.item(self._drop_row)).top() - 3
        else:
            y = self.visualItemRect(self.item(self.count() - 1)).bottom() + 3
        painter = QPainter(self.viewport())
        painter.setPen(QPen(QColor("#2563eb"), 3))
        painter.drawLine(8, y, self.viewport().width() - 8, y)


def _thumbnail_icon(pixmap: QPixmap) -> QIcon:
    """Icon that is not tinted when its item is selected."""
    icon = QIcon()
    icon.addPixmap(pixmap, QIcon.Mode.Normal)
    icon.addPixmap(pixmap, QIcon.Mode.Selected)
    return icon
