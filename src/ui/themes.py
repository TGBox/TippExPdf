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
        "hover": "#e4e4e7",
        "checked": "#f0f0f2",
        "disabled": "#a8a8b0",
    },
    Theme.DARK: {
        "window": "#18181b",
        "panel": "#27272a",
        "text": "#f4f4f5",
        "muted": "#a1a1aa",
        "border": "#3f3f46",
        "accent": "#60a5fa",
        "canvas": "#09090b",
        "hover": "#3f3f46",
        "checked": "#333338",
        "disabled": "#63636c",
    },
}


# One color per editing tool: (icon and outline, background while active).
_TOOL_COLORS = {
    Theme.LIGHT: {
        "select": ("#52525b", "#e4e4e7"),
        "cover": ("#b45309", "#fef3c7"),
        "remove": ("#dc2626", "#fee2e2"),
        "edit": ("#2563eb", "#dbeafe"),
        "move": ("#0f766e", "#ccfbf1"),
        "insert": ("#7c3aed", "#ede9fe"),
        "redact": ("#18181b", "#d4d4d8"),
    },
    Theme.DARK: {
        "select": ("#d4d4d8", "#3f3f46"),
        "cover": ("#fbbf24", "#451a03"),
        "remove": ("#f87171", "#450a0a"),
        "edit": ("#60a5fa", "#172554"),
        "move": ("#2dd4bf", "#042f2e"),
        "insert": ("#a78bfa", "#2e1065"),
        "redact": ("#fafafa", "#52525b"),
    },
}


def color(theme: Theme, name: str) -> str:
    return _COLORS[theme][name]


def tool_color(theme: Theme, tool: str) -> str:
    return _TOOL_COLORS[theme][tool][0]


def stylesheet(theme: Theme) -> str:
    c = _COLORS[theme]
    tools = "".join(
        f"""
    QToolButton[tool="{tool}"]:checked {{
        background: {background}; border-color: {foreground}; font-weight: 600;
    }}"""
        for tool, (foreground, background) in _TOOL_COLORS[theme].items()
    )
    return f"""
    QWidget {{ background: {c["window"]}; color: {c["text"]}; }}
    QMenuBar, QMenu, QToolBar, QStatusBar {{ background: {c["panel"]}; }}
    QMenuBar::item {{ padding: 5px 10px; background: transparent; }}
    QMenuBar::item:selected {{ background: {c["hover"]}; }}
    QMenu {{ border: 1px solid {c["border"]}; padding: 4px; }}
    QMenu::item {{ padding: 6px 28px 6px 10px; border-radius: 4px; }}
    QMenu::item:selected {{ background: {c["hover"]}; }}
    QMenu::item:checked {{ background: {c["checked"]}; font-weight: 600; }}
    QMenu::item:disabled {{ color: {c["disabled"]}; background: transparent; }}
    QMenu::icon {{ padding-left: 8px; }}
    QMenu::separator {{ height: 1px; background: {c["border"]}; margin: 5px 8px; }}
    QToolBar {{ border: none; border-bottom: 1px solid {c["border"]}; spacing: 2px; padding: 4px; }}
    QToolBar::separator {{ background: {c["border"]}; width: 1px; height: 1px; margin: 6px; }}
    QToolButton {{
        background: transparent; border: 1px solid transparent; border-radius: 6px; padding: 4px;
    }}
    QToolButton#qt_toolbar_ext_button {{ border: none; padding: 0; }}
    QToolButton:hover {{ background: {c["hover"]}; }}
    QToolButton:disabled {{ color: {c["disabled"]}; }}
    QToolButton:checked {{ border-color: {c["muted"]}; }}{tools}
    QToolButton:checked:disabled, QToolButton[tool]:checked:disabled {{
        background: transparent; border-color: {c["border"]};
    }}
    QStatusBar {{ color: {c["muted"]}; border-top: 1px solid {c["border"]}; }}
    QListWidget {{ background: {c["panel"]}; border: none; border-right: 1px solid {c["border"]}; }}
    QListWidget::item {{ padding: 6px; border-radius: 4px; }}
    QListWidget::item:selected {{ background: {c["accent"]}; color: {c["panel"]}; }}
    QScrollArea#pageView, QScrollArea#pageView > QWidget > QWidget {{
        background: {c["canvas"]};
    }}
    QCheckBox::indicator {{
        width: 14px; height: 14px; border: 1px solid {c["muted"]}; border-radius: 3px;
        background: {c["panel"]};
    }}
    QCheckBox::indicator:checked {{ background: {c["accent"]}; border-color: {c["accent"]}; }}
    QLineEdit, QPlainTextEdit {{
        background: {c["panel"]}; border: 1px solid {c["border"]}; border-radius: 4px;
        padding: 4px 6px;
    }}
    QLineEdit:focus, QPlainTextEdit:focus {{ border-color: {c["accent"]}; }}
    QPushButton {{
        background: {c["panel"]}; border: 1px solid {c["border"]}; border-radius: 4px;
        padding: 5px 12px;
    }}
    QPushButton:hover {{ background: {c["hover"]}; }}
    QPushButton:default {{ border-color: {c["accent"]}; }}
    QPushButton:disabled {{ color: {c["disabled"]}; }}
    QWidget#canvasHolder {{ background: {c["canvas"]}; }}
    QLabel#placeholder {{ color: {c["muted"]}; font-size: 16px; background: transparent; }}
    """
