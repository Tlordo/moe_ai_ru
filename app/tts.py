# -*- coding: utf-8 -*-
"""Синтез речи (TTS) с поддержкой сменных движков и моделей.

Поддерживаемые движки:
  - sapi     — встроенный голос Windows (System.Speech). Работает сразу, поддерживает русский.
  - piper    — Piper TTS (локальная модель .onnx из папки models/tts).
  - silero   — Silero TTS (локальная модель, требует torch; модель кладётся в models/tts).
  - external — внешний HTTP-сервис TTS.
  - none     — озвучка выключена.

Модели добавляются простым копированием в папку models/tts/.
"""

from __future__ import annotations

import os
import queue
import subprocess
import tempfile
import threading
import time
import wave
from typing import Callable, List, Optional

from .config import Config


class TTSError(RuntimeError):
    pass


class TTSCancelled(Exception):
    """Озвучку прервали (команда «замолчи» или выход из программы)."""


# Флаг прерывания текущей озвучки. Выставляется из главного потока
# (TTSQueue.stop), проверяется в фоновом потоке озвучки.
_cancel = threading.Event()


def _check_cancel() -> None:
    if _cancel.is_set():
        raise TTSCancelled()


def _run_hidden(cmd: List[str], timeout: int = 120, input_bytes: bytes = None) -> subprocess.CompletedProcess:
    """Запуск процесса без окна консоли. Прерывается флагом _cancel."""
    kwargs = {
        "stdin": subprocess.PIPE if input_bytes is not None else subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
    }
    if os.name == "nt":
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = 0  # SW_HIDE
        kwargs["startupinfo"] = si
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    _check_cancel()
    proc = subprocess.Popen(cmd, **kwargs)
    result: dict = {}

    def _communicate():
        try:
            result["out"], result["err"] = proc.communicate(input=input_bytes)
        except Exception as e:  # pragma: no cover
            result["exc"] = e

    t = threading.Thread(target=_communicate, daemon=True)
    t.start()
    deadline = time.monotonic() + timeout
    while t.is_alive():
        t.join(0.1)
        if _cancel.is_set() or time.monotonic() > deadline:
            try:
                proc.kill()
            except Exception:
                pass
            t.join(2)
            if _cancel.is_set():
                raise TTSCancelled()
            raise subprocess.TimeoutExpired(cmd, timeout)
    if "exc" in result:
        raise result["exc"]
    return subprocess.CompletedProcess(cmd, proc.returncode, result.get("out", b""), result.get("err", b""))


def list_sapi_voices() -> List[str]:
    """Вернуть список имён голосов Windows SAPI."""
    ps = (
        "Add-Type -AssemblyName System.Speech; "
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
        "$s.GetInstalledVoices() | ForEach-Object { $_.VoiceInfo.Name }; "
        "$s.Dispose()"
    )
    try:
        r = _run_hidden(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
            timeout=30,
        )
        text = (r.stdout or b"").decode("utf-8", errors="replace")
        voices = [line.strip() for line in text.replace("\r", "\n").split("\n") if line.strip()]
        return voices
    except Exception:
        return []


def _pick_russian_voice(voices: List[str]) -> str:
    # Предпочитаем русские голоса
    for v in voices:
        low = v.lower()
        if "russia" in low or "russian" in low or "irina" in low or "pavel" in low or "рус" in low:
            return v
    return voices[0] if voices else ""


def speak_sapi(text: str, voice: str = "", rate: int = 2, volume: int = 100) -> None:
    """Озвучить текст через Windows SAPI (PowerShell)."""
    if not text.strip():
        return
    # Экранируем для PowerShell here-string
    safe = text.replace("'", "''")
    # rate: -10..10, volume 0..100
    rate = max(-10, min(10, int(rate)))
    volume = max(0, min(100, int(volume)))
    select = ""
    if voice:
        v = voice.replace("'", "''")
        select = f"$s.SelectVoice('{v}'); "
    else:
        # авто-выбор русского
        select = (
            "$voices = $s.GetInstalledVoices() | ForEach-Object { $_.VoiceInfo.Name }; "
            "$ru = $voices | Where-Object { $_ -match 'Russia|Russian|Irina|Pavel|рус' } | Select-Object -First 1; "
            "if ($ru) { $s.SelectVoice($ru) }; "
        )
    ps = (
        "Add-Type -AssemblyName System.Speech; "
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
        f"{select}"
        f"$s.Rate = {rate}; "
        f"$s.Volume = {volume}; "
        f"$s.Speak('{safe}'); "
        "$s.Dispose()"
    )
    r = _run_hidden(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
        timeout=180,
    )
    if r.returncode != 0:
        err = (r.stderr or b"").decode("utf-8", errors="replace").strip()
        raise TTSError(f"Ошибка SAPI: {err or 'неизвестная ошибка'}")


def _shift_pitch_wav(path: str, factor: float) -> None:
    """Поднять тон WAV в `factor` раз, сохранив длительность.

    Простая передискретизация (линейная интерполяция). WAV должен быть
    моно 16-бит (именно такой отдаёт Piper). При ошибке файл не портится.
    """
    if abs(factor - 1.0) < 1e-3:
        return
    import struct

    try:
        with wave.open(path, "rb") as r:
            if r.getnchannels() != 1 or r.getsampwidth() != 2:
                return  # умеем только моно 16 бит
            rate = r.getframerate()
            raw = r.readframes(r.getnframes())
        n = len(raw) // 2
        if n < 2:
            return
        new_n = max(1, int(round(n / factor)))
        try:
            import numpy as np
            src_np = np.frombuffer(raw[: n * 2], dtype="<i2").astype(np.float32)
            pos = np.arange(new_n, dtype=np.float64) * factor
            out_bytes = np.interp(pos, np.arange(n), src_np).astype("<i2").tobytes()
        except Exception:
            src = struct.unpack("<%dh" % n, raw[: n * 2])
            out = []
            for i in range(new_n):
                pos_i = i * factor
                i0 = min(int(pos_i), n - 2)
                frac = pos_i - i0
                out.append(int(src[i0] * (1.0 - frac) + src[i0 + 1] * frac))
            out_bytes = struct.pack("<%dh" % len(out), *out)
        with wave.open(path, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(rate)
            w.writeframes(out_bytes)
    except Exception:
        # тембр — необязательная «украшалка», при сбое оставляем обычный голос
        return


def speak_piper(text: str, model_path: str, piper_exe: str = "", out_wav: str = "",
                pitch: float = 1.0) -> str:
    """Озвучить через Piper. Возвращает путь к wav.

    Если out_wav не задан, создаётся временный файл, который удаляется
    после проигрывания (переданный out_wav остаётся на месте).

    pitch > 1.0 поднимает тон голоса («аниме-режим»): 1.15 — моложе,
    1.3 — по-детски/аниме. Длительность речи сохраняется.
    """
    if not text.strip():
        return ""
    exe = piper_exe.strip()
    if not exe:
        raise TTSError("Не указан путь к piper.exe. Укажите его в настройках TTS или положите в models/tts/piper/.")
    if not os.path.isfile(exe):
        raise TTSError(f"piper.exe не найден: {exe}")
    if not model_path or not os.path.isfile(model_path):
        raise TTSError(f"Модель Piper не найдена: {model_path}")

    try:
        pitch = float(pitch)
    except (TypeError, ValueError):
        pitch = 1.0
    pitch = max(1.0, min(1.6, pitch))

    tmp_created = False
    if not out_wav:
        fd, out_wav = tempfile.mkstemp(prefix="moe_tts_", suffix=".wav")
        os.close(fd)
        tmp_created = True

    try:
        # piper читает текст из stdin
        cmd = [exe, "--model", model_path, "--output_file", out_wav]
        # конфиг рядом?
        cfg1 = model_path + ".json"
        cfg2 = model_path + ".onnx.json"
        if os.path.isfile(cfg1):
            cmd += ["--config", cfg1]
        elif os.path.isfile(cfg2):
            cmd += ["--config", cfg2]
        if pitch > 1.001:
            # замедляем на столько же, на сколько потом ускорим при поднятии тона,
            # чтобы длительность фразы осталась прежней
            cmd += ["--length_scale", ("%.3f" % pitch)]

        r = _run_hidden(cmd, timeout=180, input_bytes=text.encode("utf-8"))
        if r.returncode != 0:
            err = (r.stderr or b"").decode("utf-8", errors="replace").strip()
            raise TTSError(f"Ошибка Piper: {err or 'неизвестная ошибка'}")
        if not os.path.isfile(out_wav) or os.path.getsize(out_wav) == 0:
            raise TTSError("Piper не создал аудиофайл.")
        if pitch > 1.001:
            _shift_pitch_wav(out_wav, pitch)
        _play_wav(out_wav)
        return out_wav
    finally:
        if tmp_created:
            # временный файл уже проигран (PlaySound синхронный) — не копим мусор
            try:
                os.remove(out_wav)
            except OSError:
                pass


def _wav_duration(path: str) -> float:
    try:
        with wave.open(path, "rb") as w:
            rate = w.getframerate() or 1
            return w.getnframes() / float(rate)
    except Exception:
        return 0.0


def _play_wav(path: str) -> None:
    """Проиграть WAV (Windows) с возможностью прервать на середине."""
    _check_cancel()
    try:
        import winsound
    except Exception:
        winsound = None
    duration = _wav_duration(path)
    if winsound is not None and duration > 0:
        # асинхронно + ожидание: так проигрывание можно остановить в любой момент
        winsound.PlaySound(path, winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
        end = time.monotonic() + duration + 0.15
        try:
            while time.monotonic() < end:
                if _cancel.is_set():
                    raise TTSCancelled()
                time.sleep(0.05)
        finally:
            if _cancel.is_set():
                winsound.PlaySound(None, 0)
        return
    if winsound is not None:
        winsound.PlaySound(path, winsound.SND_FILENAME | winsound.SND_NODEFAULT)
        return
    # запасной путь через PowerShell
    p = path.replace("'", "''")
    ps = f"(New-Object Media.SoundPlayer '{p}').PlaySync()"
    _run_hidden(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps], timeout=180)


def speak_silero(text: str, model_dir: str, speaker: str = "xenia", sample_rate: int = 48000) -> str:
    """Озвучить через Silero TTS (требует torch и пакет silero).

    Временный WAV удаляется после проигрывания, поэтому путь не возвращается.
    """
    if not text.strip():
        return ""
    try:
        import torch  # type: ignore
    except Exception as e:
        raise TTSError(
            "Для движка Silero нужен пакет torch. Установите его или выберите движок SAPI/Piper."
        ) from e

    # Пытаемся загрузить локальную модель из model_dir, иначе — из torch.hub (если доступно)
    local_file = None
    if model_dir and os.path.isdir(model_dir):
        for cand in ("model.pt", "silero_tts.pt", "v3_1_ru.pt", "ru.pt"):
            p = os.path.join(model_dir, cand)
            if os.path.isfile(p):
                local_file = p
                break
        if local_file is None:
            # любой .pt
            for name in os.listdir(model_dir):
                if name.lower().endswith(".pt"):
                    local_file = os.path.join(model_dir, name)
                    break

    try:
        if local_file:
            model = torch.package.PackageImporter(local_file).load_pickle("tts_models", "model")
        else:
            # пробуем локальный hub-кеш или онлайн (может не быть сети)
            repo_dir = os.path.join(model_dir, "snakers4_silero-models_master") if model_dir else ""
            source = "local" if repo_dir and os.path.isdir(repo_dir) else "github"
            repo_or_dir = repo_dir if source == "local" else "snakers4/silero-models"
            model, _ = torch.hub.load(repo_or_dir=repo_or_dir, model="silero_tts",
                                      language="ru", speaker="v3_1_ru", source=source)
    except Exception as e:
        raise TTSError(
            f"Не удалось загрузить модель Silero. Положите модель (.pt) в папку models/tts или выберите SAPI. Подробности: {e}"
        ) from e

    try:
        audio = model.apply_tts(text=text, speaker=speaker, sample_rate=sample_rate)
    except Exception as e:
        raise TTSError(f"Ошибка синтеза Silero: {e}") from e

    # сохраняем wav
    fd, out_wav = tempfile.mkstemp(prefix="moe_tts_", suffix=".wav")
    os.close(fd)
    try:
        try:
            import struct
            # audio может быть torch.Tensor
            if hasattr(audio, "detach"):
                data = audio.detach().cpu().numpy()
            else:
                import numpy as np
                data = np.array(audio)
            # нормализация в int16
            maxv = float(max(abs(float(x)) for x in data)) if len(data) else 1.0
            if maxv < 1e-6:
                maxv = 1.0
            with wave.open(out_wav, "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(sample_rate)
                for x in data:
                    v = int(max(-1.0, min(1.0, float(x) / maxv)) * 32767)
                    wf.writeframes(struct.pack("<h", v))
        except Exception as e:
            raise TTSError(f"Не удалось сохранить WAV Silero: {e}") from e

        _play_wav(out_wav)
        return ""
    finally:
        # временный файл уже проигран (PlaySound синхронный) — не копим мусор
        try:
            os.remove(out_wav)
        except OSError:
            pass


def speak_external(text: str, url: str, voice: str = "") -> None:
    """Отправить текст на внешний HTTP TTS. Ожидает аудио-ответ (wav/mp3) или 200 OK."""
    if not text.strip():
        return
    import requests  # локальная зависимость проекта
    payload = {"text": text, "voice": voice}
    try:
        r = requests.post(url, json=payload, timeout=120)
    except Exception as e:
        raise TTSError(f"Не удалось подключиться к внешнему TTS: {e}") from e
    if r.status_code >= 400:
        raise TTSError(f"Внешний TTS вернул ошибку {r.status_code}: {r.text[:300]}")
    ctype = (r.headers.get("Content-Type") or "").lower()
    if "audio" in ctype or "octet-stream" in ctype or len(r.content) > 1000:
        ext = ".mp3" if "mpeg" in ctype or "mp3" in ctype else ".wav"
        fd, out = tempfile.mkstemp(prefix="moe_tts_", suffix=ext)
        os.close(fd)
        try:
            with open(out, "wb") as f:
                f.write(r.content)
            _play_wav(out)
        finally:
            try:
                os.remove(out)
            except OSError:
                pass
    # иначе считаем, что сервис сам воспроизвёл


def speak_text(text: str, cfg: Config, models_tts_dir: str) -> None:
    """Озвучить текст согласно настройкам."""
    if not bool(cfg.get("tts", "enabled", default=True)):
        return
    engine = str(cfg.get("tts", "engine", default="sapi")).strip().lower()
    if engine in ("none", "off", "выключено", "нет"):
        return

    if engine == "sapi":
        speak_sapi(
            text,
            voice=str(cfg.get("tts", "sapi_voice", default="")),
            rate=int(cfg.get("tts", "sapi_rate", default=2)),
            volume=int(cfg.get("tts", "sapi_volume", default=100)),
        )
        return

    if engine == "piper":
        model_name = str(cfg.get("tts", "piper_model", default="")).strip()
        model_path = ""
        if model_name:
            cand = os.path.join(models_tts_dir, model_name)
            if os.path.isfile(cand):
                model_path = cand
            elif os.path.isdir(cand):
                # ищем .onnx внутри
                for n in os.listdir(cand):
                    if n.lower().endswith(".onnx"):
                        model_path = os.path.join(cand, n)
                        break
        if not model_path:
            # авто-поиск любой .onnx в models/tts
            for root, _dirs, files in os.walk(models_tts_dir):
                for n in files:
                    if n.lower().endswith(".onnx"):
                        model_path = os.path.join(root, n)
                        break
                if model_path:
                    break
        piper_exe = str(cfg.get("tts", "piper_exe", default="")).strip()
        if not piper_exe:
            # ищем piper.exe в models/tts
            for root, _dirs, files in os.walk(models_tts_dir):
                for n in files:
                    if n.lower() == "piper.exe":
                        piper_exe = os.path.join(root, n)
                        break
                if piper_exe:
                    break
        try:
            pitch = float(cfg.get("tts", "piper_pitch", default=1.0) or 1.0)
        except (TypeError, ValueError):
            pitch = 1.0
        speak_piper(text, model_path=model_path, piper_exe=piper_exe, pitch=pitch)
        return

    if engine == "silero":
        model_name = str(cfg.get("tts", "silero_model", default="silero_ru")).strip()
        model_dir = os.path.join(models_tts_dir, model_name) if model_name else models_tts_dir
        if not os.path.isdir(model_dir):
            # может быть указан прямой путь или просто используем models_tts_dir
            model_dir = models_tts_dir
        speak_silero(
            text,
            model_dir=model_dir,
            speaker=str(cfg.get("tts", "silero_speaker", default="xenia")),
            sample_rate=int(cfg.get("tts", "silero_sample_rate", default=48000)),
        )
        return

    if engine == "external":
        speak_external(
            text,
            url=str(cfg.get("tts", "external_url", default="")),
            voice=str(cfg.get("tts", "external_voice", default="")),
        )
        return

    raise TTSError(f"Неизвестный движок TTS: {engine}. Доступны: sapi, piper, silero, external, none.")


class TTSQueue:
    """Очередь озвучки: реплики звучат по одной, не перекрывая друг друга.

    Один фоновый поток берёт фразы из очереди и озвучивает их. stop() очищает
    очередь и обрывает текущую фразу (процесс SAPI/Piper и проигрывание WAV).
    Колбэки вызываются из фонового потока — в GUI их нужно пробрасывать
    через сигналы Qt.
    """

    def __init__(self, models_tts_dir: str):
        self.models_tts_dir = models_tts_dir
        self._q: "queue.Queue" = queue.Queue()
        self._thread = threading.Thread(target=self._loop, name="moeai-tts", daemon=True)
        self._thread.start()

    def say(self, text: str, cfg: Config, on_error: Optional[Callable[[str], None]] = None,
            on_done: Optional[Callable[[], None]] = None) -> None:
        self._q.put((text, cfg, on_error, on_done))

    def stop(self) -> None:
        """Замолчать: выбросить очередь и прервать текущую фразу."""
        dropped = []
        while True:
            try:
                dropped.append(self._q.get_nowait())
            except queue.Empty:
                break
        _cancel.set()
        for _text, _cfg, _on_error, on_done in dropped:
            self._call(on_done)
        self._q.put(None)  # маркер: после него флаг прерывания сбрасывается

    @staticmethod
    def _call(cb, *args) -> None:
        if cb:
            try:
                cb(*args)
            except Exception:
                pass

    def _loop(self) -> None:
        while True:
            item = self._q.get()
            if item is None:
                _cancel.clear()
                continue
            text, cfg, on_error, on_done = item
            try:
                if not _cancel.is_set():
                    speak_text(text, cfg, self.models_tts_dir)
            except TTSCancelled:
                pass
            except Exception as e:
                self._call(on_error, str(e))
            finally:
                self._call(on_done)


class TTSWorker(threading.Thread):
    """Фоновая озвучка, чтобы не блокировать UI."""

    def __init__(self, text: str, cfg: Config, models_tts_dir: str, on_error=None, on_done=None):
        super().__init__(daemon=True)
        self.text = text
        self.cfg = cfg
        self.models_tts_dir = models_tts_dir
        self.on_error = on_error
        self.on_done = on_done

    def run(self):
        try:
            speak_text(self.text, self.cfg, self.models_tts_dir)
        except Exception as e:
            if self.on_error:
                try:
                    self.on_error(str(e))
                except Exception:
                    pass
        finally:
            if self.on_done:
                try:
                    self.on_done()
                except Exception:
                    pass
