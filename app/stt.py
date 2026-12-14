# -*- coding: utf-8 -*-
"""Распознавание речи с микрофона (оффлайн, Vosk).

Кнопка «Микрофон» в окне чата запускает запись с микрофона и распознаёт
русскую речь локально. Модель Vosk ищется в `models/stt/`; если её нет —
скачивается компактная русская модель (~44 МБ) и распаковывается туда.
"""

from __future__ import annotations

import json
import os
import threading
import time
import zipfile
from typing import Callable, Dict, List, Optional

import requests
from PySide6.QtCore import QThread, Signal

VOSK_MODEL_NAME = "vosk-model-small-ru-0.22"
VOSK_MODEL_URL = f"https://alphacephei.com/vosk/models/{VOSK_MODEL_NAME}.zip"

_model_cache: Dict[str, object] = {}
_model_lock = threading.Lock()


def find_vosk_model(models_stt_dir: str) -> str:
    """Найти распакованную модель Vosk в папке models/stt."""
    if not os.path.isdir(models_stt_dir):
        return ""
    for name in sorted(os.listdir(models_stt_dir)):
        path = os.path.join(models_stt_dir, name)
        if not os.path.isdir(path):
            continue
        if os.path.isdir(os.path.join(path, "am")) and os.path.isdir(os.path.join(path, "conf")):
            return path
    return ""


def _download_model(models_stt_dir: str, status_cb: Callable[[str], None]) -> str:
    os.makedirs(models_stt_dir, exist_ok=True)
    zip_path = os.path.join(models_stt_dir, "_vosk_model_download.zip")
    status_cb("Скачиваю модель распознавания речи (~44 МБ)...")
    try:
        with requests.get(VOSK_MODEL_URL, stream=True, timeout=120) as resp:
            resp.raise_for_status()
            total = int(resp.headers.get("Content-Length") or 0)
            done = 0
            last_pct = -10
            with open(zip_path, "wb") as f:
                for chunk in resp.iter_content(chunk_size=256 * 1024):
                    if not chunk:
                        continue
                    f.write(chunk)
                    done += len(chunk)
                    if total:
                        pct = int(done * 100 / total)
                        if pct >= last_pct + 10:
                            last_pct = pct
                            status_cb(f"Скачиваю модель распознавания: {pct}%")
        status_cb("Распаковываю модель распознавания...")
        with zipfile.ZipFile(zip_path) as z:
            for info in z.infolist():
                name = info.filename.replace("\\", "/")
                if name.startswith("/") or ".." in name.split("/"):
                    continue
                z.extract(info, models_stt_dir)
    finally:
        try:
            os.remove(zip_path)
        except Exception:
            pass

    path = find_vosk_model(models_stt_dir)
    if not path:
        raise RuntimeError("Не удалось найти модель Vosk после распаковки.")
    return path


def _load_model(models_stt_dir: str, status_cb: Callable[[str], None]):
    key = os.path.abspath(models_stt_dir)
    with _model_lock:
        cached = _model_cache.get(key)
        if cached is not None:
            return cached
        path = find_vosk_model(models_stt_dir) or _download_model(models_stt_dir, status_cb)
        status_cb("Загружаю модель распознавания...")
        import vosk  # тяжёлый импорт — только при первом использовании

        model = vosk.Model(path)
        _model_cache[key] = model
        return model


def _human_error(exc: BaseException) -> str:
    text = str(exc) or exc.__class__.__name__
    low = text.lower()
    if isinstance(exc, ModuleNotFoundError):
        return (
            "Не установлен пакет для распознавания речи.\n"
            "Нужны: vosk, sounddevice. Установите их командой:\n"
            "python -m pip install vosk sounddevice\n"
            f"Подробности: {text}"
        )
    if "portaudio" in low or "device" in low and "input" in low:
        return (
            "Не удалось открыть микрофон. Проверьте, что он подключён и разрешён "
            "в настройках Windows (Конфиденциальность → Микрофон).\n"
            f"Подробности: {text}"
        )
    return f"Ошибка распознавания речи: {text}"


class SpeechWorker(QThread):
    """Запись с микрофона + оффлайн-распознавание Vosk."""

    status = Signal(str)
    partial = Signal(str)
    done = Signal(str)
    failed = Signal(str)

    def __init__(self, models_stt_dir: str, parent=None):
        super().__init__(parent)
        self.models_stt_dir = models_stt_dir
        self._stop = threading.Event()

    def stop(self) -> None:
        self._stop.set()

    def run(self) -> None:  # noqa: D401
        try:
            import sounddevice as sd
            import vosk

            model = _load_model(self.models_stt_dir, self.status.emit)
            recognizer = vosk.KaldiRecognizer(model, 16000)
            recognizer.SetWords(False)

            self.status.emit("Слушаю... Говорите. Нажмите «Остановить», когда закончите.")
            parts: List[str] = []
            heard = False
            started = time.time()
            last_voice = started

            with sd.RawInputStream(
                samplerate=16000,
                blocksize=4000,
                dtype="int16",
                channels=1,
            ) as stream:
                while not self._stop.is_set():
                    data, _overflowed = stream.read(4000)
                    chunk = bytes(data)
                    if recognizer.AcceptWaveform(chunk):
                        text = json.loads(recognizer.Result()).get("text", "").strip()
                        if text:
                            parts.append(text)
                            heard = True
                            last_voice = time.time()
                    else:
                        partial = json.loads(recognizer.PartialResult()).get("partial", "").strip()
                        if partial:
                            heard = True
                            last_voice = time.time()
                            self.partial.emit(partial)
                    now = time.time()
                    # авто-стоп после ~2 секунд тишины (и не дольше 20 секунд)
                    if heard and now - last_voice > 2.0:
                        break
                    if now - started > 20.0:
                        break

            tail = json.loads(recognizer.FinalResult()).get("text", "").strip()
            if tail and (not parts or parts[-1] != tail):
                parts.append(tail)
            self.done.emit(" ".join(p for p in parts if p).strip())
        except Exception as e:
            self.failed.emit(_human_error(e))
