import time
from collections.abc import Callable
from pathlib import Path

import pymupdf


def make_pdf(path: Path, pages: int = 3, text: str | None = None, rotation: int = 0) -> Path:
    """Create a small text PDF for tests."""
    doc = pymupdf.open()
    for number in range(1, pages + 1):
        page = doc.new_page(width=595, height=842)  # A4 in points
        page.insert_text((72, 100), text or f"Testseite {number}", fontsize=24)
        page.set_rotation(rotation)
    doc.save(path)
    doc.close()
    return path


def wait_until(condition: Callable[[], object], timeout: float = 5.0) -> None:
    from PySide6.QtWidgets import QApplication

    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise TimeoutError
        QApplication.processEvents()
        time.sleep(0.01)
