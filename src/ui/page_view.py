"""Scrollable page preview with mouse selection of rectangular areas."""

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QImage, QKeyEvent, QMouseEvent, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import QLabel, QScrollArea, QStackedWidget, QWidget

from src.core import Box


class PageCanvas(QWidget):
    """Shows one rendered page and lets the user drag a selection rectangle."""

    area_selected = Signal(Box)  # in PDF points, display orientation
    move_requested = Signal(float, float)  # move the current selection by (dx, dy) points

    def __init__(self) -> None:
        super().__init__()
        self._image = QImage()
        self._zoom = 1.0
        self._selecting_enabled = False
        self._drag_start: QPoint | None = None
        self._drag_rect = QRect()
        self._highlight: QRectF | None = None
        self._selection: Box | None = None  # persistent selection of the move tool
        self._move_start: QPoint | None = None
        self._move_offset = QPoint()
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def set_page(self, image: QImage, zoom: float) -> None:
        self._image = image
        self._zoom = zoom
        self._highlight = None
        size = image.deviceIndependentSize().toSize()
        self.setFixedSize(size)
        self.update()

    def set_selecting_enabled(self, enabled: bool) -> None:
        self._selecting_enabled = enabled
        self.setCursor(Qt.CursorShape.CrossCursor if enabled else Qt.CursorShape.ArrowCursor)
        self._drag_start = None
        self.set_selection(None)

    @property
    def selection(self) -> Box | None:
        return self._selection

    def set_selection(self, box: Box | None) -> None:
        """Show a selection that can be dragged or moved with the arrow keys."""
        self._selection = box
        self._move_start = None
        self._move_offset = QPoint()
        self.update()

    def flash_box(self, box: Box) -> None:
        """Briefly outline an area, e.g. the area that was just edited."""
        self._highlight = self._to_widget_rect(box)
        self.update()

    def sizeHint(self) -> QSize:
        return self._image.deviceIndependentSize().toSize()

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        if not self._image.isNull():
            painter.drawImage(QPointF(0, 0), self._image)
        pen = QPen(QColor("#2563eb"), 1, Qt.PenStyle.DashLine)
        painter.setPen(pen)
        if self._highlight is not None:
            painter.drawRect(self._highlight)
        if self._selection is not None:
            rect = self._to_widget_rect(self._selection)
            painter.setPen(QPen(QColor("#2563eb"), 1.5))
            painter.fillRect(rect, QColor(37, 99, 235, 40))
            painter.drawRect(rect)
            if self._move_start is not None:
                painter.setPen(pen)
                painter.drawRect(rect.translated(QPointF(self._move_offset)))
        if self._drag_start is not None:
            painter.fillRect(self._drag_rect, QColor(37, 99, 235, 50))
            painter.drawRect(self._drag_rect)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if (
            self._selection is not None
            and event.button() == Qt.MouseButton.LeftButton
            and self._to_widget_rect(self._selection).contains(event.position())
        ):
            self._move_start = event.position().toPoint()
            self._move_offset = QPoint()
            return
        if self._selecting_enabled and event.button() == Qt.MouseButton.LeftButton:
            self.set_selection(None)
            self._drag_start = event.position().toPoint()
            self._drag_rect = QRect(self._drag_start, self._drag_start)
            self._highlight = None
            self.update()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._move_start is not None:
            self._move_offset = event.position().toPoint() - self._move_start
            self.update()
            return
        if self._selection is not None and self._selecting_enabled:
            inside = self._to_widget_rect(self._selection).contains(event.position())
            self.setCursor(Qt.CursorShape.SizeAllCursor if inside else Qt.CursorShape.CrossCursor)
        if self._drag_start is not None:
            self._drag_rect = QRect(self._drag_start, event.position().toPoint()).normalized()
            self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._move_start is not None and event.button() == Qt.MouseButton.LeftButton:
            offset = event.position().toPoint() - self._move_start
            self._move_start = None
            self._move_offset = QPoint()
            self.update()
            if offset.manhattanLength() >= 2:
                self.move_requested.emit(offset.x() / self._zoom, offset.y() / self._zoom)
            return
        if self._drag_start is None or event.button() != Qt.MouseButton.LeftButton:
            return
        rect = QRect(self._drag_start, event.position().toPoint()).normalized()
        self._drag_start = None
        self.update()
        if rect.width() < 3 and rect.height() < 3:
            # A click selects a tiny area, which snaps to the word under the cursor.
            rect = QRect(rect.center(), QSize(1, 1))
        self.area_selected.emit(self.to_box(rect))

    def keyPressEvent(self, event: QKeyEvent) -> None:
        steps = {
            Qt.Key.Key_Left: (-1, 0),
            Qt.Key.Key_Right: (1, 0),
            Qt.Key.Key_Up: (0, -1),
            Qt.Key.Key_Down: (0, 1),
        }
        if self._selection is None or event.key() not in steps:
            super().keyPressEvent(event)
            return
        # 1 point per key press, 10 points with Shift
        factor = 10 if event.modifiers() & Qt.KeyboardModifier.ShiftModifier else 1
        dx, dy = steps[event.key()]
        self.move_requested.emit(dx * factor, dy * factor)

    def _to_widget_rect(self, box: Box) -> QRectF:
        z = self._zoom
        return QRectF(box.x0 * z, box.y0 * z, (box.x1 - box.x0) * z, (box.y1 - box.y0) * z)

    def to_box(self, rect: QRect | QRectF) -> Box:
        """Convert widget pixels into PDF points."""
        r = QRectF(rect)
        z = self._zoom
        return Box(r.left() / z, r.top() / z, r.right() / z, r.bottom() / z)


class PageView(QScrollArea):
    """Scroll area that shows either a placeholder text or the page canvas."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("pageView")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setWidgetResizable(True)

        self.canvas = PageCanvas()
        canvas_holder = QWidget()
        canvas_holder.setObjectName("canvasHolder")
        self._canvas_holder = canvas_holder
        self.canvas.setParent(canvas_holder)

        self._placeholder = QLabel("PDF öffnen (Strg+O) oder Datei hierher ziehen")
        self._placeholder.setObjectName("placeholder")
        self._placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._stack = QStackedWidget()
        self._stack.addWidget(self._placeholder)
        self._stack.addWidget(canvas_holder)
        self.setWidget(self._stack)
        self._has_image = False

    def show_placeholder(self) -> None:
        self._has_image = False
        self._canvas_holder.setMinimumSize(0, 0)
        self._stack.setMinimumSize(0, 0)
        self._stack.setCurrentWidget(self._placeholder)

    def show_image(self, image: QImage, zoom: float) -> None:
        self._has_image = True
        self.canvas.set_page(image, zoom)
        self._stack.setCurrentWidget(self._canvas_holder)
        self._center_canvas()

    def has_image(self) -> bool:
        return self._has_image

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._center_canvas()

    def _center_canvas(self) -> None:
        margin = 12
        viewport = self.viewport().size()
        size = self.canvas.size()
        width = max(viewport.width(), size.width() + 2 * margin)
        height = max(viewport.height(), size.height() + 2 * margin)
        self._canvas_holder.setMinimumSize(width, height)
        self._stack.setMinimumSize(width, height)
        self.canvas.move((width - size.width()) // 2, (height - size.height()) // 2)
