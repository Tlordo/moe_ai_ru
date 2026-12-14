# -*- coding: utf-8 -*-
"""Клиент LLM: OpenAI-совместимый API + локальная GGUF-модель (встроенный llama.cpp)."""

from __future__ import annotations

import os
from typing import Dict, List, Optional

import requests


class LLMError(RuntimeError):
    pass


class LLMClient:
    """Клиент для OpenAI-совместимых API (Ollama / LM Studio / KoboldCpp / OpenRouter и др.)."""

    def __init__(
        self,
        base_url: str,
        api_key: str = "",
        model: str = "",
        temperature: float = 0.7,
        max_tokens: int = 512,
        timeout_sec: int = 120,
    ):
        self.base_url = (base_url or "").rstrip("/")
        self.api_key = (api_key or "").strip()
        self.model = (model or "").strip()
        self.temperature = float(temperature)
        self.max_tokens = int(max_tokens)
        self.timeout_sec = int(timeout_sec)

    def _headers(self) -> Dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    def _endpoint(self) -> str:
        base = self.base_url
        if base.endswith("/chat/completions"):
            return base
        return base + "/chat/completions"

    def chat(self, messages: List[Dict[str, str]], system_prompt: str = "") -> str:
        if not self.base_url:
            raise LLMError("Не задан URL API. Откройте настройки и укажите адрес сервера.")
        if not self.model:
            raise LLMError("Не задано имя модели. Откройте настройки и укажите модель.")

        payload_messages: List[Dict[str, str]] = []
        if system_prompt:
            payload_messages.append({"role": "system", "content": system_prompt})
        payload_messages.extend(messages)

        payload = {
            "model": self.model,
            "messages": payload_messages,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
            "stream": False,
        }

        try:
            resp = requests.post(
                self._endpoint(),
                headers=self._headers(),
                json=payload,
                timeout=self.timeout_sec,
            )
        except requests.exceptions.ConnectionError as e:
            raise LLMError(
                "Не удалось подключиться к API. Проверьте, запущен ли сервер (Ollama/LM Studio/KoboldCpp) и верный ли URL."
            ) from e
        except requests.exceptions.Timeout as e:
            raise LLMError("Превышено время ожидания ответа от модели.") from e
        except Exception as e:
            raise LLMError(f"Ошибка запроса к API: {e}") from e

        if resp.status_code >= 400:
            text = resp.text[:800]
            raise LLMError(f"API вернул ошибку {resp.status_code}: {text}")

        try:
            data = resp.json()
        except Exception as e:
            raise LLMError(f"Ответ API не является JSON: {resp.text[:400]}") from e

        try:
            choices = data.get("choices") or []
            if not choices:
                raise KeyError("choices пуст")
            msg = choices[0].get("message") or {}
            content = msg.get("content")
            if content is None:
                content = choices[0].get("text")
            if content is None:
                raise KeyError("content пуст")
            return str(content).strip()
        except Exception as e:
            raise LLMError(f"Неожиданный формат ответа API: {data}") from e

    def test_connection(self) -> str:
        return self.chat(
            [{"role": "user", "content": "Ответь одним словом по-русски: работает?"}],
            system_prompt="Ты проверка связи. Отвечай кратко по-русски.",
        )


# --- Локальный GGUF (совместимый вызов) ---


def chat_local_gguf(
    model_path: str,
    messages: List[Dict[str, str]],
    system_prompt: str = "",
    temperature: float = 0.7,
    max_tokens: int = 512,
) -> str:
    """Совместимый со старым кодом вызов: локальный GGUF через llama-server."""
    return chat_local_server(
        model_path=model_path,
        messages=messages,
        system_prompt=system_prompt,
        temperature=temperature,
        max_tokens=max_tokens,
    )


def _resolve_local_model_path(model_name: str, models_llm_dir: str) -> str:
    """Превратить имя/папку модели из настроек в полный путь к .gguf."""
    model_path = model_name
    if not os.path.isabs(model_path):
        model_path = os.path.join(models_llm_dir, model_name)
    if os.path.isdir(model_path):
        ggufs = sorted(f for f in os.listdir(model_path) if f.lower().endswith(".gguf"))
        if not ggufs:
            raise LLMError(f"В папке модели нет .gguf файлов: {model_path}")
        model_path = os.path.join(model_path, ggufs[0])
    if not os.path.isfile(model_path):
        raise LLMError(
            f"Файл модели не найден: {model_path}\n"
            "Положите .gguf в папку models/llm или выберите другую модель в настройках."
        )
    return model_path


def chat_local_server(
    model_path: str,
    messages: List[Dict[str, str]],
    system_prompt: str = "",
    temperature: float = 0.7,
    max_tokens: int = 512,
    models_llm_dir: str = "",
    timeout_sec: int = 300,
) -> str:
    """Ответ локальной GGUF-модели через встроенный llama-server (llama.cpp)."""
    from .local_llama import LocalServerError, ensure_local_server, find_server_exe

    app_dir = ""
    if models_llm_dir:
        app_dir = os.path.dirname(os.path.dirname(os.path.abspath(models_llm_dir)))
    if not app_dir or not find_server_exe(app_dir):
        app_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(model_path))))

    try:
        base_url = ensure_local_server(model_path, n_ctx=4096, app_dir=app_dir)
    except LocalServerError as e:
        raise LLMError(str(e)) from e

    client = LLMClient(
        base_url=base_url,
        model="local",
        temperature=temperature,
        max_tokens=max_tokens,
        timeout_sec=timeout_sec,
    )
    return client.chat(messages, system_prompt=system_prompt)


def chat_with_config(cfg, messages: List[Dict[str, str]], system_prompt: str, models_llm_dir: str) -> str:
    """Единая точка: выбрать режим (api/local) по конфигу и получить ответ."""
    mode = str(cfg.get("llm", "mode", default="api")).strip().lower()
    if mode == "local":
        model_name = str(cfg.get("llm", "local_model", default="")).strip()
        if not model_name:
            raise LLMError(
                "Выбран локальный режим, но модель не указана. "
                "Откройте настройки и выберите GGUF-модель из папки models/llm."
            )
        model_path = _resolve_local_model_path(model_name, models_llm_dir)
        return chat_local_server(
            model_path=model_path,
            messages=messages,
            system_prompt=system_prompt,
            temperature=float(cfg.get("llm", "temperature", default=0.7)),
            max_tokens=int(cfg.get("llm", "max_tokens", default=512)),
            models_llm_dir=models_llm_dir,
            timeout_sec=max(60, int(cfg.get("llm", "timeout_sec", default=120))),
        )

    # api mode
    client = LLMClient(
        base_url=str(cfg.get("llm", "base_url", default="")),
        api_key=str(cfg.get("llm", "api_key", default="")),
        model=str(cfg.get("llm", "model", default="")),
        temperature=float(cfg.get("llm", "temperature", default=0.7)),
        max_tokens=int(cfg.get("llm", "max_tokens", default=512)),
        timeout_sec=int(cfg.get("llm", "timeout_sec", default=120)),
    )
    return client.chat(messages, system_prompt=system_prompt)
