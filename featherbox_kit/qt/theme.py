"""Temas: "fluent" (QSS próprio) e "material" (qt-material), ambos em claro e escuro."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtWidgets import QApplication

from . import theme_images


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

# Caixa de seleção desabilitada: discreta, mas com 3:1 sobre o fundo dos quatro temas.
_DISABLED = "#858585"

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


def _fluent_boxes(p: Palette) -> str:
    """Caixas de seleção. O Fusion tira a borda da cor do fundo, e num cartão ela some."""
    glyph = "dark" if QColor(p.accent_text).lightness() < 128 else "light"

    def every(states: str, items: bool = True) -> str:
        kinds = ["QCheckBox", "QGroupBox", *(["QAbstractItemView"] if items else [])]
        return ", ".join(f"{kind}::indicator{states}" for kind in kinds)

    return f"""
    {every("")} {{
        width: 14px; height: 14px; border: 1px solid {p.muted}; border-radius: 3px;
        background: {p.input};
    }}
    {every(":checked")}, {every(":indeterminate")} {{
        background: {p.accent}; border-color: {p.accent};
    }}
    {every(":checked")} {{ image: url(:/featherbox/check-{glyph}.svg); }}
    {every(":indeterminate")} {{ image: url(:/featherbox/partial-{glyph}.svg); }}
    /* A linha do título é mais baixa que a caixa de 16 pixels, que sairia cortada. */
    QGroupBox::indicator {{ width: 12px; height: 12px; margin-top: 1px; }}
    QCheckBox::indicator:focus {{
        width: 12px; height: 12px; border: 2px solid {p.accent};
    }}
    QCheckBox::indicator:checked:focus, QCheckBox::indicator:indeterminate:focus {{
        border-color: {p.text};
    }}
    QAbstractItemView::indicator:selected {{ border-color: {p.accent_text}; }}
    {every(":disabled")} {{ border-color: {_DISABLED}; background: transparent; }}
    {every(":checked:disabled")}, {every(":indeterminate:disabled")} {{ background: {_DISABLED}; }}
    """


def _fluent_radios(p: Palette) -> str:
    """Botões de opção: a mesma borda das caixas, com o ponto feito por degradê, sem imagem."""

    def dot(inside: str, outside: str) -> str:
        return (
            "qradialgradient(cx: 0.5, cy: 0.5, radius: 0.5, fx: 0.5, fy: 0.5, "
            f"stop: 0 {inside}, stop: 0.4 {inside}, stop: 0.5 {outside}, stop: 1 {outside})"
        )

    return f"""
    QRadioButton::indicator {{
        width: 14px; height: 14px; border: 1px solid {p.muted}; border-radius: 8px;
        background: {p.input};
    }}
    QRadioButton::indicator:checked {{
        background: {dot(p.accent_text, p.accent)}; border-color: {p.accent};
    }}
    QRadioButton::indicator:focus {{
        width: 12px; height: 12px; border: 2px solid {p.accent};
    }}
    QRadioButton::indicator:checked:focus {{ border-color: {p.text}; }}
    QRadioButton::indicator:disabled {{ border-color: {_DISABLED}; background: transparent; }}
    QRadioButton::indicator:checked:disabled {{ background: {dot(p.card, _DISABLED)}; }}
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
    QPushButton[role="danger"]:disabled {{ color: {p.muted}; }}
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
    # Linha selecionada numa janela sem foco: o qt-material usa a cor comum sobre o fundo tingido.
    selected = "".join(
        f"QTableView::indicator:enabled:{state}:selected "
        f"{{ image: url(icon:/primary/checkbox_{state}_invert.svg); }}\n"
        for state in ("unchecked", "checked", "indeterminate")
    )
    return f"""
    {selected}
    QPushButton[role="primary"] {{ background: {p.accent}; color: {p.accent_text}; }}
    QPushButton[role="primary"]:disabled {{
        background: {p.card}; color: {p.muted}; border-color: {p.border};
    }}
    QPushButton[role="danger"] {{ color: {p.danger}; border-color: {p.danger}; }}
    QPushButton[role="danger"]:disabled {{ color: {p.muted}; border-color: {p.border}; }}
    QLineEdit, QSpinBox, QComboBox {{ color: {p.text}; }}
    QPlainTextEdit, QTextEdit {{ color: {p.text}; }}
    QGroupBox::indicator {{ width: 28px; height: 28px; }}
    /* Com foco, há um halo da cor de destaque: sobre ele, o ponto dessa cor quase some. */
    QRadioButton::indicator:checked:focus {{
        image: url(icon:/primary/radiobutton_checked_invert.svg);
    }}
    """


def _write_material_boxes(folder: Path, p: Palette) -> None:
    """Redesenha as caixas de seleção e os botões de opção que o qt-material acabou de gerar.

    As dele têm traço fora da grade de pixels e, desabilitadas, quase a cor do fundo.
    """
    box = '<rect x="5" y="5" width="18" height="18" rx="2" fill="none" stroke="{0}" '
    ring = '<circle cx="14" cy="14" r="9" fill="none" stroke="{0}" '
    shapes = {
        "checkbox_unchecked": (box, ""),
        "checkbox_checked": (box, '<path fill="{0}" d="M9 9h10v10H9z"/>'),
        "checkbox_indeterminate": (box, '<path fill="{0}" d="M9 19V9h10z"/>'),
        "radiobutton_unchecked": (ring, ""),
        "radiobutton_checked": (ring, '<circle cx="14" cy="14" r="5" fill="{0}"/>'),
    }
    # "_invert" é a da linha selecionada, que tem o fundo tingido.
    colors = (
        ("primary", "", p.accent),
        ("primary", "_invert", p.text),
        ("disabled", "", _DISABLED),
    )
    for name, (outline, mark) in shapes.items():
        for kind, suffix, color in colors:
            body = (outline + 'stroke-width="2"/>' + mark).format(color)
            (folder / kind / f"{name}{suffix}.svg").write_text(
                f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 28 28">{body}</svg>', "utf-8"
            )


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
        _write_material_boxes(cache_dir, p)
        app.setPalette(_qt_palette(p))
        app.setStyleSheet(app.styleSheet() + _common_qss(p) + _material_extra_qss(p))
    else:
        app.setStyle("Fusion")
        # Uma única família: uma lista de fontes de reserva (setFamilies) custa ~20 MB.
        font = QFont("Segoe UI")
        font.setPixelSize(13)
        app.setFont(font)
        app.setPalette(_qt_palette(p))
        theme_images.register()
        app.setStyleSheet(_fluent_qss(p) + _fluent_boxes(p) + _fluent_radios(p) + _common_qss(p))
    return p
