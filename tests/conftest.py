import os
from pathlib import Path

import pytest

from tests.helpers import make_pdf

# Run Qt without a visible display (also works in CI).
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture
def sample_pdf(tmp_path: Path) -> Path:
    return make_pdf(tmp_path / "sample.pdf")


@pytest.fixture(scope="session")
def qapp():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(qapp, tmp_path: Path):
    from PySide6.QtCore import QSettings

    from src.ui.main_window import MainWindow

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    win = MainWindow(settings)
    win._confirm_discard = lambda: True  # never block on a dialog in tests
    yield win
    win.close()
