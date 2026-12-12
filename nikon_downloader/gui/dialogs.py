"""Okna dialogowe: ustawienia, diagnostyka, historia pobrań, skróty klawiszowe."""

from __future__ import annotations

import platform
import sys
from dataclasses import replace
from pathlib import Path
from typing import Callable

import PySide6
from PySide6.QtCore import Qt, qVersion
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from ..database import HistoryDB
from ..formatting import human_size
from ..logging_setup import log_file_path, read_log
from ..netdiag import diagnostics_summary
from ..paths import APP_DISPLAY_NAME, APP_VERSION, app_data_dir, default_download_dir, logs_dir
from ..ptp_data import DeviceInfo
from ..ptpip import DEFAULT_HOST, DEFAULT_PORT
from ..settings import AppSettings
from .widgets import open_path, reveal_in_explorer


def _polish_buttons(box: QDialogButtonBox) -> None:
    texts = {
        QDialogButtonBox.StandardButton.Ok: "Zapisz",
        QDialogButtonBox.StandardButton.Cancel: "Anuluj",
        QDialogButtonBox.StandardButton.Close: "Zamknij",
    }
    for standard, text in texts.items():
        button = box.button(standard)
        if button is not None:
            button.setText(text)
    ok = box.button(QDialogButtonBox.StandardButton.Ok)
    if ok is not None:
        ok.setProperty("primary", True)


class SettingsDialog(QDialog):
    def __init__(self, settings: AppSettings, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Ustawienia")
        self.setMinimumWidth(560)
        self._original = settings

        root = QVBoxLayout(self)
        root.setSpacing(10)

        camera_group = QGroupBox("Aparat")
        camera_form = QFormLayout(camera_group)
        camera_form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        host_row = QHBoxLayout()
        self.host_edit = QLineEdit(settings.camera_host)
        self.host_edit.setPlaceholderText(DEFAULT_HOST)
        self.port_spin = QSpinBox()
        self.port_spin.setRange(1, 65535)
        self.port_spin.setValue(settings.camera_port)
        restore = QPushButton("Domyślne")
        restore.setToolTip(f"Przywróć {DEFAULT_HOST}:{DEFAULT_PORT}")
        restore.clicked.connect(self._restore_address)
        host_row.addWidget(self.host_edit, 1)
        host_row.addWidget(QLabel("Port:"))
        host_row.addWidget(self.port_spin)
        host_row.addWidget(restore)
        camera_form.addRow("Adres aparatu:", host_row)
        self.name_edit = QLineEdit(settings.client_name)
        self.name_edit.setMaxLength(60)
        self.name_edit.setToolTip("Nazwa komputera przekazywana aparatowi podczas łączenia")
        camera_form.addRow("Nazwa komputera:", self.name_edit)
        self.auto_connect = QCheckBox("Łącz automatycznie i ponawiaj po zerwaniu połączenia")
        self.auto_connect.setChecked(settings.auto_connect)
        camera_form.addRow("", self.auto_connect)
        root.addWidget(camera_group)

        download_group = QGroupBox("Pobieranie")
        download_form = QFormLayout(download_group)
        download_form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        dir_row = QHBoxLayout()
        self.dir_edit = QLineEdit(settings.download_dir)
        browse = QPushButton("Wybierz…")
        browse.clicked.connect(self._browse)
        dir_row.addWidget(self.dir_edit, 1)
        dir_row.addWidget(browse)
        download_form.addRow("Folder docelowy:", dir_row)
        self.date_subfolders = QCheckBox("Twórz podfoldery RRRR-MM-DD według daty wykonania")
        self.date_subfolders.setChecked(settings.date_subfolders)
        download_form.addRow("", self.date_subfolders)
        root.addWidget(download_group)

        live_group = QGroupBox("Tryb na żywo")
        live_form = QFormLayout(live_group)
        live_form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        self.live_interval = QSpinBox()
        self.live_interval.setRange(2, 300)
        self.live_interval.setSuffix(" s")
        self.live_interval.setValue(settings.live_interval)
        live_form.addRow("Sprawdzaj nowe pliki co:", self.live_interval)
        self.live_auto = QCheckBox("Automatycznie pobieraj nowo wykryte pliki")
        self.live_auto.setChecked(settings.live_auto_download)
        live_form.addRow("", self.live_auto)
        root.addWidget(live_group)

        look_group = QGroupBox("Wygląd i diagnostyka")
        look_form = QFormLayout(look_group)
        look_form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        self.theme_combo = QComboBox()
        for label, value in (("Ciemny", "dark"), ("Jasny", "light"), ("Systemowy", "system")):
            self.theme_combo.addItem(label, value)
        index = self.theme_combo.findData(settings.theme)
        self.theme_combo.setCurrentIndex(max(0, index))
        look_form.addRow("Motyw:", self.theme_combo)
        self.debug_mode = QCheckBox("Tryb debug (zapis nagłówków pakietów PTP/IP w hex do logu)")
        self.debug_mode.setChecked(settings.debug_mode)
        look_form.addRow("", self.debug_mode)
        root.addWidget(look_group)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        _polish_buttons(buttons)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def _restore_address(self) -> None:
        self.host_edit.setText(DEFAULT_HOST)
        self.port_spin.setValue(DEFAULT_PORT)

    def _browse(self) -> None:
        start = self.dir_edit.text().strip() or str(default_download_dir())
        chosen = QFileDialog.getExistingDirectory(self, "Wybierz folder docelowy", start)
        if chosen:
            self.dir_edit.setText(str(Path(chosen)))

    def _accept(self) -> None:
        host = self.host_edit.text().strip()
        if not host or " " in host:
            QMessageBox.warning(self, "Nieprawidłowy adres", "Podaj poprawny adres IP aparatu, np. 192.168.1.1.")
            return
        folder = self.dir_edit.text().strip()
        if not folder:
            QMessageBox.warning(self, "Brak folderu", "Wybierz folder, do którego mają trafiać pobrane pliki.")
            return
        try:
            Path(folder).mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            QMessageBox.warning(self, "Nieprawidłowy folder", f"Nie można utworzyć folderu:\n{folder}\n\n{exc}")
            return
        self.accept()

    def result_settings(self) -> AppSettings:
        result = replace(
            self._original,
            camera_host=self.host_edit.text().strip(),
            camera_port=self.port_spin.value(),
            client_name=self.name_edit.text().strip(),
            auto_connect=self.auto_connect.isChecked(),
            download_dir=self.dir_edit.text().strip(),
            date_subfolders=self.date_subfolders.isChecked(),
            live_interval=self.live_interval.value(),
            live_auto_download=self.live_auto.isChecked(),
            theme=self.theme_combo.currentData(),
            debug_mode=self.debug_mode.isChecked(),
        )
        result.validate()
        return result


class DiagnosticsDialog(QDialog):
    def __init__(
        self,
        settings: AppSettings,
        device: DeviceInfo | None,
        state_text: str,
        on_debug_changed: Callable[[bool], None],
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Diagnostyka")
        self.resize(900, 640)
        self._settings = settings
        self._device = device
        self._state_text = state_text
        self._on_debug_changed = on_debug_changed

        root = QVBoxLayout(self)
        root.setSpacing(8)
        self.summary = QPlainTextEdit()
        self.summary.setReadOnly(True)
        self.summary.setMaximumHeight(170)
        root.addWidget(QLabel("Informacje o systemie i połączeniu:"))
        root.addWidget(self.summary)

        log_header = QHBoxLayout()
        log_header.addWidget(QLabel(f"Log: {log_file_path()}"))
        log_header.addStretch(1)
        self.debug_check = QCheckBox("Tryb debug (nagłówki pakietów w hex)")
        self.debug_check.setChecked(settings.debug_mode)
        self.debug_check.toggled.connect(self._debug_toggled)
        log_header.addWidget(self.debug_check)
        root.addLayout(log_header)

        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        root.addWidget(self.log_view, 1)

        buttons = QHBoxLayout()
        refresh = QPushButton("Odśwież")
        refresh.clicked.connect(self.refresh)
        copy = QPushButton("Kopiuj log")
        copy.setProperty("primary", True)
        copy.setToolTip("Kopiuje informacje diagnostyczne i log do schowka")
        copy.clicked.connect(self._copy)
        open_folder = QPushButton("Otwórz folder logów")
        open_folder.clicked.connect(lambda: open_path(logs_dir()))
        close = QPushButton("Zamknij")
        close.clicked.connect(self.accept)
        self.copied_label = QLabel("")
        self.copied_label.setObjectName("muted")
        buttons.addWidget(refresh)
        buttons.addWidget(copy)
        buttons.addWidget(open_folder)
        buttons.addWidget(self.copied_label)
        buttons.addStretch(1)
        buttons.addWidget(close)
        root.addLayout(buttons)
        self.refresh()

    def _summary_text(self) -> str:
        lines = [
            f"{APP_DISPLAY_NAME} {APP_VERSION}",
            f"System: {platform.platform()}",
            f"Python: {sys.version.split()[0]}  PySide6: {PySide6.__version__}  Qt: {qVersion()}",
            f"Dane aplikacji: {app_data_dir()}",
            f"Stan połączenia: {self._state_text}",
            diagnostics_summary(self._settings.camera_host, self._settings.camera_port),
        ]
        if self._device is not None:
            d = self._device
            lines.append(
                f"Aparat: {d.manufacturer} {d.model}, firmware {d.device_version}, nr seryjny {d.serial_number}, "
                f"rozszerzenie 0x{d.vendor_extension_id:08X} v{d.vendor_extension_version}"
            )
            lines.append(f"Obsługiwane operacje: {len(d.operations_supported)}, zdarzenia: {len(d.events_supported)}")
        return "\n".join(lines)

    def refresh(self) -> None:
        self.summary.setPlainText(self._summary_text())
        self.log_view.setPlainText(read_log(600_000))
        bar = self.log_view.verticalScrollBar()
        bar.setValue(bar.maximum())

    def _copy(self) -> None:
        text = self._summary_text() + "\n\n" + "=" * 60 + "\n" + read_log(5_000_000)
        QApplication.clipboard().setText(text)
        self.copied_label.setText("Skopiowano do schowka")

    def _debug_toggled(self, enabled: bool) -> None:
        self._on_debug_changed(enabled)
        self.refresh()


class HistoryDialog(QDialog):
    def __init__(self, db: HistoryDB, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Historia pobrań")
        self.resize(980, 560)
        self._db = db

        root = QVBoxLayout(self)
        self.info = QLabel()
        self.info.setObjectName("muted")
        root.addWidget(self.info)

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["Pobrano", "Plik", "Rozmiar", "Data wykonania", "Ścieżka"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.table.doubleClicked.connect(self._reveal_selected)
        root.addWidget(self.table, 1)

        buttons = QHBoxLayout()
        reveal = QPushButton("Pokaż w folderze")
        reveal.clicked.connect(self._reveal_selected)
        clear = QPushButton("Wyczyść historię")
        clear.setProperty("danger", True)
        clear.clicked.connect(self._clear)
        close = QPushButton("Zamknij")
        close.clicked.connect(self.accept)
        buttons.addWidget(reveal)
        buttons.addWidget(clear)
        buttons.addStretch(1)
        buttons.addWidget(close)
        root.addLayout(buttons)
        self.cleared = False
        self._load()

    def _load(self) -> None:
        rows = self._db.recent(2000)
        self.table.setRowCount(len(rows))
        for r, row in enumerate(rows):
            values = [
                row.get("downloaded_at") or "",
                row.get("filename") or "",
                human_size(row.get("size") or 0),
                row.get("capture_date") or "",
                row.get("local_path") or "",
            ]
            for c, value in enumerate(values):
                item = QTableWidgetItem(str(value))
                if c == 4:
                    item.setToolTip(str(value))
                self.table.setItem(r, c, item)
        total = self._db.count()
        self.info.setText(f"Zapisanych pobrań: {total}" + (" (pokazano 2000 najnowszych)" if total > 2000 else ""))

    def _reveal_selected(self) -> None:
        row = self.table.currentRow()
        if row < 0:
            return
        item = self.table.item(row, 4)
        if item is None:
            return
        path = Path(item.text())
        if path.exists():
            reveal_in_explorer(path)
        else:
            QMessageBox.information(self, "Brak pliku", f"Plik nie istnieje już w tej lokalizacji:\n{path}")

    def _clear(self) -> None:
        answer = QMessageBox.question(
            self,
            "Wyczyść historię",
            "Usunąć całą historię pobrań?\n\nPobrane pliki pozostaną na dysku, ale aplikacja przestanie "
            "oznaczać je jako pobrane.",
        )
        if answer == QMessageBox.StandardButton.Yes:
            self._db.clear()
            self.cleared = True
            self._load()


SHORTCUTS = [
    ("Ctrl+K", "Połącz / rozłącz"),
    ("F5", "Odśwież listę plików"),
    ("Ctrl+D", "Pobierz zaznaczone"),
    ("Ctrl+Shift+D", "Pobierz wszystkie nowe"),
    ("Ctrl+P", "Wstrzymaj / wznów pobieranie"),
    ("Ctrl+Shift+X", "Anuluj pobieranie"),
    ("Ctrl+L", "Tryb na żywo"),
    ("Ctrl+A", "Zaznacz wszystkie widoczne"),
    ("Esc", "Odznacz wszystko"),
    ("Ctrl+O", "Otwórz folder docelowy"),
    ("Ctrl++ / Ctrl+-", "Powiększ / pomniejsz miniatury (także Ctrl + kółko myszy)"),
    ("Ctrl+,", "Ustawienia"),
    ("Ctrl+H", "Historia pobrań"),
    ("Ctrl+T", "Przełącz motyw jasny / ciemny"),
    ("F12", "Diagnostyka i log"),
    ("F1", "Ta lista skrótów"),
    ("Enter / dwuklik", "Pobierz plik lub otwórz pobrany"),
]


class ShortcutsDialog(QDialog):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Skróty klawiszowe")
        self.resize(520, 520)
        root = QVBoxLayout(self)
        table = QTableWidget(len(SHORTCUTS), 2)
        table.setHorizontalHeaderLabels(["Skrót", "Działanie"])
        table.verticalHeader().setVisible(False)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        for row, (keys, action) in enumerate(SHORTCUTS):
            table.setItem(row, 0, QTableWidgetItem(keys))
            table.setItem(row, 1, QTableWidgetItem(action))
        root.addWidget(table)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        _polish_buttons(buttons)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        root.addWidget(buttons)
