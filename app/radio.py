# -*- coding: utf-8 -*-
"""Проигрыватель интернет-радио на QtMultimedia.

Держит один QMediaPlayer и QAudioOutput; создаётся лениво из PetWindow.
Если QtMultimedia недоступен, объект остаётся «недоступным» и приложение
продолжает работать (поиск и сайты не зависят от плеера).
"""

from __future__ import annotations

from PySide6.QtCore import QObject, QUrl, Signal


class RadioPlayer(QObject):
    error = Signal(str)  # текст ошибки для показа пользователю

    def __init__(self, volume: int = 70, parent=None):
        super().__init__(parent)
        self._player = None
        self._audio = None
        self._media_class = None
        self._available = False
        self._load_error = ""
        self._volume = 0.7
        self.station_name = ""

        try:
            from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
            self._media_class = QMediaPlayer
            self._player = QMediaPlayer(self)
            self._audio = QAudioOutput(self)
            self._player.setAudioOutput(self._audio)
            self._player.errorOccurred.connect(self._on_error)
            self._available = True
        except Exception as e:  # нет QtMultimedia / нет мультимедиа-плагинов
            self._load_error = str(e)

        self.set_volume(volume)

    # ------------------------------------------------------------------
    def available(self) -> bool:
        return self._available

    def load_error(self) -> str:
        return self._load_error

    def set_volume(self, percent: int) -> None:
        try:
            value = max(0, min(100, int(percent)))
        except (TypeError, ValueError):
            value = 70
        self._volume = value / 100.0
        if self._audio is not None:
            try:
                self._audio.setVolume(self._volume)
            except Exception:
                pass

    def play(self, url: str, name: str = "") -> bool:
        if not self._available or self._player is None or not url:
            return False
        try:
            self._player.stop()
            if self._audio is not None:
                self._audio.setVolume(self._volume)
            self._player.setSource(QUrl(url))
            self._player.play()
            self.station_name = name
            return True
        except Exception as e:
            self._load_error = str(e)
            return False

    def stop(self) -> None:
        if self._player is None:
            return
        try:
            self._player.stop()
            self._player.setSource(QUrl())
        except Exception:
            pass
        self.station_name = ""

    def is_playing(self) -> bool:
        if not self._available or self._player is None or self._media_class is None:
            return False
        try:
            return self._player.playbackState() == self._media_class.PlayingState
        except Exception:
            return False

    # ------------------------------------------------------------------
    def _on_error(self, _error, message: str = "") -> None:
        text = (message or "").strip()
        if not text:
            return
        # «No valid playback source» и т.п. после stop() нам не интересны
        low = text.lower()
        if "no valid" in low or "not found" in low and not self.station_name:
            return
        self.error.emit(text)
