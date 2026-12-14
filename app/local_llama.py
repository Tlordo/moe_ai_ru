# -*- coding: utf-8 -*-
"""Встроенный движок локальных GGUF-моделей (llama.cpp / llama-server).

Используется режимом LLM «Локальная GGUF-модель»:
  - находит `llama-server.exe` в `tools/llama/`;
  - запускает его на свободном порту 127.0.0.1 с выбранным .gguf;
  - ждёт готовности и отдаёт OpenAI-совместимый адрес `/v1`.

Так локальные модели работают без пакета llama-cpp-python и без сборки
из исходников: достаточно готовых бинарников llama.cpp в `tools/llama/`.
"""

from __future__ import annotations

import atexit
import os
import socket
import subprocess
import threading
import time
from typing import Optional

import requests


class LocalServerError(RuntimeError):
    pass


_lock = threading.RLock()
_proc: Optional[subprocess.Popen] = None
_log_file = None
_model_path = ""
_root_url = ""
_log_path = ""


def _creation_flags() -> int:
    if os.name == "nt":
        return getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    return 0


def _find_server_exe(app_dir: str) -> str:
    """Найти llama-server.exe в tools/llama (включая подпапки)."""
    direct = os.path.join(app_dir, "tools", "llama", "llama-server.exe")
    if os.path.isfile(direct):
        return direct
    root = os.path.join(app_dir, "tools")
    if not os.path.isdir(root):
        return ""
    root_depth = root.rstrip(os.sep).count(os.sep)
    for cur, dirs, files in os.walk(root):
        if cur.count(os.sep) - root_depth > 4:
            dirs[:] = []
            continue
        if "llama-server.exe" in files:
            return os.path.join(cur, "llama-server.exe")
    return ""


def _guess_app_dir(model_path: str) -> str:
    """Определить корень программы по пути к модели (ищем tools/llama вверх)."""
    cur = os.path.dirname(os.path.abspath(model_path))
    while True:
        if os.path.isfile(os.path.join(cur, "tools", "llama", "llama-server.exe")):
            return cur
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
    # запасной вариант: models/llm/<файл> -> три уровня вверх
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(model_path))))


def find_server_exe(app_dir: str) -> str:
    """Публичная проверка: есть ли готовая сборка llama-server в tools/llama."""
    return _find_server_exe(app_dir)


def _free_port() -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])
    finally:
        s.close()


def _is_healthy(root_url: str, timeout: float = 1.0) -> bool:
    try:
        r = requests.get(root_url.rstrip("/") + "/health", timeout=timeout)
        return r.status_code == 200
    except Exception:
        return False


def _tail(path: str, lines: int = 30) -> str:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            data = f.readlines()
        return "".join(data[-lines:]).strip()
    except Exception:
        return ""


def stop_local_server() -> None:
    """Остановить запущенный llama-server (вызывается при выходе)."""
    global _proc, _log_file, _model_path, _root_url, _log_path
    with _lock:
        proc = _proc
        _proc = None
        _model_path = ""
        _root_url = ""
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        if _log_file is not None:
            try:
                _log_file.close()
            except Exception:
                pass
        _log_file = None


atexit.register(stop_local_server)


def ensure_local_server(model_path: str, n_ctx: int = 4096, app_dir: Optional[str] = None) -> str:
    """Запустить llama-server для модели и вернуть OpenAI-совместимый base URL."""
    global _proc, _log_file, _model_path, _root_url, _log_path

    model_path = os.path.abspath(model_path)
    if not os.path.isfile(model_path):
        raise LocalServerError(f"Файл модели не найден: {model_path}")

    with _lock:
        normalized = os.path.normcase(model_path)
        if (
            _proc is not None
            and _proc.poll() is None
            and _root_url
            and os.path.normcase(os.path.abspath(_model_path)) == normalized
            and _is_healthy(_root_url)
        ):
            return _root_url.rstrip("/") + "/v1"

        stop_local_server()

        app_dir = app_dir or _guess_app_dir(model_path)
        exe = _find_server_exe(app_dir)
        if not exe:
            raise LocalServerError(
                "Не найден встроенный движок llama.cpp: tools/llama/llama-server.exe.\n"
                "Скачайте сборку llama.cpp для Windows (CPU) и распакуйте её в папку "
                "tools/llama, либо выберите режим API (Ollama / LM Studio)."
            )

        port = _free_port()
        root_url = f"http://127.0.0.1:{port}"

        log_dir = os.path.join(app_dir, "data", "logs")
        os.makedirs(log_dir, exist_ok=True)
        _log_path = os.path.join(log_dir, "llama-server.log")
        _log_file = open(_log_path, "w", encoding="utf-8", errors="replace")

        threads = max(1, (os.cpu_count() or 2) - 1)
        cmd = [
            exe,
            "-m", model_path,
            "--host", "127.0.0.1",
            "--port", str(port),
            "-c", str(int(n_ctx)),
            "-t", str(threads),
            "--no-webui",
        ]
        try:
            _proc = subprocess.Popen(
                cmd,
                cwd=os.path.dirname(exe),
                stdout=_log_file,
                stderr=subprocess.STDOUT,
                creationflags=_creation_flags(),
            )
        except Exception as e:
            stop_local_server()
            raise LocalServerError(f"Не удалось запустить llama-server: {e}") from e

        deadline = time.time() + 240
        while time.time() < deadline:
            if _proc.poll() is not None:
                tail = _tail(_log_path)
                stop_local_server()
                raise LocalServerError(
                    "llama-server завершился при загрузке модели.\n"
                    + (tail or "Подробности в data/logs/llama-server.log")
                )
            if _is_healthy(root_url):
                _root_url = root_url
                _model_path = model_path
                return root_url.rstrip("/") + "/v1"
            time.sleep(0.4)

        tail = _tail(_log_path)
        stop_local_server()
        raise LocalServerError(
            "Модель не загрузилась за 4 минуты (возможно, не хватает памяти).\n"
            + (tail or "Подробности в data/logs/llama-server.log")
        )
