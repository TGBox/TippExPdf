"""Background rendering and searching so the GUI thread never blocks on PyMuPDF."""

from PySide6.QtCore import QObject, Qt, Signal, Slot
from PySide6.QtGui import QImage

from src.core import PdfDocument


class RenderWorker(QObject):
    """Lives in its own QThread and works on requests.

    Long jobs handle one page at a time and then queue themselves again. So other requests,
    e.g. for the visible page, are served in between.
    """

    page_rendered = Signal(int, int, QImage)  # request id, page index, image
    thumbnail_rendered = Signal(int, int, QImage)  # document id, page index, image
    search_finished = Signal(int, list)  # request id, matches

    _next_thumbnail = Signal(object, int, int, int, float)
    _next_search_page = Signal(object, int, int, str, bool, list)

    def __init__(self) -> None:
        super().__init__()
        self._thumbnail_run = 0
        self._search_id = 0
        self._next_thumbnail.connect(self._continue_thumbnails, Qt.ConnectionType.QueuedConnection)
        self._next_search_page.connect(self._continue_search, Qt.ConnectionType.QueuedConnection)

    @Slot(object, int, int, float)
    def render_page(self, document: PdfDocument, request_id: int, index: int, zoom: float) -> None:
        image = self._render(document, index, zoom)
        if image is not None:
            self.page_rendered.emit(request_id, index, image)

    @Slot(object, int, float)
    def render_thumbnails(self, document: PdfDocument, document_id: int, zoom: float) -> None:
        self._thumbnail_run += 1  # ends an earlier run
        self._continue_thumbnails(document, document_id, self._thumbnail_run, 0, zoom)

    @Slot(object, int, int, int, float)
    def _continue_thumbnails(
        self, document: PdfDocument, document_id: int, run: int, index: int, zoom: float
    ) -> None:
        if run != self._thumbnail_run:
            return
        image = self._render(document, index, zoom)
        if image is not None:  # None: document closed or no more pages
            self.thumbnail_rendered.emit(document_id, index, image)
            self._next_thumbnail.emit(document, document_id, run, index + 1, zoom)

    @Slot(object, int, int, float)
    def render_thumbnail(
        self, document: PdfDocument, document_id: int, index: int, zoom: float
    ) -> None:
        image = self._render(document, index, zoom)
        if image is not None:
            self.thumbnail_rendered.emit(document_id, index, image)

    @Slot(object, int, str, bool)
    def search(self, document: PdfDocument, request_id: int, query: str, match_case: bool) -> None:
        self._search_id = request_id  # ends an earlier search
        self._continue_search(document, request_id, 0, query, match_case, [])

    @Slot(object, int, int, str, bool, list)
    def _continue_search(
        self,
        document: PdfDocument,
        request_id: int,
        index: int,
        query: str,
        match_case: bool,
        found: list,
    ) -> None:
        if request_id != self._search_id or document.is_closed:
            return
        found = [*found, *document.search_page(index, query, match_case)]
        if index + 1 < document.page_count:
            self._next_search_page.emit(document, request_id, index + 1, query, match_case, found)
        else:
            self.search_finished.emit(request_id, found)

    @staticmethod
    def _render(document: PdfDocument, index: int, zoom: float) -> QImage | None:
        page = document.render_page(index, zoom)
        if page is None:
            return None
        image = QImage(
            page.samples, page.width, page.height, page.stride, QImage.Format.Format_RGB888
        )
        return image.copy()  # detach from the Python bytes buffer
