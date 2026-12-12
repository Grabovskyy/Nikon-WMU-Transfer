"""Konfiguracja logowania: plik z rotacją, tryb debug z zapisem nagłówków pakietów."""

from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from .paths import logs_dir

LOG_FORMAT = "%(asctime)s.%(msecs)03d %(levelname)-7s [%(threadName)s] %(name)s: %(message)s"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"
LOG_FILE_NAME = "nikon_downloader.log"
MAX_LOG_BYTES = 2 * 1024 * 1024
BACKUP_COUNT = 5

_file_handler: RotatingFileHandler | None = None
_stream_handler: logging.Handler | None = None


def log_file_path() -> Path:
    return logs_dir() / LOG_FILE_NAME


def setup_logging(debug: bool) -> Path:
    global _file_handler, _stream_handler
    root = logging.getLogger()
    root.setLevel(logging.DEBUG)
    formatter = logging.Formatter(LOG_FORMAT, DATE_FORMAT)

    if _file_handler is None:
        _file_handler = RotatingFileHandler(
            log_file_path(), maxBytes=MAX_LOG_BYTES, backupCount=BACKUP_COUNT, encoding="utf-8"
        )
        _file_handler.setFormatter(formatter)
        root.addHandler(_file_handler)

    if _stream_handler is None and sys.stderr is not None:
        _stream_handler = logging.StreamHandler(sys.stderr)
        _stream_handler.setFormatter(formatter)
        root.addHandler(_stream_handler)

    set_debug(debug)
    return log_file_path()


def set_debug(enabled: bool) -> None:
    level = logging.DEBUG if enabled else logging.INFO
    if _file_handler is not None:
        _file_handler.setLevel(level)
    if _stream_handler is not None:
        _stream_handler.setLevel(level)
    logging.getLogger("nikon.ptpip.packets").setLevel(logging.DEBUG if enabled else logging.WARNING)
    logging.getLogger("nikon").info("Tryb debug: %s", "włączony" if enabled else "wyłączony")


def read_log(max_bytes: int = 1_000_000) -> str:
    if _file_handler is not None:
        _file_handler.flush()
    path = log_file_path()
    try:
        size = path.stat().st_size
        with open(path, "rb") as fh:
            if size > max_bytes:
                fh.seek(size - max_bytes)
                data = fh.read()
                newline = data.find(b"\n")
                if newline >= 0:
                    data = data[newline + 1:]
            else:
                data = fh.read()
    except OSError as exc:
        return f"(Nie można odczytać logu: {exc})"
    return data.decode("utf-8", errors="replace")
