"""Ekran startowy z instrukcją krok po kroku, widoczny, gdy brak połączenia."""

from __future__ import annotations

import html

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from . import theme
from .widgets import StepCard

STEPS = [
    (
        "Włącz Wi-Fi w aparacie",
        "W aparacie wybierz <b>MENU → Menu ustawień (ikona klucza) → Wi-Fi → Połączenie sieciowe → Włącz</b>. "
        "Na ekranie aparatu pojawi się ikona Wi-Fi, a nazwa sieci (SSID) ma postać <b>Nikon_WU2_…</b>.",
    ),
    (
        "Połącz komputer z siecią aparatu",
        "Kliknij ikonę Wi-Fi na pasku zadań Windows i wybierz sieć <b>Nikon_WU2_…</b>. "
        "Jeśli ustawiono hasło, znajdziesz je w <b>MENU → Wi-Fi → Ustawienia sieci</b>. "
        "Komunikat „Brak internetu” jest normalny — aparat nie udostępnia internetu.",
    ),
    (
        "Odłącz inne sieci o adresie 192.168.1.x",
        "Aparat zawsze używa adresu <b>192.168.1.1</b>, tak samo jak wiele domowych routerów. "
        "Jeśli komputer jest jednocześnie podłączony kablem do routera, odłącz kabel lub wyłącz tę kartę "
        "sieciową na czas pobierania.",
    ),
    (
        "Przygotuj aparat do dłuższej pracy",
        "Użyj naładowanego akumulatora i wydłuż czas autowyłączania (<b>Menu ustawień osobistych → "
        "c2 Opóźnienie autowyłączania</b>) — po uśpieniu aparat wyłącza Wi-Fi. Nie łącz w tym czasie "
        "telefonu z aplikacją Wireless Mobile Utility.",
    ),
    (
        "Połącz",
        "Kliknij <b>Połącz teraz</b> (Ctrl+K). Przy włączonym automatycznym łączeniu aplikacja sama wykryje "
        "aparat i co kilka sekund ponawia próbę.",
    ),
]


class WelcomePage(QWidget):
    connectRequested = Signal()
    settingsRequested = Signal()
    diagnosticsRequested = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        outer.addWidget(scroll)

        container = QWidget()
        scroll.setWidget(container)
        row = QHBoxLayout(container)
        row.setContentsMargins(24, 28, 24, 28)
        row.addStretch(1)

        column_widget = QWidget()
        column_widget.setMaximumWidth(760)
        column = QVBoxLayout(column_widget)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(12)
        row.addWidget(column_widget, 6)
        row.addStretch(1)

        title = QLabel("Połącz aparat Nikon D5300")
        title.setObjectName("h1")
        subtitle = QLabel(
            "Aplikacja pobiera zdjęcia i filmy bezpośrednio przez Wi-Fi aparatu. Niczego nie usuwa "
            "ani nie zmienia na karcie pamięci. Wykonaj poniższe kroki:"
        )
        subtitle.setWordWrap(True)
        subtitle.setObjectName("muted")
        column.addWidget(title)
        column.addWidget(subtitle)
        column.addSpacing(6)

        for number, (step_title, step_text) in enumerate(STEPS, start=1):
            column.addWidget(StepCard(number, step_title, step_text))

        column.addSpacing(6)
        self._status_card = QFrame()
        self._status_card.setObjectName("statusCard")
        status_layout = QVBoxLayout(self._status_card)
        status_layout.setContentsMargins(16, 14, 16, 14)
        status_layout.setSpacing(6)
        self._status_label = QLabel()
        self._status_label.setTextFormat(Qt.TextFormat.RichText)
        self._status_label.setWordWrap(True)
        self._error_title = QLabel()
        self._error_title.setStyleSheet("font-weight: 600;")
        self._error_text = QLabel()
        self._error_text.setWordWrap(True)
        self._error_text.setObjectName("muted")
        self._error_text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        status_layout.addWidget(self._status_label)
        status_layout.addWidget(self._error_title)
        status_layout.addWidget(self._error_text)
        column.addWidget(self._status_card)

        buttons = QHBoxLayout()
        self.connect_button = QPushButton("Połącz teraz")
        self.connect_button.setProperty("primary", True)
        self.connect_button.setMinimumWidth(160)
        self.connect_button.clicked.connect(self.connectRequested.emit)
        settings_button = QPushButton("Ustawienia")
        settings_button.clicked.connect(self.settingsRequested.emit)
        diag_button = QPushButton("Diagnostyka")
        diag_button.clicked.connect(self.diagnosticsRequested.emit)
        buttons.addWidget(self.connect_button)
        buttons.addWidget(settings_button)
        buttons.addWidget(diag_button)
        buttons.addStretch(1)
        column.addLayout(buttons)
        column.addStretch(1)

        self._state = "disconnected"
        self._message = "Brak połączenia"
        self.set_error(None, None)
        self.set_status("disconnected", "Brak połączenia")

    def set_status(self, state: str, message: str) -> None:
        self._state = state
        self._message = message
        self.refresh()

    def refresh(self) -> None:
        c = theme.colors()
        color = {
            "connected": c["success"],
            "connecting": c["warning"],
            "waiting": c["warning"],
        }.get(self._state, c["danger"])
        self._status_label.setText(
            f'<span style="color:{color}; font-size:12pt;">●</span>&nbsp;<b>Stan:</b> {html.escape(self._message)}'
        )
        busy = self._state == "connecting"
        self.connect_button.setEnabled(not busy)
        self.connect_button.setText("Łączenie…" if busy else "Połącz teraz")

    def set_error(self, title: str | None, text: str | None) -> None:
        visible = bool(title)
        self._error_title.setVisible(visible)
        self._error_text.setVisible(visible)
        if visible:
            self._error_title.setText(title or "")
            self._error_text.setText(text or "")
