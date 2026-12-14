# -*- coding: utf-8 -*-
"""Каталог бесплатных TTS-моделей (голосов Piper) и их скачивание из настроек.

Настройки → вкладка «⬇ Скачать голос (TTS)»: список бесплатных голосов
с прямыми ссылками на Hugging Face (репозиторий rhasspy/piper-voices).
Голос сохраняется в `models/tts/piper/` как пара файлов `.onnx` + `.onnx.json`
и сразу появляется в списке моделей Piper на вкладке «TTS (голос)».

Дополнительно можно скачать сам движок Piper (piper.exe, zip с GitHub)
и любой голос по прямой ссылке на `.onnx`.

Все голоса распространяются бесплатно, но у каждого своя лицензия
(см. карточку голоса на Hugging Face — поле `license`/`MODEL_CARD`).
"""

from __future__ import annotations

import os
import re
import shutil
import threading
import time
import zipfile
from dataclasses import dataclass
from typing import List, Optional, Tuple
from urllib.parse import unquote, urlparse

from PySide6.QtCore import QThread, Signal

from .model_catalog import human_size


@dataclass(frozen=True)
class TTSFile:
    subpath: str       # путь относительно models/tts (например piper/ru_RU-irina-medium.onnx)
    url: str           # прямая ссылка
    size_bytes: int    # ожидаемый размер (0 = неизвестен)


@dataclass(frozen=True)
class TTSCatalogModel:
    key: str
    title: str
    engine: str        # "piper" | "piper-exe"
    files: Tuple[TTSFile, ...]
    language: str = ""  # рус. / англ. / ...
    gender: str = ""    # жен. / муж.
    quality: str = ""   # низкое / среднее / высокое
    note: str = ""
    license: str = ""
    # Для zip-архива: куда распаковать относительно models/tts и какой файл
    # считать признаком установки (ищется рекурсивно).
    extract_to: str = ""
    detect_file: str = ""

    @property
    def page_url(self) -> str:
        """Страница голоса на Hugging Face (или источник архива)."""
        marker = "/resolve/"
        if marker in self.files[0].url:
            return self.files[0].url.split(marker, 1)[0]
        try:
            p = urlparse(self.files[0].url)
            return f"{p.scheme}://{p.netloc}{p.path.rsplit('/', 1)[0]}"
        except Exception:
            return self.files[0].url

    @property
    def total_size(self) -> int:
        return sum(int(f.size_bytes or 0) for f in self.files)

    @property
    def main_relpath(self) -> str:
        """Относительный путь главного файла модели (для выбора в настройках)."""
        for f in self.files:
            if f.subpath.lower().endswith(".onnx"):
                return f.subpath.replace("\\", "/")
        return self.files[0].subpath.replace("\\", "/") if self.files else ""


# ---------------------------------------------------------------- catalog

_HF_VOICES = "https://huggingface.co/rhasspy/piper-voices/resolve/main"

PIPER_EXE_URL = ("https://github.com/rhasspy/piper/releases/download/"
                 "2023.11.14-2/piper_windows_amd64.zip")


def _voice_onnx_url(key: str) -> str:
    """`ru_RU-irina-medium` → прямая ссылка на .onnx в репозитории piper-voices."""
    code, rest = key.split("-", 1)
    family = code.split("_", 1)[0]
    name, quality = rest.rsplit("-", 1)
    base = f"{family}/{code}/{name}/{quality}/{key}"
    return f"{_HF_VOICES}/{base}.onnx"


def _piper_voice(key: str, title: str, language: str, gender: str,
                 size_bytes: int, note: str = "") -> TTSCatalogModel:
    url = _voice_onnx_url(key)
    quality = key.rsplit("-", 1)[-1]
    quality_ru = {"x_low": "очень низкое", "low": "низкое",
                  "medium": "среднее", "high": "высокое"}.get(quality, quality)
    return TTSCatalogModel(
        key=key,
        title=title,
        engine="piper",
        files=(
            TTSFile(f"piper/{key}.onnx", url, int(size_bytes)),
            TTSFile(f"piper/{key}.onnx.json", url + ".json", 0),
        ),
        language=language,
        gender=gender,
        quality=quality_ru,
        note=note,
        license="бесплатно (лицензия в карточке голоса)",
    )


PIPER_ENGINE = TTSCatalogModel(
    key="piper-exe",
    title="Движок Piper (piper.exe) — нужен для голосов Piper",
    engine="piper-exe",
    files=(TTSFile("piper/piper_windows_amd64.zip", PIPER_EXE_URL, 22477236),),
    language="—",
    gender="—",
    quality="—",
    note="Сам движок синтеза речи. Скачивается один раз, ~22 МБ, распакуется автоматически.",
    license="MIT",
    extract_to="piper",
    detect_file="piper.exe",
)


# Порядок: сначала русские голоса, затем остальные языки.
TTS_CATALOG: List[TTSCatalogModel] = [
    PIPER_ENGINE,

    # --- Русские голоса (Piper) ---
    _piper_voice("ru_RU-irina-medium", "Ирина — русский женский",
                 "рус.", "жен.", 63221984, "Рекомендуемый женский голос. Чистая русская речь."),
    _piper_voice("ru_RU-denis-medium", "Денис — русский мужской",
                 "рус.", "муж.", 63221984, "Спокойный мужской голос."),
    _piper_voice("ru_RU-dmitri-medium", "Дмитрий — русский мужской",
                 "рус.", "муж.", 63221984, "Мужской голос, размеренная речь."),
    _piper_voice("ru_RU-ruslan-medium", "Руслан — русский мужской",
                 "рус.", "муж.", 63221984, "Мужской голос, чуть ниже тембр."),

    # --- Украинский ---
    _piper_voice("uk_UA-lada-medium", "Лада — украинский женский",
                 "укр.", "жен.", 63221984, "Украинский женский голос."),

    # --- Английский ---
    _piper_voice("en_US-amy-low", "Amy (low) — английский женский",
                 "англ.", "жен.", 63104526, "Лёгкий и быстрый вариант для слабых ПК."),
    _piper_voice("en_US-amy-medium", "Amy — английский женский",
                 "англ.", "жен.", 63221984, "Популярный женский голос (США)."),
    _piper_voice("en_US-lessac-medium", "Lessac — английский женский",
                 "англ.", "жен.", 63201294, "Разборчивый нейтральный голос (США)."),
    _piper_voice("en_US-lessac-high", "Lessac (high) — английский женский",
                 "англ.", "жен.", 113895201, "Повышенное качество, больше размер."),
    _piper_voice("en_US-ryan-high", "Ryan (high) — английский мужской",
                 "англ.", "муж.", 120786792, "Мужской голос высокого качества (США)."),
    _piper_voice("en_GB-alba-medium", "Alba — английский женский (Британия)",
                 "англ.", "жен.", 63221984, "Шотландский акцент, мягкая подача."),
    _piper_voice("en_GB-cori-high", "Cori (high) — английский женский (Британия)",
                 "англ.", "жен.", 114219352, "Британский голос высокого качества."),

    # --- Немецкий ---
    _piper_voice("de_DE-thorsten-medium", "Thorsten — немецкий мужской",
                 "нем.", "муж.", 63221984, "Немецкий мужской голос."),
    _piper_voice("de_DE-thorsten_emotional-medium", "Thorsten Emotional — немецкий (8 эмоций)",
                 "нем.", "муж.", 76766131, "8 вариантов интонации в одном голосе."),

    # --- Французский ---
    _piper_voice("fr_FR-siwis-medium", "Siwis — французский женский",
                 "фр.", "жен.", 63221984, "Французский женский голос."),
    _piper_voice("fr_FR-tom-medium", "Tom — французский мужской",
                 "фр.", "муж.", 63511038, "Французский мужской голос."),

    # --- Испанский ---
    _piper_voice("es_ES-davefx-medium", "DaveFX — испанский мужской (Испания)",
                 "исп.", "муж.", 63221984, "Испанский (европейский) мужской голос."),
    _piper_voice("es_MX-claude-high", "Claude (high) — испанский мужской (Мексика)",
                 "исп.", "муж.", 63122309, "Латиноамериканский вариант, высокое качество."),

    # --- Другие языки ---
    _piper_voice("it_IT-paola-medium", "Paola — итальянский женский",
                 "итал.", "жен.", 63221984, "Итальянский женский голос."),
    _piper_voice("pt_BR-faber-medium", "Faber — португальский мужской (Бразилия)",
                 "порт.", "муж.", 63221984, "Бразильский португальский."),
    _piper_voice("pl_PL-darkman-medium", "Darkman — польский мужской",
                 "польск.", "муж.", 63221984, "Польский мужской голос."),
    _piper_voice("nl_NL-alex-medium", "Alex — нидерландский мужской",
                 "нидерл.", "муж.", 63221984, "Нидерландский мужской голос."),
    _piper_voice("cs_CZ-jirka-medium", "Jirka — чешский мужской",
                 "чеш.", "муж.", 63221984, "Чешский мужской голос."),
    _piper_voice("zh_CN-huayan-medium", "Huayan — китайский женский",
                 "кит.", "жен.", 63201294, "Китайский (мандарин) женский голос."),
    _piper_voice("ja_JP-hi_fi_captain-medium", "Hi-Fi Captain — японский (2 голоса)",
                 "яп.", "—", 76753841, "Два варианта японского голоса."),
    _piper_voice("ko_KR-kss-medium", "KSS — корейский женский",
                 "кор.", "жен.", 63221984, "Корейский женский голос."),
    _piper_voice("kk_KZ-issai-high", "ISSAI (high) — казахский (6 голосов)",
                 "каз.", "—", 127864258, "Казахский, высокое качество, 6 голосов."),
    _piper_voice("hi_IN-pratham-medium", "Pratham — хинди мужской",
                 "хинди", "муж.", 63516050, "Хинди, мужской голос."),
    _piper_voice("ar_JO-kareem-medium", "Kareem — арабский мужской",
                 "араб.", "муж.", 63221984, "Арабский мужской голос."),
]


def find_tts_catalog_model(key: str) -> Optional[TTSCatalogModel]:
    for m in TTS_CATALOG:
        if m.key == key:
            return m
    return None


def tts_model_path(models_dir: str, model: TTSCatalogModel) -> str:
    return os.path.join(models_dir, model.files[0].subpath.replace("/", os.sep))


def _file_done(path: str, expected: int) -> bool:
    try:
        size = os.path.getsize(path)
    except OSError:
        return False
    if expected > 0:
        return size >= int(expected * 0.999)
    return size > 0


def _find_file_named(root: str, filename: str) -> str:
    target = filename.lower()
    for cur, _dirs, files in os.walk(root):
        for name in files:
            if name.lower() == target:
                return os.path.join(cur, name)
    return ""


def find_piper_exe(models_dir: str) -> str:
    return _find_file_named(models_dir, "piper.exe")


def tts_download_state(models_dir: str, model: TTSCatalogModel) -> str:
    """'done' | 'partial' | 'none'."""
    if model.detect_file:
        if _find_file_named(os.path.join(models_dir, model.extract_to or ""), model.detect_file):
            return "done"
    else:
        if all(_file_done(tts_file_path(models_dir, f), f.size_bytes) for f in model.files):
            return "done"

    for f in model.files:
        path = tts_file_path(models_dir, f)
        if os.path.isfile(path + ".part") or os.path.isfile(path):
            return "partial"
    return "none"


def tts_file_path(models_dir: str, tts_file: TTSFile) -> str:
    return os.path.join(models_dir, tts_file.subpath.replace("/", os.sep))


def tts_partial_size(models_dir: str, model: TTSCatalogModel) -> int:
    total = 0
    for f in model.files:
        path = tts_file_path(models_dir, f)
        try:
            total += os.path.getsize(path)
        except OSError:
            pass
        try:
            total += os.path.getsize(path + ".part")
        except OSError:
            pass
    return total


def custom_tts_from_url(url: str) -> Optional[TTSCatalogModel]:
    """Собрать модель из произвольной прямой ссылки на .onnx (Piper)."""
    url = (url or "").strip().replace(" ", "%20")
    if not url:
        return None
    try:
        p = urlparse(url)
    except Exception:
        return None
    if p.scheme not in ("http", "https") or not p.netloc:
        return None
    name = unquote(os.path.basename(p.path)) or "voice.onnx"
    if not name.lower().endswith(".onnx"):
        name += ".onnx"
    name = re.sub(r"[^\w.\-]+", "_", name).strip("_") or "voice.onnx"
    return TTSCatalogModel(
        key="custom",
        title=name,
        engine="piper",
        files=(
            TTSFile(f"piper/{name}", url, 0),
            TTSFile(f"piper/{name}.json", url + ".json", 0),
        ),
        language="",
        gender="",
        quality="",
        note="Скачано по вашей ссылке. Файл .onnx.json скачивается автоматически.",
        license="уточните у автора голоса",
    )


# ---------------------------------------------------------------- download

class TTSDownloadWorker(QThread):
    """Скачивание голоса TTS (несколько файлов) в фоне с докачкой и прогрессом."""

    progress = Signal(int, int, float)   # скачано байт, всего байт (0 = ?), байт/с
    status = Signal(str)
    ok = Signal(str)                     # относительный путь главного файла ("" для движка)
    fail = Signal(str)

    def __init__(self, model: TTSCatalogModel, models_dir: str, parent=None,
                 force: bool = False):
        super().__init__(parent)
        self.model = model
        self.models_dir = models_dir
        self.force = bool(force)
        self._stop = threading.Event()
        # общий прогресс по всем файлам модели
        self._known_total = sum(int(f.size_bytes or 0) for f in model.files)
        self._done_base = 0
        self._t0 = 0.0

    def cancel(self):
        self._stop.set()

    def run(self):  # noqa: C901 — линейный сценарий скачивания
        try:
            self._run()
        except Exception as e:  # noqa: BLE001 — текст показываем пользователю
            if self._stop.is_set():
                self.fail.emit("Скачивание отменено. Скачанная часть сохранена — "
                               "при следующей попытке докачается.")
            else:
                self.fail.emit(str(e) or e.__class__.__name__)

    def _run(self):
        import requests  # локальная зависимость проекта

        os.makedirs(self.models_dir, exist_ok=True)
        self._t0 = time.time()

        if self.model.detect_file:
            self._run_engine(requests)
            return

        for tts_file in self.model.files:
            if self._stop.is_set():
                return
            final = tts_file_path(self.models_dir, tts_file)
            if not self.force and _file_done(final, tts_file.size_bytes):
                self._done_base += max(int(tts_file.size_bytes or 0), os.path.getsize(final))
                continue
            self._download_file(requests, tts_file, final)
            self._done_base += os.path.getsize(final)
            if self._stop.is_set():
                return

        self.progress.emit(self._final_done(), max(self._known_total, self._final_done()), 0.0)
        self.status.emit("Готово.")
        self.ok.emit(self.model.main_relpath)

    def _final_done(self) -> int:
        total = 0
        for f in self.model.files:
            try:
                total += os.path.getsize(tts_file_path(self.models_dir, f))
            except OSError:
                pass
        return total

    def _run_engine(self, requests):
        """Скачать и распаковать архив движка (piper.exe)."""
        existing = _find_file_named(os.path.join(self.models_dir, self.model.extract_to or ""),
                                    self.model.detect_file)
        if existing:
            self.status.emit("Движок уже установлен.")
            self.ok.emit("")
            return

        tts_file = self.model.files[0]
        final = tts_file_path(self.models_dir, tts_file)
        if not _file_done(final, tts_file.size_bytes):
            self._download_file(requests, tts_file, final)
        if self._stop.is_set():
            return

        self.status.emit("Распаковываю движок...")
        target = os.path.join(self.models_dir, self.model.extract_to or "piper")
        os.makedirs(target, exist_ok=True)
        try:
            with zipfile.ZipFile(final) as z:
                root = target
                for member in z.infolist():
                    name = member.filename
                    # защита от выхода за пределы папки (zip-slip)
                    dest = os.path.abspath(os.path.join(root, name))
                    if not dest.startswith(os.path.abspath(root)):
                        continue
                    z.extract(member, root)
        except zipfile.BadZipFile as e:
            raise RuntimeError(
                "Архив движка повреждён. Удалите файл "
                f"{os.path.basename(final)} и попробуйте снова."
            ) from e

        if not _find_file_named(target, self.model.detect_file):
            raise RuntimeError(
                "После распаковки piper.exe не найден. "
                "Скачайте архив вручную со страницы Piper и распакуйте в models/tts/piper/."
            )
        self.status.emit("Движок установлен.")
        self.ok.emit("")

    def _download_file(self, requests, tts_file: TTSFile, final: str):
        os.makedirs(os.path.dirname(final), exist_ok=True)
        part = final + ".part"
        expected = int(tts_file.size_bytes or 0)

        # Битый .part больше ожидаемого — начинаем заново.
        have = os.path.getsize(part) if os.path.isfile(part) else 0
        if expected > 0 and have > expected:
            have = 0
            try:
                os.remove(part)
            except OSError:
                pass

        # Проверка свободного места (для самого большого файла модели).
        try:
            free = shutil.disk_usage(os.path.dirname(final)).free
            need = max(0, expected - have) if expected > 0 else 0
            if need and free < need + 100 * 1024 * 1024:
                raise RuntimeError(
                    f"Недостаточно места на диске: нужно {human_size(need)}, "
                    f"свободно {human_size(free)}."
                )
        except OSError:
            pass

        headers = {
            "User-Agent": "MoeAI-RU/2.0 (TTS voice downloader)",
            "Accept": "application/octet-stream,*/*",
        }
        if have:
            headers["Range"] = f"bytes={have}-"
            self.status.emit(f"Докачиваю {os.path.basename(final)} с {human_size(have)}...")
        else:
            self.status.emit(f"Скачиваю {os.path.basename(final)}...")

        timeout = (20, 90)
        try:
            resp = requests.get(tts_file.url, headers=headers, stream=True,
                                timeout=timeout, allow_redirects=True)
        except requests.exceptions.RequestException as e:
            raise RuntimeError(f"Не удалось подключиться к серверу: {e}") from e

        with resp:
            code = resp.status_code
            if code == 416 and have and expected and have >= expected:
                os.replace(part, final)
                self.progress.emit(self._known_total, self._known_total, 0.0)
                return
            if code not in (200, 206):
                hint = ""
                if code in (401, 403):
                    hint = ("\nСервер требует входа или доступ ограничен. "
                            "Откройте страницу голоса в браузере и скачайте вручную.")
                elif code == 404:
                    hint = "\nСсылка устарела — возможно, файл переименован на Hugging Face."
                raise RuntimeError(f"Сервер вернул ошибку HTTP {code}.{hint}")

            ctype = (resp.headers.get("Content-Type") or "").lower()
            if "text/html" in ctype or "application/json" in ctype:
                raise RuntimeError(
                    "Сервер вернул не файл голоса, а страницу/ошибку.\n"
                    "Проверьте ссылку или скачайте голос через браузер."
                )

            if code == 206:
                crange = resp.headers.get("Content-Range") or ""
                m = re.search(r"/(\d+)\s*$", crange)
                if m:
                    total = int(m.group(1))
                    if expected <= 0:
                        expected = total
                        self._known_total += total
                else:
                    total = have + int(resp.headers.get("Content-Length") or 0)
                mode = "ab"
                done = have
            else:
                mode = "wb"
                done = 0
                total = expected or int(resp.headers.get("Content-Length") or 0)
                if expected <= 0 and total:
                    self._known_total += total
                    expected = total
                if have:
                    self.status.emit("Сервер не поддерживает докачку — начинаю заново.")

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
                            overall = self._done_base + done
                            speed = overall / max(0.001, now - self._t0)
                            self.progress.emit(overall, self._known_total, speed)
            except requests.exceptions.RequestException as e:
                raise RuntimeError(
                    f"Связь с сервером прервалась: {e}\n"
                    "Повторите скачивание — оно продолжится с того же места."
                ) from e

        actual = os.path.getsize(part) if os.path.isfile(part) else 0
        if expected > 0 and actual < int(expected * 0.999):
            raise RuntimeError(
                f"Скачивание прервалось: получено {human_size(actual)} из "
                f"{human_size(expected)}. Повторите — файл докачается."
            )
        os.replace(part, final)
