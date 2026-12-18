"""Główne okno aplikacji. Komunikuje się z wątkiem roboczym wyłącznie sygnałami Qt."""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import (
    QByteArray,
    QEvent,
    QItemSelection,
    QItemSelectionModel,
    QModelIndex,
    QObject,
    Qt,
    QThread,
    QTimer,
    Signal,
)
from PySide6.QtGui import QAction, QCloseEvent, QKeySequence
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QLabel,
    QListView,
    QMainWindow,
    QMenu,
    QMessageBox,
    QStackedWidget,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from ..connection import CameraWorker, ConnState
from ..database import HistoryDB
from ..formatting import plural_files
from ..logging_setup import set_debug
from ..paths import APP_DISPLAY_NAME
from ..ptp_data import DeviceInfo, ObjectInfo
from ..settings import AppSettings, save_settings
from . import theme
from .delegate import ThumbnailDelegate
from .dialogs import DiagnosticsDialog, HistoryDialog, SettingsDialog, ShortcutsDialog
from .download_panel import DownloadPanel
from .item_model import (
    KEY_ROLE,
    STATE_DOWNLOADING,
    STATE_FAILED,
    STATE_QUEUED,
    CameraFilterProxy,
    CameraItemModel,
)
from .welcome import WelcomePage
from .widgets import Banner, FilterBar, StatusPill, open_path, reveal_in_explorer, spacer, startfile_safe

log = logging.getLogger("nikon.gui")

PAGE_WELCOME = 0
PAGE_GRID = 1
GRID_VIEW = 0
GRID_EMPTY = 1


class MainWindow(QMainWindow):
    requestConnect = Signal()
    requestDisconnect = Signal()
    requestRefresh = Signal()
    requestEnqueue = Signal(object)
    requestCancel = Signal(object)
    requestCancelAll = Signal()
    requestPause = Signal(bool)
    requestApplySettings = Signal(object)
    requestShutdown = Signal()

    def __init__(self, settings: AppSettings, db: HistoryDB, worker: CameraWorker, thread: QThread) -> None:
        super().__init__()
        self._settings = settings
        self._db = db
        self._worker = worker
        self._thread = thread
        self._state = ConnState.DISCONNECTED
        self._state_message = "Brak połączenia"
        self._device: DeviceInfo | None = None
        self._serial = ""
        self._listing_active = False
        self._queue_stats: dict = {}
        self._failed_messages: list[str] = []

        self.setWindowTitle(APP_DISPLAY_NAME)
        self.setWindowIcon(theme.app_icon())
        self.resize(1280, 840)
        self.setMinimumSize(920, 620)

        self._model = CameraItemModel(self)
        self._proxy = CameraFilterProxy(self)
        self._proxy.setSourceModel(self._model)
        self._delegate = ThumbnailDelegate(self)

        self._refilter_timer = QTimer(self)
        self._refilter_timer.setSingleShot(True)
        self._refilter_timer.setInterval(300)
        self._refilter_timer.timeout.connect(self._proxy.refilter)

        self._counts_timer = QTimer(self)
        self._counts_timer.setSingleShot(True)
        self._counts_timer.setInterval(150)
        self._counts_timer.timeout.connect(self._update_counts)

        self._build_actions()
        self._build_ui()
        self._wire()
        self._restore_window()
        self._filter_bar.set_values(
            jpg=settings.filter_jpg,
            nef=settings.filter_nef,
            mov=settings.filter_mov,
            only_new=settings.filter_only_new,
            date_enabled=settings.filter_date_enabled,
            date_from=settings.filter_date_from,
            date_to=settings.filter_date_to,
            newest_first=settings.sort_newest_first,
            thumb_size=settings.thumb_size,
        )
        self._set_thumb_size(settings.thumb_size)
        self._apply_filters()
        self._act_live.blockSignals(True)
        self._act_live.setChecked(settings.live_mode)
        self._act_live.blockSignals(False)
        self._update_dest_label()
        self._update_ui_state()
        self._update_counts()

    # ================================================================== budowa UI

    def _make_action(
        self,
        text: str,
        slot,
        shortcuts: list[str] | None = None,
        tooltip: str | None = None,
        checkable: bool = False,
    ) -> QAction:
        action = QAction(text, self)
        if shortcuts:
            action.setShortcuts([QKeySequence(s) for s in shortcuts])
        description = tooltip or text
        if shortcuts:
            description = f"{description} ({shortcuts[0]})"
        action.setToolTip(description)
        action.setStatusTip(description)
        if checkable:
            action.setCheckable(True)
            action.toggled.connect(slot)
        else:
            action.triggered.connect(slot)
        self.addAction(action)
        return action

    def _build_actions(self) -> None:
        self._act_connect = self._make_action("Połącz", self._toggle_connection, ["Ctrl+K"], "Połącz z aparatem lub rozłącz")
        self._act_refresh = self._make_action("Odśwież", self._refresh, ["F5"], "Wczytaj ponownie listę plików z aparatu")
        self._act_live = self._make_action(
            "Tryb na żywo",
            self._on_live_toggled,
            ["Ctrl+L"],
            "Co kilka sekund wykrywaj nowe zdjęcia i pobieraj je automatycznie",
            checkable=True,
        )
        self._act_download_selected = self._make_action("Pobierz zaznaczone", self._download_selected, ["Ctrl+D"])
        self._act_download_new = self._make_action("Pobierz wszystkie nowe", self._download_all_new, ["Ctrl+Shift+D"])
        self._act_pause = self._make_action("Wstrzymaj / wznów", self._toggle_pause, ["Ctrl+P"])
        self._act_cancel = self._make_action("Anuluj pobieranie", self._cancel_all, ["Ctrl+Shift+X"])
        self._act_folder = self._make_action("Folder", self._open_download_folder, ["Ctrl+O"], "Otwórz folder docelowy")
        self._act_history = self._make_action("Historia", self._open_history, ["Ctrl+H"], "Historia pobrań")
        self._act_settings = self._make_action("Ustawienia", self._open_settings, ["Ctrl+,"])
        self._act_theme = self._make_action("Motyw", self._toggle_theme, ["Ctrl+T"], "Przełącz motyw jasny / ciemny")
        self._act_diag = self._make_action("Diagnostyka", self._open_diagnostics, ["F12"], "Diagnostyka, log i kopiowanie logu")
        self._act_help = self._make_action("Pomoc", self._open_shortcuts, ["F1"], "Skróty klawiszowe")
        self._act_select_all = self._make_action("Zaznacz wszystko", self._select_all, ["Ctrl+A"])
        self._act_deselect = self._make_action("Odznacz", self._deselect, ["Esc"])
        self._act_zoom_in = self._make_action("Większe miniatury", lambda: self._zoom(20), ["Ctrl++", "Ctrl+="])
        self._act_zoom_out = self._make_action("Mniejsze miniatury", lambda: self._zoom(-20), ["Ctrl+-"])

    def _build_ui(self) -> None:
        toolbar = QToolBar("Pasek główny")
        toolbar.setObjectName("mainToolbar")
        toolbar.setMovable(False)
        toolbar.setFloatable(False)
        toolbar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        toolbar.setContextMenuPolicy(Qt.ContextMenuPolicy.PreventContextMenu)
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, toolbar)

        self._status_pill = StatusPill()
        toolbar.addWidget(self._status_pill)
        toolbar.addWidget(spacer(8))
        toolbar.addAction(self._act_connect)
        toolbar.addAction(self._act_refresh)
        toolbar.addSeparator()
        toolbar.addAction(self._act_live)
        toolbar.addWidget(spacer())
        toolbar.addAction(self._act_folder)
        toolbar.addAction(self._act_history)
        toolbar.addAction(self._act_settings)
        toolbar.addAction(self._act_theme)
        toolbar.addAction(self._act_diag)
        toolbar.addAction(self._act_help)

        central = QWidget()
        layout = QVBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self._filter_bar = FilterBar()
        layout.addWidget(self._filter_bar)

        self._banner = Banner()
        layout.addWidget(self._banner)

        self._stack = QStackedWidget()
        self._welcome = WelcomePage()
        self._stack.addWidget(self._welcome)

        self._grid_stack = QStackedWidget()
        self._view = QListView()
        self._view.setObjectName("grid")
        self._view.setViewMode(QListView.ViewMode.IconMode)
        self._view.setResizeMode(QListView.ResizeMode.Adjust)
        self._view.setMovement(QListView.Movement.Static)
        self._view.setFlow(QListView.Flow.LeftToRight)
        self._view.setWrapping(True)
        self._view.setUniformItemSizes(False)
        self._view.setSpacing(0)
        self._view.setLayoutMode(QListView.LayoutMode.Batched)
        self._view.setBatchSize(300)
        self._view.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self._view.setSelectionRectVisible(True)
        self._view.setDragDropMode(QAbstractItemView.DragDropMode.NoDragDrop)
        self._view.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self._view.verticalScrollBar().setSingleStep(30)
        self._view.setMouseTracking(True)
        self._view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._view.setItemDelegate(self._delegate)
        self._view.setModel(self._proxy)
        self._view.setContentsMargins(8, 8, 8, 8)
        self._view.viewport().installEventFilter(self)
        self._grid_stack.addWidget(self._view)

        self._empty_label = QLabel("")
        self._empty_label.setObjectName("emptyLabel")
        self._empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty_label.setWordWrap(True)
        self._grid_stack.addWidget(self._empty_label)
        self._stack.addWidget(self._grid_stack)
        layout.addWidget(self._stack, 1)

        self._panel = DownloadPanel(self._model.info_for_key)
        layout.addWidget(self._panel)
        self.setCentralWidget(central)

        self._count_label = QLabel("")
        self._dest_label = QLabel("")
        self.statusBar().addWidget(self._count_label, 1)
        self.statusBar().addPermanentWidget(self._dest_label)
        self.statusBar().setSizeGripEnabled(True)

    def _wire(self) -> None:
        w = self._worker
        w.stateChanged.connect(self._on_state_changed)
        w.connectionError.connect(self._on_connection_error)
        w.errorMessage.connect(self._on_error_message)
        w.deviceInfoReady.connect(self._on_device_info)
        w.listingStarted.connect(self._on_listing_started)
        w.objectsAdded.connect(self._on_objects_added)
        w.objectsRemoved.connect(self._on_objects_removed)
        w.listingFinished.connect(self._on_listing_finished)
        w.thumbnailReady.connect(self._model.set_thumbnail_data)
        w.thumbnailFailed.connect(self._model.mark_no_thumb)
        w.downloadsQueued.connect(self._on_downloads_queued)
        w.downloadsRemoved.connect(self._on_downloads_removed)
        w.downloadStarted.connect(self._on_download_started)
        w.downloadProgress.connect(self._on_download_progress)
        w.downloadFinished.connect(self._on_download_finished)
        w.downloadFailed.connect(self._on_download_failed)
        w.queueChanged.connect(self._on_queue_changed)
        w.queueFinished.connect(self._on_queue_finished)
        w.newObjectsDetected.connect(self._on_new_objects)

        self.requestConnect.connect(w.connect_camera)
        self.requestDisconnect.connect(w.disconnect_camera)
        self.requestRefresh.connect(w.refresh_listing)
        self.requestEnqueue.connect(w.enqueue_downloads)
        self.requestCancel.connect(w.cancel_downloads)
        self.requestCancelAll.connect(w.cancel_all_downloads)
        self.requestPause.connect(w.set_paused)
        self.requestApplySettings.connect(w.apply_settings)
        self.requestShutdown.connect(w.shutdown)
        self._model.thumbnailsWanted.connect(w.set_visible_thumbs)

        self._model.downloadedChanged.connect(self._on_downloaded_changed)
        for signal in (
            self._proxy.rowsInserted,
            self._proxy.rowsRemoved,
            self._proxy.modelReset,
            self._proxy.layoutChanged,
        ):
            signal.connect(self._schedule_counts)

        self._filter_bar.changed.connect(self._apply_filters)
        self._filter_bar.thumbSizeChanged.connect(self._set_thumb_size)

        self._welcome.connectRequested.connect(self.requestConnect.emit)
        self._welcome.settingsRequested.connect(self._open_settings)
        self._welcome.diagnosticsRequested.connect(self._open_diagnostics)
        self._banner.actionRequested.connect(self._open_diagnostics)

        self._panel.downloadSelectedRequested.connect(self._download_selected)
        self._panel.downloadAllNewRequested.connect(self._download_all_new)
        self._panel.pauseToggled.connect(self.requestPause.emit)
        self._panel.cancelAllRequested.connect(self._cancel_all)
        self._panel.cancelKeysRequested.connect(self.requestCancel.emit)

        self._view.activated.connect(self._on_activated)
        self._view.customContextMenuRequested.connect(self._show_context_menu)
        self._view.selectionModel().selectionChanged.connect(self._on_selection_changed)

    # ================================================================== stan okna

    def _restore_window(self) -> None:
        if self._settings.window_geometry:
            try:
                self.restoreGeometry(QByteArray.fromBase64(self._settings.window_geometry.encode("ascii")))
            except (ValueError, UnicodeError):
                pass
        if self._settings.window_state:
            try:
                self.restoreState(QByteArray.fromBase64(self._settings.window_state.encode("ascii")))
            except (ValueError, UnicodeError):
                pass

    def _save_state(self) -> None:
        self._settings.window_geometry = bytes(self.saveGeometry().toBase64().data()).decode("ascii")
        self._settings.window_state = bytes(self.saveState().toBase64().data()).decode("ascii")
        save_settings(self._settings)

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        if self._queue_stats.get("active"):
            answer = QMessageBox.question(
                self,
                "Trwa pobieranie",
                "Kolejka pobierania nie jest pusta. Czy na pewno zamknąć aplikację?\n\n"
                "Częściowo pobrane pliki (.part) zostaną dokończone od miejsca przerwania, "
                "gdy ponownie zlecisz ich pobranie.",
            )
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
        self._save_state()
        self._worker.abort_connecting()
        self.requestShutdown.emit()
        if not self._thread.wait(8000):
            log.warning("Wątek roboczy nie zakończył się w wyznaczonym czasie")
        event.accept()

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:  # noqa: N802
        if obj is self._view.viewport() and event.type() == QEvent.Type.Wheel:
            if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
                delta = event.angleDelta().y()
                if delta:
                    self._zoom(10 if delta > 0 else -10)
                return True
        return super().eventFilter(obj, event)

    # ================================================================== zdarzenia z wątku roboczego

    def _on_state_changed(self, state: str, message: str) -> None:
        self._state = state
        self._state_message = message
        self._status_pill.set_state(state, message)
        self._welcome.set_status(state, message)
        if state == ConnState.CONNECTED:
            self._welcome.set_error(None, None)
            if self._banner.property("kind") == "error":
                self._banner.hide()
        elif state != ConnState.CONNECTING:
            self._listing_active = False
        self._update_ui_state()

    def _on_connection_error(self, title: str, message: str) -> None:
        self._welcome.set_error(title, message)
        if self._model.rowCount() > 0:
            self._banner.show_message("error", title, message, "Diagnostyka")
        self.statusBar().showMessage(title, 8000)

    def _on_error_message(self, title: str, message: str) -> None:
        self._banner.show_message("warning", title, message, "Diagnostyka")

    def _on_device_info(self, device: DeviceInfo, serial: str) -> None:
        if self._serial and serial != self._serial:
            log.info("Podłączono inny aparat (%s) — czyszczenie listy", serial)
            self._model.clear()
        self._device = device
        self._serial = serial
        self._model.set_downloaded_map(self._db.downloaded_map(serial))
        self.setWindowTitle(f"{APP_DISPLAY_NAME} — {device.display_name}")
        self._update_ui_state()

    def _on_listing_started(self, full: bool) -> None:
        self._listing_active = True
        self._update_stack()

    def _on_objects_added(self, infos: list[ObjectInfo]) -> None:
        self._model.add_or_update(infos)
        self._schedule_counts()

    def _on_objects_removed(self, keys: list[str]) -> None:
        self._model.remove_keys(keys)
        self._schedule_counts()

    def _on_listing_finished(self, keys: list[str], full: bool) -> None:
        if full:
            self._model.retain_only(keys)
            self.statusBar().showMessage(f"Wczytano listę: {plural_files(len(keys))} w aparacie", 6000)
        self._listing_active = False
        self._update_ui_state()
        self._schedule_counts()

    def _on_downloads_queued(self, keys: list[str]) -> None:
        for key in keys:
            self._model.set_state(key, STATE_QUEUED)
        self._panel.on_queued(keys)

    def _on_downloads_removed(self, keys: list[str]) -> None:
        self._model.clear_transient_states(keys)
        self._panel.on_removed(keys)

    def _on_download_started(self, key: str, name: str) -> None:
        self._model.set_progress(key, 0.0)
        self._panel.on_started(key)

    def _on_download_progress(self, key: str, done, total) -> None:
        total = int(total)
        self._model.set_progress(key, (int(done) / total) if total else 1.0)

    def _on_download_finished(self, key: str, path: str) -> None:
        self._model.mark_downloaded(key, path)
        self._panel.on_removed([key])

    def _on_download_failed(self, key: str, message: str) -> None:
        self._model.set_state(key, STATE_FAILED, message)
        self._panel.on_removed([key])
        info = self._model.info_for_key(key)
        name = info.filename if info else key.split("|", 1)[0]
        self._failed_messages.append(f"{name}: {message}")

    def _on_queue_changed(self, stats: dict) -> None:
        self._queue_stats = stats
        self._panel.update_stats(stats)
        self._update_ui_state()

    def _on_queue_finished(self, done: int, failed: int) -> None:
        if failed:
            details = "\n".join(self._failed_messages[:6])
            if len(self._failed_messages) > 6:
                details += f"\n… oraz {len(self._failed_messages) - 6} innych (szczegóły w logu)"
            self._banner.show_message(
                "warning",
                f"Pobrano {plural_files(done)}, nie udało się pobrać: {failed}",
                details,
                "Diagnostyka",
            )
        else:
            self.statusBar().showMessage(f"Pobieranie zakończone: {plural_files(done)}", 10000)
        self._failed_messages.clear()
        QApplication.alert(self, 0)

    def _on_new_objects(self, count: int, auto: bool) -> None:
        text = f"Wykryto nowe pliki: {count}"
        if auto:
            text += " — dodano do kolejki pobierania"
        self.statusBar().showMessage(text, 8000)

    def _on_downloaded_changed(self) -> None:
        if self._filter_bar.values()["only_new"]:
            self._refilter_timer.start()
        self._schedule_counts()

    # ================================================================== akcje użytkownika

    def _toggle_connection(self) -> None:
        if self._state in (ConnState.CONNECTED, ConnState.CONNECTING, ConnState.WAITING):
            self.requestDisconnect.emit()
        else:
            self.requestConnect.emit()

    def _refresh(self) -> None:
        if self._state == ConnState.CONNECTED:
            self.requestRefresh.emit()
            self.statusBar().showMessage("Odświeżanie listy plików…", 3000)

    def _on_live_toggled(self, enabled: bool) -> None:
        self._settings.live_mode = enabled
        save_settings(self._settings)
        self.requestApplySettings.emit(self._settings.worker_config())
        if enabled:
            suffix = " i pobierane automatycznie" if self._settings.live_auto_download else ""
            self.statusBar().showMessage(
                f"Tryb na żywo włączony — nowe pliki będą wykrywane co {self._settings.live_interval} s{suffix}", 8000
            )
        else:
            self.statusBar().showMessage("Tryb na żywo wyłączony", 4000)

    def _selected_keys(self) -> list[str]:
        indexes = sorted(self._view.selectionModel().selectedIndexes(), key=lambda i: i.row())
        return [idx.data(KEY_ROLE) for idx in indexes if idx.data(KEY_ROLE)]

    def _download_selected(self) -> None:
        if self._state != ConnState.CONNECTED:
            self.statusBar().showMessage("Najpierw połącz się z aparatem", 5000)
            return
        keys = self._selected_keys()
        if not keys:
            self.statusBar().showMessage("Nie zaznaczono żadnych plików", 4000)
            return
        already = {k for k in keys if self._model.is_downloaded(k)}
        if already:
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Icon.Question)
            box.setWindowTitle("Pliki już pobrane")
            box.setText(f"Wśród zaznaczonych jest {plural_files(len(already))} już pobranych.")
            box.setInformativeText(
                "Ponownie pobrane pliki otrzymają nową nazwę — istniejące pliki nigdy nie są nadpisywane."
            )
            skip_button = box.addButton("Pomiń pobrane", QMessageBox.ButtonRole.AcceptRole)
            box.addButton("Pobierz ponownie", QMessageBox.ButtonRole.ActionRole)
            cancel_button = box.addButton("Anuluj", QMessageBox.ButtonRole.RejectRole)
            box.setDefaultButton(skip_button)
            box.exec()
            clicked = box.clickedButton()
            if clicked is cancel_button or clicked is None:
                return
            if clicked is skip_button:
                keys = [k for k in keys if k not in already]
        if not keys:
            self.statusBar().showMessage("Wszystkie zaznaczone pliki zostały już pobrane", 5000)
            return
        self.requestEnqueue.emit(keys)
        self.statusBar().showMessage(f"Dodano do kolejki: {plural_files(len(keys))}", 5000)

    def _download_all_new(self) -> None:
        if self._state != ConnState.CONNECTED:
            self.statusBar().showMessage("Najpierw połącz się z aparatem", 5000)
            return
        busy_states = (STATE_QUEUED, STATE_DOWNLOADING)
        candidates = [
            info
            for info in self._model.items()
            if not self._model.is_downloaded(info.key)
            and self._model.state_of(info.key) not in busy_states
            and self._proxy.matches(info, ignore_only_new=True)
        ]
        if not candidates:
            self.statusBar().showMessage("Brak nowych plików do pobrania", 5000)
            return
        newest_first = self._filter_bar.values()["newest_first"]
        candidates.sort(key=lambda i: (i.capture_dt or datetime.min, i.filename), reverse=newest_first)
        self.requestEnqueue.emit([info.key for info in candidates])
        self.statusBar().showMessage(f"Dodano do kolejki: {plural_files(len(candidates))}", 5000)

    def _toggle_pause(self) -> None:
        if self._queue_stats.get("active"):
            self._panel.toggle_pause()

    def _cancel_all(self) -> None:
        if not self._queue_stats.get("active"):
            return
        answer = QMessageBox.question(
            self,
            "Anuluj pobieranie",
            "Anulować wszystkie pobierania w kolejce?\n\nCzęściowo pobrany plik zostanie zachowany jako .part "
            "i przy kolejnym pobraniu zostanie dokończony.",
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.requestCancelAll.emit()

    def _on_activated(self, index: QModelIndex) -> None:
        key = index.data(KEY_ROLE)
        if not key:
            return
        path = self._model.downloaded_path(key)
        if path and Path(path).exists():
            if not startfile_safe(path):
                self.statusBar().showMessage(f"Nie można otworzyć pliku {path}", 5000)
            return
        if self._state == ConnState.CONNECTED and self._model.state_of(key) not in (STATE_QUEUED, STATE_DOWNLOADING):
            self.requestEnqueue.emit([key])
            info = self._model.info_for_key(key)
            self.statusBar().showMessage(f"Dodano do kolejki: {info.filename if info else key}", 4000)

    def _show_context_menu(self, pos) -> None:
        index = self._view.indexAt(pos)
        if index.isValid() and not self._view.selectionModel().isSelected(index):
            self._view.selectionModel().select(index, QItemSelectionModel.SelectionFlag.ClearAndSelect)
        keys = self._selected_keys()
        key = index.data(KEY_ROLE) if index.isValid() else None
        path = self._model.downloaded_path(key) if key else None
        path_exists = bool(path and Path(path).exists())
        connected = self._state == ConnState.CONNECTED
        queued_keys = [k for k in keys if self._model.state_of(k) in (STATE_QUEUED, STATE_DOWNLOADING)]

        menu = QMenu(self)
        act_download = menu.addAction(f"Pobierz zaznaczone ({len(keys)})")
        act_download.setEnabled(connected and bool(keys))
        act_open = menu.addAction("Otwórz plik")
        act_open.setEnabled(path_exists)
        act_reveal = menu.addAction("Pokaż w folderze")
        act_reveal.setEnabled(path_exists)
        menu.addSeparator()
        act_dequeue = menu.addAction("Usuń z kolejki")
        act_dequeue.setEnabled(bool(queued_keys))
        act_copy = menu.addAction("Kopiuj nazwy plików")
        act_copy.setEnabled(bool(keys))
        menu.addSeparator()
        act_all = menu.addAction("Zaznacz wszystko")
        act_none = menu.addAction("Odznacz")

        chosen = menu.exec(self._view.viewport().mapToGlobal(pos))
        if chosen is None:
            return
        if chosen is act_download:
            self._download_selected()
        elif chosen is act_open and path:
            startfile_safe(path)
        elif chosen is act_reveal and path:
            reveal_in_explorer(path)
        elif chosen is act_dequeue:
            self.requestCancel.emit(queued_keys)
        elif chosen is act_copy:
            names = []
            for k in keys:
                info = self._model.info_for_key(k)
                if info:
                    names.append(info.filename)
            QApplication.clipboard().setText("\n".join(names))
        elif chosen is act_all:
            self._select_all()
        elif chosen is act_none:
            self._deselect()

    def _select_all(self) -> None:
        focus = QApplication.focusWidget()
        if focus is not None and focus is not self._view and focus.inherits("QLineEdit"):
            return
        self._view.selectAll()

    def _deselect(self) -> None:
        self._view.clearSelection()

    def _on_selection_changed(self, selected: QItemSelection, deselected: QItemSelection) -> None:
        self._schedule_counts()
        self._update_ui_state()

    def _zoom(self, delta: int) -> None:
        self._set_thumb_size(self._settings.thumb_size + delta)

    def _set_thumb_size(self, size: int) -> None:
        size = max(110, min(320, int(size)))
        self._settings.thumb_size = size
        slider = self._filter_bar.size_slider
        if slider.value() != size:
            slider.blockSignals(True)
            slider.setValue(size)
            slider.blockSignals(False)
        self._delegate.set_thumb_width(size)
        self._view.setGridSize(self._delegate.cell_size())
        self._view.doItemsLayout()
        self._view.viewport().update()

    def _apply_filters(self) -> None:
        values = self._filter_bar.values()
        date_from = values["date_from"] if values["date_enabled"] else None
        date_to = values["date_to"] if values["date_enabled"] else None
        self._proxy.set_filters(values["kinds"], date_from, date_to, values["only_new"])
        order = Qt.SortOrder.DescendingOrder if values["newest_first"] else Qt.SortOrder.AscendingOrder
        self._proxy.sort(0, order)

        s = self._settings
        s.filter_jpg = "JPG" in values["kinds"]
        s.filter_nef = "NEF" in values["kinds"]
        s.filter_mov = "MOV" in values["kinds"]
        s.filter_only_new = values["only_new"]
        s.filter_date_enabled = values["date_enabled"]
        s.filter_date_from, s.filter_date_to = self._filter_bar.date_strings()
        s.sort_newest_first = values["newest_first"]
        self._schedule_counts()

    def _open_download_folder(self) -> None:
        path = Path(self._settings.download_dir)
        try:
            path.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            QMessageBox.warning(self, "Folder docelowy", f"Nie można utworzyć folderu:\n{path}\n\n{exc}")
            return
        open_path(path)

    def _open_settings(self) -> None:
        dialog = SettingsDialog(self._settings, self)
        if dialog.exec() != SettingsDialog.DialogCode.Accepted:
            return
        old = self._settings
        new = dialog.result_settings()
        self._settings = new
        save_settings(new)
        if new.debug_mode != old.debug_mode:
            set_debug(new.debug_mode)
        if new.theme != old.theme:
            self._apply_theme(new.theme)
        self.requestApplySettings.emit(new.worker_config())
        self._update_dest_label()
        self.statusBar().showMessage("Zapisano ustawienia", 4000)

    def _open_diagnostics(self) -> None:
        dialog = DiagnosticsDialog(self._settings, self._device, self._state_message, self._set_debug, self)
        dialog.exec()

    def _set_debug(self, enabled: bool) -> None:
        self._settings.debug_mode = enabled
        set_debug(enabled)
        save_settings(self._settings)

    def _open_history(self) -> None:
        dialog = HistoryDialog(self._db, self)
        dialog.exec()
        if dialog.cleared and self._serial:
            self._model.set_downloaded_map(self._db.downloaded_map(self._serial))

    def _open_shortcuts(self) -> None:
        ShortcutsDialog(self).exec()

    def _toggle_theme(self) -> None:
        new_theme = "light" if theme.current_theme_name() == "dark" else "dark"
        self._settings.theme = new_theme
        save_settings(self._settings)
        self._apply_theme(new_theme)

    def _apply_theme(self, name: str) -> None:
        app = QApplication.instance()
        if app is not None:
            theme.apply_theme(app, name)
        self._status_pill.refresh()
        self._welcome.refresh()
        self._view.viewport().update()

    # ================================================================== odświeżanie widoku

    def _schedule_counts(self, *args) -> None:
        if not self._counts_timer.isActive():
            self._counts_timer.start()

    def _update_counts(self) -> None:
        total = self._model.rowCount()
        visible = self._proxy.rowCount()
        downloaded = self._model.downloaded_count()
        selected = len(self._view.selectionModel().selectedIndexes())
        self._count_label.setText(
            f"W aparacie: {total}  ·  widoczne: {visible}  ·  pobrane: {downloaded}  ·  zaznaczone: {selected}"
        )
        self._panel.set_selection_count(selected)
        self._update_stack()

    def _update_dest_label(self) -> None:
        suffix = "\\RRRR-MM-DD" if self._settings.date_subfolders else ""
        self._dest_label.setText(f"Folder docelowy: {self._settings.download_dir}{suffix}")

    def _update_stack(self) -> None:
        has_items = self._model.rowCount() > 0
        if not has_items and self._state != ConnState.CONNECTED:
            self._stack.setCurrentIndex(PAGE_WELCOME)
            return
        self._stack.setCurrentIndex(PAGE_GRID)
        if self._proxy.rowCount() > 0:
            self._grid_stack.setCurrentIndex(GRID_VIEW)
            return
        if not has_items and self._listing_active:
            text = "Wczytywanie listy plików z aparatu…"
        elif not has_items:
            text = "Na karcie pamięci aparatu nie ma zdjęć ani filmów."
        else:
            text = "Żaden plik nie spełnia wybranych filtrów.\nZmień filtry typu, zakres dat lub wyłącz „Tylko niepobrane”."
        self._empty_label.setText(text)
        self._grid_stack.setCurrentIndex(GRID_EMPTY)

    def _update_ui_state(self) -> None:
        connected = self._state == ConnState.CONNECTED
        engaged = self._state in (ConnState.CONNECTED, ConnState.CONNECTING, ConnState.WAITING)
        self._act_connect.setText("Rozłącz" if engaged else "Połącz")
        self._act_refresh.setEnabled(connected)
        has_selection = self._view.selectionModel().hasSelection()
        can_selected = connected and has_selection
        can_all = connected and self._model.rowCount() > 0
        self._act_download_selected.setEnabled(can_selected)
        self._act_download_new.setEnabled(can_all)
        self._panel.set_download_buttons_enabled(can_selected, can_all)
        queue_active = bool(self._queue_stats.get("active"))
        self._act_pause.setEnabled(queue_active)
        self._act_cancel.setEnabled(queue_active)
        self._update_stack()
