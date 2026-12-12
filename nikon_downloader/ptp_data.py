"""Parsowanie struktur danych PTP: DeviceInfo, ObjectInfo, tablice, zdarzenia.

Wszystkie wartości są zapisane w kolejności little-endian. String PTP to
bajt z liczbą znaków (łącznie z kończącym zerem), a po nim znaki UTF-16LE.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field
from datetime import datetime

FORMAT_ASSOCIATION = 0x3001

KIND_JPG = "JPG"
KIND_NEF = "NEF"
KIND_MOV = "MOV"
KIND_OTHER = "INNE"
MEDIA_KINDS = (KIND_JPG, KIND_NEF, KIND_MOV)

_EXTENSION_KINDS = {
    "jpg": KIND_JPG,
    "jpeg": KIND_JPG,
    "nef": KIND_NEF,
    "nrw": KIND_NEF,
    "mov": KIND_MOV,
}


class PtpParseError(ValueError):
    """Dane z aparatu mają nieprawidłową lub niepełną strukturę."""


class PtpReader:
    __slots__ = ("_data", "offset")

    def __init__(self, data: bytes | bytearray | memoryview, offset: int = 0) -> None:
        self._data = bytes(data)
        self.offset = offset

    @property
    def remaining(self) -> int:
        return len(self._data) - self.offset

    def _unpack(self, fmt: str) -> tuple:
        size = struct.calcsize(fmt)
        if self.offset + size > len(self._data):
            raise PtpParseError(
                f"Za mało danych: potrzeba {size} B na pozycji {self.offset}, dostępne {self.remaining} B"
            )
        values = struct.unpack_from(fmt, self._data, self.offset)
        self.offset += size
        return values

    def u8(self) -> int:
        return self._unpack("<B")[0]

    def u16(self) -> int:
        return self._unpack("<H")[0]

    def u32(self) -> int:
        return self._unpack("<I")[0]

    def u64(self) -> int:
        return self._unpack("<Q")[0]

    def string(self) -> str:
        count = self.u8()
        if count == 0:
            return ""
        nbytes = count * 2
        if self.offset + nbytes > len(self._data):
            raise PtpParseError(f"Ucięty string PTP na pozycji {self.offset}")
        raw = self._data[self.offset:self.offset + nbytes]
        self.offset += nbytes
        text = raw.decode("utf-16-le", errors="replace")
        nul = text.find("\x00")
        return text[:nul] if nul >= 0 else text

    def array_u16(self) -> list[int]:
        count = self.u32()
        if count * 2 > self.remaining:
            raise PtpParseError(f"Tablica u16 o długości {count} przekracza dane")
        return list(self._unpack(f"<{count}H")) if count else []

    def array_u32(self) -> list[int]:
        count = self.u32()
        if count * 4 > self.remaining:
            raise PtpParseError(f"Tablica u32 o długości {count} przekracza dane")
        return list(self._unpack(f"<{count}I")) if count else []


def parse_ptp_datetime(text: str) -> datetime | None:
    """Zamienia datę PTP w formacie YYYYMMDDThhmmss[.s][strefa] na datetime."""
    if not text:
        return None
    value = text.strip()
    try:
        return datetime.strptime(value[:15], "%Y%m%dT%H%M%S")
    except ValueError:
        pass
    try:
        return datetime.strptime(value[:13], "%Y%m%dT%H%M")
    except ValueError:
        return None


def kind_for_filename(filename: str) -> str:
    _, dot, ext = filename.rpartition(".")
    if not dot:
        return KIND_OTHER
    return _EXTENSION_KINDS.get(ext.lower(), KIND_OTHER)


@dataclass
class DeviceInfo:
    standard_version: int = 0
    vendor_extension_id: int = 0
    vendor_extension_version: int = 0
    vendor_extension_desc: str = ""
    functional_mode: int = 0
    operations_supported: list[int] = field(default_factory=list)
    events_supported: list[int] = field(default_factory=list)
    device_properties_supported: list[int] = field(default_factory=list)
    capture_formats: list[int] = field(default_factory=list)
    image_formats: list[int] = field(default_factory=list)
    manufacturer: str = ""
    model: str = ""
    device_version: str = ""
    serial_number: str = ""

    @property
    def display_name(self) -> str:
        name = " ".join(part for part in (self.manufacturer, self.model) if part).strip()
        if self.manufacturer and self.model.lower().startswith(self.manufacturer.split()[0].lower()):
            name = self.model
        return name or "Aparat"


@dataclass
class ObjectInfo:
    handle: int
    storage_id: int = 0
    object_format: int = 0
    protection_status: int = 0
    compressed_size: int = 0
    thumb_format: int = 0
    thumb_compressed_size: int = 0
    thumb_pix_width: int = 0
    thumb_pix_height: int = 0
    image_pix_width: int = 0
    image_pix_height: int = 0
    image_bit_depth: int = 0
    parent_object: int = 0
    association_type: int = 0
    association_desc: int = 0
    sequence_number: int = 0
    filename: str = ""
    capture_date_raw: str = ""
    modification_date_raw: str = ""
    keywords: str = ""
    kind: str = field(init=False, default=KIND_OTHER)
    capture_dt: datetime | None = field(init=False, default=None)
    modification_dt: datetime | None = field(init=False, default=None)
    key: str = field(init=False, default="")

    def __post_init__(self) -> None:
        self.kind = kind_for_filename(self.filename)
        self.capture_dt = parse_ptp_datetime(self.capture_date_raw)
        self.modification_dt = parse_ptp_datetime(self.modification_date_raw)
        if self.capture_dt is None:
            self.capture_dt = self.modification_dt
        self.key = f"{self.filename}|{self.compressed_size}|{self.capture_date_raw}"

    @property
    def is_folder(self) -> bool:
        return self.object_format == FORMAT_ASSOCIATION


@dataclass
class PtpEvent:
    code: int
    transaction_id: int
    params: tuple[int, ...]


def parse_device_info(data: bytes) -> DeviceInfo:
    reader = PtpReader(data)
    info = DeviceInfo()
    info.standard_version = reader.u16()
    info.vendor_extension_id = reader.u32()
    info.vendor_extension_version = reader.u16()
    info.vendor_extension_desc = reader.string()
    info.functional_mode = reader.u16()
    info.operations_supported = reader.array_u16()
    info.events_supported = reader.array_u16()
    info.device_properties_supported = reader.array_u16()
    info.capture_formats = reader.array_u16()
    info.image_formats = reader.array_u16()
    try:
        info.manufacturer = reader.string()
        info.model = reader.string()
        info.device_version = reader.string()
        info.serial_number = reader.string()
    except PtpParseError:
        pass
    return info


def parse_object_info(handle: int, data: bytes) -> ObjectInfo:
    reader = PtpReader(data)
    storage_id = reader.u32()
    object_format = reader.u16()
    protection_status = reader.u16()
    compressed_size = reader.u32()
    thumb_format = reader.u16()
    thumb_compressed_size = reader.u32()
    thumb_pix_width = reader.u32()
    thumb_pix_height = reader.u32()
    image_pix_width = reader.u32()
    image_pix_height = reader.u32()
    image_bit_depth = reader.u32()
    parent_object = reader.u32()
    association_type = reader.u16()
    association_desc = reader.u32()
    sequence_number = reader.u32()
    filename = reader.string()
    capture_date = ""
    modification_date = ""
    keywords = ""
    try:
        capture_date = reader.string()
        modification_date = reader.string()
        keywords = reader.string()
    except PtpParseError:
        pass
    return ObjectInfo(
        handle=handle,
        storage_id=storage_id,
        object_format=object_format,
        protection_status=protection_status,
        compressed_size=compressed_size,
        thumb_format=thumb_format,
        thumb_compressed_size=thumb_compressed_size,
        thumb_pix_width=thumb_pix_width,
        thumb_pix_height=thumb_pix_height,
        image_pix_width=image_pix_width,
        image_pix_height=image_pix_height,
        image_bit_depth=image_bit_depth,
        parent_object=parent_object,
        association_type=association_type,
        association_desc=association_desc,
        sequence_number=sequence_number,
        filename=filename,
        capture_date_raw=capture_date,
        modification_date_raw=modification_date,
        keywords=keywords,
    )


def parse_u32_array(data: bytes) -> list[int]:
    if not data:
        return []
    return PtpReader(data).array_u32()


def parse_event(payload: bytes | bytearray) -> PtpEvent:
    if len(payload) < 6:
        raise PtpParseError(f"Pakiet zdarzenia jest za krótki ({len(payload)} B)")
    code, transaction_id = struct.unpack_from("<HI", payload, 0)
    count = min((len(payload) - 6) // 4, 3)
    params = struct.unpack_from(f"<{count}I", payload, 6) if count else ()
    return PtpEvent(code=code, transaction_id=transaction_id, params=tuple(params))
