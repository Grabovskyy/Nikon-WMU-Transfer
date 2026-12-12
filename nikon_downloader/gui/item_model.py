"""Model listy plików z aparatu i model filtrujący/sortujący."""

from __future__ import annotations

from collections import OrderedDict
from datetime import date, datetime

from PySide6.QtCore import (
    QAbstractListModel,
    QBuffer,
    QByteArray,
    QIODevice,
    QModelIndex,
    QSortFilterProxyModel,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import QImage, QImageReader, QPixmap

from ..formatting import format_datetime, human_size
from ..paths import thumb_cache_path
from ..ptp_data import MEDIA_KINDS, ObjectInfo

INFO_ROLE = int(Qt.ItemDataRole.UserRole) + 1
KEY_ROLE = int(Qt.ItemDataRole.UserRole) + 2
STATE_ROLE = int(Qt.ItemDataRole.UserRole) + 3
PROGRESS_ROLE = int(Qt.ItemDataRole.UserRole) + 4
DOWNLOADED_ROLE = int(Qt.ItemDataRole.UserRole) + 5
THUMB_STATE_ROLE = int(Qt.ItemDataRole.UserRole) + 6

STATE_QUEUED = "queued"
STATE_DOWNLOADING = "downloading"
STATE_FAILED = "failed"

THUMB_MAX_SIDE = 360
PIXMAP_CACHE_LIMIT = 1500


def _decode_image(reader: QImageReader) -> QImage | None:
    reader.setAutoTransform(True)
    image = reader.read()
    if image.isNull():
        return None
    if max(image.width(), image.height()) > THUMB_MAX_SIDE:
        image = image.scaled(
            THUMB_MAX_SIDE,
            THUMB_MAX_SIDE,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
    return image


class CameraItemModel(QAbstractListModel):
    thumbnailsWanted = Signal(object)
    downloadedChanged = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._items: list[ObjectInfo] = []
        self._rows: dict[str, int] = {}
        self._downloaded: dict[str, str] = {}
        self._states: dict[str, str] = {}
        self._progress: dict[str, float] = {}
        self._errors: dict[str, str] = {}
        self._pixmaps: OrderedDict[str, QPixmap] = OrderedDict()
        self._no_thumb: set[str] = set()
        self._wanted: OrderedDict[str, None] = OrderedDict()
        self._want_timer = QTimer(self)
        self._want_timer.setSingleShot(True)
        self._want_timer.setInterval(150)
        self._want_timer.timeout.connect(self._flush_wanted)

    # ------------------------------------------------------------------ Qt API

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._items)

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or not 0 <= index.row() < len(self._items):
            return None
        info = self._items[index.row()]
        key = info.key
        if role == Qt.ItemDataRole.DisplayRole:
            return info.filename
        if role == Qt.ItemDataRole.DecorationRole:
            return self._thumbnail(key)
        if role == Qt.ItemDataRole.ToolTipRole:
            lines = [info.filename, format_datetime(info.capture_dt), human_size(info.compressed_size)]
            if info.image_pix_width and info.image_pix_height:
                lines.append(f"{info.image_pix_width} × {info.image_pix_height} px")
            if key in self._downloaded:
                lines.append(f"Pobrano: {self._downloaded[key]}")
            if key in self._errors:
                lines.append(f"Błąd: {self._errors[key]}")
            return "\n".join(lines)
        if role == INFO_ROLE:
            return info
        if role == KEY_ROLE:
            return key
        if role == STATE_ROLE:
            return self._states.get(key, "")
        if role == PROGRESS_ROLE:
            return self._progress.get(key, 0.0)
        if role == DOWNLOADED_ROLE:
            return key in self._downloaded
        if role == THUMB_STATE_ROLE:
            if key in self._pixmaps:
                return "ready"
            if key in self._no_thumb:
                return "none"
            return "loading"
        return None

    # ------------------------------------------------------------------ dostęp

    def info_at(self, row: int) -> ObjectInfo:
        return self._items[row]

    def info_for_key(self, key: str) -> ObjectInfo | None:
        row = self._rows.get(key)
        return self._items[row] if row is not None else None

    def items(self) -> list[ObjectInfo]:
        return list(self._items)

    def is_downloaded(self, key: str) -> bool:
        return key in self._downloaded

    def downloaded_path(self, key: str) -> str | None:
        return self._downloaded.get(key)

    def downloaded_count(self) -> int:
        return sum(1 for info in self._items if info.key in self._downloaded)

    def state_of(self, key: str) -> str:
        return self._states.get(key, "")

    # ------------------------------------------------------------------ zmiany listy

    def add_or_update(self, infos: list[ObjectInfo]) -> None:
        new_items: list[ObjectInfo] = []
        seen: set[str] = set()
        for info in infos:
            row = self._rows.get(info.key)
            if row is not None:
                self._items[row] = info
                idx = self.index(row)
                self.dataChanged.emit(idx, idx)
            elif info.key not in seen:
                seen.add(info.key)
                new_items.append(info)
        if new_items:
            first = len(self._items)
            self.beginInsertRows(QModelIndex(), first, first + len(new_items) - 1)
            for offset, info in enumerate(new_items):
                self._items.append(info)
                self._rows[info.key] = first + offset
            self.endInsertRows()

    def remove_keys(self, keys) -> None:
        rows = sorted((self._rows[k] for k in set(keys) if k in self._rows), reverse=True)
        if not rows:
            return
        for row in rows:
            self.beginRemoveRows(QModelIndex(), row, row)
            info = self._items.pop(row)
            self._states.pop(info.key, None)
            self._progress.pop(info.key, None)
            self.endRemoveRows()
        self._rows = {info.key: i for i, info in enumerate(self._items)}

    def retain_only(self, keys) -> None:
        keep = set(keys)
        self.remove_keys([info.key for info in self._items if info.key not in keep])

    def clear(self) -> None:
        self.beginResetModel()
        self._items.clear()
        self._rows.clear()
        self._states.clear()
        self._progress.clear()
        self._errors.clear()
        self._downloaded.clear()
        self._pixmaps.clear()
        self._no_thumb.clear()
        self._wanted.clear()
        self.endResetModel()
        self.downloadedChanged.emit()

    # ------------------------------------------------------------------ stan pobrań

    def _emit_row(self, key: str) -> None:
        row = self._rows.get(key)
        if row is not None:
            idx = self.index(row)
            self.dataChanged.emit(idx, idx)

    def set_downloaded_map(self, mapping: dict[str, str]) -> None:
        self._downloaded = dict(mapping)
        if self._items:
            self.dataChanged.emit(self.index(0), self.index(len(self._items) - 1))
        self.downloadedChanged.emit()

    def mark_downloaded(self, key: str, path: str) -> None:
        self._downloaded[key] = path
        self._states.pop(key, None)
        self._progress.pop(key, None)
        self._errors.pop(key, None)
        self._emit_row(key)
        self.downloadedChanged.emit()

    def set_state(self, key: str, state: str, error: str | None = None) -> None:
        if state:
            self._states[key] = state
        else:
            self._states.pop(key, None)
        if error:
            self._errors[key] = error
        elif state != STATE_FAILED:
            self._errors.pop(key, None)
        if state != STATE_DOWNLOADING:
            self._progress.pop(key, None)
        self._emit_row(key)

    def set_progress(self, key: str, fraction: float) -> None:
        self._progress[key] = max(0.0, min(1.0, fraction))
        self._states[key] = STATE_DOWNLOADING
        self._emit_row(key)

    def clear_transient_states(self, keys=None) -> None:
        targets = list(self._states.keys()) if keys is None else list(keys)
        for key in targets:
            if self._states.get(key) in (STATE_QUEUED, STATE_DOWNLOADING):
                self._states.pop(key, None)
                self._progress.pop(key, None)
                self._emit_row(key)

    # ------------------------------------------------------------------ miniatury

    def _thumbnail(self, key: str) -> QPixmap | None:
        pixmap = self._pixmaps.get(key)
        if pixmap is not None:
            self._pixmaps.move_to_end(key)
            return pixmap
        if key in self._no_thumb:
            return None
        path = thumb_cache_path(key)
        if path.exists():
            image = _decode_image(QImageReader(str(path)))
            if image is not None:
                pixmap = QPixmap.fromImage(image)
                self._store_pixmap(key, pixmap)
                return pixmap
        self._wanted[key] = None
        if not self._want_timer.isActive():
            self._want_timer.start()
        return None

    def _store_pixmap(self, key: str, pixmap: QPixmap) -> None:
        self._pixmaps[key] = pixmap
        self._pixmaps.move_to_end(key)
        while len(self._pixmaps) > PIXMAP_CACHE_LIMIT:
            self._pixmaps.popitem(last=False)

    def _flush_wanted(self) -> None:
        keys = [k for k in self._wanted if k in self._rows and k not in self._pixmaps and k not in self._no_thumb]
        self._wanted.clear()
        if keys:
            self.thumbnailsWanted.emit(keys)

    def set_thumbnail_data(self, key: str, data) -> None:
        if not data:
            self.mark_no_thumb(key)
            return
        byte_array = QByteArray(bytes(data))
        buffer = QBuffer(byte_array)
        buffer.open(QIODevice.OpenModeFlag.ReadOnly)
        image = _decode_image(QImageReader(buffer))
        buffer.close()
        if image is None:
            self.mark_no_thumb(key)
            return
        self._store_pixmap(key, QPixmap.fromImage(image))
        self._emit_row(key)

    def mark_no_thumb(self, key: str) -> None:
        self._no_thumb.add(key)
        self._emit_row(key)


class CameraFilterProxy(QSortFilterProxyModel):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._kinds: set[str] = set(MEDIA_KINDS)
        self._date_from: date | None = None
        self._date_to: date | None = None
        self._only_new = False
        self.setDynamicSortFilter(True)

    def source(self) -> CameraItemModel:
        return self.sourceModel()

    def set_filters(self, kinds: set[str], date_from: date | None, date_to: date | None, only_new: bool) -> None:
        self._kinds = set(kinds)
        self._date_from = date_from
        self._date_to = date_to
        self._only_new = only_new
        self.invalidateFilter()

    def refilter(self) -> None:
        self.invalidateFilter()

    def matches(self, info: ObjectInfo, ignore_only_new: bool = False) -> bool:
        if info.kind in MEDIA_KINDS and info.kind not in self._kinds:
            return False
        if info.capture_dt is not None:
            day = info.capture_dt.date()
            if self._date_from is not None and day < self._date_from:
                return False
            if self._date_to is not None and day > self._date_to:
                return False
        if self._only_new and not ignore_only_new and self.source().is_downloaded(info.key):
            return False
        return True

    def filterAcceptsRow(self, source_row: int, source_parent: QModelIndex) -> bool:
        model = self.source()
        if model is None or source_row >= model.rowCount():
            return False
        return self.matches(model.info_at(source_row))

    def lessThan(self, left: QModelIndex, right: QModelIndex) -> bool:
        model = self.source()
        a = model.info_at(left.row())
        b = model.info_at(right.row())
        return (a.capture_dt or datetime.min, a.filename) < (b.capture_dt or datetime.min, b.filename)
