# -*- coding: utf-8 -*-
"""Главное окно-компаньон: прозрачный персонаж поверх экрана, чат, TTS, трей."""

from __future__ import annotations

import html
import json
import os
import random
import re
import time
from datetime import datetime
from typing import Optional

from PySide6.QtCore import (
    QPoint, Qt, QThread, QTimer, Signal, QEvent, QPropertyAnimation, QEasingCurve,
)
from PySide6.QtGui import QAction, QColor, QCursor, QFont, QIcon, QPainter, QPainterPath
from PySide6.QtWidgets import (
    QApplication, QDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu, QMessageBox,
    QPushButton, QSystemTrayIcon, QTextBrowser, QTextEdit, QVBoxLayout, QWidget, QSizePolicy,
)

from .assets import load_pixmaps
from .avatar import (
    build_avatar_system_prompt, infer_emotion, normalize_direction,
    normalize_emotion, normalize_motion, parse_avatar_commands,
)
from . import actions
from .config import Config
from .internet import (
    default_station, find_station, is_internet_enabled, open_url,
    search_page_url, set_internet_enabled,
)
from .llm_client import LLMError, chat_with_config
from .memory import MemoryStore
from .radio import RadioPlayer
from .reminders import format_delay_ru, is_reminder_without_time, parse_schedule
from .settings_dialog import SettingsDialog
from .tts import TTSQueue
from .vpn_ui import VpnService
from .stt import SpeechWorker
from .live2d_widget import Live2DWidget, check_live2d_model, webengine_available


REMINDER_NEED_TIME = (
    "Когда напомнить? Скажи со временем, например: "
    "«напомни через 30 минут купить хлеб» или «напомни в 18:00 позвонить маме»."
)

# Какие спрайты использовать для канонических эмоций (если Live2D выключен).
_SPRITE_EMOTION = {
    "neutral": "idle",
    "idle": "idle",
    "talk": "talk",
    "thinking": "thinking",
    "happy": "happy",
    "surprised": "happy",
    "shy": "happy",
    "sad": "idle",
    "angry": "idle",
}


_URL_RE = re.compile(r"(https?://[^\s<>&]+)")


def _linkify(escaped_html: str) -> str:
    """Сделать ссылки в (уже экранированном) тексте кликабельными."""
    return _URL_RE.sub(r'<a href="\1">\1</a>', escaped_html)


class LLMWorker(QThread):
    ok = Signal(str)
    err = Signal(str)
    # команды аватара: [("emotion", "happy"), ("motion", "wave"), ...]
    avatar = Signal(list)

    def __init__(self, cfg: Config, user_text: str, context_messages: list, models_llm_dir: str, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.user_text = user_text
        self.context_messages = context_messages
        self.models_llm_dir = models_llm_dir

    def run(self):
        try:
            messages = list(self.context_messages)
            messages.append({"role": "user", "content": self.user_text})
            system_prompt = str(self.cfg.get("llm", "system_prompt", default=""))
            now = datetime.now()
            weekdays = [
                "понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье"
            ]
            weekday = weekdays[now.weekday()] if 0 <= now.weekday() < 7 else ""
            time_note = (
                f"Текущее время: {now.strftime('%H:%M:%S')}, дата: {now.strftime('%d.%m.%Y')}, "
                f"день недели: {weekday}. "
                "Используй это время, когда пользователь спрашивает о времени или просит напомнить."
            )
            system_prompt = (system_prompt.strip() + "\n\n" + time_note).strip() if system_prompt.strip() else time_note
            if bool(self.cfg.get("avatar", "model_control", default=True)):
                system_prompt = build_avatar_system_prompt(system_prompt)
            answer = chat_with_config(
                self.cfg,
                messages,
                system_prompt=system_prompt,
                models_llm_dir=self.models_llm_dir,
            )
            answer = (answer or "").strip()
            if bool(self.cfg.get("avatar", "model_control", default=True)):
                clean, commands = parse_avatar_commands(answer)
                if not any(kind == "emotion" for kind, _ in commands):
                    guessed = infer_emotion(clean)
                    if guessed:
                        commands.append(("emotion", guessed))
                if commands:
                    self.avatar.emit(commands)
            else:
                clean = answer
            self.ok.emit(clean)
        except LLMError as e:
            self.err.emit(str(e))
        except Exception as e:
            self.err.emit(f"Неожиданная ошибка: {e}")


class SpeechBubble(QWidget):
    """Облачко реплики рядом с персонажем."""

    def __init__(self, max_width: int = 320, parent=None):
        super().__init__(parent)
        self.max_width = max_width
        self.setWindowFlags(
            Qt.ToolTip | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 18)
        self.label = QLabel("")
        self.label.setWordWrap(True)
        self.label.setTextFormat(Qt.PlainText)  # ответ модели не должен трактоваться как HTML
        self.label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.label.setFont(QFont("Segoe UI", 10))
        self.label.setStyleSheet("color: #2b2b2b;")
        layout.addWidget(self.label)
        self._bg = QColor(255, 252, 245, 245)
        self._border = QColor(120, 100, 110, 220)

    def set_text(self, text: str):
        self.label.setMaximumWidth(self.max_width)
        self.label.setText(text)
        self.adjustSize()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        rect = self.rect().adjusted(2, 2, -2, -12)
        path = QPainterPath()
        path.addRoundedRect(rect, 14, 14)
        tail = QPainterPath()
        mid = rect.center().x()
        tail.moveTo(mid - 12, rect.bottom())
        tail.lineTo(mid, rect.bottom() + 10)
        tail.lineTo(mid + 12, rect.bottom())
        tail.closeSubpath()
        path.addPath(tail)
        p.setPen(self._border)
        p.setBrush(self._bg)
        p.drawPath(path)
        p.end()


class ChatDialog(QDialog):
    """Окно чата с персонажем."""

    def __init__(self, cfg: Config, memory: MemoryStore, models_llm_dir: str,
                 models_tts_dir: str, models_stt_dir: str, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.memory = memory
        self.models_llm_dir = models_llm_dir
        self.models_tts_dir = models_tts_dir
        self.models_stt_dir = models_stt_dir
        self.worker: Optional[LLMWorker] = None
        self.speech: Optional[SpeechWorker] = None
        self._pending_avatar: list = []
        self.setWindowTitle("Чат с Моной")
        self.resize(620, 560)

        root = QVBoxLayout(self)
        self.history = QTextBrowser()
        self.history.setOpenExternalLinks(True)
        self.history.setPlaceholderText("История диалога появится здесь...")
        root.addWidget(self.history, 1)

        self.input = QTextEdit()
        self.input.setAcceptRichText(False)
        self.input.setPlaceholderText(
            "Напишите сообщение… Enter — отправить, Shift+Enter — новая строка"
        )
        self.input.setFixedHeight(80)
        self.input.installEventFilter(self)
        root.addWidget(self.input)

        row = QHBoxLayout()
        self.status = QLabel("Готово")
        self.status.setStyleSheet("color:#666;")
        row.addWidget(self.status, 1)

        self.btn_clear = QPushButton("🧹 Очистить историю")
        self.btn_clear.setToolTip("Удалить всю историю диалога")
        self.btn_clear.clicked.connect(self.clear_history)
        row.addWidget(self.btn_clear)

        self.btn_mic = QPushButton("🎤 Говорить")
        self.btn_mic.setToolTip("Нажмите и говорите — Мона услышит и ответит")
        self.btn_mic.clicked.connect(self.toggle_mic)
        row.addWidget(self.btn_mic)

        self.btn_send = QPushButton("Отправить")
        self.btn_send.setDefault(False)
        self.btn_send.setAutoDefault(False)
        self.btn_send.clicked.connect(self.send)
        row.addWidget(self.btn_send)
        root.addLayout(row)

        self._load_history()

    def _load_history(self):
        msgs = self.memory.get_recent_messages(limit=int(self.cfg.get("memory", "max_history_messages", default=40)))
        for m in msgs:
            role = "Вы" if m["role"] == "user" else "Мона"
            self._append(role, m["content"])

    _WHO_COLORS = {"Вы": "#2f6fb0", "Мона": "#c2185b", "Система": "#9a6700"}

    def _append(self, who: str, text: str):
        color = self._WHO_COLORS.get(who, "#444")
        body = _linkify(self._escape(text))
        self.history.append(
            f'<p style="margin:6px 0"><b style="color:{color}">{html.escape(who)}</b><br>{body}</p>'
        )
        sb = self.history.verticalScrollBar()
        sb.setValue(sb.maximum())

    @staticmethod
    def _escape(s: str) -> str:
        return html.escape(s or "", quote=False).replace("\n", "<br>")

    def eventFilter(self, obj, event):
        # Enter — отправить, Shift+Enter — перенос строки
        if obj is self.input and event.type() == QEvent.KeyPress and \
                event.key() in (Qt.Key_Return, Qt.Key_Enter):
            if event.modifiers() & Qt.ShiftModifier:
                return False
            self.send()
            return True
        return super().eventFilter(obj, event)

    # --- отправка сообщения ---
    def send(self):
        text = self.input.toPlainText().strip()
        if not text or self.worker is not None:
            return
        self.input.clear()
        self.ask(text)

    def ask(self, text: str):
        text = (text or "").strip()
        if not text or self.worker is not None:
            return
        self._append("Вы", text)
        self.memory.add_message("user", text)
        # напоминания вида «напомни через час, сходить в магазин...»
        parent = self.parent()
        confirm = ""
        if parent is not None and hasattr(parent, "_schedule_reminders"):
            confirm = parent._schedule_reminders(text) or ""
            if not confirm and is_reminder_without_time(text):
                confirm = REMINDER_NEED_TIME

        # Если это команда-напоминание — подтверждаем сразу (быстро и надежно).
        if confirm:
            self._append("Мона", confirm)
            self.memory.add_message("assistant", confirm)
            self.status.setText("Готово")
            if parent is not None:
                if hasattr(parent, "set_emotion"):
                    parent.set_emotion("happy")
                if hasattr(parent, "_speak_async"):
                    parent._speak_async(confirm)
            return

        # интернет-команды: «включи интернет», «найди в интернете ...», радио, фильмы
        if parent is not None and hasattr(parent, "handle_internet_command"):
            if parent.handle_internet_command(text, source="chat"):
                return

        context = self.memory.get_context_messages(limit=int(self.cfg.get("memory", "max_context_messages", default=20)))
        self.status.setText("Мона думает...")
        self.btn_send.setEnabled(False)
        self.btn_clear.setEnabled(False)
        if self.parent() and hasattr(self.parent(), "set_emotion"):
            self.parent().set_emotion("thinking")

        ctx = context[:-1] if context and context[-1].get("role") == "user" else context
        self._pending_avatar = []
        self.worker = LLMWorker(self.cfg, text, ctx, self.models_llm_dir, self)
        self.worker.avatar.connect(self._on_avatar)
        self.worker.ok.connect(self._on_ok)
        self.worker.err.connect(self._on_err)
        self.worker.finished.connect(self._on_done)
        self.worker.start()

    def _on_avatar(self, commands: list):
        self._pending_avatar = list(commands or [])

    def _on_ok(self, answer: str):
        commands = list(self._pending_avatar)
        self._pending_avatar = []
        self._append("Мона", answer)
        self.memory.add_message("assistant", answer)
        self.status.setText("Готово")
        if self.parent() and hasattr(self.parent(), "show_reply"):
            self.parent().show_reply(answer, commands)

    def _on_err(self, err: str):
        self._append("Система", f"Ошибка: {err}")
        self.status.setText("Ошибка")
        if self.parent() and hasattr(self.parent(), "set_emotion"):
            self.parent().set_emotion("idle")
        QMessageBox.warning(self, "Ошибка", err)

    def _on_done(self):
        self.btn_send.setEnabled(True)
        self.btn_clear.setEnabled(True)
        worker = self.sender()
        self.worker = None
        # поток отработал — освобождаем QThread, иначе они копятся на диалоге
        if worker is not None:
            worker.deleteLater()

    # --- микрофон (оффлайн-распознавание Vosk) ---
    def toggle_mic(self):
        if self.speech is not None:
            self.speech.stop()
            self.btn_mic.setEnabled(False)
            self.status.setText("Останавливаю запись...")
            return
        if self.worker is not None:
            self.status.setText("Подождите: Мона ещё отвечает...")
            return
        # не включаем второй микрофон, если у персонажа уже идёт голосовой разговор
        parent = self.parent()
        if parent is not None and isinstance(parent, QWidget) and \
                getattr(parent, "is_voice_mode_active", lambda: False)():
            parent.stop_voice_mode("Микрофон переключён в окно чата.")
        self._start_mic()

    def _start_mic(self):
        self.btn_mic.setText("⏹ Остановить")
        self.btn_mic.setToolTip("Нажмите, чтобы закончить запись")
        self.status.setText("Готовлю микрофон...")
        self.speech = SpeechWorker(self.models_stt_dir, self)
        self.speech.status.connect(self._on_speech_status)
        self.speech.partial.connect(self._on_speech_partial)
        self.speech.done.connect(self._on_speech_done)
        self.speech.failed.connect(self._on_speech_failed)
        self.speech.finished.connect(self._on_speech_finished)
        self.speech.start()

    def _on_speech_status(self, text: str):
        self.status.setText(text)

    def _on_speech_partial(self, text: str):
        self.status.setText(f"Слышу: {text}")

    def _on_speech_done(self, text: str):
        text = (text or "").strip()
        if not text:
            self.status.setText("Речь не распознана — попробуйте ещё раз")
            return
        if self.worker is not None:
            # модель ещё думает — положим распознанное в поле ввода
            self.input.setPlainText(text)
            self.status.setText("Распознано — нажмите «Отправить»")
            return
        self.ask(text)

    def _on_speech_failed(self, err: str):
        self.status.setText("Ошибка микрофона")
        self._append("Система", f"Микрофон: {err}")
        QMessageBox.warning(self, "Микрофон", err)

    def _on_speech_finished(self):
        worker = self.sender()
        self.speech = None
        self.btn_mic.setText("🎤 Говорить")
        self.btn_mic.setEnabled(True)
        self.btn_mic.setToolTip("Нажмите и говорите — Мона услышит и ответит")
        if worker is not None:
            worker.deleteLater()

    def _stop_speech(self):
        if self.speech is not None:
            try:
                self.speech.stop()
            except Exception:
                pass

    # --- история ---
    def clear_history(self):
        if self.worker is not None or self.speech is not None:
            self.status.setText("Дождитесь завершения текущего действия")
            return
        res = QMessageBox.question(
            self,
            "Очистить историю",
            "Удалить всю историю диалога? Это действие необратимо.",
        )
        if res != QMessageBox.Yes:
            return
        self.memory.clear_history()
        self.history.clear()
        self.status.setText("История очищена")
        if self.parent() and hasattr(self.parent(), "show_bubble"):
            self.parent().show_bubble("История очищена.", seconds=4)

    def closeEvent(self, event):
        self._stop_speech()
        super().closeEvent(event)

    def reject(self):
        self._stop_speech()
        super().reject()


class ScheduleDialog(QDialog):
    """Чат-расписание: пишешь время и действие — программа напомнит и озвучит."""

    def __init__(self, parent: "PetWindow"):
        super().__init__(parent)
        self._parent_window = parent
        self.setWindowTitle("Расписание (будильник)")
        self.resize(620, 620)
        self._history_path = os.path.join(getattr(parent, "app_dir", "."), "data", "schedule_chat.json")

        layout = QVBoxLayout(self)

        hint = QLabel(
            "Пишите время и действие. Программа сама напомнит и озвучит в нужное время.\n"
            "Примеры:  в 10:00 физкультура   |   в 12:00 продукты   |   через 20 минут чай"
        )
        hint.setWordWrap(True)
        layout.addWidget(hint)

        layout.addWidget(QLabel("Чат расписания:"))
        self.history = QTextEdit()
        self.history.setReadOnly(True)
        layout.addWidget(self.history, 2)

        input_row = QHBoxLayout()
        self.input = QLineEdit()
        self.input.setPlaceholderText("Например: в 10:00 физкультура")
        self.input.returnPressed.connect(self._add)
        input_row.addWidget(self.input, 1)
        self.btn_add = QPushButton("Добавить")
        self.btn_add.clicked.connect(self._add)
        input_row.addWidget(self.btn_add)
        layout.addLayout(input_row)

        actions = QHBoxLayout()
        self.btn_remove = QPushButton("Удалить выбранное")
        self.btn_remove.clicked.connect(self._remove_selected)
        actions.addWidget(self.btn_remove)
        self.btn_clear_done = QPushButton("Очистить выполненные")
        self.btn_clear_done.clicked.connect(self._clear_done)
        actions.addWidget(self.btn_clear_done)
        self.btn_clear_history = QPushButton("Очистить историю")
        self.btn_clear_history.clicked.connect(self._clear_history)
        actions.addWidget(self.btn_clear_history)
        layout.addLayout(actions)

        layout.addWidget(QLabel("Запланированные напоминания:"))
        self.list = QListWidget()
        layout.addWidget(self.list, 1)

        self.status = QLabel("")
        layout.addWidget(self.status)

        self._load_history()
        self.refresh()

    def _append(self, who: str, text: str):
        body = html.escape(text or "", quote=False).replace("\n", "<br>")
        self.history.append(f"<b>{html.escape(who)}:</b> {body}")
        sb = self.history.verticalScrollBar()
        sb.setValue(sb.maximum())

    def _load_history(self):
        try:
            if not os.path.isfile(self._history_path):
                return
            with open(self._history_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, list):
                return
            for item in data[-200:]:
                if not isinstance(item, dict):
                    continue
                who = str(item.get("who") or "")
                text = str(item.get("text") or "")
                if who and text:
                    self._append(who, text)
        except Exception:
            pass

    def _save_history_entry(self, who: str, text: str):
        try:
            os.makedirs(os.path.dirname(self._history_path), exist_ok=True)
            data = []
            if os.path.isfile(self._history_path):
                with open(self._history_path, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                if isinstance(loaded, list):
                    data = loaded
            data.append({"who": who, "text": text, "ts": time.time()})
            data = data[-300:]
            with open(self._history_path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def refresh(self):
        self.list.clear()
        items = []
        for idx, item in enumerate(getattr(self._parent_window, "_reminders", []) or []):
            try:
                fire_at = float(item[0])
                text = str(item[1] or "")
                done = bool(item[2])
            except Exception:
                continue
            items.append((idx, fire_at, text, done))
        items.sort(key=lambda x: (x[3], x[1]))
        for idx, fire_at, text, done in items:
            when = datetime.fromtimestamp(fire_at).strftime("%d.%m %H:%M")
            mark = "✓" if done else "•"
            label = f"{mark} {when} — {text}"
            lw = QListWidgetItem(label)
            lw.setData(Qt.UserRole, idx)
            self.list.addItem(lw)
        pending = sum(1 for _, _, _, done in items if not done)
        self.status.setText(f"Активных: {pending} | Всего: {len(items)}")

    def _add(self):
        raw = self.input.text().strip()
        if not raw:
            return
        self.input.clear()
        self._append("Вы", raw)
        self._save_history_entry("Вы", raw)

        confirm = self._parent_window._schedule_reminders(raw, lenient=True)
        if confirm:
            # короткий ответ в чат
            reply = confirm.replace("\n", " | ")
            self._append("Мона", reply)
            self._save_history_entry("Мона", reply)
            self.status.setText("Добавлено в расписание")
        else:
            reply = "Не поняла время. Пример: в 10:00 физкультура или через 20 минут чай"
            self._append("Мона", reply)
            self._save_history_entry("Мона", reply)
            self.status.setText("Не распознано")
        self.refresh()

    def _remove_selected(self):
        item = self.list.currentItem()
        if item is None:
            return
        idx = item.data(Qt.UserRole)
        reminders = getattr(self._parent_window, "_reminders", None)
        if reminders is None or not isinstance(idx, int) or idx < 0 or idx >= len(reminders):
            return
        try:
            removed = reminders[idx]
            del reminders[idx]
        except Exception:
            return
        if hasattr(self._parent_window, "_save_reminders"):
            self._parent_window._save_reminders()
        if not any(not bool(it[2]) for it in reminders):
            timer = getattr(self._parent_window, "_reminder_timer", None)
            if timer is not None:
                timer.stop()
        text = str(removed[1]) if isinstance(removed, list) and len(removed) > 1 else "напоминание"
        msg = f"Удалено: {text}"
        self._append("Мона", msg)
        self._save_history_entry("Мона", msg)
        self.refresh()

    def _clear_done(self):
        reminders = getattr(self._parent_window, "_reminders", None)
        if reminders is None:
            return
        before = len(reminders)
        self._parent_window._reminders = [it for it in reminders if not bool(it[2])]
        removed = before - len(self._parent_window._reminders)
        if hasattr(self._parent_window, "_save_reminders"):
            self._parent_window._save_reminders()
        if removed:
            msg = f"Очищено выполненных: {removed}"
            self._append("Мона", msg)
            self._save_history_entry("Мона", msg)
        self.refresh()

    def _clear_history(self):
        self.history.clear()
        try:
            if os.path.isfile(self._history_path):
                os.remove(self._history_path)
        except Exception:
            pass
        self.status.setText("История очищена")


class PetWindow(QWidget):
    """Прозрачное окно с персонажем (спрайт или Live2D)."""

    # сигналы из фонового потока озвучки (Qt доставит их в главный поток)
    tts_done = Signal()
    tts_error = Signal(str)

    def __init__(self, cfg: Config, memory: MemoryStore, assets_dir: str, app_dir: str, app: QApplication):
        super().__init__(None)
        self.cfg = cfg
        self.memory = memory
        self.assets_dir = assets_dir
        self.app_dir = app_dir
        self.models_llm_dir = os.path.join(app_dir, "models", "llm")
        self.models_tts_dir = os.path.join(app_dir, "models", "tts")
        self.models_stt_dir = os.path.join(app_dir, "models", "stt")
        self.models_live2d_dir = os.path.join(app_dir, "models", "live2d")
        self.app = app

        self._drag_offset = QPoint()
        self._dragging = False
        self._emotion = "idle"
        self._emotion_canonical = "idle"
        self._emotion_token = 0
        self._pos_anim: Optional[QPropertyAnimation] = None
        self._chat_dialog: Optional[ChatDialog] = None
        self._settings_dialog: Optional[SettingsDialog] = None
        self._reply_worker: Optional[LLMWorker] = None

        # --- голосовой разговор без чата (кнопка у персонажа) ---
        self._voice_mode = False
        self._voice_paused = False
        self._voice_speech: Optional[SpeechWorker] = None
        self._voice_worker: Optional[LLMWorker] = None
        self._voice_pending_avatar: list = []
        self._tts_active = 0
        self._changing_flags = False
        self._voice_idle_ms = max(
            10000,
            int(float(self.cfg.get("voice", "idle_timeout_sec", default=120)) * 1000),
        )
        self._voice_idle_remaining_ms = self._voice_idle_ms
        self._voice_idle_timer = QTimer(self)
        self._voice_idle_timer.setSingleShot(True)
        self._voice_idle_timer.timeout.connect(self._on_voice_idle_timeout)
        # напоминания ("напомни через час, сходить в магазин...")
        self._reminders: list = []
        self._reminders_path = os.path.join(self.app_dir, "data", "reminders.json")
        self._reminder_timer = QTimer(self)
        self._reminder_timer.setInterval(500)
        self._reminder_timer.timeout.connect(self._check_reminders)
        self._load_reminders()
        self._schedule_dialog: Optional[ScheduleDialog] = None
        self.tts_done.connect(self._on_tts_done)
        self.tts_error.connect(self._show_tts_error_ui)

        # интернет-инструменты: радио и фоновый поиск
        self._radio: Optional[RadioPlayer] = None
        self._search_worker: Optional[actions.SearchWorker] = None

        self._pixmaps = load_pixmaps(self.assets_dir, size=512)
        self._sprite_size = int(self.cfg.get("ui", "sprite_size", default=320))
        try:
            self._zoom = float(self.cfg.get("ui", "zoom", default=1.0))
        except (TypeError, ValueError):
            self._zoom = 1.0
        self._zoom = max(0.5, min(3.0, self._zoom))
        self._zoom_save_timer = QTimer(self)
        self._zoom_save_timer.setSingleShot(True)
        self._zoom_save_timer.timeout.connect(self._persist_zoom)

        self._live2d: Optional[Live2DWidget] = None
        self._live2d_enabled = False
        self._live2d_problem = ""
        self._tts = TTSQueue(self.models_tts_dir)
        # VPN (sing-box): служба живёт всё время работы программы
        self.vpn_service = VpnService(self.cfg, self.app_dir)
        self._vpn_reply_source = ""
        self.vpn_service.status_changed.connect(self._on_vpn_status)

        self._init_ui()
        self._init_tray()
        self._apply_window_flags()

        self.bubble = SpeechBubble(max_width=int(self.cfg.get("ui", "bubble_width", default=320)))
        self.bubble.hide()
        self._bubble_timer = QTimer(self)
        self._bubble_timer.setSingleShot(True)
        self._bubble_timer.timeout.connect(self.bubble.hide)

        # приветствие
        QTimer.singleShot(800, self._greet)
        QTimer.singleShot(1500, self._vpn_autostart)

    # --- UI ---
    def _display_size(self) -> int:
        return max(80, int(round(self._sprite_size * self._zoom)))

    def _init_ui(self):
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setWindowTitle("Моё-АИ (RU)")

        size = self._display_size()
        self.label = QLabel(self)
        self.label.setAlignment(Qt.AlignCenter)
        self.label.setFixedSize(size, size)
        self._apply_pixmap()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.label)

        # Live2D (если настроено)
        self._setup_live2d(initial=True)

        self.resize(size, size)

        x = int(self.cfg.get("ui", "start_x", default=200))
        y = int(self.cfg.get("ui", "start_y", default=200))
        self.move(x, y)
        self.setToolTip(
            "Мона — двойной клик: чат, ПКМ: меню, перетаскивание: переместить. "
            "Колесо мыши — приблизить/отдалить. Кнопка 🎤 — голосовой разговор без чата."
        )

        self._init_mic_button()

    # --- кнопка микрофона у персонажа ---
    def _init_mic_button(self):
        self.mic_btn = QPushButton("🎤", self)
        self.mic_btn.setFixedSize(46, 46)
        self.mic_btn.setCursor(Qt.PointingHandCursor)
        self.mic_btn.clicked.connect(self.toggle_voice_mode)
        self._update_mic_button()
        self._position_mic_button()
        self.mic_btn.show()
        self.mic_btn.raise_()

    def _position_mic_button(self):
        if not hasattr(self, "mic_btn"):
            return
        margin = 8
        x = max(0, self.width() - self.mic_btn.width() - margin)
        y = max(0, self.height() - self.mic_btn.height() - margin)
        self.mic_btn.move(x, y)

    def _update_mic_button(self):
        if not hasattr(self, "mic_btn"):
            return
        if self._voice_mode:
            self.mic_btn.setText("🔴")
            self.mic_btn.setToolTip(
                "Идёт голосовой разговор. Нажмите, чтобы выключить микрофон."
            )
            self.mic_btn.setStyleSheet(
                "QPushButton {"
                " background: rgba(255, 255, 255, 235);"
                " border: 2px solid #e0245e; border-radius: 23px;"
                " font-size: 18px; padding: 0px;"
                "}"
                "QPushButton:hover { background: #ffe3ec; }"
            )
        else:
            self.mic_btn.setText("🎤")
            self.mic_btn.setToolTip(
                "Голосовой разговор без чата. Нажмите и говорите — Мона ответит голосом."
            )
            self.mic_btn.setStyleSheet(
                "QPushButton {"
                " background: rgba(255, 255, 255, 225);"
                " border: 2px solid #6ab04c; border-radius: 23px;"
                " font-size: 18px; padding: 0px;"
                "}"
                "QPushButton:hover { background: #ffffff; border-color: #4e8f34; }"
            )
        self.mic_btn.raise_()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._position_mic_button()

    def _resolve_live2d_model(self) -> str:
        model_dir = str(self.cfg.get("live2d", "model_dir", default="")).strip()
        if not model_dir:
            return ""
        # абсолютный или относительный к app_dir
        if not os.path.isabs(model_dir):
            model_dir = os.path.join(self.app_dir, model_dir)
        problems = check_live2d_model(model_dir)
        if problems:
            # модель повреждена/неполная — показываем спрайт и объясняем почему
            name = os.path.basename(os.path.normpath(model_dir))
            self._live2d_problem = f"Live2D-модель «{name}» не открывается: {'; '.join(problems)}. Показываю обычный спрайт."
            return ""
        self._live2d_problem = ""
        return model_dir

    def _setup_live2d(self, initial: bool = False):
        """Создаёт/переключает Live2D виджет в зависимости от настроек."""
        enabled = bool(self.cfg.get("live2d", "enabled", default=True))
        model_dir = self._resolve_live2d_model()
        want_live2d = enabled and bool(model_dir) and webengine_available()

        if want_live2d:
            if self._live2d is None:
                self._live2d = Live2DWidget(model_dir, self)
                self._live2d.setAttribute(Qt.WA_TranslucentBackground, True)
                self._live2d.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
                # вставляем в layout вместо label
                lay = self.layout()
                if lay is not None:
                    lay.addWidget(self._live2d)
                # Перехватываем события мыши из webview для перетаскивания/меню
                self._install_live2d_event_filter()
            else:
                # если модель изменилась — перезагрузим
                if os.path.normcase(os.path.normpath(self._live2d.current_model_path())) != os.path.normcase(os.path.normpath(model_dir)):
                    self._live2d.load_model(model_dir)
            self.label.hide()
            self._live2d.show()
            self._live2d_enabled = True
        else:
            # fallback на спрайт
            if self._live2d is not None:
                self._live2d.hide()
            self.label.show()
            self._live2d_enabled = False
        if hasattr(self, "mic_btn"):
            self._position_mic_button()
            self.mic_btn.raise_()

    def _install_live2d_event_filter(self):
        if not self._live2d or not self._live2d._view:
            return
        view = self._live2d._view
        view.installEventFilter(self)
        try:
            view.loadFinished.connect(lambda _ok: self._hook_webengine_children())
        except Exception:
            pass
        # focusProxy появляется после загрузки; попробуем позже тоже
        QTimer.singleShot(1000, self._hook_webengine_children)
        QTimer.singleShot(3000, self._hook_webengine_children)

    def _hook_webengine_children(self):
        if not self._live2d or not self._live2d._view:
            return
        view = self._live2d._view
        # Установим фильтр на всех дочерних виджетов (внутренний RenderWidget)
        for child in view.findChildren(QWidget):
            try:
                child.installEventFilter(self)
            except Exception:
                pass

    def eventFilter(self, obj, event):
        # Перехватываем мышь с webview, чтобы работали перетаскивание/ПКМ/двойной клик
        if self._live2d and self._live2d_enabled:
            view = self._live2d._view
            if view is not None and (obj is view or obj in view.findChildren(QWidget)):
                et = event.type()
                if et == QEvent.MouseButtonPress:
                    self.mousePressEvent(event)
                    return True
                if et == QEvent.MouseMove:
                    self.mouseMoveEvent(event)
                    return True
                if et == QEvent.MouseButtonRelease:
                    self.mouseReleaseEvent(event)
                    return True
                if et == QEvent.MouseButtonDblClick:
                    self.mouseDoubleClickEvent(event)
                    return True
                if et == QEvent.Wheel:
                    self.wheelEvent(event)
                    return True
                if et == QEvent.ContextMenu:
                    self._show_context_menu()
                    return True
        return super().eventFilter(obj, event)

    def _apply_window_flags(self):
        flags = Qt.FramelessWindowHint | Qt.Tool
        if bool(self.cfg.get("ui", "always_on_top", default=True)):
            flags |= Qt.WindowStaysOnTopHint
        # setWindowFlags() на мгновение прячет окно — не считаем это «скрытием персонажа»
        self._changing_flags = True
        try:
            self.setWindowFlags(flags)
            self.show()  # пересоздаёт winId при смене флагов
        finally:
            self._changing_flags = False
        if hasattr(self, "mic_btn"):
            self.mic_btn.raise_()

    def _apply_pixmap(self):
        pix = self._pixmaps.get(self._emotion) or self._pixmaps.get("idle")
        if pix:
            size = self._display_size()
            self.label.setPixmap(pix.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation))

    # --- масштабирование колёсиком мыши ---
    def _persist_zoom(self):
        self.cfg.set(round(float(self._zoom), 3), "ui", "zoom")
        self.cfg.set(int(self.x()), "ui", "start_x")
        self.cfg.set(int(self.y()), "ui", "start_y")
        self.cfg.save()

    def zoom_by(self, factor: float):
        new_zoom = max(0.5, min(3.0, float(self._zoom) * float(factor)))
        if abs(new_zoom - self._zoom) < 1e-3:
            return
        self._apply_zoom(new_zoom)

    def _apply_zoom(self, new_zoom: float):
        """Изменить размер аватара. Live2D перерисовывается в новом разрешении,
        поэтому качество не теряется; спрайт масштабируется с посильным сглаживанием."""
        old_center = self.frameGeometry().center()
        self._zoom = float(new_zoom)
        size = self._display_size()
        self.label.setFixedSize(size, size)
        self._apply_pixmap()
        self.resize(size, size)

        # сохраняем центр окна на месте
        x = old_center.x() - size // 2
        y = old_center.y() - size // 2
        screen = QApplication.screenAt(old_center) or self.screen() or QApplication.primaryScreen()
        if screen is not None:
            geo = screen.availableGeometry()
            max_x = max(geo.left(), geo.right() - size + 1)
            max_y = max(geo.top(), geo.bottom() - size + 1)
            x = min(max(geo.left(), x), max_x)
            y = min(max(geo.top(), y), max_y)
        self.move(x, y)

        self._position_mic_button()
        if hasattr(self, "mic_btn"):
            self.mic_btn.raise_()
        # QWebEngineView может не успеть пересчитать canvas — попросим повторно
        if self._live2d_enabled and self._live2d:
            QTimer.singleShot(120, self._live2d.refit)
        self._zoom_save_timer.start(500)

    def wheelEvent(self, event):
        delta = 0
        try:
            delta = int(event.angleDelta().y())
        except Exception:
            delta = 0
        if not delta:
            try:
                pd = event.pixelDelta()
                delta = int(pd.y()) if pd is not None else 0
            except Exception:
                delta = 0
        if delta:
            self.zoom_by(1.1 if delta > 0 else (1.0 / 1.1))
            event.accept()
            return
        super().wheelEvent(event)

    def _init_tray(self):
        self.tray = QSystemTrayIcon(self)
        icon = self._pixmaps.get("idle")
        if icon:
            self.tray.setIcon(QIcon(icon))
        else:
            self.tray.setIcon(self.app.windowIcon())
        self.tray.setToolTip("Моё-АИ (RU) — Мона")

        menu = QMenu()
        act_chat = QAction("Открыть чат", self)
        act_chat.triggered.connect(self.open_chat)
        menu.addAction(act_chat)

        act_settings = QAction("Настройки...", self)
        act_settings.triggered.connect(self.open_settings)
        menu.addAction(act_settings)

        menu.addSeparator()
        act_show = QAction("Показать / скрыть персонажа", self)
        act_show.triggered.connect(self.toggle_visible)
        menu.addAction(act_show)

        act_top = QAction("Поверх всех окон", self)
        act_top.setCheckable(True)
        act_top.setChecked(bool(self.cfg.get("ui", "always_on_top", default=True)))
        act_top.triggered.connect(self.toggle_always_on_top)
        self._act_top = act_top
        menu.addAction(act_top)

        act_internet = QAction("🌐 Интернет-возможности", self)
        act_internet.setCheckable(True)
        act_internet.setChecked(is_internet_enabled(self.cfg))
        act_internet.triggered.connect(self.toggle_internet)
        self._act_internet = act_internet
        menu.addAction(act_internet)

        act_vpn = QAction("🛡 VPN: выключен", self)
        act_vpn.setCheckable(True)
        act_vpn.triggered.connect(lambda checked: self.toggle_vpn())
        self._act_vpn = act_vpn
        menu.addAction(act_vpn)

        menu.addSeparator()
        act_quit = QAction("Выход", self)
        act_quit.triggered.connect(self.quit_app)
        menu.addAction(act_quit)

        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.show()

    # --- поведение ---
    def _greet(self):
        if self._live2d_problem and bool(self.cfg.get("live2d", "enabled", default=True)):
            self.show_bubble(self._live2d_problem + " Другую модель можно выбрать в настройках.", seconds=15)
        else:
            self.show_bubble("Привет! Я Мона. Двойной клик — открыть чат, ПКМ — меню.")
        self.set_emotion("idle")

    def set_emotion(self, name: str, seconds: Optional[float] = None):
        canonical = normalize_emotion(name) or "idle"
        self._emotion_canonical = canonical
        sprite = _SPRITE_EMOTION.get(canonical, canonical)
        if sprite not in self._pixmaps:
            sprite = "idle"
        self._emotion = sprite
        self._apply_pixmap()
        if self._live2d_enabled and self._live2d:
            self._live2d.set_emotion(canonical)
        self._emotion_token += 1
        token = self._emotion_token
        if seconds and canonical not in ("idle", "neutral"):
            QTimer.singleShot(
                int(max(1.0, float(seconds)) * 1000),
                lambda: self._reset_emotion(token),
            )

    def _reset_emotion(self, token: int):
        if token == self._emotion_token:
            self.set_emotion("idle")

    def show_bubble(self, text: str, seconds: Optional[int] = None):
        if not text:
            return
        sec = int(self.cfg.get("ui", "show_bubble_seconds", default=12)) if seconds is None else int(seconds)
        self.bubble.set_text(text)
        self._place_bubble()
        self.bubble.show()
        self._bubble_timer.start(max(2, sec) * 1000)

    def _place_bubble(self):
        """Облачко справа сверху от персонажа, в пределах экрана, где он стоит."""
        geo = self.frameGeometry()
        screen = QApplication.screenAt(geo.center()) or self.screen() or QApplication.primaryScreen()
        area = screen.availableGeometry()
        bw, bh = self.bubble.width(), self.bubble.height()
        x = geo.right() - 10
        if x + bw > area.right() - 10:  # справа не помещается — ставим слева
            x = geo.left() - bw + 10
        y = geo.top() - bh + 30
        x = min(max(area.left() + 10, x), area.right() - bw - 10)
        y = min(max(area.top() + 10, y), area.bottom() - bh - 10)
        self.bubble.move(x, y)

    def show_reply(self, text: str, avatar_commands: Optional[list] = None):
        # показать в облачке (коротко) и озвучить
        short = text.strip()
        if len(short) > 500:
            short = short[:497] + "..."
        self.set_emotion("talk")
        has_emotion = False
        if avatar_commands:
            has_emotion = any(kind == "emotion" for kind, _ in avatar_commands)
            self.apply_avatar_commands(avatar_commands)
        if not has_emotion:
            QTimer.singleShot(2500, lambda: self.set_emotion("idle"))
        self.show_bubble(short)
        self._speak_async(text)

    def _speak_async(self, text: str):
        if not bool(self.cfg.get("tts", "enabled", default=True)):
            return
        engine = str(self.cfg.get("tts", "engine", default="sapi")).strip().lower()
        if engine in ("none", "off", ""):
            return
        # пока говорит TTS, микрофон слушать не должен (иначе услышит сам себя)
        if self._voice_mode:
            self._voice_pause()
        # ограничим длину озвучки, чтобы не говорить роман
        to_say = text.strip()
        if len(to_say) > 800:
            to_say = to_say[:800] + "..."
        self._tts_active += 1
        # движение рта во время озвучки (работает на любой Live2D-модели)
        if self._live2d_enabled and self._live2d:
            self._live2d.start_talking()
        self._tts.say(to_say, self.cfg, on_error=self.tts_error.emit, on_done=self.tts_done.emit)

    def is_speaking(self) -> bool:
        return self._tts_active > 0

    def stop_speaking(self):
        """«Замолчи»: оборвать текущую фразу и очередь озвучки."""
        self._tts.stop()

    def _show_tts_error_ui(self, msg: str):
        # вызывается уже в главном потоке через сигнал tts_error
        self.show_bubble(f"[TTS] {msg}", seconds=8)

    def _on_tts_done(self):
        """Вызывается из главного потока, когда озвучка закончила играть."""
        self._tts_active = max(0, self._tts_active - 1)
        if self._tts_active == 0 and self._live2d:
            self._live2d.stop_talking()
        if self._tts_active == 0 and self._voice_mode and self._voice_worker is None:
            self._voice_resume()

    # --- управление аватаром моделью (эмоции, жесты, перемещение) ---
    def apply_avatar_commands(self, commands: list):
        if not commands:
            return
        emotion_sec = float(self.cfg.get("avatar", "emotion_seconds", default=12))
        allow_movement = bool(self.cfg.get("avatar", "allow_movement", default=True))
        for item in commands:
            try:
                kind, value = item[0], item[1]
            except Exception:
                continue
            if kind == "emotion":
                emo = normalize_emotion(value)
                if emo:
                    self.set_emotion(emo, seconds=emotion_sec)
            elif kind == "motion":
                motion = normalize_motion(value)
                if motion:
                    self.play_motion(motion)
            elif kind == "move":
                if allow_movement:
                    direction = normalize_direction(value)
                    if direction:
                        self.avatar_move(direction)

    def play_motion(self, motion: str):
        """Проиграть жест аватара: сначала Live2D, иначе — небольшая анимация окна."""
        if self._live2d_enabled and self._live2d:
            self._live2d.play_motion(motion)
            return
        self._sprite_gesture(motion)

    def _sprite_gesture(self, motion: str):
        """Простая анимация для спрайтового режима (без Live2D)."""
        if motion in ("wave", "tap", "dance"):
            self.set_emotion("happy")
        elif motion == "nod":
            self._nudge(0, -12)
        elif motion == "shake":
            self._nudge(-14, 0)
        elif motion == "jump":
            self._nudge(0, -22)
        elif motion == "walk":
            self._nudge(24, 0)

    def _nudge(self, dx: int, dy: int):
        target = QPoint(self.x() + dx, self.y() + dy)
        self._animate_pos(target, duration=180, save=False)
        QTimer.singleShot(220, lambda: self._animate_pos(
            QPoint(self.x() - dx, self.y() - dy), duration=180, save=False
        ))

    def avatar_move(self, direction: str):
        """Физически переместить персонажа по экрану (команда [move:...])."""
        if direction not in ("left", "right", "up", "down", "center"):
            return
        screen = self.screen() or QApplication.primaryScreen()
        if screen is None:
            return
        geo = screen.availableGeometry()
        step = 180
        x, y = self.x(), self.y()
        if direction == "left":
            x -= step
        elif direction == "right":
            x += step
        elif direction == "up":
            y -= step
        elif direction == "down":
            y += step
        elif direction == "center":
            x = geo.center().x() - self.width() // 2

        max_x = max(geo.left(), geo.right() - self.width() + 1)
        max_y = max(geo.top(), geo.bottom() - self.height() + 1)
        x = min(max(geo.left(), x), max_x)
        y = min(max(geo.top(), y), max_y)
        self._animate_pos(QPoint(x, y), duration=850, save=True)

    def _animate_pos(self, target: QPoint, duration: int = 850, save: bool = True):
        if self._pos_anim is not None:
            try:
                self._pos_anim.stop()
            except Exception:
                pass
        anim = QPropertyAnimation(self, b"pos", self)
        anim.setDuration(max(60, int(duration)))
        anim.setStartValue(self.pos())
        anim.setEndValue(target)
        anim.setEasingCurve(QEasingCurve.InOutQuad)
        if save:
            anim.finished.connect(self._save_position)
        self._pos_anim = anim
        anim.start()

    def _save_position(self):
        self.cfg.set(int(self.x()), "ui", "start_x")
        self.cfg.set(int(self.y()), "ui", "start_y")
        self.cfg.save()

    # --- напоминания (произносим «напомни через час, сходить в магазин...») ---
    def _load_reminders(self):
        try:
            if not os.path.isfile(self._reminders_path):
                return
            with open(self._reminders_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, list):
                return
            now = time.time()
            changed = False
            for item in data:
                if not isinstance(item, dict):
                    continue
                text = str(item.get("text") or "").strip()
                fire_at = float(item.get("fire_at") or 0)
                done = bool(item.get("done"))
                if not text or fire_at <= 0:
                    continue
                if done:
                    # выполненные оставляем только недолго (для истории в файле)
                    if fire_at < now - 86400:
                        changed = True
                        continue
                    self._reminders.append([fire_at, text, True])
                    continue
                # просроченные, но не выполненные — сработают сразу после запуска
                if fire_at < now - 86400:
                    changed = True
                    continue
                self._reminders.append([fire_at, text, False])
            if any(not bool(it[2]) for it in self._reminders):
                self._reminder_timer.start(500)
            if changed:
                self._save_reminders()
        except Exception:
            pass

    def _save_reminders(self):
        try:
            os.makedirs(os.path.dirname(self._reminders_path), exist_ok=True)
            data = []
            for item in self._reminders:
                try:
                    fire_at, text, done = item[0], item[1], bool(item[2])
                except Exception:
                    continue
                data.append({"fire_at": float(fire_at), "text": str(text), "done": bool(done)})
            with open(self._reminders_path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def _schedule_reminders(self, text: str, lenient: bool = False) -> str:
        """Разобрать просьбу «напомни ...» и запланировать задачи. Пустая строка — если не просили."""
        tasks = parse_schedule(text, lenient=lenient)
        if not tasks:
            return ""
        lines = []
        now = time.time()
        for t in tasks:
            fire_at = now + t.delay
            self._reminders.append([fire_at, t.text, False])
            dt = datetime.fromtimestamp(fire_at)
            when = dt.strftime("%H:%M") if dt.date() == datetime.now().date() else dt.strftime("%d.%m %H:%M")
            if t.delay > 0:
                lines.append(f"• {when} (через {format_delay_ru(t.delay)}) — {t.text}")
            else:
                lines.append(f"• {when} — {t.text}")
        self._reminder_timer.start(500)
        self._save_reminders()
        if self._schedule_dialog is not None and self._schedule_dialog.isVisible():
            self._schedule_dialog.refresh()
        confirm = "Хорошо, напомню:\n" + "\n".join(lines)
        self.show_bubble(confirm, seconds=8)
        return confirm

    def _check_reminders(self):
        now = time.time()
        pending = False
        fired = False
        for item in self._reminders:
            if not item[2] and item[0] <= now:
                item[2] = True
                fired = True
                self._announce_reminder(item[1])
        for item in self._reminders:
            if not item[2]:
                pending = True
        if fired:
            self._save_reminders()
            if self._schedule_dialog is not None and self._schedule_dialog.isVisible():
                self._schedule_dialog.refresh()
        if pending:
            self._reminder_timer.start(500)
        else:
            self._reminder_timer.stop()

    def _announce_reminder(self, text: str):
        # показываем задачу и зачитываем её (TTS, если включён)
        self.show_bubble(text, seconds=15)
        self._speak_async(text)
        # дублируем в чат расписания, если открыт/создан
        try:
            if self._schedule_dialog is not None:
                msg = f"Напоминание: {text}"
                self._schedule_dialog._append("Мона", msg)
                self._schedule_dialog._save_history_entry("Мона", msg)
                if self._schedule_dialog.isVisible():
                    self._schedule_dialog.refresh()
        except Exception:
            pass

    # --- голосовой разговор без чата ---
    def toggle_voice_mode(self):
        if self._voice_mode:
            self.stop_voice_mode("Микрофон выключен.")
        else:
            self.start_voice_mode()

    def is_voice_mode_active(self) -> bool:
        return self._voice_mode

    def start_voice_mode(self):
        if self._voice_mode:
            return
        # микрофон окна чата и микрофон у персонажа не должны работать одновременно
        if self._chat_dialog is not None and self._chat_dialog.speech is not None:
            self._chat_dialog._stop_speech()
        if self._voice_worker is not None:
            self.show_bubble("Подождите: я ещё отвечаю…", seconds=5)
            return
        self._voice_mode = True
        self._voice_paused = False
        self._voice_idle_remaining_ms = self._voice_idle_ms
        self._update_mic_button()
        self.set_emotion("talk")
        self.show_bubble(
            "Слушаю вас… Говорите — чат открывать не нужно. "
            "После ответа снова буду слушать.",
            seconds=8,
        )
        self._voice_idle_timer.start(self._voice_idle_ms)
        self._start_voice_listen()

    def stop_voice_mode(self, message: str = ""):
        was_active = self._voice_mode or self._voice_speech is not None
        self._voice_mode = False
        self._voice_paused = False
        self._voice_idle_timer.stop()
        if self._voice_speech is not None:
            try:
                self._voice_speech.stop()
            except Exception:
                pass
        self._update_mic_button()
        self.set_emotion("idle")
        if message and was_active:
            self.show_bubble(message, seconds=6)

    def _on_voice_idle_timeout(self):
        if self._voice_mode:
            self.stop_voice_mode("Две минуты тишины — выключаю микрофон.")

    def _voice_pause(self):
        """Пауза слушания: пока Мона думает или говорит."""
        self._voice_paused = True
        if self._voice_idle_timer.isActive():
            self._voice_idle_remaining_ms = max(1000, self._voice_idle_timer.remainingTime())
            self._voice_idle_timer.stop()
        if self._voice_speech is not None:
            try:
                self._voice_speech.stop()
            except Exception:
                pass

    def _voice_resume(self):
        """Снова включить слушание после ответа и озвучки."""
        if not self._voice_mode:
            return
        self._voice_paused = False
        self.set_emotion("talk")
        if self._voice_idle_remaining_ms <= 0:
            self._voice_idle_remaining_ms = self._voice_idle_ms
        self._voice_idle_timer.start(self._voice_idle_remaining_ms)
        QTimer.singleShot(350, self._start_voice_listen)

    def _start_voice_listen(self):
        if not self._voice_mode or self._voice_paused:
            return
        if self._voice_speech is not None or self._voice_worker is not None:
            return
        if self._tts_active > 0:
            return
        w = SpeechWorker(self.models_stt_dir, self)
        w.status.connect(self._voice_on_status)
        w.partial.connect(self._voice_on_partial)
        w.done.connect(self._voice_on_heard)
        w.failed.connect(self._voice_on_failed)
        w.finished.connect(self._voice_on_listen_finished)
        self._voice_speech = w
        w.start()

    def _voice_on_status(self, text: str):
        if not self._voice_mode:
            return
        if "Скачиваю" in text or "Загружаю" in text:
            self.show_bubble(text, seconds=6)

    def _voice_on_partial(self, text: str):
        if not self._voice_mode or not text:
            return
        # пока человек говорит — таймер тишины не должен выключать микрофон
        if len(text) >= 3:
            self._voice_idle_remaining_ms = self._voice_idle_ms
            self._voice_idle_timer.start(self._voice_idle_ms)
        self.show_bubble(f"Слышу: {text}", seconds=4)

    def _voice_on_heard(self, text: str):
        text = (text or "").strip()
        if not self._voice_mode or not text:
            return
        if self._voice_worker is not None:
            return
        # любая новая фраза сбрасывает счётчик тишины на полные 2 минуты
        self._voice_idle_remaining_ms = self._voice_idle_ms
        self._voice_idle_timer.start(self._voice_idle_ms)
        self.memory.add_message("user", text)
        if self._chat_dialog is not None and self._chat_dialog.isVisible():
            self._chat_dialog._append("Вы", text)
        # напоминания типа «напомни через час, сходить в магазин...»
        confirm = self._schedule_reminders(text)
        if not confirm and is_reminder_without_time(text):
            confirm = REMINDER_NEED_TIME
        if confirm:
            self._voice_reply_local(confirm)
            return
        # интернет-команды выполняем локально, без LLM
        if self.handle_internet_command(text, source="voice"):
            return
        self._voice_ask(text)

    def _voice_reply_local(self, answer: str):
        """Локальный ответ (без LLM), например подтверждение напоминания."""
        answer = (answer or "").strip()
        if not answer:
            if self._voice_mode:
                self._voice_resume()
            return
        self.memory.add_message("assistant", answer)
        if self._chat_dialog is not None and self._chat_dialog.isVisible():
            self._chat_dialog._append("Мона", answer)
        self.set_emotion("happy")
        self.show_bubble(answer, seconds=10)
        self._speak_async(answer)
        # если TTS выключен, сами возобновим слушание
        if self._voice_mode and self._tts_active == 0:
            self._voice_resume()

    def _voice_ask(self, text: str):
        self._voice_pause()
        self.set_emotion("thinking")
        self.show_bubble("Думаю…", seconds=20)
        context = self.memory.get_context_messages(
            limit=int(self.cfg.get("memory", "max_context_messages", default=20))
        )
        ctx = context[:-1] if context and context[-1].get("role") == "user" else context
        self._voice_pending_avatar = []
        worker = LLMWorker(self.cfg, text, ctx, self.models_llm_dir, self)
        self._voice_worker = worker
        worker.avatar.connect(self._voice_on_avatar)
        worker.ok.connect(self._voice_on_answer)
        worker.err.connect(self._voice_on_error)
        worker.finished.connect(self._voice_on_answer_finished)
        worker.start()

    def _voice_on_avatar(self, commands: list):
        self._voice_pending_avatar = list(commands or [])

    def _voice_on_answer(self, answer: str):
        commands = list(self._voice_pending_avatar)
        self._voice_pending_avatar = []
        self.memory.add_message("assistant", answer)
        if self._chat_dialog is not None and self._chat_dialog.isVisible():
            self._chat_dialog._append("Мона", answer)
        self.show_reply(answer, commands)

    def _voice_on_error(self, err: str):
        short = err if len(err) <= 300 else err[:297] + "..."
        self.show_bubble("Ошибка: " + short, seconds=10)
        self.set_emotion("idle")
    def _voice_on_answer_finished(self):
        worker = self.sender()
        self._voice_worker = None
        if worker is not None:
            worker.deleteLater()
        if self._voice_mode and self._tts_active == 0:
            self._voice_resume()

    def _voice_on_failed(self, err: str):
        self.stop_voice_mode("Микрофон недоступен.")
        QMessageBox.warning(self, "Микрофон", err)

    def _voice_on_listen_finished(self):
        worker = self.sender()
        self._voice_speech = None
        if worker is not None:
            worker.deleteLater()
        if not self._voice_mode or self._voice_paused:
            return
        if self._voice_worker is not None or self._tts_active > 0:
            return
        # тишина в этот раз — просто продолжаем слушать,
        # а когда истечёт общий лимит тишины, таймер выключит микрофон
        QTimer.singleShot(200, self._start_voice_listen)

    # --- интернет-возможности (поиск, сайты, радио, фильмы) ---
    def handle_internet_command(self, text: str, source: str = "chat") -> bool:
        """Выполнить локальную команду (интернет, радио, «замолчи»). True — распознана."""
        if actions.is_stop_speaking_command(text):
            self.stop_speaking()
            if self._radio is not None and self._radio.is_playing():
                self._radio.stop()
            self.set_emotion("idle")
            if self._chat_dialog is not None and self._chat_dialog.isVisible():
                self._chat_dialog.status.setText("Молчу")
            if source == "voice" and self._voice_mode:
                QTimer.singleShot(300, self._voice_resume)
            self.show_bubble("🤐", seconds=2)
            return True

        cmd = actions.parse_local_command(text)
        if cmd is None:
            return False

        if cmd.kind in ("vpn_on", "vpn_off", "vpn_status"):
            if cmd.kind == "vpn_on":
                reply = self.vpn_service.connect_vpn()
            elif cmd.kind == "vpn_off":
                reply = self.vpn_service.disconnect_vpn()
            else:
                reply = self.vpn_service.status_text()
                if self.vpn_service.is_running():
                    self.vpn_service.check()
            if self.vpn_service.busy:
                self._vpn_reply_source = source  # итог сообщим, когда VPN переключится
            self._internet_reply(reply, source)
            return True

        if cmd.kind == "internet_status":
            self._internet_reply(
                actions.reply_internet_status(is_internet_enabled(self.cfg)), source
            )
            return True

        if cmd.kind in ("internet_on", "internet_off"):
            enabled = cmd.kind == "internet_on"
            self._apply_internet_enabled(enabled)
            self._internet_reply(
                actions.reply_internet_on() if enabled else actions.reply_internet_off(),
                source,
            )
            return True

        # всё остальное требует включённого интернета
        if not is_internet_enabled(self.cfg):
            self._internet_reply(actions.reply_internet_disabled(), source)
            return True

        if cmd.kind == "radio_stop":
            radio = self._get_radio()
            was_playing = bool(radio and (radio.is_playing() or radio.station_name))
            if radio is not None:
                radio.stop()
            self._internet_reply(actions.reply_radio_stopped(was_playing), source)
            return True

        if cmd.kind == "radio_status":
            radio = self._get_radio()
            name = ""
            if radio is not None and radio.is_playing():
                name = radio.station_name
            self._internet_reply(actions.reply_radio_status(name), source)
            return True

        if cmd.kind == "radio_play":
            station = cmd.station
            if station is None:
                last = str(self.cfg.get("internet", "radio_station", default=""))
                station = find_station(last) or default_station()
            radio = self._get_radio()
            if radio is None or not radio.available():
                self._internet_reply(actions.reply_radio_unavailable(), source)
                return True
            radio.set_volume(int(self.cfg.get("internet", "radio_volume", default=70)))
            if radio.play(station.url, station.name):
                self.cfg.set(station.name, "internet", "radio_station")
                self.cfg.save()
                self._internet_reply(actions.reply_radio_playing(station), source)
            else:
                self._internet_reply(
                    "Не получилось включить радио. Попробуй другую станцию.", source
                )
            return True

        if cmd.kind == "open_url":
            ok = open_url(cmd.url)
            self._internet_reply(actions.reply_open_url(cmd.url, ok), source)
            return True

        if cmd.kind in ("search", "movie"):
            if not cmd.query:
                if cmd.kind == "movie":
                    self._internet_reply(actions.reply_need_movie(), source)
                else:
                    self._internet_reply(actions.reply_need_query("найти"), source)
                return True
            self._start_search(cmd, source)
            return True

        return False

    def _apply_internet_enabled(self, enabled: bool):
        set_internet_enabled(self.cfg, enabled)
        if not enabled and self._radio is not None:
            self._radio.stop()
        act = getattr(self, "_act_internet", None)
        if act is not None:
            act.setChecked(bool(enabled))

    def toggle_internet(self, checked=None):
        """Переключатель из меню/трея: checked=None — инвертировать состояние."""
        enabled = (not is_internet_enabled(self.cfg)) if checked is None else bool(checked)
        self._apply_internet_enabled(enabled)
        self._internet_reply(
            actions.reply_internet_on() if enabled else actions.reply_internet_off(),
            "ui",
        )

    def _get_radio(self) -> Optional[RadioPlayer]:
        if self._radio is None:
            self._radio = RadioPlayer(
                int(self.cfg.get("internet", "radio_volume", default=70)), self
            )
            self._radio.error.connect(self._on_radio_error)
        return self._radio

    def _on_radio_error(self, message: str):
        short = (message or "").strip()
        if len(short) > 200:
            short = short[:197] + "..."
        if short:
            self.show_bubble(f"Радио: {short}", seconds=10)

    def _start_search(self, cmd: actions.LocalCommand, source: str):
        if self._search_worker is not None:
            self._internet_reply("Подожди немного, я ещё ищу прошлый запрос.", source)
            return
        max_results = int(self.cfg.get("internet", "max_results", default=5))
        full_query = f"{cmd.query} смотреть онлайн" if cmd.kind == "movie" else cmd.query
        worker = actions.SearchWorker(full_query, max_results, self)
        self._search_worker = worker
        if source == "voice":
            self._voice_pause()
        if source == "chat" and self._chat_dialog is not None:
            self._chat_dialog.status.setText("Ищу в интернете...")
        self.set_emotion("thinking")
        self.show_bubble("Ищу в интернете…", seconds=20)
        worker.ok.connect(
            lambda found, results: self._on_search_ok(
                found, results, cmd.kind, cmd.query, source
            )
        )
        worker.err.connect(lambda _q, err: self._on_search_err(err, source))
        worker.finished.connect(self._on_search_finished)
        worker.start()

    def _on_search_ok(self, found_query: str, results: list, kind: str,
                      original_query: str, source: str):
        engine = str(self.cfg.get("internet", "search_engine", default="yandex"))
        opened = False
        if bool(self.cfg.get("internet", "open_browser", default=True)):
            if kind == "movie" and results:
                opened = open_url(results[0].url)
                if not opened:
                    opened = open_url(search_page_url(found_query, engine))
            else:
                opened = open_url(search_page_url(found_query, engine))
        voice = source == "voice"
        if kind == "movie":
            reply = actions.format_movie_answer(original_query, results, opened, voice)
            spoken = actions.format_movie_answer(original_query, results, opened, True)
        else:
            reply = actions.format_search_answer(original_query, results, opened, voice)
            spoken = actions.format_search_answer(original_query, results, opened, True)
        self._internet_reply(reply, source, speak_text=spoken)

    def _on_search_err(self, err: str, source: str):
        self._internet_reply(actions.reply_internet_error(err), source)

    def _on_search_finished(self):
        worker = self.sender()
        self._search_worker = None
        if worker is not None:
            worker.deleteLater()

    def _internet_reply(self, text: str, source: str = "chat",
                        speak_text: Optional[str] = None):
        text = (text or "").strip()
        if not text:
            return
        spoken = (speak_text or text).strip()
        if source == "voice":
            self._voice_reply_local(text)
            return
        if source == "ui":
            self.set_emotion("happy")
            self.show_bubble(spoken if len(spoken) <= 500 else spoken[:497] + "...")
            self._speak_async(spoken)
            return
        if self._chat_dialog is not None and self._chat_dialog.isVisible():
            self._chat_dialog._append("Мона", text)
            self._chat_dialog.status.setText("Готово")
        self.memory.add_message("assistant", text)
        self.set_emotion("happy")
        self.show_bubble(spoken if len(spoken) <= 500 else spoken[:497] + "...")
        self._speak_async(spoken)

    # --- события мыши ---
    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            if self._pos_anim is not None:
                try:
                    self._pos_anim.stop()
                except Exception:
                    pass
            self._dragging = True
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()
        elif event.button() == Qt.RightButton:
            self._show_context_menu()
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._dragging and (event.buttons() & Qt.LeftButton):
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            if self.bubble.isVisible():
                self._place_bubble()  # облачко едет за персонажем
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._dragging = False
            # сохранить позицию
            self._save_position()
            event.accept()
        else:
            super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.open_chat()
            event.accept()
        else:
            super().mouseDoubleClickEvent(event)

    # --- меню / действия ---
    def _show_context_menu(self):
        menu = QMenu(self)
        a_voice = menu.addAction(
            "🔴 Выключить микрофон" if self._voice_mode else "🎤 Голосовой разговор (без чата)"
        )
        a1 = menu.addAction("💬 Открыть чат")
        a_sched = menu.addAction("📝 Расписание / напоминания")
        a2 = menu.addAction("⚙ Настройки...")
        a_net = menu.addAction(
            "🌐 Интернет: включён — выключить"
            if is_internet_enabled(self.cfg)
            else "🌐 Интернет: выключен — включить"
        )
        a_vpn = menu.addAction(
            "🛡 VPN: включён — выключить" if self.vpn_service.is_running() else "🛡 VPN: выключен — включить"
        )
        menu.addSeparator()
        a_mute = menu.addAction("🔇 Замолчать") if self.is_speaking() else None
        a3 = menu.addAction("👋 Сказать что-нибудь")
        a4 = menu.addAction("🔊 Повторить последнюю реплику")
        a_tap = menu.addAction("✨ Анимация / тап по модели")
        menu.addSeparator()
        a_zoom_in = menu.addAction("🔍 Увеличить (колесо вверх)")
        a_zoom_out = menu.addAction("🔍 Уменьшить (колесо вниз)")
        a_zoom_reset = menu.addAction("🔍 Обычный размер")
        menu.addSeparator()
        a5 = menu.addAction("📁 Открыть папку моделей")
        a5b = menu.addAction("📁 Открыть папку Live2D-моделей")
        a6 = menu.addAction("📁 Открыть папку программы")
        menu.addSeparator()
        a_reload = menu.addAction("🔄 Перезагрузить Live2D-модель")
        a7 = menu.addAction("🧹 Очистить историю")
        a8 = menu.addAction("Скрыть")
        a9 = menu.addAction("Выход")

        chosen = menu.exec(QCursor.pos())
        if chosen == a_voice:
            self.toggle_voice_mode()
        elif chosen == a1:
            self.open_chat()
        elif chosen == a_sched:
            self.open_schedule_dialog()
        elif chosen == a2:
            self.open_settings()
        elif chosen == a_net:
            self.toggle_internet()
        elif chosen == a_vpn:
            self.toggle_vpn()
        elif a_mute is not None and chosen == a_mute:
            self.stop_speaking()
        elif chosen == a3:
            self.say_random()
        elif chosen == a4:
            self.repeat_last()
        elif chosen == a_tap:
            self.tap_model()
        elif chosen == a_zoom_in:
            self.zoom_by(1.15)
        elif chosen == a_zoom_out:
            self.zoom_by(1.0 / 1.15)
        elif chosen == a_zoom_reset:
            self._apply_zoom(1.0)
        elif chosen == a5:
            self._open_folder(os.path.join(self.app_dir, "models"))
        elif chosen == a5b:
            self._open_folder(os.path.join(self.app_dir, "models", "live2d"))
        elif chosen == a6:
            self._open_folder(self.app_dir)
        elif chosen == a_reload:
            self.reload_live2d()
        elif chosen == a7:
            self.clear_history()
        elif chosen == a8:
            self.hide()
        elif chosen == a9:
            self.quit_app()

    def tap_model(self):
        if self._live2d_enabled and self._live2d:
            self._live2d.tap()
            self.show_bubble("✨", seconds=2)
        else:
            self.say_random()

    def reload_live2d(self):
        self._setup_live2d(initial=False)
        if self._live2d_enabled and self._live2d:
            self._live2d.reload()
            self.show_bubble("Live2D-модель перезагружена.", seconds=4)
        else:
            self.show_bubble("Live2D-модель не включена (используется спрайт).", seconds=5)

    def _open_folder(self, path: str):
        os.makedirs(path, exist_ok=True)
        try:
            os.startfile(path)  # type: ignore[attr-defined]
        except Exception:
            pass

    def say_random(self):
        phrases = [
            "Я рядом, если хочешь поболтать.",
            "Можно открыть настройки и выбрать модель или голос.",
            "Модели можно просто положить в папку models — я их увижу.",
            "Если хочешь, расскажи, как проходит твой день.",
            "Всё работает локально, а настройки — на русском.",
        ]
        text = random.choice(phrases)
        self.set_emotion("happy")
        self.show_bubble(text)
        self._speak_async(text)
        QTimer.singleShot(2500, lambda: self.set_emotion("idle"))

    def repeat_last(self):
        msgs = self.memory.get_recent_messages(limit=50)
        last = ""
        for m in reversed(msgs):
            if m.get("role") == "assistant" and m.get("content"):
                last = str(m["content"])
                break
        if not last:
            self.show_bubble("Пока нет реплик для повтора.")
            return
        self.show_bubble(last[:500] + ("..." if len(last) > 500 else ""))
        self._speak_async(last)

    def open_chat(self):
        if self._chat_dialog is None:
            self._chat_dialog = ChatDialog(
                self.cfg, self.memory, self.models_llm_dir,
                self.models_tts_dir, self.models_stt_dir, self,
            )
        self._chat_dialog.show()
        self._chat_dialog.raise_()
        self._chat_dialog.activateWindow()
        self.set_emotion("talk")

    def open_schedule_dialog(self):
        if self._schedule_dialog is None:
            self._schedule_dialog = ScheduleDialog(self)
        self._schedule_dialog.refresh()
        self._schedule_dialog.show()
        self._schedule_dialog.raise_()
        self._schedule_dialog.activateWindow()

    def open_settings(self):
        dlg = SettingsDialog(self.cfg, self.app_dir, self)
        if dlg.exec() == QDialog.Accepted:
            # применяем настройки на лету
            new_size = int(self.cfg.get("ui", "sprite_size", default=320))
            if new_size != self._sprite_size:
                self._sprite_size = new_size
                self._apply_zoom(self._zoom)
                self._apply_pixmap()
            self.bubble.max_width = int(self.cfg.get("ui", "bubble_width", default=320))
            # обновить флаги поверх окон
            self._apply_window_flags()
            if hasattr(self, "_act_top"):
                self._act_top.setChecked(bool(self.cfg.get("ui", "always_on_top", default=True)))
            if hasattr(self, "_act_internet"):
                self._act_internet.setChecked(is_internet_enabled(self.cfg))
            if self._radio is not None:
                self._radio.set_volume(
                    int(self.cfg.get("internet", "radio_volume", default=70))
                )
                if not is_internet_enabled(self.cfg):
                    self._radio.stop()
            # Live2D модель могла измениться
            self._setup_live2d(initial=False)
            self.show_bubble("Настройки сохранены.")

    # --- VPN ---
    def toggle_vpn(self):
        text = self.vpn_service.disconnect_vpn() if self.vpn_service.is_running() else self.vpn_service.connect_vpn()
        if self.vpn_service.busy:
            self._vpn_reply_source = "bubble"
        self.show_bubble(text, seconds=6)

    def _on_vpn_status(self, text: str, running: bool):
        if hasattr(self, "_act_vpn"):
            self._act_vpn.setChecked(running)
            self._act_vpn.setText("🛡 VPN: включён" if running else "🛡 VPN: выключен")
        self.tray.setToolTip("Моё-АИ (RU) — Мона" + (" · 🛡 VPN" if running else ""))
        src, self._vpn_reply_source = self._vpn_reply_source, ""
        if src in ("chat", "voice"):  # пользователь сам просил — сообщаем итог
            self._internet_reply(text, src)
        elif src:
            self.show_bubble(text, seconds=8)

    def _vpn_autostart(self):
        if bool(self.cfg.get("vpn", "autostart", default=False)) and self.vpn_service.selected_server():
            self.vpn_service.connect_vpn()
            if self.vpn_service.busy:
                self._vpn_reply_source = "bubble"

    def clear_history(self):
        if self._chat_dialog is not None:
            self._chat_dialog.clear_history()
            return
        res = QMessageBox.question(self, "Очистить историю", "Удалить всю историю диалога? Это действие необратимо.")
        if res == QMessageBox.Yes:
            self.memory.clear_history()
            self.show_bubble("История очищена.")

    def toggle_visible(self):
        if self.isVisible():
            self.hide()
        else:
            self.show()
            self.raise_()

    def toggle_always_on_top(self, checked: bool):
        self.cfg.set(bool(checked), "ui", "always_on_top")
        self.cfg.save()
        self._apply_window_flags()
        if hasattr(self, "_act_top"):
            self._act_top.setChecked(bool(checked))

    def _on_tray_activated(self, reason):
        if reason == QSystemTrayIcon.Trigger:
            self.toggle_visible()
        elif reason == QSystemTrayIcon.DoubleClick:
            self.open_chat()

    def quit_app(self):
        # сохранить позицию и масштаб
        if self._search_worker is not None:
            self._search_worker.wait(2000)
        if self._radio is not None:
            self._radio.stop()
        self.stop_voice_mode()
        self._tts.stop()
        self.vpn_service.shutdown()
        if self._live2d:
            self._live2d.stop_talking()
        self.cfg.set(int(self.x()), "ui", "start_x")
        self.cfg.set(int(self.y()), "ui", "start_y")
        self.cfg.set(round(float(self._zoom), 3), "ui", "zoom")
        try:
            self.cfg.save()
        except Exception:
            pass
        self.tray.hide()
        self.bubble.hide()
        self.app.quit()

    def closeEvent(self, event):
        # закрытие окна = спрятать в трей (не выход)
        event.ignore()
        self.hide()
        self.tray.showMessage("Моё-АИ (RU)", "Я свернулась в трей. Двойной клик по иконке — открыть чат.", QSystemTrayIcon.Information, 3000)

    def hideEvent(self, event):
        # если персонажа скрыли — микрофон выключаем (приватность) и закрываем рот
        if self._live2d:
            self._live2d.stop_talking()
        if self._voice_mode and not self._changing_flags:
            self.stop_voice_mode("Микрофон выключен: персонаж скрыт.")
        super().hideEvent(event)
