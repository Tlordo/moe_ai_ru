#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Моё-АИ (RU) — десктоп-компаньон с LLM, озвучкой и Live2D.

Запуск: run.cmd (без консоли) или run_debug.cmd (с журналом).
Зависимости ставит install.cmd в папки python\\ и lib\\ рядом с программой.

Все данные, кэш и временные файлы хранятся в папке программы (data\\).
"""

from __future__ import annotations

import hashlib
import logging
import os
import sys
import time
import traceback

APP_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(APP_DIR, "data")
CACHE_DIR = os.path.join(DATA_DIR, "cache")
TMP_DIR = os.path.join(DATA_DIR, "tmp")
LOG_DIR = os.path.join(DATA_DIR, "logs")
APPDATA_DIR = os.path.join(DATA_DIR, "appdata")
LOCALAPPDATA_DIR = os.path.join(DATA_DIR, "appdata_local")
for _p in (CACHE_DIR, TMP_DIR, LOG_DIR, APPDATA_DIR, LOCALAPPDATA_DIR):
    os.makedirs(_p, exist_ok=True)

# --- портативный режим: кэш и временные файлы — только внутри папки программы ---
os.environ["TMP"] = TMP_DIR
os.environ["TEMP"] = TMP_DIR
os.environ["TMPDIR"] = TMP_DIR
os.environ["XDG_CACHE_HOME"] = CACHE_DIR
os.environ["PIP_CACHE_DIR"] = os.path.join(CACHE_DIR, "pip")
os.environ["APPDATA"] = APPDATA_DIR
os.environ["LOCALAPPDATA"] = LOCALAPPDATA_DIR
os.environ["HOME"] = DATA_DIR
os.environ.setdefault("QT_SCALE_FACTOR_ROUNDING_POLICY", "PassThrough")

# библиотеки из lib\ (их ставит install.cmd)
_LIB = os.path.join(APP_DIR, "lib")
if os.path.isdir(_LIB) and _LIB not in sys.path:
    sys.path.insert(0, _LIB)
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

LOG_PATH = os.path.join(LOG_DIR, "app.log")
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    handlers=[logging.FileHandler(LOG_PATH, mode="w", encoding="utf-8")],
)
log = logging.getLogger("moeai")


def _fatal(message: str) -> None:
    """Показать ошибку запуска даже без консоли (pythonw)."""
    log.error(message)
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, message, "Моё-АИ (RU) — ошибка", 0x10)
    except Exception:
        print(message, file=sys.stderr)


try:
    from PySide6.QtCore import Qt  # noqa: E402
    from PySide6.QtGui import QFont  # noqa: E402
    from PySide6.QtNetwork import QLocalServer, QLocalSocket  # noqa: E402
    from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402
except Exception as _e:  # нет зависимостей
    _fatal(
        "Не найдены библиотеки программы (PySide6).\n\n"
        "Запустите install.cmd в папке программы — он скачает всё необходимое.\n\n"
        f"Подробности: {_e}"
    )
    raise SystemExit(1)

from app.config import Config  # noqa: E402
from app.local_llama import stop_local_server  # noqa: E402
from app.memory import MemoryStore  # noqa: E402
from app.pet_window import PetWindow  # noqa: E402

# имя «замка» одной копии; hash() в Python случайный между запусками, поэтому md5
_INSTANCE_KEY = "MoeAI-RU-" + hashlib.md5(os.path.normcase(APP_DIR).encode("utf-8")).hexdigest()[:12]


def _cleanup_tmp(max_age_sec: float = 24 * 3600) -> None:
    """Удалить старые временные файлы озвучки и скачиваний."""
    now = time.time()
    try:
        names = os.listdir(TMP_DIR)
    except OSError:
        return
    for name in names:
        path = os.path.join(TMP_DIR, name)
        try:
            if os.path.isfile(path) and now - os.path.getmtime(path) > max_age_sec:
                os.remove(path)
        except OSError:
            pass


def _notify_running_instance() -> bool:
    """Если программа уже запущена — попросить её показаться. True — уже запущена."""
    sock = QLocalSocket()
    sock.connectToServer(_INSTANCE_KEY)
    if sock.waitForConnected(300):
        sock.write(b"show")
        sock.waitForBytesWritten(300)
        sock.disconnectFromServer()
        return True
    return False


def _install_excepthook(app: QApplication) -> None:
    shown = {"busy": False}

    def hook(exc_type, exc, tb):
        text = "".join(traceback.format_exception(exc_type, exc, tb))
        log.error("Необработанная ошибка:\n%s", text)
        if shown["busy"]:
            return
        shown["busy"] = True
        try:
            QMessageBox.warning(
                None, "Моё-АИ (RU) — ошибка",
                f"Произошла ошибка: {exc}\n\nПрограмма продолжит работу. "
                f"Подробности записаны в журнал:\n{LOG_PATH}",
            )
        finally:
            shown["busy"] = False

    sys.excepthook = hook


def main() -> int:
    # нужно для QtWebEngine (рендер Live2D)
    QApplication.setAttribute(Qt.AA_ShareOpenGLContexts, True)
    app = QApplication(sys.argv)
    app.setApplicationName("MoeAI-RU")
    app.setOrganizationName("MoeAI-RU")
    app.setQuitOnLastWindowClosed(False)  # живём в трее
    app.setFont(QFont("Segoe UI", 10))

    if _notify_running_instance():
        log.info("Программа уже запущена — показываю существующее окно.")
        return 0
    QLocalServer.removeServer(_INSTANCE_KEY)
    server = QLocalServer()
    server.listen(_INSTANCE_KEY)

    _install_excepthook(app)
    _cleanup_tmp()

    cfg = Config(os.path.join(APP_DIR, "config.json")).load()
    db_path = os.path.join(APP_DIR, str(cfg.get("memory", "db_file", default="data/history.sqlite3")))
    memory = MemoryStore(db_path)

    window = PetWindow(cfg=cfg, memory=memory, assets_dir=os.path.join(APP_DIR, "assets"),
                       app_dir=APP_DIR, app=app)
    window.show()
    if cfg.load_warning:
        QMessageBox.warning(window, "Моё-АИ (RU)", cfg.load_warning)

    def _on_second_instance():
        conn = server.nextPendingConnection()
        if conn is not None:
            conn.deleteLater()
        window.show()
        window.raise_()
        window.show_bubble("Я уже здесь!", seconds=4)

    server.newConnection.connect(_on_second_instance)
    log.info("Запуск: Python %s, папка %s", sys.version.split()[0], APP_DIR)

    try:
        return app.exec()
    finally:
        stop_local_server()


if __name__ == "__main__":
    raise SystemExit(main())
