"""Formatowanie wartości do wyświetlenia w interfejsie (po polsku)."""

from __future__ import annotations

import math
from datetime import datetime


def _decimal(value: float, digits: int = 1) -> str:
    return f"{value:.{digits}f}".replace(".", ",")


def human_size(num_bytes: int | float | None) -> str:
    if num_bytes is None:
        return "—"
    value = float(num_bytes)
    if value < 1024:
        return f"{int(value)} B"
    for unit in ("KB", "MB", "GB", "TB"):
        value /= 1024.0
        if value < 1024 or unit == "TB":
            return f"{_decimal(value)} {unit}"
    return f"{_decimal(value)} TB"


def human_speed(bytes_per_second: float | None) -> str:
    if not bytes_per_second or bytes_per_second <= 0:
        return "0 B/s"
    return f"{human_size(bytes_per_second)}/s"


def human_duration(seconds: float | None) -> str:
    if seconds is None or math.isinf(seconds) or math.isnan(seconds) or seconds < 0:
        return "—"
    total = int(round(seconds))
    if total < 60:
        return f"{total} s"
    minutes, secs = divmod(total, 60)
    if minutes < 60:
        return f"{minutes} min {secs:02d} s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours} h {minutes:02d} min"


def format_datetime(value: datetime | None) -> str:
    if value is None:
        return "brak daty"
    return value.strftime("%d.%m.%Y %H:%M")


def plural_files(count: int) -> str:
    if count == 1:
        return "1 plik"
    if 2 <= count % 10 <= 4 and not 12 <= count % 100 <= 14:
        return f"{count} pliki"
    return f"{count} plików"
