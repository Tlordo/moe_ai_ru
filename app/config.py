# -*- coding: utf-8 -*-
"""Конфигурация приложения (загрузка/сохранение config.json)."""

from __future__ import annotations

import json
import os
from copy import deepcopy
from typing import Any, Dict

APP_VERSION = "2.2.0"

DEFAULT_CONFIG: Dict[str, Any] = {
    "llm": {
        # Режим: "api" (OpenAI-compatible сервер) или "local" (модель из папки models/llm)
        "mode": "api",
        "base_url": "http://127.0.0.1:11434/v1",  # Ollama по умолчанию
        "api_key": "",
        "model": "llama3.1:8b",
        # Для mode="local": имя файла/папки модели внутри models/llm
        "local_model": "",
        "temperature": 0.7,
        "max_tokens": 512,
        "timeout_sec": 120,
        "system_prompt": (
            "Ты — дружелюбная виртуальная собеседница по имени Мона. "
            "Отвечай по-русски, кратко и тепло. "
            "Поддерживай разговор, помни контекст беседы. "
            "Если не знаешь ответ — честно скажи об этом."
        ),
    },
    "tts": {
        "enabled": True,
        # Движок: "sapi" (голос Windows, всегда доступен), "piper" (модель из папки),
        # "silero" (локальная модель Silero), "external" (HTTP API), "none" (выключено)
        "engine": "sapi",
        # Для sapi: имя голоса Windows (пусто = авто-выбор русского)
        "sapi_voice": "",
        "sapi_rate": 2,   # -10..10
        "sapi_volume": 100,  # 0..100
        # Для piper: имя папки/файла модели внутри models/tts
        "piper_model": "",
        "piper_exe": "",  # путь к piper.exe (пусто = искать в models/tts/piper/)
        # Для silero: имя модели/папки внутри models/tts (или "silero_ru")
        "silero_model": "silero_ru",
        "silero_speaker": "xenia",
        "silero_sample_rate": 48000,
        # Для external: URL HTTP TTS (ожидается POST/GET, см. README)
        "external_url": "http://127.0.0.1:5002/api/tts",
        "external_voice": "",
        # Тон голоса Piper: 1.0 — обычный, 1.15 — моложе, 1.3 — «аниме»
        "piper_pitch": 1.0,
    },
    "ui": {
        "always_on_top": True,
        "sprite_size": 220,
        "bubble_width": 320,
        "start_x": 200,
        "start_y": 200,
        "show_bubble_seconds": 12,
        # Масштаб аватара: 0.5 … 3.0 (колесо мыши у персонажа)
        "zoom": 1.0,
    },
    "memory": {
        "max_history_messages": 40,
        "max_context_messages": 20,
        "db_file": "data/history.sqlite3",
    },
    "voice": {
        # Голосовой разговор у персонажа: сколько секунд тишины ждать до отключения
        "idle_timeout_sec": 120,
    },
    "internet": {
        # Разрешить Моне сетевые действия: поиск, сайты, радио, поиск фильмов.
        # Выключение не затрагивает LLM и озвучку — только интернет-инструменты.
        "enabled": True,
        # Поисковик, который открывается в браузере: yandex / google / bing
        "search_engine": "yandex",
        # Сколько результатов показывать в чате
        "max_results": 5,
        # Открывать страницу с результатами в браузере
        "open_browser": True,
        # Громкость интернет-радио, 0..100
        "radio_volume": 70,
        # Последняя включённая станция
        "radio_station": "Европа Плюс",
    },
    "avatar": {
        # Модель сама управляет эмоциями и жестами аватара (служебные теги)
        "model_control": True,
        # Сколько секунд держится эмоция, выбранная моделью
        "emotion_seconds": 12,
        # Разрешить модели физически перемещать персонажа по экрану
        "allow_movement": True,
    },
    "vpn": {
        # Ключи vless:// vmess:// trojan:// ss:// hysteria2:// tuic:// — по одному на элемент
        "links": [],
        "subscription": "",
        "selected": 0,
        # proxy — системный прокси; tun — весь компьютер (нужны права администратора)
        "mode": "proxy",
        "ru_direct": True,
        "autostart": False,
        "port": 10808,
    },
    "live2d": {
        # Live2D-модель вместо спрайта (нужен PySide6-WebEngine)
        "enabled": True,
        # Папка модели относительно папки программы (или абсолютный путь)
        "model_dir": "models/live2d/mao 1",
    },
    "app": {
        "name": "Моё-АИ (RU)",
        "version": APP_VERSION,
    },
}


def _deep_merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    out = deepcopy(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


_OBSOLETE_SECTIONS = ("vpn_bypass",)


class Config:
    def __init__(self, path: str):
        self.path = path
        self.data: Dict[str, Any] = deepcopy(DEFAULT_CONFIG)
        # Сообщение для пользователя, если config.json был повреждён
        self.load_warning = ""

    @staticmethod
    def _read_json(path: str) -> Dict[str, Any]:
        with open(path, "r", encoding="utf-8-sig") as f:
            raw = json.load(f)
        if not isinstance(raw, dict):
            raise ValueError("ожидался JSON-объект")
        return raw

    def load(self) -> "Config":
        base = deepcopy(DEFAULT_CONFIG)
        # шаблон рядом с config.json (config.default.json) задаёт значения по умолчанию
        template = os.path.join(os.path.dirname(os.path.abspath(self.path)), "config.default.json")
        if os.path.isfile(template):
            try:
                base = _deep_merge(base, self._read_json(template))
            except Exception:
                pass

        if os.path.exists(self.path):
            try:
                self.data = _deep_merge(base, self._read_json(self.path))
            except Exception as e:
                # не затираем испорченный файл молча: сохраняем копию для ручного восстановления
                backup = self.path + ".broken"
                try:
                    os.replace(self.path, backup)
                except OSError:
                    backup = ""
                self.data = base
                self.load_warning = (
                    f"Файл настроек повреждён ({e}). Загружены настройки по умолчанию"
                    + (f", старый файл сохранён как {os.path.basename(backup)}." if backup else ".")
                )
                self.save()
        else:
            self.data = base
            self.save()

        for key in _OBSOLETE_SECTIONS:
            self.data.pop(key, None)
        self.data.setdefault("app", {})["version"] = APP_VERSION
        return self

    def save(self) -> None:
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, self.path)

    def get(self, *keys: str, default=None):
        cur: Any = self.data
        for k in keys:
            if not isinstance(cur, dict) or k not in cur:
                return default
            cur = cur[k]
        return cur

    def set(self, value: Any, *keys: str) -> None:
        cur = self.data
        for k in keys[:-1]:
            if k not in cur or not isinstance(cur[k], dict):
                cur[k] = {}
            cur = cur[k]
        cur[keys[-1]] = value
