# -*- coding: utf-8 -*-
"""Каталог бесплатных GGUF-моделей и их скачивание прямо из настроек.

Настройки → вкладка «Скачать LLM»: список проверенных бесплатных моделей
с прямыми ссылками на Hugging Face. Модель скачивается в `models/llm/`,
поддерживается докачка (файл `.part`), после скачивания модель сразу
появляется в списке локальных моделей.

Все модели распространяются бесплатно, но у каждой своя лицензия
(см. поле `license` и страницу модели на Hugging Face).
"""

from __future__ import annotations

import os
import re
import shutil
import threading
import time
from dataclasses import dataclass
from typing import List, Optional
from urllib.parse import unquote, urlparse

from PySide6.QtCore import QThread, Signal


@dataclass(frozen=True)
class CatalogModel:
    key: str            # короткий идентификатор
    title: str          # отображаемое название
    filename: str       # имя файла в models/llm
    url: str            # прямая ссылка на .gguf
    size_bytes: int     # ожидаемый размер (0 = неизвестен)
    params: str = ""    # число параметров
    ram: str = ""       # сколько примерно нужно ОЗУ
    language: str = ""  # языки
    note: str = ""      # короткое описание
    license: str = ""   # лицензия

    @property
    def page_url(self) -> str:
        """Страница модели на Hugging Face (без /resolve/main/...)."""
        marker = "/resolve/"
        if marker in self.url:
            return self.url.split(marker, 1)[0]
        # запасной вариант — корень сайта
        try:
            p = urlparse(self.url)
            return f"{p.scheme}://{p.netloc}"
        except Exception:
            return self.url


def human_size(n: int) -> str:
    if n <= 0:
        return "?"
    v = float(n)
    for unit in ("Б", "КБ", "МБ", "ГБ", "ТБ"):
        if v < 1024 or unit == "ТБ":
            if unit == "Б":
                return f"{int(v)} {unit}"
            return f"{v:.1f} {unit}"
        v /= 1024
    return f"{v:.1f} ТБ"


_HF = "https://huggingface.co"


def _hf(repo: str, filename: str) -> str:
    return f"{_HF}/{repo}/resolve/main/{filename}"


# Список отсортирован по размеру (от лёгких к тяжёлым).
CATALOG: List[CatalogModel] = [
    CatalogModel(
        key="qwen2.5-0.5b",
        title="Qwen2.5 0.5B Instruct",
        filename="Qwen2.5-0.5B-Instruct-Q4_K_M.gguf",
        url=_hf("bartowski/Qwen2.5-0.5B-Instruct-GGUF",
                "Qwen2.5-0.5B-Instruct-Q4_K_M.gguf"),
        size_bytes=397808192,
        params="0.5B", ram="~1 ГБ", language="рус./англ.",
        note="Самая лёгкая и быстрая. Для слабых ПК; ответы простые.",
        license="Apache-2.0",
    ),
    CatalogModel(
        key="llama3.2-1b",
        title="Llama 3.2 1B Instruct",
        filename="Llama-3.2-1B-Instruct-Q4_K_M.gguf",
        url=_hf("bartowski/Llama-3.2-1B-Instruct-GGUF",
                "Llama-3.2-1B-Instruct-Q4_K_M.gguf"),
        size_bytes=807694464,
        params="1B", ram="~1.5 ГБ", language="англ. (рус. слабее)",
        note="Очень быстрая, хорошо держит диалог на английском.",
        license="Llama 3.2 Community License",
    ),
    CatalogModel(
        key="qwen2.5-1.5b",
        title="Qwen2.5 1.5B Instruct",
        filename="Qwen2.5-1.5B-Instruct-Q4_K_M.gguf",
        url=_hf("bartowski/Qwen2.5-1.5B-Instruct-GGUF",
                "Qwen2.5-1.5B-Instruct-Q4_K_M.gguf"),
        size_bytes=986048768,
        params="1.5B", ram="~2 ГБ", language="рус./англ.",
        note="Рекомендуется для начала: быстрая и понимает русский.",
        license="Apache-2.0",
    ),
    CatalogModel(
        key="smollm2-1.7b",
        title="SmolLM2 1.7B Instruct",
        filename="SmolLM2-1.7B-Instruct-Q4_K_M.gguf",
        url=_hf("QuantFactory/SmolLM2-1.7B-Instruct-GGUF",
                "SmolLM2-1.7B-Instruct.Q4_K_M.gguf"),
        size_bytes=1055609536,
        params="1.7B", ram="~2 ГБ", language="англ. (рус. слабее)",
        note="Компактная модель для простых диалогов и подсказок.",
        license="Apache-2.0",
    ),
    CatalogModel(
        key="gemma2-2b",
        title="Gemma 2 2B Instruct",
        filename="gemma-2-2b-it-Q4_K_M.gguf",
        url=_hf("bartowski/gemma-2-2b-it-GGUF",
                "gemma-2-2b-it-Q4_K_M.gguf"),
        size_bytes=1708582752,
        params="2B", ram="~3 ГБ", language="рус./англ.",
        note="Аккуратные ответы, приятный стиль; русский средний.",
        license="Gemma Terms of Use",
    ),
    CatalogModel(
        key="qwen2.5-3b",
        title="Qwen2.5 3B Instruct",
        filename="Qwen2.5-3B-Instruct-Q4_K_M.gguf",
        url=_hf("bartowski/Qwen2.5-3B-Instruct-GGUF",
                "Qwen2.5-3B-Instruct-Q4_K_M.gguf"),
        size_bytes=1929903264,
        params="3B", ram="~3.5 ГБ", language="рус./англ.",
        note="Лучший баланс качества и скорости для обычного ПК.",
        license="Apache-2.0",
    ),
    CatalogModel(
        key="llama3.2-3b",
        title="Llama 3.2 3B Instruct",
        filename="Llama-3.2-3B-Instruct-Q4_K_M.gguf",
        url=_hf("bartowski/Llama-3.2-3B-Instruct-GGUF",
                "Llama-3.2-3B-Instruct-Q4_K_M.gguf"),
        size_bytes=2019377696,
        params="3B", ram="~3.5 ГБ", language="англ. (рус. средне)",
        note="Быстрая и универсальная, хороша для чата.",
        license="Llama 3.2 Community License",
    ),
    CatalogModel(
        key="phi3.5-mini",
        title="Phi-3.5 mini Instruct",
        filename="Phi-3.5-mini-instruct-Q4_K_M.gguf",
        url=_hf("bartowski/Phi-3.5-mini-instruct-GGUF",
                "Phi-3.5-mini-instruct-Q4_K_M.gguf"),
        size_bytes=2393232672,
        params="3.8B", ram="~4 ГБ", language="рус./англ.",
        note="Умная для своего размера, хорошо рассуждает.",
        license="MIT",
    ),
    CatalogModel(
        key="mistral-7b",
        title="Mistral 7B Instruct v0.3",
        filename="Mistral-7B-Instruct-v0.3-Q4_K_M.gguf",
        url=_hf("bartowski/Mistral-7B-Instruct-v0.3-GGUF",
                "Mistral-7B-Instruct-v0.3-Q4_K_M.gguf"),
        size_bytes=4372812000,
        params="7B", ram="~6 ГБ", language="рус./англ.",
        note="Классическая модель 7B, стабильные ответы.",
        license="Apache-2.0",
    ),
    CatalogModel(
        key="qwen2.5-7b",
        title="Qwen2.5 7B Instruct",
        filename="Qwen2.5-7B-Instruct-Q4_K_M.gguf",
        url=_hf("bartowski/Qwen2.5-7B-Instruct-GGUF",
                "Qwen2.5-7B-Instruct-Q4_K_M.gguf"),
        size_bytes=4683074240,
        params="7B", ram="~7 ГБ", language="рус./англ.",
        note="Заметно умнее 3B, отличный русский. Нужен ПК помощнее.",
        license="Apache-2.0",
    ),
    CatalogModel(
        key="deepseek-r1-7b",
        title="DeepSeek-R1 Distill Qwen 7B",
        filename="DeepSeek-R1-Distill-Qwen-7B-Q4_K_M.gguf",
        url=_hf("bartowski/DeepSeek-R1-Distill-Qwen-7B-GGUF",
                "DeepSeek-R1-Distill-Qwen-7B-Q4_K_M.gguf"),
        size_bytes=4683073504,
        params="7B", ram="~7 ГБ", language="рус./англ.",
        note="Модель «рассуждающая»: думает пошагово перед ответом.",
        license="MIT",
    ),
    CatalogModel(
        key="saiga-llama3-8b",
        title="Saiga Llama3 8B (русская)",
        filename="saiga_llama3_8b-Q4_K.gguf",
        url=_hf("IlyaGusev/saiga_llama3_8b_gguf", "model-q4_K.gguf"),
        size_bytes=4920734016,
        params="8B", ram="~7 ГБ", language="рус./англ.",
        note="Русскоязычная модель (Saiga) — хорошо говорит по-русски.",
        license="Llama 3 Community License",
    ),
    CatalogModel(
        key="gemma2-9b",
        title="Gemma 2 9B Instruct",
        filename="gemma-2-9b-it-Q4_K_M.gguf",
        url=_hf("bartowski/gemma-2-9b-it-GGUF",
                "gemma-2-9b-it-Q4_K_M.gguf"),
        size_bytes=5761057728,
        params="9B", ram="~8 ГБ", language="рус./англ.",
        note="Высокое качество текста, нужен ПК с 8+ ГБ ОЗУ.",
        license="Gemma Terms of Use",
    ),
    CatalogModel(
        key="vikhr-nemo-12b",
        title="Vikhr-Nemo 12B (русская)",
        filename="Vikhr-Nemo-12B-Instruct-R-21-09-24-Q4_K_M.gguf",
        url=_hf("bartowski/Vikhr-Nemo-12B-Instruct-R-21-09-24-GGUF",
                "Vikhr-Nemo-12B-Instruct-R-21-09-24-Q4_K_M.gguf"),
        size_bytes=7477218976,
        params="12B", ram="~12 ГБ", language="рус./англ.",
        note="Самая сильная русская модель в списке. Нужен мощный ПК.",
        license="Apache-2.0",
    ),
]


def find_catalog_model(key: str) -> Optional[CatalogModel]:
    for m in CATALOG:
        if m.key == key:
            return m
    return None


def model_path(models_dir: str, model: CatalogModel) -> str:
    return os.path.join(models_dir, model.filename)


def download_state(models_dir: str, model: CatalogModel) -> str:
    """'done' | 'partial' | 'broken' | 'none'."""
    final = model_path(models_dir, model)
    try:
        sz = os.path.getsize(final)
    except OSError:
        sz = -1
    if sz >= 0:
        if model.size_bytes <= 0:
            return "done"
        if sz >= int(model.size_bytes * 0.999):
            return "done"
        return "broken"
    if os.path.exists(final + ".part"):
        return "partial"
    return "none"


def partial_size(models_dir: str, model: CatalogModel) -> int:
    try:
        return os.path.getsize(model_path(models_dir, model) + ".part")
    except OSError:
        return 0


def custom_model_from_url(url: str) -> Optional[CatalogModel]:
    """Собрать модель из произвольной прямой ссылки на .gguf."""
    url = (url or "").strip()
    if not url:
        return None
    try:
        p = urlparse(url)
    except Exception:
        return None
    if p.scheme not in ("http", "https") or not p.netloc:
        return None
    name = unquote(os.path.basename(p.path)) or "model.gguf"
    if not name.lower().endswith(".gguf"):
        name += ".gguf"
    name = re.sub(r"[^\w.\-а-яА-ЯёЁ ]+", "_", name).strip() or "model.gguf"
    return CatalogModel(
        key="custom",
        title=name,
        filename=name,
        url=url,
        size_bytes=0,
        params="", ram="", language="",
        note="Скачано по вашей ссылке.",
        license="уточните на сайте автора",
    )


class ModelDownloadWorker(QThread):
    """Скачивание GGUF-модели в фоне с докачкой и прогрессом."""

    progress = Signal(int, int, float)   # скачано байт, всего байт (0 = ?), байт/с
    status = Signal(str)
    ok = Signal(str)                     # путь к готовому файлу
    fail = Signal(str)

    def __init__(self, model: CatalogModel, models_dir: str, parent=None):
        super().__init__(parent)
        self.model = model
        self.models_dir = models_dir
        self._stop = threading.Event()

    def cancel(self):
        self._stop.set()

    def run(self):  # noqa: C901 — линейный сценарий скачивания
        try:
            self._run()
        except Exception as e:  # noqa: BLE001 — показываем текст пользователю
            if self._stop.is_set():
                self.fail.emit("Скачивание отменено. Скачанная часть сохранена — "
                               "при следующей попытке докачается.")
            else:
                self.fail.emit(str(e) or e.__class__.__name__)

    def _run(self):
        import requests  # локальная зависимость проекта

        os.makedirs(self.models_dir, exist_ok=True)
        model = self.model
        final = model_path(self.models_dir, model)
        part = final + ".part"
        expected = int(model.size_bytes or 0)

        # Уже скачано полностью?
        if os.path.isfile(final):
            sz = os.path.getsize(final)
            if expected <= 0 or sz >= int(expected * 0.999):
                self.status.emit("Модель уже скачана.")
                self.ok.emit(final)
                return
            raise RuntimeError(
                f"Файл «{os.path.basename(final)}» уже существует, но его размер "
                f"({human_size(sz)}) не совпадает с ожидаемым ({human_size(expected)}).\n"
                "Удалите или переименуйте этот файл и попробуйте снова."
            )

        have = os.path.getsize(part) if os.path.isfile(part) else 0
        if expected > 0 and have > expected:
            # битый .part — начинаем заново
            have = 0
            try:
                os.remove(part)
            except OSError:
                pass

        # Проверка свободного места
        try:
            free = shutil.disk_usage(self.models_dir).free
            need = max(0, expected - have) if expected > 0 else 0
            if need and free < need + 100 * 1024 * 1024:
                raise RuntimeError(
                    f"Недостаточно места на диске: нужно {human_size(need)}, "
                    f"свободно {human_size(free)}."
                )
        except OSError:
            pass

        headers = {
            "User-Agent": "MoeAI-RU/2.0 (GGUF model downloader)",
            "Accept": "application/octet-stream,*/*",
        }
        if have:
            headers["Range"] = f"bytes={have}-"
            self.status.emit(f"Докачиваю модель с {human_size(have)}...")
        else:
            self.status.emit("Подключаюсь к серверу...")

        timeout = (20, 90)
        try:
            resp = requests.get(model.url, headers=headers, stream=True,
                                timeout=timeout, allow_redirects=True)
        except requests.exceptions.RequestException as e:
            raise RuntimeError(f"Не удалось подключиться к серверу: {e}") from e

        with resp:
            code = resp.status_code
            if code == 416 and have and expected and have >= expected:
                # Уже всё скачано — просто переименуем.
                os.replace(part, final)
                self.ok.emit(final)
                return
            if code not in (200, 206):
                hint = ""
                if code in (401, 403):
                    hint = ("\nСервер требует входа или доступ ограничен. "
                            "Откройте страницу модели в браузере и скачайте вручную.")
                elif code == 404:
                    hint = "\nСсылка устарела — возможно, файл переименован на Hugging Face."
                raise RuntimeError(f"Сервер вернул ошибку HTTP {code}.{hint}")

            ctype = (resp.headers.get("Content-Type") or "").lower()
            if "text/html" in ctype or "application/json" in ctype:
                raise RuntimeError(
                    "Сервер вернул не файл модели, а страницу/ошибку.\n"
                    "Проверьте ссылку или скачайте модель через браузер."
                )

            if code == 206:
                crange = resp.headers.get("Content-Range") or ""
                m = re.search(r"/(\d+)\s*$", crange)
                if m:
                    total = int(m.group(1))
                    if expected <= 0:
                        expected = total
                else:
                    total = have + int(resp.headers.get("Content-Length") or 0)
                mode = "ab"
                done = have
            else:
                # сервер не поддержал докачку — качаем с нуля
                mode = "wb"
                done = 0
                total = expected or int(resp.headers.get("Content-Length") or 0)
                if have:
                    self.status.emit("Сервер не поддерживает докачку — начинаю заново.")

            self.status.emit("Скачиваю модель...")
            t0 = time.time()
            last_emit = 0.0
            chunk_size = 1024 * 512
            try:
                with open(part, mode) as f:
                    for chunk in resp.iter_content(chunk_size=chunk_size):
                        if self._stop.is_set():
                            f.flush()
                            return
                        if not chunk:
                            continue
                        f.write(chunk)
                        done += len(chunk)
                        now = time.time()
                        if now - last_emit >= 0.4:
                            last_emit = now
                            speed = done / max(0.001, now - t0)
                            self.progress.emit(done, total, speed)
            except requests.exceptions.RequestException as e:
                raise RuntimeError(
                    f"Связь с сервером прервалась: {e}\n"
                    "Повторите скачивание — оно продолжится с того же места."
                ) from e

        self.progress.emit(done, total, 0.0)
        actual = os.path.getsize(part) if os.path.isfile(part) else 0
        if expected > 0 and actual < int(expected * 0.999):
            raise RuntimeError(
                f"Скачивание прервалось: получено {human_size(actual)} из "
                f"{human_size(expected)}. Повторите — файл докачается."
            )
        os.replace(part, final)
        self.status.emit("Готово.")
        self.ok.emit(final)
