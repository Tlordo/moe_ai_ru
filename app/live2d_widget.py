# -*- coding: utf-8 -*-
"""Виджет отображения Live2D (Cubism) модели через QWebEngineView."""

from __future__ import annotations

import json
import os
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import List, Optional

from PySide6.QtCore import Qt, QUrl
from PySide6.QtWidgets import QWidget, QVBoxLayout, QLabel

try:
    from PySide6.QtWebEngineWidgets import QWebEngineView  # type: ignore
    from PySide6.QtWebEngineCore import QWebEngineSettings  # type: ignore
    _WEBENGINE_OK = True
except Exception:
    QWebEngineView = None  # type: ignore
    QWebEngineSettings = None  # type: ignore
    _WEBENGINE_OK = False

# --- локальный HTTP-сервер ---
# WebEngine не даёт странице с file:// делать XHR/fetch к model3.json и текстурам,
# поэтому viewer и модель отдаются через HTTP на 127.0.0.1. Сервер раздаёт ТОЛЬКО
# две папки: /web/ — сам viewer (app/web) и /model/ — папку выбранной модели.
# Остальные файлы программы (config.json с ключами API, история) недоступны.
_SERVER_LOCK = threading.Lock()
_SERVER: Optional[ThreadingHTTPServer] = None
_SERVER_PORT: Optional[int] = None
_ROOTS: dict = {}  # префикс URL -> абсолютная папка
_WEB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")


class _ScopedHandler(SimpleHTTPRequestHandler):
    """Отдаёт файлы только из зарегистрированных папок, без листинга каталогов."""

    def log_message(self, format, *args):  # noqa: A002
        pass

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def list_directory(self, path):
        self.send_error(404)
        return None

    def translate_path(self, path):
        from urllib.parse import unquote, urlsplit
        rel = unquote(urlsplit(path).path).lstrip("/")
        prefix, _, rest = rel.partition("/")
        with _SERVER_LOCK:
            root = _ROOTS.get(prefix)
        if not root:
            return ""
        full = os.path.abspath(os.path.join(root, *[p for p in rest.split("/") if p]))
        # защита от выхода за пределы папки (../)
        if os.path.normcase(full) != os.path.normcase(root) and \
                not os.path.normcase(full).startswith(os.path.normcase(root) + os.sep):
            return ""
        return full

    def send_head(self):
        if not self.translate_path(self.path):
            self.send_error(404)
            return None
        return super().send_head()


def _ensure_local_server() -> int:
    """Запускает (один раз) локальный HTTP-сервер на 127.0.0.1."""
    global _SERVER, _SERVER_PORT
    with _SERVER_LOCK:
        if _SERVER is not None and _SERVER_PORT is not None:
            return _SERVER_PORT
        _ROOTS["web"] = os.path.abspath(_WEB_DIR)
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), _ScopedHandler)
        httpd.daemon_threads = True
        port = int(httpd.server_address[1])
        t = threading.Thread(target=httpd.serve_forever, name="moeai-live2d-http", daemon=True)
        t.start()
        _SERVER = httpd
        _SERVER_PORT = port
        return port


def _serve_model_dir(model_dir: str) -> None:
    with _SERVER_LOCK:
        _ROOTS["model"] = os.path.abspath(model_dir)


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


def check_live2d_model(model_dir: str) -> List[str]:
    """Проверить, что модель можно открыть. Пустой список — всё в порядке.

    Критичные файлы — model3.json, .moc3 и текстуры: без них модель не загрузится.
    Отсутствие движений/выражений/физики не мешает показу, поэтому не считается ошибкой.
    """
    model_json = find_model3_json(model_dir)
    if not model_json:
        return ["нет файла *.model3.json"]
    if is_encrypted_live2d_model(model_dir):
        return ["модель зашифрована"]
    try:
        with open(model_json, "r", encoding="utf-8-sig") as f:
            data = json.load(f)
        refs = data.get("FileReferences") or {}
    except Exception as e:
        return [f"model3.json повреждён: {e}"]
    base = os.path.dirname(model_json)
    problems: List[str] = []
    moc = str(refs.get("Moc") or "")
    if not moc:
        problems.append("в model3.json не указан .moc3")
    elif not os.path.isfile(os.path.join(base, moc)):
        problems.append(f"нет файла {moc}")
    textures = [str(t) for t in (refs.get("Textures") or [])]
    missing = [t for t in textures if not os.path.isfile(os.path.join(base, t))]
    if missing:
        problems.append("нет текстур: " + ", ".join(missing[:3]) + ("…" if len(missing) > 3 else ""))
    return problems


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

        html = Path(_WEB_DIR) / "live2d.html"
        if not html.exists():
            self._fallback.setText(f"Не найден viewer: {html}")
            self._fallback.show()
            self._view.hide()
            return

        try:
            port = _ensure_local_server()
        except Exception as e:
            self._fallback.setText(f"Не удалось запустить локальный сервер Live2D:\n{e}")
            self._fallback.show()
            self._view.hide()
            return

        from urllib.parse import quote
        model_dir = os.path.dirname(os.path.abspath(model_json))
        _serve_model_dir(model_dir)
        model_url = f"http://127.0.0.1:{port}/model/{quote(os.path.basename(model_json))}"

        # model передаём как base64url, чтобы не было проблем с #, пробелами и двойным decode
        import base64
        from PySide6.QtCore import QUrlQuery
        model_b64 = base64.urlsafe_b64encode(model_url.encode("utf-8")).decode("ascii")
        url = QUrl(f"http://127.0.0.1:{port}/web/live2d.html")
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
