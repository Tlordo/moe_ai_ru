# -*- coding: utf-8 -*-
"""Виджет отображения Live2D (Cubism) модели через QWebEngineView."""

from __future__ import annotations

import json
import os
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt, QUrl, QTimer
from PySide6.QtWidgets import QWidget, QVBoxLayout, QLabel

try:
    from PySide6.QtWebEngineWidgets import QWebEngineView  # type: ignore
    from PySide6.QtWebEngineCore import QWebEngineSettings  # type: ignore
    _WEBENGINE_OK = True
except Exception:
    QWebEngineView = None  # type: ignore
    QWebEngineSettings = None  # type: ignore
    _WEBENGINE_OK = False

# --- локальный HTTP-сервер (чтобы WebEngine мог грузить model3.json/текстуры без file:// XHR ограничений) ---
_SERVER_LOCK = threading.Lock()
_SERVER: Optional[ThreadingHTTPServer] = None
_SERVER_PORT: Optional[int] = None
_SERVER_ROOT: Optional[str] = None


def _ensure_local_server(root_dir: str) -> int:
    """Запускает (один раз) локальный HTTP-сервер на 127.0.0.1, отдающий файлы из root_dir."""
    global _SERVER, _SERVER_PORT, _SERVER_ROOT
    root_dir = os.path.abspath(root_dir)
    with _SERVER_LOCK:
        if _SERVER is not None and _SERVER_PORT is not None and _SERVER_ROOT == root_dir:
            return _SERVER_PORT
        # если уже был сервер, но для другого root — остановим
        if _SERVER is not None:
            try:
                _SERVER.shutdown()
                _SERVER.server_close()  # иначе слушающий сокет остаётся открытым
            except Exception:
                pass
            _SERVER = None
            _SERVER_PORT = None
            _SERVER_ROOT = None

        class _QuietHandler(SimpleHTTPRequestHandler):
            def log_message(self, format, *args):  # noqa: A002
                pass

        handler = partial(_QuietHandler, directory=root_dir)
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        httpd.daemon_threads = True
        port = int(httpd.server_address[1])
        t = threading.Thread(target=httpd.serve_forever, name="moeai-live2d-http", daemon=True)
        t.start()
        _SERVER = httpd
        _SERVER_PORT = port
        _SERVER_ROOT = root_dir
        return port


def webengine_available() -> bool:
    return _WEBENGINE_OK


def find_model3_json(model_dir: str) -> Optional[str]:
    """Возвращает путь к *.model3.json внутри папки модели (рекурсивно)."""
    if not model_dir:
        return None
    p = Path(model_dir)
    if p.is_file() and p.name.endswith(".model3.json"):
        return str(p)
    if not p.is_dir():
        return None
    # сначала в корне
    for f in sorted(p.glob("*.model3.json")):
        return str(f)
    # потом рекурсивно
    for f in sorted(p.rglob("*.model3.json")):
        return str(f)
    return None


def is_encrypted_live2d_model(model_dir: str) -> bool:
    """Грубая проверка: модель похожа на зашифрованную (Ainimate/moe-ai)."""
    model_json = find_model3_json(model_dir)
    if not model_json:
        return False
    try:
        with open(model_json, 'rb') as f:
            b = f.read(32)
    except Exception:
        return False
    # валидный JSON начинается с { или [
    if b.lstrip().startswith((b'{', b'[')):
        return False
    return True


def list_live2d_models(models_root: str) -> list[str]:
    """Список папок/моделей (относительные имена) внутри models/live2d."""
    res: list[str] = []
    root = Path(models_root)
    if not root.is_dir():
        return res
    for child in sorted(root.iterdir()):
        if child.is_dir() and find_model3_json(str(child)):
            res.append(child.name)
        elif child.is_file() and child.name.endswith('.model3.json'):
            res.append(child.name)
    return res


class Live2DWidget(QWidget):
    """Прозрачный виджет с Live2D-моделью."""

    def __init__(self, model_path: str = "", parent=None):
        super().__init__(parent)
        self._model_path = model_path
        self._ready = False
        self._pending_emotion: Optional[str] = None
        self._talking = False

        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(0)

        self._view: Optional[QWebEngineView] = None
        self._fallback = QLabel("Live2D недоступен")
        self._fallback.setAlignment(Qt.AlignCenter)
        self._fallback.setStyleSheet("color:#555; background:transparent;")
        self._fallback.hide()
        self._layout.addWidget(self._fallback)

        if not _WEBENGINE_OK:
            self._fallback.setText("Live2D недоступен: модуль PySide6 QtWebEngine не найден.\n"
                                   "Установите PySide6-Addons с WebEngine или используйте спрайтовый режим.")
            self._fallback.show()
            return

        self._view = QWebEngineView(self)
        self._view.setAttribute(Qt.WA_TranslucentBackground, True)
        self._view.setAttribute(Qt.WA_OpaquePaintEvent, False)
        self._view.setStyleSheet("background: transparent; border: none;")
        try:
            page = self._view.page()
            page.setBackgroundColor(Qt.transparent)
        except Exception:
            pass
        # Разрешаем локальным файлам грузить другие локальные файлы
        try:
            settings = self._view.settings()
            settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, True)
            settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, True)
            settings.setAttribute(QWebEngineSettings.WebAttribute.PlaybackRequiresUserGesture, False)
            settings.setAttribute(QWebEngineSettings.WebAttribute.ShowScrollBars, False)
        except Exception:
            pass

        self._layout.addWidget(self._view)
        self._view.loadFinished.connect(self._on_load_finished)

        if model_path:
            self.load_model(model_path)

    def _on_load_finished(self, ok: bool):
        self._ready = bool(ok)
        if ok and self._pending_emotion:
            self.set_emotion(self._pending_emotion)
            self._pending_emotion = None
        if ok and self._talking:
            self.start_talking()

    def load_model(self, model_path: str):
        """Загрузить модель (путь к папке модели или к .model3.json)."""
        self._model_path = model_path
        self._ready = False
        if not self._view:
            return
        model_json = find_model3_json(model_path)
        if not model_json:
            self._fallback.setText(f"Модель Live2D не найдена:\n{model_path}")
            self._fallback.show()
            self._view.hide()
            return
        # Предупреждение о зашифрованных моделях (moe-ai / Ainimate)
        if is_encrypted_live2d_model(model_path):
            self._fallback.setText(
                "Эта Live2D-модель зашифрована (Ainimate/moe-ai) и не может быть открыта стандартным viewer'ом.\n\n"
                f"Папка: {model_path}\n\n"
                "Выберите рабочую модель (например Hiyori) в Настройки → Live2D (2D модель).\n"
                "Оригинальные файлы сохранены без изменений."
            )
            self._fallback.show()
            self._view.hide()
            return
        self._fallback.hide()
        self._view.show()

        app_dir = Path(__file__).resolve().parent.parent  # .../moe_ai_ru
        html = Path(__file__).resolve().parent / "web" / "live2d.html"
        if not html.exists():
            self._fallback.setText(f"Не найден viewer: {html}")
            self._fallback.show()
            return

        # ВАЖНО: грузим через локальный HTTP-сервер, а не file://.
        # Иначе Chromium/WebEngine блокирует XHR/fetch к model3.json (Network error).
        try:
            port = _ensure_local_server(str(app_dir))
        except Exception as e:
            # fallback на file:// (может не сработать для XHR, но лучше чем ничего)
            model_url = QUrl.fromLocalFile(os.path.abspath(model_json)).toString()
            url = QUrl.fromLocalFile(str(html))
            from PySide6.QtCore import QUrlQuery
            q = QUrlQuery()
            q.addQueryItem("model", model_url)
            url.setQuery(q)
            self._view.setUrl(url)
            return

        def to_http_url(abs_path: str) -> str:
            abs_path = os.path.abspath(abs_path)
            try:
                rel = os.path.relpath(abs_path, str(app_dir))
            except Exception:
                rel = abs_path
            rel = rel.replace(os.sep, "/")
            # если модель вне app_dir — fallback на file://
            if rel.startswith(".."):
                return QUrl.fromLocalFile(abs_path).toString()
            from urllib.parse import quote
            rel_enc = "/".join(quote(part) for part in rel.split("/"))
            return f"http://127.0.0.1:{port}/{rel_enc}"

        model_url = to_http_url(model_json)
        viewer_url = to_http_url(str(html))

        # Передаём model как base64url, чтобы избежать проблем с #, пробелами и двойным decode.
        import base64
        model_b64 = base64.urlsafe_b64encode(model_url.encode("utf-8")).decode("ascii")
        from PySide6.QtCore import QUrlQuery
        url = QUrl(viewer_url)
        q = QUrlQuery()
        q.addQueryItem("model_b64", model_b64)
        url.setQuery(q)
        self._view.setUrl(url)

    def reload(self):
        if self._model_path:
            self.load_model(self._model_path)

    def set_emotion(self, name: str):
        """Попросить модель сыграть эмоцию/движение."""
        if not self._view:
            return
        if not self._ready:
            self._pending_emotion = name
            return
        js = f"if(window.live2dSetEmotion) window.live2dSetEmotion({json.dumps(name)});"
        try:
            self._view.page().runJavaScript(js)
        except Exception:
            pass

    def tap(self):
        if not self._view or not self._ready:
            return
        try:
            self._view.page().runJavaScript("if(window.live2dTap) window.live2dTap();")
        except Exception:
            pass

    def start_talking(self):
        """Открывать рот, пока играет озвучка (работает на любой Cubism-модели)."""
        self._talking = True
        if not self._view or not self._ready:
            return
        try:
            self._view.page().runJavaScript(
                "if(window.live2dStartTalking) window.live2dStartTalking();"
            )
        except Exception:
            pass

    def stop_talking(self):
        """Закрыть рот после окончания озвучки."""
        self._talking = False
        if not self._view or not self._ready:
            return
        try:
            self._view.page().runJavaScript(
                "if(window.live2dStopTalking) window.live2dStopTalking();"
            )
        except Exception:
            pass

    def refit(self):
        """Пересчитать масштаб и центровку (после изменения размера окна)."""
        if not self._view or not self._ready:
            return
        try:
            self._view.page().runJavaScript(
                "if(window.live2dRefit) window.live2dRefit();"
            )
        except Exception:
            pass

    def play_motion(self, name: str):
        """Проиграть жест по имени (nod/shake/wave/tap/dance/jump/walk)."""
        if not self._view:
            return
        if not self._ready:
            return
        js = f"if(window.live2dPlayGesture) window.live2dPlayGesture({json.dumps(name)});"
        try:
            self._view.page().runJavaScript(js)
        except Exception:
            pass

    def current_model_path(self) -> str:
        return self._model_path
