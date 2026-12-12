"""Ustawienia aplikacji zapisywane w pliku JSON w katalogu danych użytkownika."""

from __future__ import annotations

import json
import logging
import os
import uuid
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from .paths import default_download_dir, settings_path
from .ptpip import DEFAULT_HOST, DEFAULT_PORT

log = logging.getLogger("nikon.settings")

THEMES = ("dark", "light", "system")


@dataclass
class AppSettings:
    camera_host: str = DEFAULT_HOST
    camera_port: int = DEFAULT_PORT
    client_name: str = "Nikon D5300 Downloader"
    client_guid: str = ""
    auto_connect: bool = True
    download_dir: str = field(default_factory=lambda: str(default_download_dir()))
    date_subfolders: bool = True
    live_mode: bool = False
    live_interval: int = 5
    live_auto_download: bool = True
    theme: str = "dark"
    debug_mode: bool = False
    thumb_size: int = 170
    sort_newest_first: bool = True
    filter_jpg: bool = True
    filter_nef: bool = True
    filter_mov: bool = True
    filter_only_new: bool = False
    filter_date_enabled: bool = False
    filter_date_from: str = ""
    filter_date_to: str = ""
    window_geometry: str = ""
    window_state: str = ""

    def ensure_guid(self) -> bool:
        try:
            if len(bytes.fromhex(self.client_guid)) == 16:
                return False
        except ValueError:
            pass
        self.client_guid = uuid.uuid4().hex
        return True

    def validate(self) -> None:
        self.camera_host = (self.camera_host or DEFAULT_HOST).strip() or DEFAULT_HOST
        if not 1 <= self.camera_port <= 65535:
            self.camera_port = DEFAULT_PORT
        self.client_name = (self.client_name or "").strip()[:60] or "Nikon D5300 Downloader"
        self.live_interval = max(2, min(300, self.live_interval))
        self.thumb_size = max(110, min(320, self.thumb_size))
        if self.theme not in THEMES:
            self.theme = "dark"
        if not self.download_dir.strip():
            self.download_dir = str(default_download_dir())

    def worker_config(self) -> dict:
        return {
            "host": self.camera_host,
            "port": self.camera_port,
            "client_name": self.client_name,
            "guid": self.client_guid,
            "auto_connect": self.auto_connect,
            "download_dir": self.download_dir,
            "date_subfolders": self.date_subfolders,
            "live_mode": self.live_mode,
            "live_interval": self.live_interval,
            "live_auto_download": self.live_auto_download,
        }


def _compatible(expected: object, value: object) -> bool:
    if isinstance(expected, bool):
        return isinstance(value, bool)
    if isinstance(expected, int):
        return isinstance(value, int) and not isinstance(value, bool)
    if isinstance(expected, str):
        return isinstance(value, str)
    return False


def load_settings(path: Path | None = None) -> AppSettings:
    path = path or settings_path()
    settings = AppSettings()
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        data = {}
    except (OSError, json.JSONDecodeError) as exc:
        log.warning("Nie można odczytać ustawień (%s) — używam domyślnych", exc)
        data = {}
    if isinstance(data, dict):
        for f in fields(AppSettings):
            if f.name in data and _compatible(getattr(settings, f.name), data[f.name]):
                setattr(settings, f.name, data[f.name])
    settings.validate()
    return settings


def save_settings(settings: AppSettings, path: Path | None = None) -> None:
    path = path or settings_path()
    tmp = path.with_suffix(".tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(asdict(settings), fh, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except OSError as exc:
        log.error("Nie można zapisać ustawień: %s", exc)
