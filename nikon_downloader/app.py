"""Punkt wejścia aplikacji: konfiguracja Qt, logowania, bazy i wątku roboczego."""

from __future__ import annotations

import logging
import sqlite3
import sys
import threading

from PySide6.QtCore import QThread, Qt
from PySide6.QtGui import QFont, QGuiApplication
from PySide6.QtWidgets import QApplication, QMessageBox

from .connection import CameraWorker
from .database import HistoryDB
from .gui import theme
from .gui.main_window import MainWindow
from .logging_setup import setup_logging
from .paths import APP_DISPLAY_NAME, APP_VERSION, ORGANIZATION, database_path
from .settings import load_settings, save_settings

log = logging.getLogger("nikon")


def _set_windows_app_id() -> None:
    if sys.platform != "win32":
        return
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("NikonDownloader.D5300Downloader.1")
    except (AttributeError, OSError):
        pass


def _install_exception_hooks() -> None:
    def excepthook(exc_type, exc, tb) -> None:
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc, tb)
            return
        log.critical("Nieobsłużony wyjątek", exc_info=(exc_type, exc, tb))
        app = QApplication.instance()
        if app is not None and QThread.currentThread() == app.thread():
            QMessageBox.critical(
                None,
                "Nieoczekiwany błąd",
                f"Wystąpił nieoczekiwany błąd:\n{exc}\n\nSzczegóły zapisano w logu (Diagnostyka → Kopiuj log).",
            )

    def thread_excepthook(args: threading.ExceptHookArgs) -> None:
        log.critical(
            "Nieobsłużony wyjątek w wątku %s",
            args.thread.name if args.thread else "?",
            exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
        )

    sys.excepthook = excepthook
    threading.excepthook = thread_excepthook


def main() -> int:
    _set_windows_app_id()
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)

    app = QApplication(sys.argv)
    app.setApplicationName(APP_DISPLAY_NAME)
    app.setApplicationDisplayName(APP_DISPLAY_NAME)
    app.setApplicationVersion(APP_VERSION)
    app.setOrganizationName(ORGANIZATION)
    if sys.platform == "win32":
        app.setFont(QFont("Segoe UI", 10))

    settings = load_settings()
    if settings.ensure_guid():
        save_settings(settings)

    log_path = setup_logging(settings.debug_mode)
    _install_exception_hooks()
    log.info("=== %s %s — start (log: %s) ===", APP_DISPLAY_NAME, APP_VERSION, log_path)

    theme.apply_theme(app, settings.theme)
    app.setWindowIcon(theme.app_icon())

    try:
        db = HistoryDB(database_path())
    except sqlite3.Error as exc:
        log.critical("Nie można otworzyć bazy historii: %s", exc)
        QMessageBox.critical(None, APP_DISPLAY_NAME, f"Nie można otworzyć bazy historii pobrań:\n{exc}")
        return 1

    worker = CameraWorker(settings.worker_config(), db)
    thread = QThread()
    thread.setObjectName("CameraWorkerThread")
    worker.moveToThread(thread)
    thread.started.connect(worker.start)

    window = MainWindow(settings, db, worker, thread)
    window.show()
    thread.start()

    exit_code = app.exec()

    if thread.isRunning():
        thread.quit()
        thread.wait(3000)
    db.close()
    log.info("=== Zakończono (kod %d) ===", exit_code)
    return exit_code
