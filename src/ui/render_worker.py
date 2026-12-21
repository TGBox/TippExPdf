"""Background page rendering so the GUI thread never blocks on PyMuPDF."""

from PySide6.QtCore import QObject, Signal, Slot
from PySide6.QtGui import QImage

from src.core import PdfDocument


class RenderWorker(QObject):
    """Lives in its own QThread and renders pages on request."""

    page_rendered = Signal(int, int, QImage)  # request id, page index, image
    thumbnail_rendered = Signal(int, int, QImage)  # document id, page index, image

    @Slot(object, int, int, float)
    def render_page(self, document: PdfDocument, request_id: int, index: int, zoom: float) -> None:
        image = self._render(document, index, zoom)
        if image is not None:
            self.page_rendered.emit(request_id, index, image)

    @Slot(object, int, float)
    def render_thumbnails(self, document: PdfDocument, document_id: int, zoom: float) -> None:
        for index in range(document.page_count if not document.is_closed else 0):
            image = self._render(document, index, zoom)
            if image is None:
                return
            self.thumbnail_rendered.emit(document_id, index, image)

    @Slot(object, int, int, float)
    def render_thumbnail(
        self, document: PdfDocument, document_id: int, index: int, zoom: float
    ) -> None:
        image = self._render(document, index, zoom)
        if image is not None:
            self.thumbnail_rendered.emit(document_id, index, image)

    @staticmethod
    def _render(document: PdfDocument, index: int, zoom: float) -> QImage | None:
        page = document.render_page(index, zoom)
        if page is None:
            return None
        image = QImage(
            page.samples, page.width, page.height, page.stride, QImage.Format.Format_RGB888
        )
        return image.copy()  # detach from the Python bytes buffer
