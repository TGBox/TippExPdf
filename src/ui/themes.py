"""Light and dark Qt stylesheets."""

from enum import StrEnum


class Theme(StrEnum):
    LIGHT = "light"
    DARK = "dark"


_COLORS = {
    Theme.LIGHT: {
        "window": "#f4f4f5",
        "panel": "#ffffff",
        "text": "#18181b",
        "muted": "#52525b",
        "border": "#d4d4d8",
        "accent": "#2563eb",
        "canvas": "#a1a1aa",
    },
    Theme.DARK: {
        "window": "#18181b",
        "panel": "#27272a",
        "text": "#f4f4f5",
        "muted": "#a1a1aa",
        "border": "#3f3f46",
        "accent": "#60a5fa",
        "canvas": "#09090b",
    },
}


def stylesheet(theme: Theme) -> str:
    c = _COLORS[theme]
    return f"""
    QWidget {{ background: {c["window"]}; color: {c["text"]}; }}
    QMenuBar, QMenu, QToolBar, QStatusBar {{ background: {c["panel"]}; }}
    QMenu::item:selected, QMenuBar::item:selected {{
        background: {c["accent"]}; color: {c["panel"]};
    }}
    QToolBar {{ border-bottom: 1px solid {c["border"]}; spacing: 4px; }}
    QToolButton {{ padding: 4px 8px; border-radius: 4px; }}
    QToolButton:hover {{ background: {c["border"]}; }}
    QToolButton:checked {{ background: {c["accent"]}; color: {c["panel"]}; }}
    QStatusBar {{ color: {c["muted"]}; border-top: 1px solid {c["border"]}; }}
    QListWidget {{ background: {c["panel"]}; border: none; border-right: 1px solid {c["border"]}; }}
    QListWidget::item {{ padding: 6px; border-radius: 4px; }}
    QListWidget::item:selected {{ background: {c["accent"]}; color: {c["panel"]}; }}
    QScrollArea#pageView, QScrollArea#pageView > QWidget > QWidget {{
        background: {c["canvas"]};
    }}
    QWidget#canvasHolder {{ background: {c["canvas"]}; }}
    QLabel#placeholder {{ color: {c["muted"]}; font-size: 16px; background: transparent; }}
    """
