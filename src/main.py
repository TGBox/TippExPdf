import sys
from pathlib import Path

from PySide6.QtWidgets import QApplication

from src.core.fonts import system_fonts
from src.ui.main_window import MainWindow, application_settings
from src.ui.translation import install_german_translation


def main() -> None:
    system_fonts.preload()  # scanning installed fonts can take a moment
    app = QApplication(sys.argv)
    install_german_translation(app)
    window = MainWindow(application_settings())
    window.show()
    if len(sys.argv) > 1:
        window.open_file(Path(sys.argv[1]))
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
