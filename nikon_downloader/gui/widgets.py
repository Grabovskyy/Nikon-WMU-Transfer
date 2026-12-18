"""Małe, wielokrotnie używane widżety: wskaźnik stanu, baner, pasek filtrów, etykieta z elipsą."""

from __future__ import annotations

import html
import os
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

from PySide6.QtCore import QDate, QSize, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QFontMetrics
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDateEdit,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QSlider,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import theme


def open_path(path: str | Path) -> None:
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))


def reveal_in_explorer(path: str | Path) -> None:
    target = Path(path)
    if sys.platform == "win32" and target.exists():
        subprocess.Popen(["explorer", "/select,", str(target)])
    else:
        open_path(target.parent if target.is_file() else target)


def repolish(widget: QWidget) -> None:
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)
    widget.update()


class ElidedLabel(QLabel):
    def __init__(self, text: str = "", parent=None, mode: Qt.TextElideMode = Qt.TextElideMode.ElideMiddle) -> None:
        super().__init__(parent)
        self._full_text = text
        self._mode = mode
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(60)
        self._update_text()

    def setText(self, text: str) -> None:  # noqa: N802
        self._full_text = text
        self.setToolTip(text)
        self._update_text()

    def full_text(self) -> str:
        return self._full_text

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._update_text()

    def _update_text(self) -> None:
        metrics = QFontMetrics(self.font())
        super().setText(metrics.elidedText(self._full_text, self._mode, max(10, self.width() - 2)))


class StatusPill(QLabel):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("statusPill")
        self.setTextFormat(Qt.TextFormat.RichText)
        self.setMaximumWidth(460)
        self._state = "disconnected"
        self._message = "Brak połączenia"
        self.refresh()

    def set_state(self, state: str, message: str) -> None:
        self._state = state
        self._message = message
        self.refresh()

    def refresh(self) -> None:
        c = theme.colors()
        color = {
            "connected": c["success"],
            "connecting": c["warning"],
            "waiting": c["warning"],
            "disconnected": c["danger"],
        }.get(self._state, c["subtext"])
        self.setText(f'<span style="color:{color}; font-size:12pt;">●</span>&nbsp;{html.escape(self._message)}')
        self.setToolTip(self._message)


class Banner(QFrame):
    actionRequested = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("banner")
        self.setProperty("kind", "info")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 10, 10, 10)
        layout.setSpacing(12)

        text_column = QVBoxLayout()
        text_column.setSpacing(2)
        self._title = QLabel()
        self._title.setStyleSheet("font-weight: 600;")
        self._text = QLabel()
        self._text.setWordWrap(True)
        self._text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        text_column.addWidget(self._title)
        text_column.addWidget(self._text)
        layout.addLayout(text_column, 1)

        self._action = QPushButton()
        self._action.clicked.connect(self.actionRequested.emit)
        self._action.hide()
        layout.addWidget(self._action, 0, Qt.AlignmentFlag.AlignTop)

        close = QToolButton()
        close.setText("✕")
        close.setAutoRaise(True)
        close.setToolTip("Ukryj")
        close.clicked.connect(self.hide)
        layout.addWidget(close, 0, Qt.AlignmentFlag.AlignTop)
        self.hide()

    def show_message(self, kind: str, title: str, text: str, action_text: str | None = None) -> None:
        self.setProperty("kind", kind)
        repolish(self)
        self._title.setText(title)
        self._text.setText(text)
        if action_text:
            self._action.setText(action_text)
            self._action.show()
        else:
            self._action.hide()
        self.show()


def _chip(text: str, tooltip: str) -> QToolButton:
    button = QToolButton()
    button.setObjectName("chip")
    button.setText(text)
    button.setCheckable(True)
    button.setToolTip(tooltip)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    return button


class FilterBar(QFrame):
    changed = Signal()
    thumbSizeChanged = Signal(int)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("filterBar")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 8, 14, 8)
        layout.setSpacing(8)

        label = QLabel("Typ:")
        label.setObjectName("muted")
        layout.addWidget(label)
        self.chip_jpg = _chip("JPG", "Pokaż zdjęcia JPG")
        self.chip_nef = _chip("NEF", "Pokaż zdjęcia RAW (NEF)")
        self.chip_mov = _chip("MOV", "Pokaż filmy MOV")
        for chip in (self.chip_jpg, self.chip_nef, self.chip_mov):
            chip.setChecked(True)
            chip.toggled.connect(self._emit_changed)
            layout.addWidget(chip)

        layout.addSpacing(10)
        self.chip_only_new = _chip("Tylko niepobrane", "Ukryj pliki, które zostały już pobrane")
        self.chip_only_new.toggled.connect(self._emit_changed)
        layout.addWidget(self.chip_only_new)

        layout.addSpacing(10)
        self.date_enabled = QCheckBox("Zakres dat:")
        self.date_enabled.setToolTip("Pokaż tylko pliki wykonane w podanym zakresie dat")
        self.date_enabled.toggled.connect(self._on_date_toggled)
        layout.addWidget(self.date_enabled)
        today = QDate.currentDate()
        self.date_from = QDateEdit(today.addDays(-30))
        self.date_to = QDateEdit(today)
        for edit in (self.date_from, self.date_to):
            edit.setCalendarPopup(True)
            edit.setDisplayFormat("dd.MM.yyyy")
            edit.setEnabled(False)
            edit.dateChanged.connect(self._emit_changed)
        layout.addWidget(self.date_from)
        dash = QLabel("–")
        dash.setObjectName("muted")
        layout.addWidget(dash)
        layout.addWidget(self.date_to)

        layout.addSpacing(10)
        self.sort_combo = QComboBox()
        self.sort_combo.addItem("Najnowsze najpierw", True)
        self.sort_combo.addItem("Najstarsze najpierw", False)
        self.sort_combo.setToolTip("Sortowanie po dacie wykonania")
        self.sort_combo.currentIndexChanged.connect(self._emit_changed)
        layout.addWidget(self.sort_combo)

        layout.addStretch(1)
        size_label = QLabel("Rozmiar:")
        size_label.setObjectName("muted")
        layout.addWidget(size_label)
        self.size_slider = QSlider(Qt.Orientation.Horizontal)
        self.size_slider.setRange(110, 320)
        self.size_slider.setSingleStep(10)
        self.size_slider.setPageStep(30)
        self.size_slider.setFixedWidth(130)
        self.size_slider.setToolTip("Rozmiar miniatur (Ctrl + kółko myszy, Ctrl + / Ctrl -)")
        self.size_slider.valueChanged.connect(self.thumbSizeChanged.emit)
        layout.addWidget(self.size_slider)

    def _emit_changed(self, *_args) -> None:
        self.changed.emit()

    def _on_date_toggled(self, enabled: bool) -> None:
        self.date_from.setEnabled(enabled)
        self.date_to.setEnabled(enabled)
        self.changed.emit()

    def values(self) -> dict:
        kinds = set()
        if self.chip_jpg.isChecked():
            kinds.add("JPG")
        if self.chip_nef.isChecked():
            kinds.add("NEF")
        if self.chip_mov.isChecked():
            kinds.add("MOV")
        date_from: date = self.date_from.date().toPython()
        date_to: date = self.date_to.date().toPython()
        if date_from > date_to:
            date_from, date_to = date_to, date_from
        return {
            "kinds": kinds,
            "only_new": self.chip_only_new.isChecked(),
            "date_enabled": self.date_enabled.isChecked(),
            "date_from": date_from,
            "date_to": date_to,
            "newest_first": bool(self.sort_combo.currentData()),
            "thumb_size": self.size_slider.value(),
        }

    def set_values(
        self,
        *,
        jpg: bool,
        nef: bool,
        mov: bool,
        only_new: bool,
        date_enabled: bool,
        date_from: str,
        date_to: str,
        newest_first: bool,
        thumb_size: int,
    ) -> None:
        widgets = (
            self.chip_jpg,
            self.chip_nef,
            self.chip_mov,
            self.chip_only_new,
            self.date_enabled,
            self.date_from,
            self.date_to,
            self.sort_combo,
            self.size_slider,
        )
        for widget in widgets:
            widget.blockSignals(True)
        self.chip_jpg.setChecked(jpg)
        self.chip_nef.setChecked(nef)
        self.chip_mov.setChecked(mov)
        self.chip_only_new.setChecked(only_new)
        self.date_enabled.setChecked(date_enabled)
        parsed_from = QDate.fromString(date_from, "yyyy-MM-dd")
        parsed_to = QDate.fromString(date_to, "yyyy-MM-dd")
        if parsed_from.isValid():
            self.date_from.setDate(parsed_from)
        if parsed_to.isValid():
            self.date_to.setDate(parsed_to)
        self.date_from.setEnabled(date_enabled)
        self.date_to.setEnabled(date_enabled)
        self.sort_combo.setCurrentIndex(0 if newest_first else 1)
        self.size_slider.setValue(thumb_size)
        for widget in widgets:
            widget.blockSignals(False)

    def date_strings(self) -> tuple[str, str]:
        return self.date_from.date().toString("yyyy-MM-dd"), self.date_to.date().toString("yyyy-MM-dd")


class StepCard(QFrame):
    def __init__(self, number: int, title: str, text: str, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("stepCard")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(14)
        badge = QLabel(str(number))
        badge.setObjectName("stepNumber")
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(badge, 0, Qt.AlignmentFlag.AlignTop)
        column = QVBoxLayout()
        column.setSpacing(4)
        heading = QLabel(title)
        heading.setObjectName("h2")
        body = QLabel(text)
        body.setWordWrap(True)
        body.setObjectName("muted")
        body.setTextFormat(Qt.TextFormat.RichText)
        column.addWidget(heading)
        column.addWidget(body)
        layout.addLayout(column, 1)


def hline() -> QFrame:
    line = QFrame()
    line.setFrameShape(QFrame.Shape.HLine)
    line.setFixedHeight(1)
    return line


def spacer(width: int = 0) -> QWidget:
    widget = QWidget()
    if width:
        widget.setFixedWidth(width)
    else:
        widget.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
    return widget


def startfile_safe(path: str) -> bool:
    try:
        if sys.platform == "win32":
            os.startfile(path)  # type: ignore[attr-defined]
        else:
            open_path(path)
        return True
    except OSError:
        return False


def fixed_size(widget: QWidget, size: QSize) -> QWidget:
    widget.setFixedSize(size)
    return widget
