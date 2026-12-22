import ctypes
import sys
from contextlib import suppress
from pathlib import Path

from PySide6.QtWidgets import QApplication

from src.core.fonts import system_fonts
from src.ui.main_window import APP_TITLE, MainWindow, app_icon, application_settings
from src.ui.translation import install_german_translation


def _set_windows_app_id() -> None:
    """Assign an explicit AppUserModelID so Windows uses our icon in the taskbar."""
    if sys.platform != "win32":
        return
    windll = getattr(ctypes, "windll", None)
    if windll is not None:
        with suppress(AttributeError, OSError):
            windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_TITLE)


def main() -> None:
    system_fonts.preload()  # scanning installed fonts can take a moment
    _set_windows_app_id()
    app = QApplication(sys.argv)
    icon = app_icon()
    if not icon.isNull():
        app.setWindowIcon(icon)
    install_german_translation(app)
    window = MainWindow(application_settings())
    window.show()
    if len(sys.argv) > 1:
        window.open_file(Path(sys.argv[1]))
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
