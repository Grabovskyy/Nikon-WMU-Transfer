"""Ścieżki aplikacji: dane użytkownika, logi, cache miniatur, baza, ustawienia."""

from __future__ import annotations

import functools
import hashlib
import os
from pathlib import Path

APP_NAME = "NikonD5300Downloader"
APP_DISPLAY_NAME = "Nikon D5300 Downloader"
APP_VERSION = "1.0.1"
ORGANIZATION = "NikonDownloader"


@functools.lru_cache(maxsize=1)
def app_data_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
    root = Path(base) if base else Path.home() / ".local" / "share"
    path = root / APP_NAME
    path.mkdir(parents=True, exist_ok=True)
    return path


@functools.lru_cache(maxsize=1)
def logs_dir() -> Path:
    path = app_data_dir() / "logs"
    path.mkdir(parents=True, exist_ok=True)
    return path


@functools.lru_cache(maxsize=1)
def thumbs_dir() -> Path:
    path = app_data_dir() / "thumbs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def database_path() -> Path:
    return app_data_dir() / "history.sqlite3"


def settings_path() -> Path:
    return app_data_dir() / "settings.json"


def default_download_dir() -> Path:
    return Path.home() / "Pictures" / "Nikon D5300"


def thumb_cache_path(key: str) -> Path:
    digest = hashlib.sha1(key.encode("utf-8")).hexdigest()
    return thumbs_dir() / digest[:2] / f"{digest}.jpg"
