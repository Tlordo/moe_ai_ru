#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""Моё-АИ (RU) — десктоп-компаньон с LLM и TTS.

Запуск:
    python main.py
или:
    D:\ii2\_tmp\py\python.exe D:\ii2\moe_ai_ru\main.py

Все данные/кэш/временные файлы направляются в папку проекта (D:\ii2\moe_ai_ru\data).
"""

from __future__ import annotations

import os
import sys

# --- жёсткая изоляция на папку проекта (без записи на C:) ---
APP_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(APP_DIR, "data")
CACHE_DIR = os.path.join(DATA_DIR, "cache")
TMP_DIR = os.path.join(DATA_DIR, "tmp")
APPDATA_DIR = os.path.join(DATA_DIR, "appdata")
LOCALAPPDATA_DIR = os.path.join(DATA_DIR, "appdata_local")
for _p in (CACHE_DIR, TMP_DIR, APPDATA_DIR, LOCALAPPDATA_DIR):
    os.makedirs(_p, exist_ok=True)

os.environ["TMP"] = TMP_DIR
os.environ["TEMP"] = TMP_DIR
os.environ["TMPDIR"] = TMP_DIR
os.environ["XDG_CACHE_HOME"] = CACHE_DIR
os.environ["PIP_CACHE_DIR"] = os.path.join(CACHE_DIR, "pip")
os.environ["APPDATA"] = APPDATA_DIR
os.environ["LOCALAPPDATA"] = LOCALAPPDATA_DIR
os.environ["HOME"] = DATA_DIR
os.environ.setdefault("QT_SCALE_FACTOR_ROUNDING_POLICY", "PassThrough")

# Локальные зависимости: ищем в нескольких местах (portable-режим)
for _lib in (
    os.path.join(APP_DIR, "lib"),
    os.path.join(os.path.dirname(APP_DIR), "moe_app", "lib"),
    os.path.join(os.path.dirname(APP_DIR), "lib"),
    r"D:\ii2\moe_app\lib",
    r"D:\ii2\moe_ai_ru\lib",
):
    if os.path.isdir(_lib) and _lib not in sys.path:
        sys.path.insert(0, _lib)
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

from PySide6.QtWidgets import QApplication  # noqa: E402
from PySide6.QtGui import QFont  # noqa: E402
from PySide6.QtCore import Qt  # noqa: E402

from app.config import Config  # noqa: E402
from app.memory import MemoryStore  # noqa: E402
from app.pet_window import PetWindow  # noqa: E402
from app.local_llama import stop_local_server  # noqa: E402


def main() -> int:
    # Нужно для QtWebEngine (Live2D рендер)
    try:
        QApplication.setAttribute(Qt.AA_ShareOpenGLContexts, True)
    except Exception:
        pass
    app = QApplication(sys.argv)
    app.setApplicationName("MoeAI-RU")
    app.setOrganizationName("MoeAI-RU")
    app.setQuitOnLastWindowClosed(False)  # живём в трее

    font = QFont("Segoe UI", 10)
    app.setFont(font)

    config_path = os.path.join(APP_DIR, "config.json")
    cfg = Config(config_path).load()

    db_path = os.path.join(APP_DIR, str(cfg.get("memory", "db_file", default="data/history.sqlite3")))
    memory = MemoryStore(db_path)

    assets_dir = os.path.join(APP_DIR, "assets")
    window = PetWindow(cfg=cfg, memory=memory, assets_dir=assets_dir, app_dir=APP_DIR, app=app)
    window.show()

    code = app.exec()
    stop_local_server()
    return code


if __name__ == "__main__":
    raise SystemExit(main())
