# -*- coding: utf-8 -*-
"""Сканирование папок с моделями LLM и TTS.

Позволяет добавлять модели простым копированием файлов в папки:
  models/llm/  — модели LLM (GGUF и др.)
  models/tts/  — модели/голоса TTS (Piper .onnx, Silero и др.)
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import List, Optional


@dataclass
class ModelInfo:
    name: str           # отображаемое имя
    path: str           # полный путь
    kind: str           # "llm-gguf" | "llm-folder" | "tts-piper" | "tts-onnx" | "tts-silero" | "tts-other"
    size_bytes: int = 0
    note: str = ""


def _size_str(n: int) -> str:
    if n <= 0:
        return ""
    v = float(n)
    for unit in ("Б", "КБ", "МБ", "ГБ"):
        if v < 1024:
            if unit == "Б":
                return f"{int(v)} {unit}"
            return f"{v:.1f} {unit}"
        v /= 1024
    return f"{v:.2f} ГБ"


def _file_size(path: str) -> int:
    try:
        return os.path.getsize(path)
    except Exception:
        return 0


def scan_llm_models(models_dir: str) -> List[ModelInfo]:
    """Найти модели LLM в папке."""
    out: List[ModelInfo] = []
    if not os.path.isdir(models_dir):
        return out
    for name in sorted(os.listdir(models_dir)):
        full = os.path.join(models_dir, name)
        if name.lower() in ("readme.txt", "readme.md"):
            continue
        if os.path.isfile(full):
            low = name.lower()
            if low.endswith(".gguf"):
                sz = _file_size(full)
                out.append(ModelInfo(
                    name=name,
                    path=full,
                    kind="llm-gguf",
                    size_bytes=sz,
                    note=f"GGUF, {_size_str(sz)}",
                ))
            elif low.endswith((".bin", ".safetensors", ".pt")):
                sz = _file_size(full)
                out.append(ModelInfo(
                    name=name,
                    path=full,
                    kind="llm-file",
                    size_bytes=sz,
                    note=f"Файл модели, {_size_str(sz)}",
                ))
        elif os.path.isdir(full):
            # папка с моделью (например распакованная HF-модель)
            has_config = os.path.exists(os.path.join(full, "config.json"))
            ggufs = [f for f in os.listdir(full) if f.lower().endswith(".gguf")]
            note_parts = []
            if ggufs:
                note_parts.append(f"GGUF: {len(ggufs)} шт.")
            if has_config:
                note_parts.append("config.json")
            out.append(ModelInfo(
                name=name + "/",
                path=full,
                kind="llm-folder",
                size_bytes=0,
                note=", ".join(note_parts) if note_parts else "Папка модели",
            ))
    return out


# Человекочитаемые имена известных голосов и их пол.
_KNOWN_VOICES = {
    "irina": ("Ирина", "жен."),
    "elena": ("Елена", "жен."),
    "anna": ("Анна", "жен."),
    "natasha": ("Наташа", "жен."),
    "baya": ("Бая", "жен."),
    "kseniya": ("Ксения", "жен."),
    "xenia": ("Ксения", "жен."),
    "denis": ("Денис", "муж."),
    "dmitri": ("Дмитрий", "муж."),
    "ruslan": ("Руслан", "муж."),
    "aidar": ("Айдар", "муж."),
    "eugene": ("Евгений", "муж."),
}

_LANG_LABELS = {
    "ru": "рус.",
    "en": "англ.",
    "ja": "яп.",
    "de": "нем.",
    "fr": "фр.",
    "es": "исп.",
    "it": "итал.",
    "uk": "укр.",
    "pl": "польск.",
    "zh": "кит.",
    "tr": "тур.",
}

_QUALITY = ("x_low", "x-low", "low", "medium", "high")


def friendly_voice_name(filename: str) -> str:
    """`ru_RU-irina-medium.onnx` -> `Ирина (рус., жен.)`."""
    base = filename.rsplit(".", 1)[0]
    toks = [t for t in base.split("-") if t]
    lang = ""
    if toks and re.match(r"^[A-Za-z]{2}_[A-Za-z]{2}$", toks[0]):
        lang = toks[0][:2].lower()
        toks = toks[1:]
    elif toks and re.match(r"^[A-Za-z]{2}$", toks[-1]):
        lang = toks[-1].lower()
        toks = toks[:-1]
    quality = ""
    if toks and toks[-1].lower() in _QUALITY:
        quality = toks[-1].lower()
        toks = toks[:-1]
    key = "-".join(toks).lower()
    title, gender = _KNOWN_VOICES.get(key, ("", ""))
    if not title:
        title = "-".join(toks).strip() or base
        title = title[:1].upper() + title[1:]
    bits = [title]
    if lang:
        bits.append(_LANG_LABELS.get(lang, lang.upper()))
    if gender:
        bits.append(gender)
    if quality:
        bits.append(quality)
    return " ".join(bits)


def scan_tts_models(models_dir: str) -> List[ModelInfo]:
    """Найти модели/голоса TTS в папке (включая вложенные папки)."""
    out: List[ModelInfo] = []
    if not os.path.isdir(models_dir):
        return out
    for root, dirs, files in os.walk(models_dir):
        dirs.sort()
        for name in sorted(files):
            low = name.lower()
            full = os.path.join(root, name)
            if low in ("readme.txt", "readme.md"):
                continue
            # Piper: .onnx (+ рядом .onnx.json)
            if low.endswith(".onnx"):
                sz = _file_size(full)
                has_json = os.path.isfile(full + ".json") or os.path.isfile(full + ".onnx.json")
                note = _size_str(sz) if sz > 0 else "0 Б"
                if sz < 1024:
                    note += ", пустой/недокачан"
                elif has_json:
                    note += ", конфиг OK"
                else:
                    note += ", НЕТ .json конфига"
                out.append(ModelInfo(name=friendly_voice_name(name), path=full,
                                     kind="tts-piper", size_bytes=sz, note=note))
            elif low.endswith((".pt", ".pth")):
                sz = _file_size(full)
                out.append(ModelInfo(name=friendly_voice_name(name), path=full, kind="tts-silero",
                                     size_bytes=sz, note=f"Модель (PyTorch), {_size_str(sz)}"))
            elif low.endswith(".zip") and "silero" in low:
                sz = _file_size(full)
                out.append(ModelInfo(name=name, path=full, kind="tts-silero",
                                     size_bytes=sz, note=f"Silero пакет, {_size_str(sz)}"))
    return out


def describe_model(m: ModelInfo) -> str:
    base = m.name
    if m.note:
        return f"{base}  —  {m.note}"
    return base
