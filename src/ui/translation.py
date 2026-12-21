"""German texts for Qt's own dialogs and buttons (OK, Abbrechen, Speichern, ...)."""

from PySide6.QtCore import QLibraryInfo, QLocale, QTranslator
from PySide6.QtWidgets import QApplication

UI_LOCALE = QLocale(QLocale.Language.German, QLocale.Country.Germany)


def install_german_translation(app: QApplication) -> bool:
    """Load Qt's bundled German translation. Returns False if it is not available."""
    QLocale.setDefault(UI_LOCALE)
    translator = QTranslator(app)  # parented to app, so it lives as long as the app
    path = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
    if not translator.load(UI_LOCALE, "qtbase", "_", path):
        return False
    return app.installTranslator(translator)
