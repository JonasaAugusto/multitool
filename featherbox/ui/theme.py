"""Temas: "fluent" (QSS próprio) e "material" (qt-material), ambos em claro e escuro."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtWidgets import QApplication


@dataclass(frozen=True)
class Palette:
    window: str
    sidebar: str
    card: str
    card_hover: str
    border: str
    text: str
    muted: str
    accent: str
    accent_hover: str
    accent_text: str
    input: str
    danger: str
    ok: str = "#2ea043"
    warn: str = "#d29922"
    busy: str = "#3b82f6"


_PALETTES = {
    ("fluent", "dark"): Palette(
        "#202020",
        "#1a1a1a",
        "#2b2b2b",
        "#333333",
        "#3d3d3d",
        "#f3f3f3",
        "#a6a6a6",
        "#60cdff",
        "#7ad6ff",
        "#00131f",
        "#2d2d2d",
        "#ff7b72",
    ),
    ("fluent", "light"): Palette(
        "#f3f3f3",
        "#eaeaea",
        "#ffffff",
        "#f6f6f6",
        "#dedede",
        "#1b1b1b",
        "#5f5f5f",
        "#005fb8",
        "#1a6fc0",
        "#ffffff",
        "#ffffff",
        "#c42b1c",
        "#0f7b0f",
        "#9d5d00",
        "#005fb8",
    ),
    ("material", "dark"): Palette(
        "#31363b",
        "#232629",
        "#31363b",
        "#3a4046",
        "#4f5b62",
        "#ffffff",
        "#b0bec5",
        "#448aff",
        "#83b9ff",
        "#000000",
        "#31363b",
        "#ff5252",
    ),
    ("material", "light"): Palette(
        "#fafafa",
        "#e6e6e6",
        "#ffffff",
        "#f5f5f5",
        "#d6d6d6",
        "#212121",
        "#555555",
        "#2962ff",
        "#448aff",
        "#ffffff",
        "#ffffff",
        "#d32f2f",
        "#2e7d32",
        "#a66300",
        "#2962ff",
    ),
}

_current = _PALETTES[("fluent", "dark")]


def current() -> Palette:
    return _current


def palette_for(style: str, mode: str) -> Palette:
    return _PALETTES[(style, mode)]


def _common_qss(p: Palette) -> str:
    return f"""
    QLabel[role="heading"] {{ font-size: 22px; font-weight: 600; }}
    QLabel[role="subtitle"] {{ font-size: 15px; font-weight: 600; }}
    QLabel[role="muted"] {{ color: {p.muted}; }}
    QLabel[level="ok"] {{ color: {p.ok}; }}
    QLabel[level="warn"] {{ color: {p.warn}; }}
    QLabel[level="error"] {{ color: {p.danger}; }}
    QLabel[level="busy"] {{ color: {p.busy}; }}
    QFrame#card {{ background: {p.card}; border: 1px solid {p.border}; border-radius: 8px; }}
    QFrame#card QLabel {{ background: transparent; }}
    QFrame#sidebar {{ background: {p.sidebar}; border: none; border-right: 1px solid {p.border}; }}
    QFrame#sidebar QLabel {{ background: transparent; color: {p.muted}; }}
    QFrame#sidebar QPushButton {{
        background: transparent; border: none; border-radius: 6px; padding: 8px 10px;
        text-align: left; color: {p.text}; min-height: 20px; text-transform: none;
        font-weight: 400;
    }}
    QFrame#sidebar QPushButton:hover {{ background: {p.card_hover}; }}
    QFrame#sidebar QPushButton:checked {{
        background: {p.card}; border-left: 3px solid {p.accent};
    }}
    QFrame#sidebar QScrollArea, QWidget#sidebarList {{ background: transparent; border: none; }}
    QFrame#sidebarDivider {{ background: {p.border}; border: none; max-height: 1px; }}
    QPushButton#toolCard {{
        background: {p.card}; border: 1px solid {p.border}; border-radius: 8px;
        text-align: left; padding: 0; text-transform: none;
    }}
    QPushButton#toolCard:hover, QPushButton#toolCard:focus {{
        background: {p.card_hover}; border-color: {p.accent};
    }}
    QPushButton#toolCard QLabel {{ background: transparent; color: {p.text}; }}
    QPushButton#toolCard QLabel[role="muted"] {{ color: {p.muted}; }}
    QFrame#dropArea {{ border: 2px dashed {p.border}; border-radius: 8px; }}
    QFrame#dropArea[active="true"] {{ border-color: {p.accent}; }}
    """


def _fluent_qss(p: Palette) -> str:
    return f"""
    QWidget {{ color: {p.text}; font-size: 13px; }}
    QMainWindow, QDialog, QWidget#page, QStackedWidget {{ background: {p.window}; }}
    QScrollArea {{ background: transparent; border: none; }}
    QScrollArea > QWidget > QWidget {{ background: transparent; }}
    QPushButton {{
        background: {p.card}; border: 1px solid {p.border}; border-radius: 5px;
        padding: 6px 14px; min-height: 20px;
    }}
    QPushButton:hover {{ background: {p.card_hover}; }}
    QPushButton:focus {{ border-color: {p.accent}; }}
    QPushButton:disabled {{ color: {p.muted}; }}
    QPushButton[role="primary"] {{
        background: {p.accent}; color: {p.accent_text}; border-color: {p.accent};
        font-weight: 600;
    }}
    QPushButton[role="primary"]:hover {{ background: {p.accent_hover}; }}
    QPushButton[role="primary"]:disabled {{
        background: {p.card}; color: {p.muted}; border-color: {p.border};
    }}
    QPushButton[role="danger"] {{ color: {p.danger}; }}
    /* QSpinBox e QComboBox ficam com o Fusion: estilizá-los apaga as setas. */
    QLineEdit, QPlainTextEdit, QTextEdit {{
        background: {p.input}; border: 1px solid {p.border}; border-radius: 5px; padding: 5px 8px;
        selection-background-color: {p.accent}; selection-color: {p.accent_text};
    }}
    QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus {{
        border-bottom: 2px solid {p.accent};
    }}
    QComboBox QAbstractItemView, QMenu, QListWidget, QTableWidget, QTreeWidget {{
        background: {p.card}; border: 1px solid {p.border}; border-radius: 5px;
        selection-background-color: {p.accent}; selection-color: {p.accent_text};
    }}
    QMenu::item {{ padding: 6px 22px; }}
    QMenu::item:selected {{ background: {p.accent}; color: {p.accent_text}; }}
    QHeaderView::section {{ background: {p.card}; border: none; padding: 6px; }}
    QCheckBox::indicator, QRadioButton::indicator {{ width: 16px; height: 16px; }}
    QScrollBar:vertical {{ background: transparent; width: 10px; }}
    QScrollBar::handle:vertical {{ background: {p.border}; border-radius: 4px; min-height: 30px; }}
    QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
    QToolTip {{ background: {p.card}; color: {p.text}; border: 1px solid {p.border}; }}
    QTabBar::tab {{ padding: 7px 14px; }}
    QTabBar::tab:selected {{ border-bottom: 2px solid {p.accent}; }}
    QProgressBar {{ border: 1px solid {p.border}; border-radius: 4px; text-align: center; }}
    QProgressBar::chunk {{ background: {p.accent}; }}
    """


def _material_extra_qss(p: Palette) -> str:
    return f"""
    QPushButton[role="primary"] {{ background: {p.accent}; color: {p.accent_text}; }}
    QPushButton[role="danger"] {{ color: {p.danger}; border-color: {p.danger}; }}
    QLineEdit, QSpinBox, QComboBox {{ color: {p.text}; }}
    QPlainTextEdit, QTextEdit {{ color: {p.text}; }}
    """


def _qt_palette(p: Palette) -> QPalette:
    result = QPalette()
    roles = QPalette.ColorRole
    for role, color in (
        (roles.Window, p.window),
        (roles.WindowText, p.text),
        (roles.Base, p.input),
        (roles.AlternateBase, p.card),
        (roles.Text, p.text),
        (roles.Button, p.card),
        (roles.ButtonText, p.text),
        (roles.Highlight, p.accent),
        (roles.HighlightedText, p.accent_text),
        (roles.PlaceholderText, p.muted),
        (roles.ToolTipBase, p.card),
        (roles.ToolTipText, p.text),
        (roles.Link, p.accent),
    ):
        result.setColor(role, QColor(color))
    return result


def apply_theme(app: QApplication, style: str, mode: str, cache_dir: Path) -> Palette:
    global _current
    _current = p = palette_for(style, mode)
    app.setStyleSheet("")
    if style == "material":
        # Importado só se escolhido. Os ícones gerados ficam na pasta de dados do app.
        from qt_material import apply_stylesheet

        cache_dir.mkdir(parents=True, exist_ok=True)
        apply_stylesheet(
            app,
            theme=f"{mode}_blue.xml",
            invert_secondary=mode == "light",
            parent=str(cache_dir.resolve()),
        )
        app.setPalette(_qt_palette(p))
        app.setStyleSheet(app.styleSheet() + _common_qss(p) + _material_extra_qss(p))
    else:
        app.setStyle("Fusion")
        # Uma única família: uma lista de fontes de reserva (setFamilies) custa ~20 MB.
        font = QFont("Segoe UI")
        font.setPixelSize(13)
        app.setFont(font)
        app.setPalette(_qt_palette(p))
        app.setStyleSheet(_fluent_qss(p) + _common_qss(p))
    return p
