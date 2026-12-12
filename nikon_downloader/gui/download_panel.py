"""Panel pobierania: postęp pliku i całości, prędkość, pozostały czas, kolejka."""

from __future__ import annotations

import time
from collections import deque
from typing import Callable

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..formatting import human_duration, human_size, human_speed, plural_files
from ..ptp_data import ObjectInfo
from .widgets import ElidedLabel

KEY_DATA_ROLE = int(Qt.ItemDataRole.UserRole) + 1
SPEED_WINDOW = 6.0


class DownloadPanel(QFrame):
    downloadSelectedRequested = Signal()
    downloadAllNewRequested = Signal()
    pauseToggled = Signal(bool)
    cancelAllRequested = Signal()
    cancelKeysRequested = Signal(object)

    def __init__(self, info_lookup: Callable[[str], ObjectInfo | None], parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("downloadPanel")
        self._info_lookup = info_lookup
        self._samples: deque[tuple[float, int]] = deque()
        self._last_stats: dict | None = None
        self._queue_items: dict[str, QListWidgetItem] = {}
        self._current_key = ""

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 10, 14, 10)
        root.setSpacing(8)

        top = QHBoxLayout()
        top.setSpacing(8)
        title = QLabel("Pobieranie")
        title.setObjectName("panelTitle")
        self.summary = QLabel("Brak zadań w kolejce")
        self.summary.setObjectName("muted")
        top.addWidget(title)
        top.addSpacing(6)
        top.addWidget(self.summary)
        top.addStretch(1)

        self.btn_queue = QPushButton("Kolejka (0)")
        self.btn_queue.setCheckable(True)
        self.btn_queue.setToolTip("Pokaż lub ukryj listę plików w kolejce")
        self.btn_queue.toggled.connect(self._toggle_queue)
        self.btn_pause = QPushButton("Wstrzymaj")
        self.btn_pause.setCheckable(True)
        self.btn_pause.setToolTip("Wstrzymaj lub wznów pobieranie (Ctrl+P)")
        self.btn_pause.toggled.connect(self._on_pause_toggled)
        self.btn_cancel = QPushButton("Anuluj")
        self.btn_cancel.setProperty("danger", True)
        self.btn_cancel.setToolTip("Anuluj wszystkie pobierania (Ctrl+Shift+X). Częściowe pliki .part zostają do wznowienia.")
        self.btn_cancel.clicked.connect(self.cancelAllRequested.emit)
        top.addWidget(self.btn_queue)
        top.addWidget(self.btn_pause)
        top.addWidget(self.btn_cancel)
        top.addSpacing(14)

        self.btn_selected = QPushButton("Pobierz zaznaczone")
        self.btn_selected.setToolTip("Pobierz zaznaczone pliki (Ctrl+D)")
        self.btn_selected.clicked.connect(self.downloadSelectedRequested.emit)
        self.btn_all_new = QPushButton("Pobierz wszystkie nowe")
        self.btn_all_new.setProperty("primary", True)
        self.btn_all_new.setToolTip(
            "Pobierz wszystkie niepobrane pliki zgodne z aktywnymi filtrami typu i daty (Ctrl+Shift+D)"
        )
        self.btn_all_new.clicked.connect(self.downloadAllNewRequested.emit)
        top.addWidget(self.btn_selected)
        top.addWidget(self.btn_all_new)
        root.addLayout(top)

        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(6)
        file_caption = QLabel("Plik")
        file_caption.setObjectName("muted")
        total_caption = QLabel("Całość")
        total_caption.setObjectName("muted")
        self.file_name = ElidedLabel("—")
        self.total_counts = QLabel("—")
        self.file_bar = QProgressBar()
        self.file_bar.setRange(0, 1000)
        self.total_bar = QProgressBar()
        self.total_bar.setRange(0, 1000)
        self.file_info = QLabel("")
        self.file_info.setObjectName("muted")
        self.total_info = QLabel("")
        self.total_info.setObjectName("muted")
        mono = QFont(self.font())
        mono.setStyleHint(QFont.StyleHint.Monospace)
        for label in (self.file_info, self.total_info):
            label.setMinimumWidth(260)
            label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        grid.addWidget(file_caption, 0, 0)
        grid.addWidget(self.file_name, 0, 1)
        grid.addWidget(self.file_bar, 0, 2)
        grid.addWidget(self.file_info, 0, 3)
        grid.addWidget(total_caption, 1, 0)
        grid.addWidget(self.total_counts, 1, 1)
        grid.addWidget(self.total_bar, 1, 2)
        grid.addWidget(self.total_info, 1, 3)
        grid.setColumnStretch(1, 2)
        grid.setColumnStretch(2, 3)
        grid.setColumnMinimumWidth(1, 160)
        root.addLayout(grid)

        self.queue_box = QWidget()
        queue_layout = QVBoxLayout(self.queue_box)
        queue_layout.setContentsMargins(0, 4, 0, 0)
        queue_layout.setSpacing(6)
        self.queue_list = QListWidget()
        self.queue_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.queue_list.setMaximumHeight(170)
        self.queue_list.setAlternatingRowColors(True)
        queue_buttons = QHBoxLayout()
        self.btn_remove_selected = QPushButton("Usuń zaznaczone z kolejki")
        self.btn_remove_selected.clicked.connect(self._remove_selected)
        queue_buttons.addWidget(self.btn_remove_selected)
        queue_buttons.addStretch(1)
        queue_layout.addWidget(self.queue_list)
        queue_layout.addLayout(queue_buttons)
        self.queue_box.hide()
        root.addWidget(self.queue_box)

        self._tick = QTimer(self)
        self._tick.setInterval(1000)
        self._tick.timeout.connect(self._on_tick)
        self._tick.start()
        self._reset_view()

    # ------------------------------------------------------------------ akcje

    def _toggle_queue(self, visible: bool) -> None:
        self.queue_box.setVisible(visible)

    def _on_pause_toggled(self, paused: bool) -> None:
        self.btn_pause.setText("Wznów" if paused else "Wstrzymaj")
        self.pauseToggled.emit(paused)

    def _remove_selected(self) -> None:
        keys = [item.data(KEY_DATA_ROLE) for item in self.queue_list.selectedItems()]
        if keys:
            self.cancelKeysRequested.emit(keys)

    def set_pause_checked(self, paused: bool) -> None:
        self.btn_pause.blockSignals(True)
        self.btn_pause.setChecked(paused)
        self.btn_pause.setText("Wznów" if paused else "Wstrzymaj")
        self.btn_pause.blockSignals(False)

    def toggle_pause(self) -> None:
        if self.btn_pause.isEnabled():
            self.btn_pause.toggle()

    def set_selection_count(self, count: int) -> None:
        self.btn_selected.setText(f"Pobierz zaznaczone ({count})" if count else "Pobierz zaznaczone")

    def set_download_buttons_enabled(self, selected: bool, all_new: bool) -> None:
        self.btn_selected.setEnabled(selected)
        self.btn_all_new.setEnabled(all_new)

    # ------------------------------------------------------------------ kolejka

    def _item_text(self, key: str, current: bool = False) -> str:
        info = self._info_lookup(key)
        name = info.filename if info else key.split("|", 1)[0]
        size = human_size(info.compressed_size) if info else ""
        prefix = "▶  " if current else ""
        return f"{prefix}{name}    {size}".rstrip()

    def _update_queue_button(self) -> None:
        self.btn_queue.setText(f"Kolejka ({len(self._queue_items)})")

    def on_queued(self, keys: list[str]) -> None:
        for key in keys:
            if key in self._queue_items:
                continue
            item = QListWidgetItem(self._item_text(key))
            item.setData(KEY_DATA_ROLE, key)
            self.queue_list.addItem(item)
            self._queue_items[key] = item
        self._update_queue_button()

    def on_started(self, key: str) -> None:
        previous = self._queue_items.get(self._current_key)
        if previous is not None:
            previous.setText(self._item_text(self._current_key))
            font = previous.font()
            font.setBold(False)
            previous.setFont(font)
        self._current_key = key
        item = self._queue_items.get(key)
        if item is not None:
            item.setText(self._item_text(key, current=True))
            font = item.font()
            font.setBold(True)
            item.setFont(font)

    def on_removed(self, keys: list[str]) -> None:
        for key in keys:
            item = self._queue_items.pop(key, None)
            if item is not None:
                row = self.queue_list.row(item)
                if row >= 0:
                    self.queue_list.takeItem(row)
            if key == self._current_key:
                self._current_key = ""
        self._update_queue_button()

    # ------------------------------------------------------------------ statystyki

    def _reset_view(self) -> None:
        self.file_name.setText("—")
        self.file_bar.setValue(0)
        self.total_bar.setValue(0)
        self.file_info.setText("")
        self.total_info.setText("")
        self.total_counts.setText("—")
        self.btn_pause.setEnabled(False)
        self.btn_cancel.setEnabled(False)

    def _speed(self) -> float:
        if len(self._samples) < 2:
            return 0.0
        t0, b0 = self._samples[0]
        t1, b1 = self._samples[-1]
        if t1 - t0 < 0.8:
            return 0.0
        return max(0.0, (b1 - b0) / (t1 - t0))

    def _add_sample(self, transferred: int) -> None:
        now = time.monotonic()
        self._samples.append((now, transferred))
        while self._samples and now - self._samples[0][0] > SPEED_WINDOW:
            self._samples.popleft()

    def _on_tick(self) -> None:
        stats = self._last_stats
        if stats and stats.get("active") and not stats.get("paused"):
            self._add_sample(int(stats.get("transferred", 0)))
            self._render(stats)

    def update_stats(self, stats: dict) -> None:
        previous = self._last_stats
        self._last_stats = stats
        if not stats.get("active"):
            self._samples.clear()
            self._reset_view()
            self.summary.setText("Brak zadań w kolejce")
            self.set_pause_checked(bool(stats.get("paused")))
            self.btn_pause.setEnabled(bool(stats.get("paused")))
            return
        if previous is None or int(stats.get("transferred", 0)) < int(previous.get("transferred", 0)):
            self._samples.clear()
        if stats.get("paused") or not stats.get("connected", True):
            self._samples.clear()
        else:
            self._add_sample(int(stats.get("transferred", 0)))
        self._render(stats)

    def _render(self, stats: dict) -> None:
        paused = bool(stats.get("paused"))
        connected = bool(stats.get("connected", True))
        self.set_pause_checked(paused)
        self.btn_pause.setEnabled(True)
        self.btn_cancel.setEnabled(True)

        current_total = int(stats.get("current_total", 0))
        current_done = int(stats.get("current_done", 0))
        name = stats.get("current_name") or "—"
        self.file_name.setText(name)
        if current_total > 0:
            self.file_bar.setValue(int(current_done * 1000 / current_total))
            percent = current_done * 100 // current_total
            self.file_info.setText(f"{human_size(current_done)} / {human_size(current_total)}  ({percent} %)")
        else:
            self.file_bar.setValue(0)
            self.file_info.setText("")

        files_total = int(stats.get("files_total", 0))
        files_done = int(stats.get("files_done", 0))
        files_failed = int(stats.get("files_failed", 0))
        bytes_total = int(stats.get("bytes_total", 0))
        bytes_done = min(int(stats.get("bytes_done", 0)), bytes_total) if bytes_total else 0
        self.total_counts.setText(f"{files_done + files_failed} z {files_total}")
        self.total_bar.setValue(int(bytes_done * 1000 / bytes_total) if bytes_total else 0)

        if not connected:
            self.total_info.setText("Oczekiwanie na połączenie z aparatem…")
        elif paused:
            self.total_info.setText(f"Wstrzymano · {human_size(bytes_done)} / {human_size(bytes_total)}")
        else:
            speed = self._speed()
            remaining = max(0, bytes_total - bytes_done)
            eta = remaining / speed if speed > 0 else None
            self.total_info.setText(f"{human_speed(speed)} · pozostało {human_duration(eta)}")

        pending = int(stats.get("pending", 0))
        parts = [f"w kolejce: {plural_files(pending)}", f"{human_size(bytes_done)} z {human_size(bytes_total)}"]
        if files_failed:
            parts.append(f"błędy: {files_failed}")
        self.summary.setText(" · ".join(parts))
