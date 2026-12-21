import os
from pathlib import Path

import pymupdf
import pytest

# Run Qt without a visible display (also works in CI).
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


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


@pytest.fixture
def sample_pdf(tmp_path: Path) -> Path:
    return make_pdf(tmp_path / "sample.pdf")


@pytest.fixture(scope="session")
def qapp():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])
