"""Motywy ciemny i jasny, arkusz stylów oraz ikona aplikacji rysowana w kodzie."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QLinearGradient, QPainter, QPalette, QPixmap
from PySide6.QtWidgets import QApplication

DARK = {
    "window": "#17181c",
    "surface": "#1f2126",
    "surface2": "#272a31",
    "card": "#23262c",
    "card_hover": "#2b2f37",
    "thumb_bg": "#141519",
    "border": "#33363e",
    "text": "#e8eaed",
    "subtext": "#9aa0aa",
    "disabled": "#5c6069",
    "accent": "#4f8cff",
    "accent_hover": "#6a9dff",
    "accent_soft": "rgba(79, 140, 255, 46)",
    "success": "#3fb950",
    "warning": "#e3a008",
    "danger": "#f85149",
    "danger_soft": "rgba(248, 81, 73, 36)",
    "warning_soft": "rgba(227, 160, 8, 36)",
    "info_soft": "rgba(79, 140, 255, 30)",
    "input": "#15171b",
    "hover": "#2c3038",
    "pressed": "#353a44",
    "scrollbar": "#3a3e47",
    "on_accent": "#ffffff",
}

LIGHT = {
    "window": "#f4f5f7",
    "surface": "#ffffff",
    "surface2": "#eef0f3",
    "card": "#ffffff",
    "card_hover": "#f2f5fa",
    "thumb_bg": "#e4e7ec",
    "border": "#d9dce1",
    "text": "#1d2026",
    "subtext": "#5f6670",
    "disabled": "#a7adb6",
    "accent": "#2f6fed",
    "accent_hover": "#4a82f0",
    "accent_soft": "rgba(47, 111, 237, 36)",
    "success": "#1f9d55",
    "warning": "#c27c0e",
    "danger": "#d73a49",
    "danger_soft": "rgba(215, 58, 73, 26)",
    "warning_soft": "rgba(194, 124, 14, 30)",
    "info_soft": "rgba(47, 111, 237, 22)",
    "input": "#ffffff",
    "hover": "#eceff3",
    "pressed": "#e1e5ea",
    "scrollbar": "#c4c9d0",
    "on_accent": "#ffffff",
}

KIND_COLORS = {
    "JPG": "#3b82f6",
    "NEF": "#f59e0b",
    "MOV": "#a855f7",
    "INNE": "#6b7280",
}

_current: dict[str, str] = dict(DARK)
_current_name = "dark"


def colors() -> dict[str, str]:
    return _current


def current_theme_name() -> str:
    return _current_name


def resolve_theme(name: str) -> str:
    if name in ("dark", "light"):
        return name
    try:
        scheme = QGuiApplication.styleHints().colorScheme()
        return "light" if scheme == Qt.ColorScheme.Light else "dark"
    except AttributeError:
        return "dark"


def apply_theme(app: QApplication, name: str) -> str:
    global _current_name
    resolved = resolve_theme(name)
    palette_colors = DARK if resolved == "dark" else LIGHT
    _current.clear()
    _current.update(palette_colors)
    _current_name = resolved

    app.setStyle("Fusion")
    c = palette_colors
    pal = QPalette()
    pal.setColor(QPalette.ColorRole.Window, QColor(c["window"]))
    pal.setColor(QPalette.ColorRole.WindowText, QColor(c["text"]))
    pal.setColor(QPalette.ColorRole.Base, QColor(c["input"]))
    pal.setColor(QPalette.ColorRole.AlternateBase, QColor(c["surface2"]))
    pal.setColor(QPalette.ColorRole.ToolTipBase, QColor(c["surface"]))
    pal.setColor(QPalette.ColorRole.ToolTipText, QColor(c["text"]))
    pal.setColor(QPalette.ColorRole.Text, QColor(c["text"]))
    pal.setColor(QPalette.ColorRole.Button, QColor(c["surface2"]))
    pal.setColor(QPalette.ColorRole.ButtonText, QColor(c["text"]))
    pal.setColor(QPalette.ColorRole.BrightText, QColor(c["danger"]))
    pal.setColor(QPalette.ColorRole.Highlight, QColor(c["accent"]))
    pal.setColor(QPalette.ColorRole.HighlightedText, QColor(c["on_accent"]))
    pal.setColor(QPalette.ColorRole.Link, QColor(c["accent"]))
    pal.setColor(QPalette.ColorRole.PlaceholderText, QColor(c["subtext"]))
    for role in (QPalette.ColorRole.WindowText, QPalette.ColorRole.Text, QPalette.ColorRole.ButtonText):
        pal.setColor(QPalette.ColorGroup.Disabled, role, QColor(c["disabled"]))
    app.setPalette(pal)
    app.setStyleSheet(build_stylesheet(c))
    return resolved


def build_stylesheet(c: dict[str, str]) -> str:
    return f"""
QWidget {{
    color: {c['text']};
}}
QMainWindow, QDialog {{
    background: {c['window']};
}}
QToolTip {{
    background: {c['surface']};
    color: {c['text']};
    border: 1px solid {c['border']};
    padding: 6px;
    border-radius: 6px;
}}
QToolBar#mainToolbar {{
    background: {c['surface']};
    border: none;
    border-bottom: 1px solid {c['border']};
    padding: 6px 10px;
    spacing: 4px;
}}
QToolBar#mainToolbar QToolButton {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: 7px;
    padding: 6px 12px;
}}
QToolBar#mainToolbar QToolButton:hover {{
    background: {c['hover']};
}}
QToolBar#mainToolbar QToolButton:pressed {{
    background: {c['pressed']};
}}
QToolBar#mainToolbar QToolButton:checked {{
    background: {c['accent_soft']};
    border-color: {c['accent']};
}}
QToolBar#mainToolbar QToolButton:disabled {{
    color: {c['disabled']};
}}
QToolBar::separator {{
    background: {c['border']};
    width: 1px;
    margin: 6px 6px;
}}
QPushButton {{
    background: {c['surface2']};
    border: 1px solid {c['border']};
    border-radius: 7px;
    padding: 6px 14px;
    min-height: 18px;
}}
QPushButton:hover {{
    background: {c['hover']};
}}
QPushButton:pressed {{
    background: {c['pressed']};
}}
QPushButton:checked {{
    background: {c['accent_soft']};
    border-color: {c['accent']};
}}
QPushButton:disabled {{
    color: {c['disabled']};
    background: {c['surface']};
}}
QPushButton[primary="true"] {{
    background: {c['accent']};
    border-color: {c['accent']};
    color: {c['on_accent']};
    font-weight: 600;
}}
QPushButton[primary="true"]:hover {{
    background: {c['accent_hover']};
}}
QPushButton[primary="true"]:disabled {{
    background: {c['surface2']};
    border-color: {c['border']};
    color: {c['disabled']};
}}
QPushButton[danger="true"]:hover {{
    border-color: {c['danger']};
    color: {c['danger']};
}}
QToolButton#chip {{
    background: {c['surface2']};
    border: 1px solid {c['border']};
    border-radius: 13px;
    padding: 4px 12px;
}}
QToolButton#chip:hover {{
    background: {c['hover']};
}}
QToolButton#chip:checked {{
    background: {c['accent_soft']};
    border-color: {c['accent']};
    color: {c['text']};
    font-weight: 600;
}}
QLineEdit, QSpinBox, QDateEdit, QComboBox {{
    background: {c['input']};
    border: 1px solid {c['border']};
    border-radius: 6px;
    padding: 4px 8px;
    min-height: 20px;
    selection-background-color: {c['accent']};
    selection-color: {c['on_accent']};
}}
QLineEdit:focus, QSpinBox:focus, QDateEdit:focus, QComboBox:focus {{
    border-color: {c['accent']};
}}
QLineEdit:disabled, QSpinBox:disabled, QDateEdit:disabled, QComboBox:disabled {{
    color: {c['disabled']};
}}
QComboBox QAbstractItemView {{
    background: {c['surface']};
    border: 1px solid {c['border']};
    selection-background-color: {c['accent']};
    selection-color: {c['on_accent']};
}}
QProgressBar {{
    background: {c['input']};
    border: 1px solid {c['border']};
    border-radius: 5px;
    max-height: 10px;
    min-height: 10px;
    text-align: center;
    color: transparent;
}}
QProgressBar::chunk {{
    background: {c['accent']};
    border-radius: 4px;
}}
QListView#grid {{
    background: {c['window']};
    border: none;
    outline: none;
}}
QListWidget, QTableWidget, QPlainTextEdit {{
    background: {c['input']};
    border: 1px solid {c['border']};
    border-radius: 6px;
}}
QPlainTextEdit {{
    font-family: Consolas, "Cascadia Mono", monospace;
    font-size: 9pt;
}}
QHeaderView::section {{
    background: {c['surface2']};
    border: none;
    border-right: 1px solid {c['border']};
    border-bottom: 1px solid {c['border']};
    padding: 5px 8px;
}}
QFrame#filterBar {{
    background: {c['surface']};
    border-bottom: 1px solid {c['border']};
}}
QFrame#downloadPanel {{
    background: {c['surface']};
    border-top: 1px solid {c['border']};
}}
QFrame#banner {{
    margin: 10px 12px 2px 12px;
    border-radius: 8px;
    border: 1px solid {c['border']};
    background: {c['info_soft']};
}}
QFrame#banner[kind="error"] {{
    border-color: {c['danger']};
    background: {c['danger_soft']};
}}
QFrame#banner[kind="warning"] {{
    border-color: {c['warning']};
    background: {c['warning_soft']};
}}
QFrame#banner[kind="info"] {{
    border-color: {c['accent']};
    background: {c['info_soft']};
}}
QFrame#stepCard, QFrame#statusCard {{
    background: {c['surface']};
    border: 1px solid {c['border']};
    border-radius: 10px;
}}
QLabel#stepNumber {{
    background: {c['accent']};
    color: {c['on_accent']};
    border-radius: 15px;
    min-width: 30px;
    max-width: 30px;
    min-height: 30px;
    max-height: 30px;
    font-weight: 700;
}}
QLabel#statusPill {{
    background: {c['surface2']};
    border: 1px solid {c['border']};
    border-radius: 13px;
    padding: 3px 12px;
}}
QLabel#h1 {{
    font-size: 20pt;
    font-weight: 700;
}}
QLabel#h2 {{
    font-size: 12pt;
    font-weight: 600;
}}
QLabel#panelTitle {{
    font-size: 11pt;
    font-weight: 600;
}}
QLabel#muted {{
    color: {c['subtext']};
}}
QLabel#emptyLabel {{
    color: {c['subtext']};
    font-size: 12pt;
}}
QStatusBar {{
    background: {c['surface']};
    border-top: 1px solid {c['border']};
    color: {c['subtext']};
}}
QStatusBar QLabel {{
    color: {c['subtext']};
    padding: 0 6px;
}}
QMenu {{
    background: {c['surface']};
    border: 1px solid {c['border']};
    border-radius: 8px;
    padding: 4px;
}}
QMenu::item {{
    padding: 6px 22px;
    border-radius: 5px;
}}
QMenu::item:selected {{
    background: {c['accent']};
    color: {c['on_accent']};
}}
QMenu::item:disabled {{
    color: {c['disabled']};
}}
QMenu::separator {{
    height: 1px;
    background: {c['border']};
    margin: 4px 8px;
}}
QGroupBox {{
    border: 1px solid {c['border']};
    border-radius: 8px;
    margin-top: 16px;
    padding: 12px 10px 10px 10px;
    font-weight: 600;
}}
QGroupBox::title {{
    subcontrol-origin: margin;
    left: 12px;
    padding: 0 4px;
    color: {c['subtext']};
}}
QScrollArea {{
    border: none;
    background: transparent;
}}
QScrollBar:vertical {{
    background: transparent;
    width: 11px;
    margin: 2px;
}}
QScrollBar::handle:vertical {{
    background: {c['scrollbar']};
    border-radius: 4px;
    min-height: 32px;
}}
QScrollBar:horizontal {{
    background: transparent;
    height: 11px;
    margin: 2px;
}}
QScrollBar::handle:horizontal {{
    background: {c['scrollbar']};
    border-radius: 4px;
    min-width: 32px;
}}
QScrollBar::add-line, QScrollBar::sub-line {{
    width: 0;
    height: 0;
}}
QScrollBar::add-page, QScrollBar::sub-page {{
    background: transparent;
}}
QSlider::groove:horizontal {{
    height: 4px;
    background: {c['border']};
    border-radius: 2px;
}}
QSlider::handle:horizontal {{
    background: {c['accent']};
    width: 14px;
    height: 14px;
    margin: -6px 0;
    border-radius: 7px;
}}
"""


def app_icon() -> QIcon:
    icon = QIcon()
    for size in (16, 20, 24, 32, 40, 48, 64, 96, 128, 256):
        pixmap = QPixmap(size, size)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        s = float(size)
        rect = QRectF(s * 0.03, s * 0.03, s * 0.94, s * 0.94)
        gradient = QLinearGradient(rect.topLeft(), rect.bottomRight())
        gradient.setColorAt(0.0, QColor("#5b97ff"))
        gradient.setColorAt(1.0, QColor("#2547b8"))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(gradient)
        painter.drawRoundedRect(rect, s * 0.22, s * 0.22)

        painter.setBrush(QColor("#ffffff"))
        painter.drawRoundedRect(QRectF(s * 0.36, s * 0.25, s * 0.28, s * 0.14), s * 0.04, s * 0.04)
        painter.drawRoundedRect(QRectF(s * 0.17, s * 0.33, s * 0.66, s * 0.44), s * 0.08, s * 0.08)
        center = QPointF(s * 0.5, s * 0.55)
        painter.setBrush(QColor("#2547b8"))
        painter.drawEllipse(center, s * 0.155, s * 0.155)
        painter.setBrush(QColor("#9cc0ff"))
        painter.drawEllipse(center, s * 0.075, s * 0.075)
        painter.setBrush(QColor("#ffb020"))
        painter.drawEllipse(QPointF(s * 0.73, s * 0.41), s * 0.03, s * 0.03)
        painter.end()
        icon.addPixmap(pixmap)
    return icon
