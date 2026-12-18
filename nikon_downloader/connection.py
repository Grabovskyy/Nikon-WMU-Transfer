"""Menedżer połączenia — wątek roboczy, który jest jedynym właścicielem gniazd.

Wątek ma własną pętlę zdarzeń Qt. Praca jest dzielona na krótkie kroki
(jedna transakcja PTP na krok), więc między krokami obsługiwane są sygnały
z GUI (pauza, anulowanie, nowe zlecenia). Kolejność priorytetów:

1. pobieranie plików (porcje po 1 MB przez GetPartialObject),
2. miniatury widoczne na ekranie,
3. wczytywanie listy obiektów,
4. pozostałe miniatury,
5. keepalive (GetStorageIDs po 10 s bezczynności).
"""

from __future__ import annotations

import logging
import os
import threading
import time
import uuid
from collections import OrderedDict, deque
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QObject, QThread, QTimer, Signal, Slot

from . import downloader
from .database import HistoryDB
from .netdiag import describe_connection_error
from .paths import thumb_cache_path
from .ptp_data import DeviceInfo, ObjectInfo, PtpEvent, PtpParseError
from .ptpip import (
    EventCode,
    PtpIpCamera,
    PtpIpConnectionError,
    PtpIpError,
    PtpResponseError,
    event_name,
)

log = logging.getLogger("nikon.connection")

KEEPALIVE_INTERVAL = 10.0
EVENT_POLL_MS = 250
KEEPALIVE_CHECK_MS = 1000
RECONNECT_BASE = 2.0
RECONNECT_MAX = 15.0
MAX_FILE_ERRORS = 3
LISTING_FLUSH_COUNT = 16
LISTING_FLUSH_SECONDS = 0.35


class ConnState:
    DISCONNECTED = "disconnected"
    CONNECTING = "connecting"
    CONNECTED = "connected"
    WAITING = "waiting"


@dataclass
class _Download:
    key: str
    info: ObjectInfo
    directory: Path
    part_path: Path
    offset: int
    total: int
    errors: int = 0


@dataclass
class _ListingJob:
    full: bool
    auto_download: bool
    handles: list[int] | None = None
    detect_removed: bool = True
    pending: deque = field(default_factory=deque)
    auto_handles: set = field(default_factory=set)
    keys: list = field(default_factory=list)
    batch: list = field(default_factory=list)
    new_items: list = field(default_factory=list)
    last_flush: float = field(default_factory=time.monotonic)
    failed: int = 0


class CameraWorker(QObject):
    stateChanged = Signal(str, str)
    connectionError = Signal(str, str)
    errorMessage = Signal(str, str)
    deviceInfoReady = Signal(object, str)
    listingStarted = Signal(bool)
    objectsAdded = Signal(object)
    objectsRemoved = Signal(object)
    listingFinished = Signal(object, bool)
    thumbnailReady = Signal(str, object)
    thumbnailFailed = Signal(str)
    downloadsQueued = Signal(object)
    downloadsRemoved = Signal(object)
    downloadStarted = Signal(str, str)
    downloadProgress = Signal(str, object, object)
    downloadFinished = Signal(str, str)
    downloadFailed = Signal(str, str)
    queueChanged = Signal(object)
    queueFinished = Signal(int, int)
    newObjectsDetected = Signal(int, bool)

    def __init__(self, config: dict, db: HistoryDB) -> None:
        super().__init__()
        self._cfg = dict(config)
        self._db = db
        self._camera: PtpIpCamera | None = None
        self._connecting: PtpIpCamera | None = None
        self._device: DeviceInfo | None = None
        self._serial = ""
        self._state = ConnState.DISCONNECTED
        self._want_connected = False
        self._attempts = 0
        self._shutting_down = False

        self._objects: dict[int, ObjectInfo] = {}
        self._by_key: dict[str, ObjectInfo] = {}
        self._skipped_handles: set[int] = set()
        self._listing: _ListingJob | None = None
        self._listing_rerun_full = False
        self._listing_done_once = False

        self._thumb_visible: OrderedDict[str, None] = OrderedDict()
        self._thumb_background: OrderedDict[str, None] = OrderedDict()
        self._thumb_failed: set[str] = set()

        self._dl_queue: deque[str] = deque()
        self._dl_current: _Download | None = None
        self._dl_sizes: dict[str, int] = {}
        self._paused = False
        self._stats = self._empty_stats()

        self._pump_timer = QTimer(self)
        self._pump_timer.setSingleShot(True)
        self._pump_timer.setInterval(0)
        self._pump_timer.timeout.connect(self._pump)

        self._event_timer = QTimer(self)
        self._event_timer.setInterval(EVENT_POLL_MS)
        self._event_timer.timeout.connect(self._poll_events)

        self._keepalive_timer = QTimer(self)
        self._keepalive_timer.setInterval(KEEPALIVE_CHECK_MS)
        self._keepalive_timer.timeout.connect(self._keepalive_check)

        self._reconnect_timer = QTimer(self)
        self._reconnect_timer.setSingleShot(True)
        self._reconnect_timer.timeout.connect(self._try_connect)

        self._live_timer = QTimer(self)
        self._live_timer.timeout.connect(self._live_tick)

    # ================================================================== sloty (z GUI)

    @Slot()
    def start(self) -> None:
        threading.current_thread().name = "CameraWorker"
        log.info("Wątek roboczy aparatu uruchomiony")
        self._event_timer.start()
        self._keepalive_timer.start()
        self._set_state(ConnState.DISCONNECTED, "Brak połączenia")
        self._emit_queue()
        if self._cfg.get("auto_connect", True):
            self._want_connected = True
            self._reconnect_timer.start(300)

    @Slot()
    def connect_camera(self) -> None:
        self._want_connected = True
        self._attempts = 0
        if self._camera is None:
            self._reconnect_timer.stop()
            self._try_connect()

    @Slot()
    def disconnect_camera(self) -> None:
        self._want_connected = False
        self._reconnect_timer.stop()
        if self._camera is not None:
            log.info("Rozłączanie na żądanie użytkownika")
            self._close(graceful=True)
        self._set_state(ConnState.DISCONNECTED, "Rozłączono")

    @Slot()
    def refresh_listing(self) -> None:
        if self._camera is None:
            return
        self._start_listing(full=True, auto_download=False)

    @Slot(object)
    def apply_settings(self, config: dict) -> None:
        old = self._cfg
        self._cfg = dict(config)
        connection_changed = any(old.get(k) != self._cfg.get(k) for k in ("host", "port", "client_name", "guid"))
        self._update_live_timer()
        if connection_changed and self._camera is not None:
            log.info("Zmieniono parametry połączenia — ponowne łączenie")
            self._close(graceful=True)
            self._attempts = 0
            if self._want_connected:
                self._set_state(ConnState.CONNECTING, "Ponowne łączenie z nowymi ustawieniami…")
                self._reconnect_timer.start(200)

    @Slot(object)
    def set_visible_thumbs(self, keys: list[str]) -> None:
        for key in reversed(list(self._thumb_visible.keys())):
            self._thumb_background[key] = None
            self._thumb_background.move_to_end(key, last=False)
        self._thumb_visible = OrderedDict()
        for key in keys:
            if key in self._thumb_failed:
                continue
            self._thumb_background.pop(key, None)
            self._thumb_visible[key] = None
        self._schedule()

    @Slot(object)
    def enqueue_downloads(self, keys: list[str]) -> None:
        added: list[str] = []
        for key in keys:
            if key in self._dl_sizes:
                continue
            info = self._by_key.get(key)
            if info is None:
                continue
            self._dl_queue.append(key)
            self._dl_sizes[key] = info.compressed_size
            self._stats["files_total"] += 1
            self._stats["bytes_total"] += info.compressed_size
            added.append(key)
        if added:
            log.info("Dodano do kolejki pobierania: %d plików", len(added))
            self.downloadsQueued.emit(added)
            self._emit_queue()
            self._schedule()

    @Slot(object)
    def cancel_downloads(self, keys: list[str]) -> None:
        wanted = set(keys)
        removed: list[str] = []
        if self._dl_current is not None and self._dl_current.key in wanted:
            removed.append(self._dl_current.key)
            log.info("Anulowano bieżące pobieranie %s (plik .part zostaje do wznowienia)", self._dl_current.info.filename)
            self._dl_current = None
        remaining = deque()
        for key in self._dl_queue:
            if key in wanted:
                removed.append(key)
            else:
                remaining.append(key)
        self._dl_queue = remaining
        for key in removed:
            size = self._dl_sizes.pop(key, 0)
            self._stats["files_total"] = max(0, self._stats["files_total"] - 1)
            self._stats["bytes_total"] = max(0, self._stats["bytes_total"] - size)
        if removed:
            self.downloadsRemoved.emit(removed)
        self._finish_queue_if_idle()
        self._emit_queue()

    @Slot()
    def cancel_all_downloads(self) -> None:
        keys = list(self._dl_sizes.keys())
        if keys:
            self.cancel_downloads(keys)

    @Slot(bool)
    def set_paused(self, paused: bool) -> None:
        self._paused = bool(paused)
        log.info("Pobieranie %s", "wstrzymane" if self._paused else "wznowione")
        self._emit_queue()
        if not self._paused:
            self._schedule()

    def abort_connecting(self) -> None:
        """Wywoływane bezpośrednio z wątku GUI: przerywa trwającą próbę połączenia."""
        self._shutting_down = True
        camera = self._connecting
        if camera is not None:
            camera.abort()

    @Slot()
    def shutdown(self) -> None:
        log.info("Zamykanie wątku roboczego")
        self._shutting_down = True
        self._want_connected = False
        for timer in (self._pump_timer, self._event_timer, self._keepalive_timer, self._reconnect_timer, self._live_timer):
            timer.stop()
        if self._camera is not None:
            self._close(graceful=True)
        thread = QThread.currentThread()
        if thread is not None:
            thread.quit()

    # ================================================================== połączenie

    def _set_state(self, state: str, message: str) -> None:
        self._state = state
        self.stateChanged.emit(state, message)

    @Slot()
    def _try_connect(self) -> None:
        if self._shutting_down or not self._want_connected or self._camera is not None:
            return
        host = str(self._cfg.get("host", "192.168.1.1"))
        port = int(self._cfg.get("port", 15740))
        self._set_state(ConnState.CONNECTING, f"Łączenie z {host}…")
        try:
            guid = bytes.fromhex(str(self._cfg.get("guid", "")))
            if len(guid) != 16:
                raise ValueError
        except ValueError:
            guid = uuid.uuid4().bytes
        camera = PtpIpCamera(host, port, guid=guid, client_name=str(self._cfg.get("client_name", "")))
        self._connecting = camera
        try:
            camera.connect()
            try:
                device = camera.get_device_info()
            except PtpParseError as exc:
                log.warning("Nie można odczytać DeviceInfo: %s", exc)
                device = DeviceInfo(model=camera.camera_name)
        except PtpIpError as exc:
            self._connecting = None
            camera.close(close_session=False)
            if self._shutting_down:
                return
            self._attempts += 1
            title, message = describe_connection_error(exc, host, port)
            log.warning("Próba połączenia nr %d nieudana: %s", self._attempts, exc)
            self.connectionError.emit(title, message)
            self._schedule_reconnect()
            return
        self._connecting = None
        if self._shutting_down:
            camera.close(close_session=True)
            return

        self._camera = camera
        self._device = device
        self._attempts = 0
        self._serial = (device.serial_number or "").strip() or (device.model or camera.camera_name or "nieznany").strip()
        self._reset_session_state()
        self._set_state(ConnState.CONNECTED, f"Połączono: {device.display_name}")
        self.deviceInfoReady.emit(device, self._serial)
        self._start_listing(full=True, auto_download=False)
        self._update_live_timer()
        self._emit_queue()

    def _schedule_reconnect(self) -> None:
        if self._shutting_down or not self._want_connected:
            self._set_state(ConnState.DISCONNECTED, "Brak połączenia")
            return
        delay = min(RECONNECT_BASE * (1.5 ** max(0, self._attempts - 1)), RECONNECT_MAX)
        self._set_state(ConnState.WAITING, f"Oczekiwanie na aparat — ponowna próba za {round(delay)} s")
        self._reconnect_timer.start(int(delay * 1000))

    def _connection_lost(self, exc: BaseException) -> None:
        if self._camera is None:
            return
        log.warning("Utracono połączenie z aparatem: %s", exc)
        self._close(graceful=False)
        host = str(self._cfg.get("host"))
        port = int(self._cfg.get("port", 15740))
        _title, message = describe_connection_error(exc, host, port)
        self.connectionError.emit("Utracono połączenie z aparatem", message)
        self._attempts = 1
        self._schedule_reconnect()

    def _close(self, graceful: bool) -> None:
        camera = self._camera
        self._camera = None
        self._live_timer.stop()
        self._pump_timer.stop()
        if camera is not None:
            camera.close(close_session=graceful)
        self._reset_session_state()
        self._emit_queue()

    def _reset_session_state(self) -> None:
        if self._dl_current is not None:
            self._dl_queue.appendleft(self._dl_current.key)
            self._dl_current = None
        self._listing = None
        self._listing_rerun_full = False
        self._listing_done_once = False
        self._objects.clear()
        self._by_key.clear()
        self._skipped_handles.clear()
        self._thumb_background.clear()

    def _update_live_timer(self) -> None:
        interval = max(2, int(self._cfg.get("live_interval", 5)))
        self._live_timer.setInterval(interval * 1000)
        if self._camera is not None and self._cfg.get("live_mode"):
            if not self._live_timer.isActive():
                log.info("Tryb na żywo włączony (co %d s)", interval)
                self._live_timer.start()
        elif self._live_timer.isActive():
            log.info("Tryb na żywo wyłączony")
            self._live_timer.stop()

    # ================================================================== pętla pracy

    def _schedule(self) -> None:
        if self._camera is not None and not self._pump_timer.isActive():
            self._pump_timer.start()

    @Slot()
    def _pump(self) -> None:
        if self._camera is None:
            return
        try:
            did_work = self._step()
        except PtpIpConnectionError as exc:
            self._connection_lost(exc)
            return
        except Exception:
            log.exception("Nieoczekiwany błąd w wątku roboczym")
            did_work = False
        if did_work:
            self._schedule()

    def _step(self) -> bool:
        if not self._paused and self._download_step():
            return True
        if self._thumb_step(self._thumb_visible):
            return True
        if self._listing_step():
            return True
        if self._thumb_step(self._thumb_background):
            return True
        return False

    # ------------------------------------------------------------------ lista obiektów

    def _start_listing(self, full: bool, auto_download: bool, handles: list[int] | None = None) -> None:
        if self._camera is None:
            return
        job = self._listing
        if job is not None:
            if handles is not None:
                for handle in handles:
                    if handle not in self._objects and handle not in job.pending:
                        job.pending.append(handle)
                    if auto_download:
                        job.auto_handles.add(handle)
            elif full:
                self._listing_rerun_full = True
            return
        job = _ListingJob(full=full, auto_download=auto_download)
        if handles is not None:
            job.handles = list(handles)
            job.detect_removed = False
            job.pending = deque(h for h in handles if h not in self._objects)
            if auto_download:
                job.auto_handles.update(handles)
        self._listing = job
        if full:
            self.listingStarted.emit(True)
        self._schedule()

    def _listing_step(self) -> bool:
        job = self._listing
        camera = self._camera
        if job is None or camera is None:
            return False

        if job.handles is None:
            try:
                handles = camera.get_object_handles()
            except PtpResponseError as exc:
                log.error("GetObjectHandles nie powiodło się: %s", exc)
                self.errorMessage.emit("Nie udało się wczytać listy plików", str(exc))
                self._listing = None
                return True
            except PtpParseError as exc:
                log.error("Nieprawidłowa lista obiektów: %s", exc)
                self.errorMessage.emit("Nie udało się wczytać listy plików", str(exc))
                self._listing = None
                return True
            job.handles = handles
            current = set(handles)
            if job.detect_removed:
                removed_keys = []
                for handle in [h for h in self._objects if h not in current]:
                    info = self._objects.pop(handle)
                    if self._by_key.get(info.key) is info:
                        del self._by_key[info.key]
                    removed_keys.append(info.key)
                self._skipped_handles &= current
                if removed_keys:
                    log.info("Usunięte z aparatu: %d obiektów", len(removed_keys))
                    self.objectsRemoved.emit(removed_keys)
            if job.full:
                job.pending = deque(h for h in handles if h not in self._skipped_handles)
            else:
                job.pending = deque(h for h in handles if h not in self._objects and h not in self._skipped_handles)
            log.info(
                "GetObjectHandles: %d obiektów, do odczytania: %d (%s)",
                len(handles),
                len(job.pending),
                "pełna lista" if job.full else "przyrostowo",
            )
            return True

        if job.pending:
            handle = job.pending.popleft()
            info = self._objects.get(handle)
            if info is None:
                if handle in self._skipped_handles:
                    return True
                try:
                    info = camera.get_object_info(handle)
                except PtpResponseError as exc:
                    job.failed += 1
                    log.warning("GetObjectInfo(0x%08X) nie powiodło się: %s", handle, exc)
                    return True
                except PtpParseError as exc:
                    job.failed += 1
                    log.warning("Nieprawidłowe ObjectInfo dla 0x%08X: %s", handle, exc)
                    return True
                if info.is_folder:
                    self._skipped_handles.add(handle)
                    return True
                self._objects[handle] = info
                self._by_key[info.key] = info
                job.new_items.append(info)
            job.keys.append(info.key)
            job.batch.append(info)
            if len(job.batch) >= LISTING_FLUSH_COUNT or time.monotonic() - job.last_flush >= LISTING_FLUSH_SECONDS:
                self._flush_listing(job)
            return True

        self._finish_listing(job)
        return True

    def _flush_listing(self, job: _ListingJob) -> None:
        if job.batch:
            self.objectsAdded.emit(list(job.batch))
            job.batch.clear()
        job.last_flush = time.monotonic()

    def _finish_listing(self, job: _ListingJob) -> None:
        self._flush_listing(job)
        self._listing = None
        self._listing_done_once = True
        self.listingFinished.emit(list(job.keys), job.full)
        log.info(
            "Lista zakończona: %d plików, nowych %d, błędów %d",
            len(job.keys),
            len(job.new_items),
            job.failed,
        )

        if not job.full and job.new_items:
            auto_items = [
                info
                for info in job.new_items
                if (job.auto_download or info.handle in job.auto_handles)
                and not self._db.is_downloaded(self._serial, info.key)
            ]
            self.newObjectsDetected.emit(len(job.new_items), bool(auto_items))
            if auto_items:
                auto_items.sort(key=lambda i: (i.capture_dt or datetime.min, i.filename))
                self.enqueue_downloads([info.key for info in auto_items])

        newest_first = sorted(
            job.new_items,
            key=lambda i: (i.capture_dt or datetime.min, i.filename),
            reverse=True,
        )
        for info in newest_first:
            key = info.key
            if key in self._thumb_failed or key in self._thumb_visible:
                continue
            if thumb_cache_path(key).exists():
                continue
            self._thumb_background[key] = None

        if self._listing_rerun_full:
            self._listing_rerun_full = False
            self._start_listing(full=True, auto_download=False)

    @Slot()
    def _live_tick(self) -> None:
        if self._camera is None or self._listing is not None or not self._listing_done_once:
            return
        self._start_listing(full=False, auto_download=bool(self._cfg.get("live_auto_download", True)))

    # ------------------------------------------------------------------ miniatury

    def _thumb_step(self, queue: OrderedDict) -> bool:
        camera = self._camera
        if camera is None or not queue:
            return False
        found = None
        for key in queue:
            if key in self._by_key:
                found = key
                break
        if found is None:
            if self._listing is None and self._listing_done_once and queue is self._thumb_background:
                queue.clear()
            return False
        del queue[found]
        info = self._by_key[found]
        path = thumb_cache_path(found)
        if path.exists():
            try:
                self.thumbnailReady.emit(found, path.read_bytes())
                return True
            except OSError:
                pass
        try:
            data = camera.get_thumb(info.handle)
        except PtpResponseError as exc:
            log.info("Brak miniatury dla %s: %s", info.filename, exc)
            self._thumb_failed.add(found)
            self.thumbnailFailed.emit(found)
            return True
        if not data:
            self._thumb_failed.add(found)
            self.thumbnailFailed.emit(found)
            return True
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_bytes(data)
            os.replace(tmp, path)
        except OSError as exc:
            log.warning("Nie można zapisać miniatury w cache: %s", exc)
        self.thumbnailReady.emit(found, data)
        return True

    # ------------------------------------------------------------------ pobieranie

    def _empty_stats(self) -> dict:
        return {
            "files_total": 0,
            "files_done": 0,
            "files_failed": 0,
            "bytes_total": 0,
            "bytes_finished": 0,
            "transferred": 0,
        }

    def _emit_queue(self) -> None:
        current = self._dl_current
        stats = dict(self._stats)
        stats["bytes_done"] = stats["bytes_finished"] + (current.offset if current else 0)
        stats.update(
            paused=self._paused,
            connected=self._camera is not None,
            pending=len(self._dl_queue),
            active=bool(current is not None or self._dl_queue),
            current_key=current.key if current else "",
            current_name=current.info.filename if current else "",
            current_done=current.offset if current else 0,
            current_total=current.total if current else 0,
        )
        self.queueChanged.emit(stats)

    def _finish_queue_if_idle(self) -> None:
        if self._dl_current is not None or self._dl_queue:
            return
        if self._stats["files_total"] == 0 and self._stats["files_failed"] == 0:
            self._stats = self._empty_stats()
            return
        done = self._stats["files_done"]
        failed = self._stats["files_failed"]
        log.info("Kolejka zakończona: pobrano %d, błędów %d", done, failed)
        self._stats = self._empty_stats()
        self.queueFinished.emit(done, failed)

    def _fail_download(self, key: str, message: str) -> None:
        try:
            self._dl_queue.remove(key)
        except ValueError:
            pass
        if self._dl_current is not None and self._dl_current.key == key:
            self._dl_current = None
        size = self._dl_sizes.pop(key, 0)
        self._stats["files_failed"] += 1
        self._stats["bytes_total"] = max(0, self._stats["bytes_total"] - size)
        log.error("Pobieranie %s nie powiodło się: %s", key.split("|", 1)[0], message)
        self.downloadFailed.emit(key, message)
        self._finish_queue_if_idle()

    def _begin_download(self, info: ObjectInfo) -> _Download:
        base = Path(str(self._cfg.get("download_dir", ""))).expanduser()
        directory = downloader.target_directory(base, info, bool(self._cfg.get("date_subfolders", True)))
        directory.mkdir(parents=True, exist_ok=True)
        part = downloader.part_path(directory, info)
        offset = downloader.resume_offset(part, info.compressed_size)
        remaining = info.compressed_size - offset
        if not downloader.has_free_space(directory, remaining):
            raise downloader.DownloadError(f"Za mało miejsca na dysku w {directory}")
        if offset:
            log.info("Wznawianie %s od bajtu %d z %d", info.filename, offset, info.compressed_size)
        else:
            log.info("Pobieranie %s (%d B) do %s", info.filename, info.compressed_size, directory)
        return _Download(
            key=info.key,
            info=info,
            directory=directory,
            part_path=part,
            offset=offset,
            total=info.compressed_size,
        )

    def _download_step(self) -> bool:
        camera = self._camera
        if camera is None:
            return False

        if self._dl_current is None:
            if not self._dl_queue:
                return False
            key = next((k for k in self._dl_queue if k in self._by_key), None)
            if key is None:
                if self._listing is None and self._listing_done_once:
                    for missing in list(self._dl_queue):
                        self._fail_download(missing, "Plik nie jest już dostępny w aparacie.")
                    self._emit_queue()
                    return True
                return False
            self._dl_queue.remove(key)
            info = self._by_key[key]
            try:
                self._dl_current = self._begin_download(info)
            except (OSError, downloader.DownloadError) as exc:
                self._fail_download(key, f"Nie można przygotować pliku docelowego: {exc}")
                if isinstance(exc, downloader.DownloadError) and "miejsca" in str(exc):
                    self._paused = True
                    self.errorMessage.emit("Za mało miejsca na dysku", f"{exc}. Pobieranie zostało wstrzymane.")
                self._emit_queue()
                return True
            self.downloadStarted.emit(key, info.filename)
            self.downloadProgress.emit(key, self._dl_current.offset, self._dl_current.total)
            self._emit_queue()
            return True

        state = self._dl_current
        if state.offset < state.total:
            want = min(downloader.CHUNK_SIZE, state.total - state.offset)
            try:
                chunk = camera.get_partial_object(state.info.handle, state.offset, want)
            except PtpResponseError as exc:
                state.errors += 1
                log.warning("GetPartialObject %s @%d: %s (próba %d)", state.info.filename, state.offset, exc, state.errors)
                if state.errors >= MAX_FILE_ERRORS:
                    self._fail_download(state.key, f"Aparat zwrócił błąd: {exc}")
                    self._emit_queue()
                return True
            if not chunk:
                state.errors += 1
                if state.errors >= MAX_FILE_ERRORS:
                    self._fail_download(state.key, "Aparat nie zwrócił danych pliku.")
                    self._emit_queue()
                return True
            if len(chunk) > state.total - state.offset:
                chunk = chunk[: state.total - state.offset]
            try:
                downloader.write_chunk(state.part_path, state.offset, chunk)
            except OSError as exc:
                self._fail_download(state.key, f"Błąd zapisu na dysk: {exc}")
                self._emit_queue()
                return True
            state.offset += len(chunk)
            state.errors = 0
            self._stats["transferred"] += len(chunk)
            self.downloadProgress.emit(state.key, state.offset, state.total)

        if state.offset >= state.total:
            try:
                final_path = downloader.finalize(state.part_path, state.directory, state.info)
            except (OSError, downloader.DownloadError) as exc:
                self._fail_download(state.key, f"Nie można zakończyć zapisu pliku: {exc}")
                self._emit_queue()
                return True
            self._dl_current = None
            self._dl_sizes.pop(state.key, None)
            self._stats["files_done"] += 1
            self._stats["bytes_finished"] += state.total
            try:
                self._db.add_download(self._serial, state.info, str(final_path))
            except Exception:
                log.exception("Nie można zapisać historii pobrania")
            log.info("Pobrano %s -> %s", state.info.filename, final_path)
            self.downloadFinished.emit(state.key, str(final_path))
            self._finish_queue_if_idle()

        self._emit_queue()
        return True

    # ------------------------------------------------------------------ zdarzenia i keepalive

    @Slot()
    def _poll_events(self) -> None:
        camera = self._camera
        if camera is None:
            return
        try:
            events = camera.poll_events()
        except PtpIpConnectionError as exc:
            self._connection_lost(exc)
            return
        for event in events:
            self._handle_event(event)

    def _handle_event(self, event: PtpEvent) -> None:
        log.debug("Zdarzenie %s %s", event_name(event.code), [f"0x{p:08X}" for p in event.params])
        if event.code == EventCode.OBJECT_ADDED and event.params:
            handle = event.params[0]
            if handle not in self._objects and handle not in self._skipped_handles:
                auto = (
                    bool(self._cfg.get("live_mode"))
                    and bool(self._cfg.get("live_auto_download", True))
                    and self._listing_done_once
                )
                self._start_listing(full=False, auto_download=auto, handles=[handle])
        elif event.code == EventCode.OBJECT_REMOVED and event.params:
            info = self._objects.pop(event.params[0], None)
            if info is not None:
                if self._by_key.get(info.key) is info:
                    del self._by_key[info.key]
                self.objectsRemoved.emit([info.key])
        elif event.code in (EventCode.STORE_ADDED, EventCode.STORE_REMOVED):
            log.info("Zmiana kart pamięci w aparacie — odświeżanie listy")
            self._start_listing(full=True, auto_download=False)

    @Slot()
    def _keepalive_check(self) -> None:
        camera = self._camera
        if camera is None or self._pump_timer.isActive():
            return
        if time.monotonic() - camera.last_activity < KEEPALIVE_INTERVAL:
            return
        try:
            camera.get_storage_ids()
            log.debug("Keepalive: GetStorageIDs OK")
        except PtpIpConnectionError as exc:
            self._connection_lost(exc)
        except PtpIpError as exc:
            log.warning("Keepalive: %s", exc)
            camera.last_activity = time.monotonic()
        except PtpParseError as exc:
            log.warning("Keepalive: %s", exc)
            camera.last_activity = time.monotonic()
