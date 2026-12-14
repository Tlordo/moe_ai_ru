# -*- coding: utf-8 -*-
"""Проверка состояния движков TTS: что работает, а что нет.

Используется в окне настроек, чтобы статус был виден сразу,
без захода в папку models/tts.

Статусы:
  ok      — работает прямо сейчас;
  partial — установлен частично (не хватает модели/пакета);
  missing — не установлен или не настроен.
"""

from __future__ import annotations

import importlib.util
import os
from dataclasses import dataclass, field
from typing import List, Optional

STATE_OK = "ok"
STATE_PARTIAL = "partial"
STATE_MISSING = "missing"
STATE_ERROR = "error"

STATE_LABELS = {
    STATE_OK: "РАБОТАЕТ",
    STATE_PARTIAL: "НЕ ГОТОВ",
    STATE_MISSING: "НЕ УСТАНОВЛЕН",
    STATE_ERROR: "НЕ ОТВЕЧАЕТ",
}


@dataclass
class TTSStatus:
    engine: str
    title: str
    state: str
    details: List[str] = field(default_factory=list)
    hint: str = ""
    is_active: bool = False

    @property
    def label(self) -> str:
        return STATE_LABELS.get(self.state, self.state)


def _walk_files(root: str, suffix: str) -> List[str]:
    out: List[str] = []
    if not root or not os.path.isdir(root):
        return out
    suffix = suffix.lower()
    for cur, _dirs, files in os.walk(root):
        for name in files:
            if name.lower().endswith(suffix):
                out.append(os.path.join(cur, name))
    return out


def _find_file_named(root: str, filename: str) -> List[str]:
    out: List[str] = []
    if not root or not os.path.isdir(root):
        return out
    target = filename.lower()
    for cur, _dirs, files in os.walk(root):
        for name in files:
            if name.lower() == target:
                out.append(os.path.join(cur, name))
    return out


def _has_module(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except Exception:
        return False


def _is_russian_voice(name: str) -> bool:
    low = (name or "").lower()
    return any(k in low for k in ("russia", "russian", "irina", "pavel", "elena", "рус"))


def _size_mb(path: str) -> str:
    try:
        n = os.path.getsize(path)
    except OSError:
        return "?"
    if n >= 1024 * 1024:
        return f"{n / (1024 * 1024):.1f} МБ"
    if n >= 1024:
        return f"{n / 1024:.0f} КБ"
    return f"{n} Б"


def _check_sapi(sapi_voices: Optional[List[str]]) -> TTSStatus:
    voices = list(sapi_voices or [])
    if sapi_voices is None:
        try:
            from .tts import list_sapi_voices
            voices = list_sapi_voices()
        except Exception:
            voices = []

    ru = [v for v in voices if _is_russian_voice(v)]
    details = [f"Всего голосов Windows: {len(voices)}"]
    if ru:
        details.append("Русские: " + ", ".join(ru[:3]))
        state = STATE_OK
        hint = "Работает сразу, без скачивания и интернета."
    elif voices:
        details.append("Русский голос не найден (есть только другие языки)")
        state = STATE_PARTIAL
        hint = "Можно выбрать любой голос, но для русского лучше добавить русский SAPI-голос."
    else:
        details.append("Голоса Windows (SAPI) не найдены")
        state = STATE_MISSING
        hint = "SAPI недоступен. Обычно это значит, что отключена служба System.Speech."
    return TTSStatus("sapi", "Голос Windows (SAPI)", state, details, hint)


def _check_piper(cfg, models_dir: str) -> TTSStatus:
    exe_cfg = ""
    if cfg is not None:
        exe_cfg = str(cfg.get("tts", "piper_exe", default="") or "").strip()

    exe_path = ""
    if exe_cfg and os.path.isfile(exe_cfg):
        exe_path = exe_cfg
    else:
        found = _find_file_named(models_dir, "piper.exe")
        exe_path = found[0] if found else ""

    onnx_all = [p for p in _walk_files(models_dir, ".onnx") if not p.lower().endswith(".onnx.json")]
    ready: List[str] = []
    no_cfg: List[str] = []
    tiny: List[str] = []
    for p in onnx_all:
        try:
            size = os.path.getsize(p)
        except OSError:
            size = 0
        if size < 1024:
            tiny.append(p)
        elif os.path.isfile(p + ".json") or os.path.isfile(p + ".onnx.json"):
            ready.append(p)
        else:
            no_cfg.append(p)

    exe_ok = bool(exe_path and os.path.isfile(exe_path))
    if exe_ok and ready:
        state = STATE_OK
        hint = ""
    elif exe_ok or onnx_all or exe_cfg:
        state = STATE_PARTIAL
        if tiny:
            hint = "Файл модели .onnx пустой/недокачан. Скачайте модель до конца (см. models/tts/piper/)."
        else:
            hint = "Нужны piper.exe и модель .onnx вместе с файлом .onnx.json в папке models/tts/piper/."
    else:
        state = STATE_MISSING
        hint = (
            "Скачайте Piper (piper.exe) и русскую модель .onnx + .onnx.json в models/tts/piper/ "
            "или откройте вкладку «⬇ Скачать голос (TTS)» — там всё скачивается в один клик."
        )

    details = [
        "piper.exe: " + ("найден" if exe_ok else ("указан, но файла нет" if exe_cfg else "НЕТ")),
        f"Модели .onnx: {len(onnx_all)} (готовы: {len(ready)})",
    ]
    if ready:
        details.append("Готовые модели: " + ", ".join(
            f"{os.path.basename(p)} ({_size_mb(p)})" for p in ready[:3]
        ))
    if no_cfg:
        details.append("Без .json (не запустятся): " + ", ".join(os.path.basename(p) for p in no_cfg[:3]))
    if tiny:
        details.append("Пустые/недокачанные: " + ", ".join(os.path.basename(p) for p in tiny[:3]))
    return TTSStatus("piper", "Piper (локальная .onnx-модель)", state, details, hint)


def _check_silero(models_dir: str) -> TTSStatus:
    has_torch = _has_module("torch")
    pts = _walk_files(models_dir, ".pt") + _walk_files(models_dir, ".pth")
    if has_torch and pts:
        state = STATE_OK
        hint = ""
    elif has_torch or pts:
        state = STATE_PARTIAL
        hint = "Нужны и пакет torch, и модель .pt (например v3_1_ru.pt) в models/tts/silero_ru/."
    else:
        state = STATE_MISSING
        hint = "Установите torch и положите модель .pt в models/tts/silero_ru/."
    details = [
        "Пакет torch: " + ("установлен" if has_torch else "НЕТ"),
        f"Модели .pt: {len(pts)}",
    ]
    if pts:
        details.append("Найдено: " + ", ".join(os.path.basename(p) for p in pts[:3]))
    return TTSStatus("silero", "Silero (локальная модель, нужен torch)", state, details, hint)


def _check_external(cfg, check: bool = False) -> TTSStatus:
    url = ""
    if cfg is not None:
        url = str(cfg.get("tts", "external_url", default="") or "").strip()
    if not url:
        return TTSStatus(
            "external", "Внешний HTTP TTS-сервер", STATE_MISSING,
            ["Адрес TTS-сервера не указан"],
            "Укажите URL внешнего TTS-сервера в поле ниже.",
        )
    if not check:
        return TTSStatus(
            "external", "Внешний HTTP TTS-сервер", STATE_PARTIAL,
            [f"Адрес: {url}", "Доступность сервера автоматически не проверяется"],
            "Нажмите «Проверить ещё раз», чтобы проверить связь с сервером.",
        )
    try:
        import requests
        r = requests.get(url, timeout=3)
        state = STATE_OK
        details = [f"Адрес: {url}", f"Сервер ответил: HTTP {r.status_code}"]
        hint = ""
    except Exception as e:
        state = STATE_ERROR
        low = str(e).lower()
        if "connection refused" in low or "newconnectionerror" in low or "max retries" in low:
            short = "сервер не запущен или недоступен по этому адресу"
        elif "timed out" in low or "timeout" in low:
            short = "превышено время ожидания ответа"
        else:
            short = (str(e).splitlines() or [""])[0][:120]
        details = [f"Адрес: {url}", "Сервер не ответил: " + short]
        hint = "Проверьте, что TTS-сервер запущен, и адрес указан верно."
    return TTSStatus("external", "Внешний HTTP TTS-сервер", state, details, hint)


def detect_tts_status(models_tts_dir: str, cfg=None, sapi_voices: Optional[List[str]] = None,
                      check_external: bool = False) -> List[TTSStatus]:
    """Проверить все движки TTS и вернуть их статусы.

    sapi_voices можно передать, если список голосов Windows уже получен
    (чтобы не запускать PowerShell повторно).
    check_external=True дополнительно пингует внешний TTS-сервер (может занять до 3 сек).
    """
    active = ""
    if cfg is not None:
        active = str(cfg.get("tts", "engine", default="sapi") or "").strip().lower()
    statuses = [
        _check_sapi(sapi_voices),
        _check_piper(cfg, models_tts_dir),
        _check_silero(models_tts_dir),
        _check_external(cfg, check=check_external),
    ]
    for st in statuses:
        st.is_active = st.engine == active
    return statuses
