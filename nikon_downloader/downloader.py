"""Operacje na plikach docelowych: ścieżki, pliki .part, wznawianie i finalizacja.

Zasady:
- dane trafiają najpierw do pliku .part,
- pobieranie wznawia się od ostatniego zapisanego bajtu,
- po osiągnięciu pełnego rozmiaru plik dostaje docelową nazwę,
- istniejące pliki nigdy nie są nadpisywane (dodawany jest sufiks „ (1)”, „ (2)”...).
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import shutil
from datetime import datetime
from pathlib import Path

from .ptp_data import ObjectInfo

log = logging.getLogger("nikon.downloader")

CHUNK_SIZE = 1024 * 1024
PART_SUFFIX = ".part"
SPACE_MARGIN = 32 * 1024 * 1024

_INVALID_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED_NAMES = {"CON", "PRN", "AUX", "NUL"} | {f"COM{i}" for i in range(1, 10)} | {f"LPT{i}" for i in range(1, 10)}


class DownloadError(Exception):
    """Błąd przygotowania lub zakończenia pobierania pliku."""


def sanitize_filename(name: str, fallback: str = "plik") -> str:
    cleaned = _INVALID_CHARS.sub("_", name or "").strip().rstrip(". ")
    if not cleaned:
        cleaned = fallback
    if cleaned.split(".")[0].upper() in _RESERVED_NAMES:
        cleaned = "_" + cleaned
    return cleaned[:200]


def safe_name_for(info: ObjectInfo) -> str:
    return sanitize_filename(info.filename, f"obiekt_{info.handle:08X}")


def target_directory(base: Path, info: ObjectInfo, date_subfolders: bool) -> Path:
    if not date_subfolders:
        return base
    moment = info.capture_dt or datetime.now()
    return base / moment.strftime("%Y-%m-%d")


def part_path(directory: Path, info: ObjectInfo) -> Path:
    digest = hashlib.sha1(info.key.encode("utf-8")).hexdigest()[:10]
    return directory / f"{safe_name_for(info)}.{digest}{PART_SUFFIX}"


def resume_offset(part: Path, total: int) -> int:
    try:
        size = part.stat().st_size
    except FileNotFoundError:
        return 0
    if size > total:
        log.warning("Plik %s jest większy niż oczekiwano (%d > %d) — pobieranie od nowa", part, size, total)
        try:
            part.unlink()
        except OSError as exc:
            raise DownloadError(f"Nie można usunąć uszkodzonego pliku tymczasowego {part}: {exc}") from exc
        return 0
    return size


def has_free_space(directory: Path, needed: int) -> bool:
    try:
        usage = shutil.disk_usage(directory)
    except OSError:
        return True
    return usage.free >= needed + SPACE_MARGIN


def write_chunk(part: Path, offset: int, data: bytes) -> None:
    mode = "r+b" if part.exists() else "wb"
    with open(part, mode) as fh:
        fh.seek(offset)
        fh.write(data)
        fh.truncate()


def unique_path(directory: Path, filename: str) -> Path:
    candidate = directory / filename
    if not candidate.exists():
        return candidate
    stem, suffix = os.path.splitext(filename)
    for index in range(1, 10000):
        candidate = directory / f"{stem} ({index}){suffix}"
        if not candidate.exists():
            return candidate
    raise DownloadError(f"Nie można znaleźć wolnej nazwy dla {filename} w {directory}")


def finalize(part: Path, directory: Path, info: ObjectInfo) -> Path:
    total = info.compressed_size
    if not part.exists():
        if total == 0:
            part.touch()
        else:
            raise DownloadError("Brak pliku tymczasowego .part")
    size = part.stat().st_size
    if size != total:
        raise DownloadError(f"Nieprawidłowy rozmiar pliku tymczasowego ({size} B zamiast {total} B)")

    name = safe_name_for(info)
    target: Path | None = None
    for _attempt in range(50):
        candidate = unique_path(directory, name)
        try:
            if candidate.exists():
                continue
            os.rename(part, candidate)
        except FileExistsError:
            continue
        target = candidate
        break
    if target is None:
        raise DownloadError(f"Nie udało się nadać docelowej nazwy plikowi {name}")

    moment = info.capture_dt or info.modification_dt
    if moment is not None:
        try:
            timestamp = moment.timestamp()
            os.utime(target, (timestamp, timestamp))
        except (OSError, OverflowError, ValueError) as exc:
            log.debug("Nie ustawiono daty pliku %s: %s", target, exc)
    return target
