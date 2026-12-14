# -*- coding: utf-8 -*-
"""Окно настроек: LLM, TTS, интерфейс, память. Всё на русском."""

from __future__ import annotations

import os
from copy import deepcopy
from typing import Optional
from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QFont
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFormLayout,
    QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox, QPushButton, QProgressBar,
    QPlainTextEdit, QScrollArea, QSpinBox, QTabWidget, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget, QListWidget, QListWidgetItem, QGroupBox,
)

from .config import Config
from .model_manager import scan_llm_models, scan_tts_models, describe_model
from .model_catalog import (
    CATALOG, CatalogModel, ModelDownloadWorker, custom_model_from_url, download_state,
    human_size, partial_size,
)
from .tts_catalog import (
    TTS_CATALOG, TTSCatalogModel, TTSDownloadWorker, custom_tts_from_url,
    find_piper_exe, tts_download_state, tts_partial_size,
)
from .tts import list_sapi_voices
from .internet import apply_vpn_strategy, toggle_vpn_bypass
from .tts_status import detect_tts_status, STATE_OK, STATE_PARTIAL, STATE_MISSING, STATE_ERROR
from .live2d_widget import list_live2d_models, find_model3_json, webengine_available


class SettingsDialog(QDialog):
    def __init__(self, cfg: Config, app_dir: str, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.app_dir = app_dir
        self.models_llm_dir = os.path.join(app_dir, "models", "llm")
        self.models_tts_dir = os.path.join(app_dir, "models", "tts")
        # скачивание моделей: фоновый поток и отложенное закрытие окна
        self._dl_worker: Optional[ModelDownloadWorker] = None
        self._tts_dl_worker: Optional[TTSDownloadWorker] = None
        self._closing_action = ""
        self.setWindowTitle("Настройки — Моё-АИ (RU)")
        self.resize(880, 780)

        root = QVBoxLayout(self)
        self.tabs = QTabWidget()
        root.addWidget(self.tabs)

        self._build_llm_tab()
        self._build_download_tab()
        self._build_tts_tab()
        self._build_tts_download_tab()
        self._build_live2d_tab()
        self._build_ui_tab()
        self._build_internet_tab()
        self._build_vpn_tab()
        self._build_memory_tab()

        # кнопки
        btns = QHBoxLayout()
        btns.addStretch(1)
        self.btn_test_llm = QPushButton("Проверить LLM")
        self.btn_test_tts = QPushButton("Проверить голос (TTS)")
        self.btn_save = QPushButton("Сохранить")
        self.btn_cancel = QPushButton("Отмена")
        btns.addWidget(self.btn_test_llm)
        btns.addWidget(self.btn_test_tts)
        btns.addWidget(self.btn_save)
        btns.addWidget(self.btn_cancel)
        root.addLayout(btns)

        self.btn_cancel.clicked.connect(self.reject)
        self.btn_save.clicked.connect(self._save)
        self.btn_test_llm.clicked.connect(self._test_llm)
        self.btn_test_tts.clicked.connect(self._test_tts)
        self.tabs.currentChanged.connect(self._on_tab_changed)

    def _on_tab_changed(self, index: int):
        # Таблица статусов TTS подгоняет высоту строк только когда вкладка
        # получила реальную ширину (иначе текст считается перенесённым в узкую колонку).
        if getattr(self, "tts_tab", None) is self.tabs.widget(index):
            self._schedule_tts_status_fit()

    # ---------- LLM ----------
    def _build_llm_tab(self):
        tab = QWidget()
        form = QFormLayout(tab)

        self.llm_mode = QComboBox()
        self.llm_mode.addItem("API (OpenAI-совместимый сервер: Ollama / LM Studio / и т.п.)", "api")
        self.llm_mode.addItem("Локальная GGUF-модель из папки models/llm (встроенный llama.cpp)", "local")
        cur_mode = str(self.cfg.get("llm", "mode", default="api"))
        self.llm_mode.setCurrentIndex(0 if cur_mode != "local" else 1)

        # API
        self.base_url = QLineEdit(str(self.cfg.get("llm", "base_url", default="")))
        self.base_url.setPlaceholderText("http://127.0.0.1:11434/v1")
        self.api_key = QLineEdit(str(self.cfg.get("llm", "api_key", default="")))
        self.api_key.setPlaceholderText("Ключ API (если не нужен — оставьте пустым)")
        self.api_key.setEchoMode(QLineEdit.Password)
        self.model = QLineEdit(str(self.cfg.get("llm", "model", default="")))
        self.model.setPlaceholderText("Например: llama3.1:8b  или  qwen2.5:7b")

        # Local GGUF
        self.local_model = QComboBox()
        self.local_model.setEditable(True)
        self._refresh_llm_models()
        cur_local = str(self.cfg.get("llm", "local_model", default=""))
        if cur_local:
            i = self.local_model.findText(cur_local)
            if i >= 0:
                self.local_model.setCurrentIndex(i)
            else:
                self.local_model.setEditText(cur_local)

        btn_refresh_llm = QPushButton("Обновить список моделей")
        btn_refresh_llm.clicked.connect(self._refresh_llm_models)
        btn_open_llm = QPushButton("Открыть папку LLM-моделей")
        btn_open_llm.clicked.connect(lambda: self._open_folder(self.models_llm_dir))
        btn_download_llm = QPushButton("⬇ Скачать бесплатную модель...")
        btn_download_llm.clicked.connect(lambda: self.tabs.setCurrentWidget(self.download_tab))

        llm_btns = QHBoxLayout()
        llm_btns.addWidget(btn_refresh_llm)
        llm_btns.addWidget(btn_open_llm)
        llm_btns.addWidget(btn_download_llm)
        llm_btns_w = QWidget(); llm_btns_w.setLayout(llm_btns)

        self.temperature = QDoubleSpinBox()
        self.temperature.setRange(0.0, 2.0)
        self.temperature.setSingleStep(0.05)
        self.temperature.setValue(float(self.cfg.get("llm", "temperature", default=0.7)))

        self.max_tokens = QSpinBox()
        self.max_tokens.setRange(16, 32768)
        self.max_tokens.setValue(int(self.cfg.get("llm", "max_tokens", default=512)))

        self.timeout_sec = QSpinBox()
        self.timeout_sec.setRange(5, 600)
        self.timeout_sec.setValue(int(self.cfg.get("llm", "timeout_sec", default=120)))

        self.system_prompt = QPlainTextEdit()
        self.system_prompt.setPlainText(str(self.cfg.get("llm", "system_prompt", default="")))
        self.system_prompt.setMinimumHeight(140)

        form.addRow("Режим LLM:", self.llm_mode)
        form.addRow("URL API (OpenAI-compatible):", self.base_url)
        form.addRow("API ключ:", self.api_key)
        form.addRow("Имя модели (для API):", self.model)
        form.addRow("Локальная модель (GGUF из models/llm):", self.local_model)
        form.addRow("", llm_btns_w)
        form.addRow("Температура:", self.temperature)
        form.addRow("Макс. токенов ответа:", self.max_tokens)
        form.addRow("Таймаут (сек):", self.timeout_sec)
        form.addRow("Системный промпт (характер):", self.system_prompt)

        hint = QLabel(
            "Как выбрать LLM:\n"
            "• API (проще): установите Ollama/LM Studio, скачайте модель там, укажите URL и имя модели.\n"
            "• Локальный файл: положите .gguf в папку models/llm, нажмите «Обновить список моделей» и выберите файл.\n"
            "  Программа сама запустит встроенный движок llama.cpp из tools/llama — ничего устанавливать не нужно.\n"
            "• Нет модели? Откройте вкладку «⬇ Скачать LLM» — там список бесплатных моделей с кнопкой «Скачать».\n"
            f"Папка LLM-моделей: {self.models_llm_dir}"
        )
        hint.setWordWrap(True)
        hint.setTextInteractionFlags(Qt.TextSelectableByMouse)
        hint.setStyleSheet("color:#555;")
        form.addRow("", hint)

        self.tabs.addTab(tab, "LLM (мозг)")

    def _refresh_llm_models(self):
        current = self.local_model.currentText() if hasattr(self, "local_model") else ""
        self.local_model.clear()
        self.local_model.addItem("(не выбрано)", "")
        for m in scan_llm_models(self.models_llm_dir):
            rel = os.path.relpath(m.path, self.models_llm_dir)
            self.local_model.addItem(describe_model(m), rel)
        if current:
            found = False
            for i in range(self.local_model.count()):
                if self.local_model.itemData(i) == current or self.local_model.itemText(i) == current:
                    self.local_model.setCurrentIndex(i)
                    found = True
                    break
            if not found:
                self.local_model.setEditText(current)

    # ---------- Скачивание LLM-моделей ----------
    def _build_download_tab(self):
        tab = QWidget()
        layout = QVBoxLayout(tab)

        intro = QLabel(
            "Бесплатные LLM-модели (GGUF) с прямыми ссылками на Hugging Face. "
            "Нажмите «Скачать выбранную» — файл сохранится в папку models/llm "
            "и сразу появится в списке локальных моделей на вкладке «LLM (мозг)».\n"
            "Интернет нужен только для скачивания: потом модель работает офлайн. "
            "Большие модели (7B и выше) требуют много ОЗУ и места на диске."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        self.dl_table = QTableWidget(0, 6)
        self.dl_table.setHorizontalHeaderLabels(
            ["Модель", "Размер", "ОЗУ", "Язык", "Статус", "Для чего"]
        )
        self.dl_table.verticalHeader().setVisible(False)
        self.dl_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.dl_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.dl_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.dl_table.setWordWrap(True)
        self.dl_table.setMinimumHeight(300)
        header = self.dl_table.horizontalHeader()
        for col in range(5):
            header.setSectionResizeMode(col, QHeaderView.Interactive)
        header.setSectionResizeMode(5, QHeaderView.Stretch)
        self.dl_table.setColumnWidth(0, 215)
        self.dl_table.setColumnWidth(1, 80)
        self.dl_table.setColumnWidth(2, 75)
        self.dl_table.setColumnWidth(3, 100)
        self.dl_table.setColumnWidth(4, 110)
        self.dl_table.itemSelectionChanged.connect(self._refresh_download_details)
        layout.addWidget(self.dl_table, 1)

        self.dl_url_label = QLabel("")
        self.dl_url_label.setWordWrap(True)
        self.dl_url_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.dl_url_label.setStyleSheet("color:#555;")
        layout.addWidget(self.dl_url_label)

        btns = QHBoxLayout()
        self.btn_dl = QPushButton("⬇ Скачать выбранную")
        self.btn_dl.clicked.connect(self._download_selected)
        self.btn_dl_cancel = QPushButton("Отменить скачивание")
        self.btn_dl_cancel.clicked.connect(self._cancel_download)
        self.btn_dl_cancel.setEnabled(False)
        self.btn_dl_page = QPushButton("Страница модели ↗")
        self.btn_dl_page.clicked.connect(self._open_catalog_page)
        self.btn_dl_link = QPushButton("Копировать ссылку")
        self.btn_dl_link.clicked.connect(self._copy_catalog_link)
        self.btn_dl_folder = QPushButton("Открыть папку models/llm")
        self.btn_dl_folder.clicked.connect(lambda: self._open_folder(self.models_llm_dir))
        btns.addWidget(self.btn_dl)
        btns.addWidget(self.btn_dl_cancel)
        btns.addWidget(self.btn_dl_page)
        btns.addWidget(self.btn_dl_link)
        btns.addWidget(self.btn_dl_folder)
        btns_w = QWidget(); btns_w.setLayout(btns)
        layout.addWidget(btns_w)

        self.dl_progress = QProgressBar()
        self.dl_progress.setRange(0, 100)
        self.dl_progress.setValue(0)
        self.dl_progress.setVisible(False)
        layout.addWidget(self.dl_progress)

        self.dl_status = QLabel("")
        self.dl_status.setWordWrap(True)
        self.dl_status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.dl_status)

        custom_group = QGroupBox("Или скачать по своей ссылке")
        custom_layout = QHBoxLayout(custom_group)
        self.dl_custom_url = QLineEdit()
        self.dl_custom_url.setPlaceholderText("Прямая ссылка на файл .gguf (например, с Hugging Face)")
        self.dl_custom_url.returnPressed.connect(self._download_custom)
        self.btn_dl_custom = QPushButton("Скачать по ссылке")
        self.btn_dl_custom.clicked.connect(self._download_custom)
        custom_layout.addWidget(self.dl_custom_url, 1)
        custom_layout.addWidget(self.btn_dl_custom)
        layout.addWidget(custom_group)

        hint = QLabel(
            "Все модели в списке можно скачивать и использовать бесплатно, но у каждой "
            "своя лицензия (Apache-2.0, MIT, Llama, Gemma Terms) — подробности на странице модели. "
            f"Папка: {self.models_llm_dir}"
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#555;")
        hint.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(hint)

        self.download_tab = tab
        self.tabs.addTab(tab, "⬇ Скачать LLM")

        self._refresh_download_table()
        # по умолчанию выделяем рекомендуемую модель 1.5B
        for i, m in enumerate(CATALOG):
            if m.key == "qwen2.5-1.5b":
                self.dl_table.selectRow(i)
                break

    def _selected_catalog_model(self) -> Optional[CatalogModel]:
        row = self.dl_table.currentRow()
        if 0 <= row < len(CATALOG):
            return CATALOG[row]
        return CATALOG[0] if CATALOG else None

    def _refresh_download_table(self):
        if not hasattr(self, "dl_table"):
            return
        current_key = ""
        sel = self._selected_catalog_model()
        if sel is not None:
            current_key = sel.key

        self.dl_table.blockSignals(True)
        self.dl_table.setRowCount(len(CATALOG))
        for row, m in enumerate(CATALOG):
            state = download_state(self.models_llm_dir, m)
            if state == "done":
                status_text = "✅ скачана"
            elif state == "partial":
                status_text = f"⏳ {human_size(partial_size(self.models_llm_dir, m))} из {human_size(m.size_bytes)}"
            elif state == "broken":
                status_text = "⚠️ неполный файл"
            else:
                status_text = "—"

            title_item = QTableWidgetItem(m.title)
            title_item.setData(Qt.UserRole, m.key)
            title_item.setToolTip(
                f"{m.title}\nПараметры: {m.params or '?'}, квантование Q4_K_M\n"
                f"Размер файла: {human_size(m.size_bytes)}\n"
                f"Лицензия: {m.license or 'см. сайт'}\n{m.url}"
            )
            if state == "done":
                f = QFont(); f.setBold(True)
                title_item.setFont(f)

            size_item = QTableWidgetItem(human_size(m.size_bytes))
            ram_item = QTableWidgetItem(m.ram or "—")
            lang_item = QTableWidgetItem(m.language or "—")
            status_item = QTableWidgetItem(status_text)
            note_item = QTableWidgetItem(m.note)
            note_item.setToolTip(m.note)
            if state == "done":
                status_item.setForeground(QColor("#1b5e20"))
            elif state in ("partial", "broken"):
                status_item.setForeground(QColor("#8a5a00"))

            for col, item in enumerate((title_item, size_item, ram_item, lang_item,
                                        status_item, note_item)):
                item.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
                self.dl_table.setItem(row, col, item)

        # восстановить выделение
        target_row = 0
        for i, m in enumerate(CATALOG):
            if m.key == current_key:
                target_row = i
                break
        self.dl_table.selectRow(target_row)
        self.dl_table.blockSignals(False)
        self.dl_table.resizeRowsToContents()
        self._refresh_download_details()

    def _refresh_download_details(self):
        if not hasattr(self, "dl_url_label"):
            return
        m = self._selected_catalog_model()
        if m is None:
            self.dl_url_label.setText("")
            return
        self.dl_url_label.setText(
            f"Страница модели: {m.page_url}\nПрямая ссылка на файл: {m.url}"
        )

    def _open_catalog_page(self):
        m = self._selected_catalog_model()
        if m is not None:
            QDesktopServices.openUrl(QUrl(m.page_url))

    def _copy_catalog_link(self):
        m = self._selected_catalog_model()
        if m is not None:
            QApplication.clipboard().setText(m.url)
            self.dl_status.setText("Прямая ссылка скопирована в буфер обмена.")

    def _download_selected(self):
        m = self._selected_catalog_model()
        if m is None:
            return
        if m.size_bytes >= 1500 * 1024 * 1024:
            res = QMessageBox.question(
                self, "Скачать модель?",
                f"Скачать «{m.title}»?\n\n"
                f"Размер: {human_size(m.size_bytes)}. Нужно примерно {m.ram} ОЗУ.\n"
                "Скачивание может занять время — его можно отменить, "
                "и при следующей попытке оно продолжится с того же места.",
            )
            if res != QMessageBox.Yes:
                return
        self._start_download(m)

    def _download_custom(self):
        m = custom_model_from_url(self.dl_custom_url.text())
        if m is None:
            QMessageBox.warning(self, "Ссылка", "Введите прямую ссылку http(s) на файл .gguf.")
            return
        if os.path.exists(os.path.join(self.models_llm_dir, m.filename)):
            if QMessageBox.question(
                self, "Файл уже есть",
                f"Файл «{m.filename}» уже есть в models/llm. Скачать заново?",
            ) != QMessageBox.Yes:
                return
        self._start_download(m)

    def _start_download(self, model: CatalogModel):
        if self._running_downloads():
            QMessageBox.information(
                self, "Скачивание",
                "Уже идёт скачивание. Дождитесь окончания или нажмите «Отменить скачивание».",
            )
            return
        self._set_downloading(True)
        self.dl_progress.setVisible(True)
        self.dl_progress.setRange(0, 0)
        self.dl_progress.setValue(0)
        self.dl_status.setText(f"Начинаю скачивание «{model.title}»...")

        worker = ModelDownloadWorker(model, self.models_llm_dir, self)
        self._dl_worker = worker
        worker.progress.connect(self._on_dl_progress)
        worker.status.connect(self._on_dl_status)
        worker.ok.connect(self._on_dl_ok)
        worker.fail.connect(self._on_dl_fail)
        worker.finished.connect(self._on_dl_finished)
        worker.start()

    def _set_downloading(self, busy: bool):
        for w in (self.btn_dl, self.btn_dl_page, self.btn_dl_custom, self.dl_table):
            w.setEnabled(not busy)
        self.btn_dl_cancel.setEnabled(busy)

    def _cancel_download(self):
        if self._dl_worker is not None and self._dl_worker.isRunning():
            self.btn_dl_cancel.setEnabled(False)
            self.dl_status.setText("Останавливаю скачивание (скачанная часть сохранится)...")
            self._dl_worker.cancel()

    def _on_dl_status(self, text: str):
        self.dl_status.setText(text)

    def _on_dl_progress(self, done: int, total: int, speed: float):
        if total > 0:
            pct = max(0, min(100, int(done * 100 / total)))
            self.dl_progress.setRange(0, 100)
            self.dl_progress.setValue(pct)
            self.dl_progress.setFormat(f"{pct}% — {human_size(done)} из {human_size(total)}")
        else:
            self.dl_progress.setRange(0, 0)
            self.dl_progress.setFormat(f"{human_size(done)}")
        speed_text = f" • {human_size(int(speed))}/с" if speed > 0 else ""
        self.dl_status.setText(f"Скачано {human_size(done)} из {human_size(total)}{speed_text}")

    def _on_dl_ok(self, path: str):
        self.dl_progress.setRange(0, 100)
        self.dl_progress.setValue(100)
        self.dl_status.setText(f"Готово: {os.path.basename(path)}")
        self._refresh_download_table()
        self._refresh_llm_models()

        # сразу выбираем скачанный файл в списке локальных моделей
        rel = os.path.relpath(path, self.models_llm_dir)
        idx = self.local_model.findData(rel)
        if idx < 0:
            idx = self.local_model.findText(rel)
        if idx >= 0:
            self.local_model.setCurrentIndex(idx)

        if self._closing_action:
            return
        QMessageBox.information(
            self, "Модель скачана",
            f"Модель сохранена:\n{path}\n\n"
            "Она уже выбрана в списке локальных моделей. Чтобы использовать её, "
            "выберите режим «Локальная GGUF-модель» и нажмите «Проверить LLM».",
        )

    def _on_dl_fail(self, message: str):
        self.dl_progress.setRange(0, 100)
        self.dl_progress.setValue(0)
        self.dl_status.setText("Скачивание не завершено.")
        self._refresh_download_table()
        if self._closing_action:
            return
        QMessageBox.warning(self, "Скачивание модели", message)

    def _on_dl_finished(self):
        w = self.sender()
        if w is self._dl_worker:
            self._dl_worker = None
        self._set_downloading(False)
        if isinstance(w, ModelDownloadWorker):
            w.deleteLater()
        self._finish_closing_if_idle()

    def _running_downloads(self):
        """Активные фоновые загрузки (LLM и TTS)."""
        out = []
        for w in (self._dl_worker, self._tts_dl_worker):
            if w is not None and w.isRunning():
                out.append(w)
        return out

    def _finish_closing_if_idle(self):
        """Закрыть окно, если оно ждало окончания всех загрузок."""
        if self._running_downloads():
            return
        action = self._closing_action
        if action:
            self._closing_action = ""
            if action == "accept":
                self.accept()
            else:
                super().reject()

    # ---------- TTS ----------
    def _build_tts_tab(self):
        tab = QWidget()
        outer = QVBoxLayout(tab)
        outer.setContentsMargins(0, 0, 0, 0)

        # --- Статус движков: видно сразу, не заходя в папку models/tts ---
        status_group = QGroupBox("Статус движков TTS — что работает сейчас")
        status_layout = QVBoxLayout(status_group)

        self.tts_status_table = QTableWidget(0, 3)
        self.tts_status_table.setHorizontalHeaderLabels(
            ["Движок", "Статус", "Подробности / что сделать"]
        )
        self.tts_status_table.verticalHeader().setVisible(False)
        self.tts_status_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tts_status_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tts_status_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tts_status_table.setWordWrap(True)
        self.tts_status_table.setMinimumHeight(200)
        self.tts_status_table.setMaximumHeight(300)
        header = self.tts_status_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Interactive)
        header.setSectionResizeMode(1, QHeaderView.Interactive)
        header.setSectionResizeMode(2, QHeaderView.Stretch)
        self.tts_status_table.setColumnWidth(0, 285)
        self.tts_status_table.setColumnWidth(1, 150)
        self.tts_status_table.cellClicked.connect(self._on_tts_status_clicked)
        status_layout.addWidget(self.tts_status_table)

        status_btns = QHBoxLayout()
        btn_recheck = QPushButton("Проверить ещё раз")
        btn_recheck.clicked.connect(self._recheck_tts)
        self.tts_status_path = QLabel(f"Папка моделей: {self.models_tts_dir}")
        self.tts_status_path.setStyleSheet("color:#555;")
        self.tts_status_path.setTextInteractionFlags(Qt.TextSelectableByMouse)
        status_btns.addWidget(btn_recheck)
        status_btns.addWidget(self.tts_status_path, 1)
        status_btns_w = QWidget(); status_btns_w.setLayout(status_btns)
        status_layout.addWidget(status_btns_w)

        outer.addWidget(status_group)

        # --- Настройки движка (в прокручиваемой области) ---
        form_container = QWidget()
        form = QFormLayout(form_container)
        form.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        scroll.setWidget(form_container)
        outer.addWidget(scroll, 1)

        self.tts_enabled = QCheckBox("Включить озвучку ответов")
        self.tts_enabled.setChecked(bool(self.cfg.get("tts", "enabled", default=True)))

        self.tts_engine = QComboBox()
        self.tts_engine.addItem("Голос Windows (SAPI) — просто и работает сразу", "sapi")
        self.tts_engine.addItem("Piper (локальная модель .onnx из папки models/tts)", "piper")
        self.tts_engine.addItem("Silero (локальная модель, нужен torch)", "silero")
        self.tts_engine.addItem("Внешний HTTP TTS-сервер", "external")
        self.tts_engine.addItem("Отключено", "none")
        cur_engine = str(self.cfg.get("tts", "engine", default="sapi"))
        for i in range(self.tts_engine.count()):
            if self.tts_engine.itemData(i) == cur_engine:
                self.tts_engine.setCurrentIndex(i)
                break

        # SAPI
        self.sapi_voice = QComboBox()
        self.sapi_voice.setEditable(True)
        self._refresh_sapi_voices()
        cur_voice = str(self.cfg.get("tts", "sapi_voice", default=""))
        if cur_voice:
            j = self.sapi_voice.findText(cur_voice)
            if j >= 0:
                self.sapi_voice.setCurrentIndex(j)
            else:
                self.sapi_voice.setEditText(cur_voice)

        self.sapi_rate = QSpinBox()
        self.sapi_rate.setRange(-10, 10)
        self.sapi_rate.setValue(int(self.cfg.get("tts", "sapi_rate", default=2)))

        self.sapi_volume = QSpinBox()
        self.sapi_volume.setRange(0, 100)
        self.sapi_volume.setValue(int(self.cfg.get("tts", "sapi_volume", default=100)))

        # Piper
        self.piper_model = QComboBox()
        self.piper_model.setEditable(True)
        self._refresh_tts_models()
        cur_piper = str(self.cfg.get("tts", "piper_model", default=""))
        if cur_piper:
            j = self.piper_model.findData(cur_piper)
            if j < 0:
                j = self.piper_model.findText(cur_piper)
            if j >= 0:
                self.piper_model.setCurrentIndex(j)
            else:
                self.piper_model.setEditText(cur_piper)

        self.piper_exe = QLineEdit(str(self.cfg.get("tts", "piper_exe", default="")))
        self.piper_exe.setPlaceholderText("Путь к piper.exe (или положите в models/tts/piper/)")

        # Тембр голоса: обычный или «аниме» (тон выше, длительность та же)
        self.piper_pitch = QComboBox()
        self.piper_pitch.addItem("Обычный голос (1.00)", 1.0)
        self.piper_pitch.addItem("Милее / моложе (1.15)", 1.15)
        self.piper_pitch.addItem("Аниме-девочка (1.30)", 1.30)
        self.piper_pitch.addItem("Очень высокий (1.45)", 1.45)
        self.piper_pitch.setToolTip(
            "Поднимает тон голоса (например, Ирины), не меняя скорость речи.\n"
            "1.15 — мягче и моложе, 1.30–1.45 — «аниме»-тембр."
        )
        try:
            cur_pitch = float(self.cfg.get("tts", "piper_pitch", default=1.0) or 1.0)
        except (TypeError, ValueError):
            cur_pitch = 1.0
        best = min(range(self.piper_pitch.count()),
                   key=lambda i: abs(float(self.piper_pitch.itemData(i)) - cur_pitch))
        self.piper_pitch.setCurrentIndex(best)

        btn_refresh_tts = QPushButton("Обновить список TTS-моделей")
        btn_refresh_tts.clicked.connect(self._refresh_tts_models)
        btn_open_tts = QPushButton("Открыть папку TTS-моделей")
        btn_open_tts.clicked.connect(lambda: self._open_folder(self.models_tts_dir))
        btn_download_tts = QPushButton("⬇ Скачать бесплатный голос...")
        btn_download_tts.clicked.connect(
            lambda: self.tabs.setCurrentWidget(self.tts_download_tab))
        tts_btns = QHBoxLayout()
        tts_btns.addWidget(btn_refresh_tts)
        tts_btns.addWidget(btn_open_tts)
        tts_btns.addWidget(btn_download_tts)
        tts_btns_w = QWidget(); tts_btns_w.setLayout(tts_btns)

        # Silero
        self.silero_model = QLineEdit(str(self.cfg.get("tts", "silero_model", default="silero_ru")))
        self.silero_speaker = QLineEdit(str(self.cfg.get("tts", "silero_speaker", default="xenia")))
        self.silero_speaker.setPlaceholderText("Например: xenia, aidar, baya, kseniya, eugene")

        # External
        self.external_url = QLineEdit(str(self.cfg.get("tts", "external_url", default="http://127.0.0.1:5002/api/tts")))
        self.external_voice = QLineEdit(str(self.cfg.get("tts", "external_voice", default="")))

        form.addRow("", self.tts_enabled)
        form.addRow("Движок TTS:", self.tts_engine)
        form.addRow("Голос Windows (SAPI):", self.sapi_voice)
        form.addRow("Скорость SAPI (-10..10):", self.sapi_rate)
        form.addRow("Громкость SAPI (0..100):", self.sapi_volume)
        form.addRow("Модель Piper (из models/tts):", self.piper_model)
        form.addRow("Путь к piper.exe:", self.piper_exe)
        form.addRow("Тембр голоса (аниме):", self.piper_pitch)
        form.addRow("", tts_btns_w)
        form.addRow("Модель Silero:", self.silero_model)
        form.addRow("Голос Silero (speaker):", self.silero_speaker)
        form.addRow("URL внешнего TTS:", self.external_url)
        form.addRow("Голос внешнего TTS:", self.external_voice)

        hint = QLabel(
            "Как выбрать голос:\n"
            "• Проще всего: выберите «Голос Windows (SAPI)» и русский голос из списка.\n"
            "• Piper: положите piper.exe и модель (.onnx + .onnx.json) в models/tts/piper/, затем выберите модель.\n"
            "  Нет модели? Откройте вкладку «⬇ Скачать голос (TTS)» — там бесплатные голоса с кнопкой «Скачать».\n"
            "• Аниме-тембр: «Тембр голоса (аниме)» — поднимает тон любого голоса (1.15 мягче, 1.30–1.45 аниме).\n"
            "• Silero: положите .pt модель в models/tts/silero_ru/ (нужен torch).\n"
            f"Папка TTS-моделей: {self.models_tts_dir}"
        )
        hint.setWordWrap(True)
        hint.setTextInteractionFlags(Qt.TextSelectableByMouse)
        hint.setStyleSheet("color:#555;")
        form.addRow("", hint)

        self.tts_engine.currentIndexChanged.connect(lambda *_: self._refresh_tts_status())
        self._refresh_tts_status()

        self.tts_tab = tab
        self.tabs.addTab(tab, "TTS (голос)")

    def _refresh_sapi_voices(self):
        current = self.sapi_voice.currentText() if hasattr(self, "sapi_voice") else ""
        self.sapi_voice.clear()
        self.sapi_voice.addItem("(голос Windows по умолчанию)", "")
        try:
            voices = list_sapi_voices()
        except Exception:
            voices = []
        self._sapi_voices_cache = list(voices)
        for v in voices:
            self.sapi_voice.addItem(v, v)
        if current:
            j = self.sapi_voice.findText(current)
            if j >= 0:
                self.sapi_voice.setCurrentIndex(j)
            else:
                self.sapi_voice.setEditText(current)

    def _sapi_voice_value(self) -> str:
        """Имя выбранного голоса SAPI. Пусто = авто-выбор русского."""
        idx = self.sapi_voice.currentIndex()
        data = self.sapi_voice.itemData(idx) if idx >= 0 else None
        if data is not None:
            data = str(data).strip()
            if data:
                return data
        text = self.sapi_voice.currentText().strip()
        if text == "(голос Windows по умолчанию)":
            return ""
        return text

    def _piper_model_value(self) -> str:
        """Относительный путь к модели Piper. Пусто = авто-поиск .onnx в models/tts."""
        idx = self.piper_model.currentIndex()
        data = self.piper_model.itemData(idx) if idx >= 0 else None
        if data is not None:
            data = str(data).strip()
            if data:
                return data
        text = self.piper_model.currentText().strip()
        if text in ("", "(не выбрано)"):
            return ""
        if "  —  " in text:
            text = text.split("  —  ", 1)[0].strip()
        return text

    def _refresh_tts_status(self, check_external: bool = False):
        """Заполнить таблицу «что работает / что нет» в настройках TTS."""
        if not hasattr(self, "tts_status_table"):
            return
        try:
            statuses = detect_tts_status(
                self.models_tts_dir,
                self._status_cfg(),
                sapi_voices=getattr(self, "_sapi_voices_cache", None),
                check_external=check_external,
            )
        except Exception:
            statuses = []

        colors = {
            STATE_OK: (QColor("#e6f4ea"), QColor("#1b5e20")),
            STATE_PARTIAL: (QColor("#fff4d6"), QColor("#8a5a00")),
            STATE_MISSING: (QColor("#fdecec"), QColor("#b71c1c")),
            STATE_ERROR: (QColor("#fde2e1"), QColor("#b71c1c")),
        }
        table = self.tts_status_table
        table.setRowCount(len(statuses))
        for row, st in enumerate(statuses):
            bg, fg = colors.get(st.state, (QColor("#f5f5f5"), QColor("#333333")))
            title = ("▶ " + st.title) if st.is_active else st.title

            name_item = QTableWidgetItem(title)
            name_item.setData(Qt.UserRole, st.engine)
            name_item.setToolTip("Нажмите, чтобы выбрать этот движок")
            if st.is_active:
                f = QFont()
                f.setBold(True)
                name_item.setFont(f)

            state_item = QTableWidgetItem(st.label)
            f = QFont()
            f.setBold(True)
            state_item.setFont(f)
            state_item.setForeground(fg)
            state_item.setTextAlignment(Qt.AlignCenter)

            lines = list(st.details)
            if st.hint and st.state != STATE_OK:
                lines.append("Что сделать: " + st.hint)
            detail_text = "\n".join(lines)
            detail_item = QTableWidgetItem(detail_text)
            detail_item.setToolTip(detail_text)

            for item in (name_item, state_item, detail_item):
                item.setBackground(bg)
                item.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)

            table.setItem(row, 0, name_item)
            table.setItem(row, 1, state_item)
            table.setItem(row, 2, detail_item)
        # Высоту строк подгоняем после того, как таблица получит реальную ширину,
        # иначе длинный текст переносится в 16-пиксельную колонку.
        self._schedule_tts_status_fit()

    def _schedule_tts_status_fit(self):
        QTimer.singleShot(0, self._fit_tts_status_rows)

    def _fit_tts_status_rows(self):
        if hasattr(self, "tts_status_table") and self.tts_status_table.rowCount() > 0:
            self.tts_status_table.resizeRowsToContents()

    def _status_cfg(self):
        """Копия конфига с текущими (ещё не сохранёнными) значениями TTS."""
        tmp = Config(self.cfg.path)
        tmp.data = deepcopy(self.cfg.data)
        if hasattr(self, "tts_engine"):
            tmp.set(self.tts_engine.currentData() or "sapi", "tts", "engine")
        if hasattr(self, "piper_exe"):
            tmp.set(self.piper_exe.text().strip(), "tts", "piper_exe")
        if hasattr(self, "external_url"):
            tmp.set(self.external_url.text().strip(), "tts", "external_url")
        return tmp

    def _on_tts_status_clicked(self, row: int, _column: int):
        item = self.tts_status_table.item(row, 0)
        if item is None:
            return
        engine = str(item.data(Qt.UserRole) or "")
        if not engine:
            return
        for i in range(self.tts_engine.count()):
            if self.tts_engine.itemData(i) == engine:
                self.tts_engine.setCurrentIndex(i)
                break

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_tts_status_rows()

    def _recheck_tts(self):
        """Перепроверить голоса Windows, список моделей и статусы движков."""
        self._refresh_sapi_voices()
        self._refresh_tts_models()
        self._refresh_tts_status(check_external=True)

    def _refresh_tts_models(self):
        current = self.piper_model.currentText() if hasattr(self, "piper_model") else ""
        current_data = self.piper_model.itemData(self.piper_model.currentIndex()) if hasattr(self, "piper_model") and self.piper_model.count() > 0 else ""
        self.piper_model.clear()
        self.piper_model.addItem("(не выбрано)", "")
        for m in scan_tts_models(self.models_tts_dir):
            rel = os.path.relpath(m.path, self.models_tts_dir).replace("\\", "/")
            self.piper_model.addItem(describe_model(m), rel)
        target = str(current_data).strip() if current_data else current
        if target:
            norm = target.replace("\\", "/")
            found = False
            for i in range(self.piper_model.count()):
                data = str(self.piper_model.itemData(i) or "").replace("\\", "/")
                if data == norm or self.piper_model.itemText(i) == target:
                    self.piper_model.setCurrentIndex(i)
                    found = True
                    break
            if not found:
                self.piper_model.setEditText(target)
        self._refresh_tts_status()

    def _open_folder(self, path: str):
        os.makedirs(path, exist_ok=True)
        try:
            os.startfile(path)  # type: ignore[attr-defined]
        except Exception:
            pass

    # ---------- Скачивание TTS-голосов ----------
    def _build_tts_download_tab(self):
        tab = QWidget()
        layout = QVBoxLayout(tab)

        intro = QLabel(
            "Бесплатные голоса для озвучки (Piper) с прямыми ссылками на Hugging Face. "
            "Нажмите «⬇ Скачать выбранную» — голос сохранится в папку models/tts/piper "
            "и сразу появится в списке моделей Piper на вкладке «TTS (голос)».\n"
            "Интернет нужен только для скачивания: потом голос работает офлайн. "
            "Для голосов Piper также нужен движок piper.exe — его можно скачать здесь же "
            "первой строкой списка (если он ещё не установлен)."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        filter_row = QHBoxLayout()
        filter_row.addWidget(QLabel("Показать голоса:"))
        self.tts_dl_lang = QComboBox()
        self.tts_dl_lang.addItem("Все языки", "all")
        self.tts_dl_lang.addItem("Только русские", "ru")
        self.tts_dl_lang.addItem("Английские", "en")
        self.tts_dl_lang.addItem("Другие языки", "other")
        self.tts_dl_lang.currentIndexChanged.connect(
            lambda *_: self._refresh_tts_download_table())
        filter_row.addWidget(self.tts_dl_lang)
        filter_row.addStretch(1)
        filter_w = QWidget(); filter_w.setLayout(filter_row)
        layout.addWidget(filter_w)

        self.tts_dl_table = QTableWidget(0, 7)
        self.tts_dl_table.setHorizontalHeaderLabels(
            ["Модель / голос", "Язык", "Пол", "Качество", "Размер", "Статус", "Описание"]
        )
        self.tts_dl_table.verticalHeader().setVisible(False)
        self.tts_dl_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tts_dl_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tts_dl_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tts_dl_table.setWordWrap(True)
        self.tts_dl_table.setMinimumHeight(300)
        header = self.tts_dl_table.horizontalHeader()
        for col in range(6):
            header.setSectionResizeMode(col, QHeaderView.Interactive)
        header.setSectionResizeMode(6, QHeaderView.Stretch)
        self.tts_dl_table.setColumnWidth(0, 265)
        self.tts_dl_table.setColumnWidth(1, 70)
        self.tts_dl_table.setColumnWidth(2, 55)
        self.tts_dl_table.setColumnWidth(3, 85)
        self.tts_dl_table.setColumnWidth(4, 80)
        self.tts_dl_table.setColumnWidth(5, 110)
        self.tts_dl_table.itemSelectionChanged.connect(self._refresh_tts_download_details)
        layout.addWidget(self.tts_dl_table, 1)

        self.tts_dl_url_label = QLabel("")
        self.tts_dl_url_label.setWordWrap(True)
        self.tts_dl_url_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.tts_dl_url_label.setStyleSheet("color:#555;")
        layout.addWidget(self.tts_dl_url_label)

        btns = QHBoxLayout()
        self.btn_tts_dl = QPushButton("⬇ Скачать выбранную")
        self.btn_tts_dl.clicked.connect(self._download_tts_selected)
        self.btn_tts_dl_cancel = QPushButton("Отменить скачивание")
        self.btn_tts_dl_cancel.clicked.connect(self._cancel_tts_download)
        self.btn_tts_dl_cancel.setEnabled(False)
        self.btn_tts_dl_page = QPushButton("Страница голоса ↗")
        self.btn_tts_dl_page.clicked.connect(self._open_tts_catalog_page)
        self.btn_tts_dl_link = QPushButton("Копировать ссылку")
        self.btn_tts_dl_link.clicked.connect(self._copy_tts_catalog_link)
        self.btn_tts_dl_folder = QPushButton("Открыть папку models/tts")
        self.btn_tts_dl_folder.clicked.connect(lambda: self._open_folder(self.models_tts_dir))
        btns.addWidget(self.btn_tts_dl)
        btns.addWidget(self.btn_tts_dl_cancel)
        btns.addWidget(self.btn_tts_dl_page)
        btns.addWidget(self.btn_tts_dl_link)
        btns.addWidget(self.btn_tts_dl_folder)
        btns_w = QWidget(); btns_w.setLayout(btns)
        layout.addWidget(btns_w)

        self.tts_dl_progress = QProgressBar()
        self.tts_dl_progress.setRange(0, 100)
        self.tts_dl_progress.setValue(0)
        self.tts_dl_progress.setVisible(False)
        layout.addWidget(self.tts_dl_progress)

        self.tts_dl_status = QLabel("")
        self.tts_dl_status.setWordWrap(True)
        self.tts_dl_status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.tts_dl_status)

        custom_group = QGroupBox("Или скачать голос по своей ссылке (.onnx)")
        custom_layout = QHBoxLayout(custom_group)
        self.tts_dl_custom_url = QLineEdit()
        self.tts_dl_custom_url.setPlaceholderText(
            "Прямая ссылка на файл .onnx (например, с Hugging Face) — .onnx.json скачается сам")
        self.tts_dl_custom_url.returnPressed.connect(self._download_tts_custom)
        self.btn_tts_dl_custom = QPushButton("Скачать по ссылке")
        self.btn_tts_dl_custom.clicked.connect(self._download_tts_custom)
        custom_layout.addWidget(self.tts_dl_custom_url, 1)
        custom_layout.addWidget(self.btn_tts_dl_custom)
        layout.addWidget(custom_group)

        hint = QLabel(
            "Все голоса в списке можно скачивать и использовать бесплатно, но у каждого "
            "своя лицензия (см. карточку голоса на Hugging Face). Русские голоса Piper: "
            "Ирина, Денис, Дмитрий, Руслан. Голоса Windows (SAPI) скачивать не нужно — "
            "они уже есть в системе.\n"
            f"Папка: {self.models_tts_dir}"
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#555;")
        hint.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(hint)

        self.tts_download_tab = tab
        self.tabs.addTab(tab, "⬇ Скачать голос (TTS)")

        self._refresh_tts_download_table()
        # по умолчанию выделяем русский голос Ирины (или движок, если не установлен)
        for i, m in enumerate(self._tts_catalog_view()):
            if m.key == "ru_RU-irina-medium":
                self.tts_dl_table.selectRow(i)
                break

    def _tts_catalog_view(self) -> list:
        """Отфильтрованный список моделей по выбранному языку."""
        if not hasattr(self, "tts_dl_lang"):
            return list(TTS_CATALOG)
        mode = str(self.tts_dl_lang.currentData() or "all")
        if mode == "all":
            return list(TTS_CATALOG)
        # движок нужен для любого языка — показываем его всегда
        engine = [m for m in TTS_CATALOG if m.engine == "piper-exe"]
        if mode == "ru":
            return engine + [m for m in TTS_CATALOG if m.language == "рус."]
        if mode == "en":
            return engine + [m for m in TTS_CATALOG if m.language == "англ."]
        return engine + [m for m in TTS_CATALOG if m.language not in ("рус.", "англ.")]

    def _selected_tts_model(self) -> Optional[TTSCatalogModel]:
        view = self._tts_catalog_view()
        row = self.tts_dl_table.currentRow()
        if 0 <= row < len(view):
            return view[row]
        return view[0] if view else None

    def _refresh_tts_download_table(self):
        if not hasattr(self, "tts_dl_table"):
            return
        current_key = ""
        sel = self._selected_tts_model()
        if sel is not None:
            current_key = sel.key

        view = self._tts_catalog_view()
        self.tts_dl_table.blockSignals(True)
        self.tts_dl_table.setRowCount(len(view))
        for row, m in enumerate(view):
            state = tts_download_state(self.models_tts_dir, m)
            if state == "done":
                status_text = "✅ скачана"
            elif state == "partial":
                status_text = f"⏳ {human_size(tts_partial_size(self.models_tts_dir, m))}"
            else:
                status_text = "—"

            title_item = QTableWidgetItem(m.title)
            title_item.setData(Qt.UserRole, m.key)
            title_item.setToolTip(
                f"{m.title}\nРазмер: {human_size(m.total_size)}\n"
                f"Лицензия: {m.license or 'см. сайт'}\n{m.files[0].url}"
            )
            if state == "done":
                f = QFont(); f.setBold(True)
                title_item.setFont(f)

            lang_item = QTableWidgetItem(m.language or "—")
            gender_item = QTableWidgetItem(m.gender or "—")
            quality_item = QTableWidgetItem(m.quality or "—")
            size_item = QTableWidgetItem(human_size(m.total_size) if m.total_size else "?")
            status_item = QTableWidgetItem(status_text)
            note_item = QTableWidgetItem(m.note)
            note_item.setToolTip(m.note)
            if state == "done":
                status_item.setForeground(QColor("#1b5e20"))
            elif state == "partial":
                status_item.setForeground(QColor("#8a5a00"))

            for col, item in enumerate((title_item, lang_item, gender_item, quality_item,
                                        size_item, status_item, note_item)):
                item.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
                self.tts_dl_table.setItem(row, col, item)

        target_row = 0
        for i, m in enumerate(view):
            if m.key == current_key:
                target_row = i
                break
        if view:
            self.tts_dl_table.selectRow(target_row)
        self.tts_dl_table.blockSignals(False)
        self.tts_dl_table.resizeRowsToContents()
        self._refresh_tts_download_details()

    def _refresh_tts_download_details(self):
        if not hasattr(self, "tts_dl_url_label"):
            return
        m = self._selected_tts_model()
        if m is None:
            self.tts_dl_url_label.setText("")
            return
        links = "\n".join(f"  {f.url}" for f in m.files)
        self.tts_dl_url_label.setText(
            f"Страница голоса: {m.page_url}\nПрямые ссылки на файлы:\n{links}"
        )

    def _open_tts_catalog_page(self):
        m = self._selected_tts_model()
        if m is not None:
            QDesktopServices.openUrl(QUrl(m.page_url))

    def _copy_tts_catalog_link(self):
        m = self._selected_tts_model()
        if m is not None:
            QApplication.clipboard().setText(m.files[0].url)
            self.tts_dl_status.setText("Прямая ссылка скопирована в буфер обмена.")

    def _download_tts_selected(self):
        m = self._selected_tts_model()
        if m is None:
            return
        state = tts_download_state(self.models_tts_dir, m)
        if state == "done":
            QMessageBox.information(
                self, "Уже скачано",
                f"«{m.title}» уже есть в models/tts. Её можно выбрать на вкладке «TTS (голос)».",
            )
            return
        if m.total_size >= 900 * 1024 * 1024:
            res = QMessageBox.question(
                self, "Скачать голос?",
                f"Скачать «{m.title}»?\n\nРазмер: {human_size(m.total_size)}.\n"
                "Скачивание можно отменить, и при следующей попытке оно продолжится "
                "с того же места.",
            )
            if res != QMessageBox.Yes:
                return
        self._start_tts_download(m)

    def _download_tts_custom(self):
        m = custom_tts_from_url(self.tts_dl_custom_url.text())
        if m is None:
            QMessageBox.warning(
                self, "Ссылка",
                "Введите прямую ссылку http(s) на файл голоса .onnx.\n"
                "Файл .onnx.json должен лежать рядом по адресу <ссылка>.json.",
            )
            return
        force = False
        if os.path.exists(self.models_tts_dir + os.sep + m.files[0].subpath.replace("/", os.sep)):
            if QMessageBox.question(
                self, "Файл уже есть",
                f"Файл «{m.files[0].subpath}» уже есть в models/tts. Скачать заново?",
            ) != QMessageBox.Yes:
                return
            force = True
        self._start_tts_download(m, force=force)

    def _start_tts_download(self, model: TTSCatalogModel, force: bool = False):
        if self._running_downloads():
            QMessageBox.information(
                self, "Скачивание",
                "Уже идёт скачивание. Дождитесь окончания или нажмите «Отменить скачивание».",
            )
            return
        self._set_tts_downloading(True)
        self.tts_dl_progress.setVisible(True)
        self.tts_dl_progress.setRange(0, 0)
        self.tts_dl_progress.setValue(0)
        self.tts_dl_status.setText(f"Начинаю скачивание «{model.title}»...")

        worker = TTSDownloadWorker(model, self.models_tts_dir, self, force=force)
        self._tts_dl_worker = worker
        worker.progress.connect(self._on_tts_dl_progress)
        worker.status.connect(self._on_tts_dl_status)
        worker.ok.connect(self._on_tts_dl_ok)
        worker.fail.connect(self._on_tts_dl_fail)
        worker.finished.connect(self._on_tts_dl_finished)
        worker.start()

    def _set_tts_downloading(self, busy: bool):
        for w in (self.btn_tts_dl, self.btn_tts_dl_page, self.btn_tts_dl_custom,
                  self.btn_tts_dl_link, self.tts_dl_table, self.tts_dl_lang):
            w.setEnabled(not busy)
        self.btn_tts_dl_cancel.setEnabled(busy)

    def _cancel_tts_download(self):
        if self._tts_dl_worker is not None and self._tts_dl_worker.isRunning():
            self.btn_tts_dl_cancel.setEnabled(False)
            self.tts_dl_status.setText("Останавливаю скачивание (скачанная часть сохранится)...")
            self._tts_dl_worker.cancel()

    def _on_tts_dl_status(self, text: str):
        self.tts_dl_status.setText(text)

    def _on_tts_dl_progress(self, done: int, total: int, speed: float):
        if total > 0:
            pct = max(0, min(100, int(done * 100 / total)))
            self.tts_dl_progress.setRange(0, 100)
            self.tts_dl_progress.setValue(pct)
            self.tts_dl_progress.setFormat(f"{pct}% — {human_size(done)} из {human_size(total)}")
        else:
            self.tts_dl_progress.setRange(0, 0)
            self.tts_dl_progress.setFormat(f"{human_size(done)}")
        speed_text = f" • {human_size(int(speed))}/с" if speed > 0 else ""
        self.tts_dl_status.setText(f"Скачано {human_size(done)} из {human_size(total)}{speed_text}")

    def _on_tts_dl_ok(self, relpath: str):
        self.tts_dl_progress.setRange(0, 100)
        self.tts_dl_progress.setValue(100)
        self._refresh_tts_download_table()
        self._refresh_tts_models()

        # выбираем скачанный голос и переключаем движок на Piper
        if relpath:
            idx = self.piper_model.findData(relpath)
            if idx < 0:
                idx = self.piper_model.findData(relpath.replace("/", os.sep))
            if idx >= 0:
                self.piper_model.setCurrentIndex(idx)
            self.tts_dl_status.setText(f"Готово: {os.path.basename(relpath)}")
        else:
            # скачан движок piper.exe — путь в конфиг не пишем:
            # программа сама находит его в models/tts (не сломается при переносе папки)
            exe = find_piper_exe(self.models_tts_dir)
            self.tts_dl_status.setText(
                f"Готово: движок Piper установлен ({exe})." if exe
                else "Готово: движок Piper установлен.")

        if self.tts_engine.currentData() != "piper":
            for i in range(self.tts_engine.count()):
                if self.tts_engine.itemData(i) == "piper":
                    self.tts_engine.setCurrentIndex(i)
                    break
        self._refresh_tts_status()

        if self._closing_action:
            return
        if relpath:
            extra = ""
            if not find_piper_exe(self.models_tts_dir):
                extra = ("\n\nВнимание: движок piper.exe ещё не установлен. "
                         "Скачайте его первой строкой списка — иначе голос не зазвучит.")
            QMessageBox.information(
                self, "Голос скачан",
                f"Голос сохранён:\n{os.path.join(self.models_tts_dir, relpath.replace('/', os.sep))}\n\n"
                "Он уже выбран в списке моделей Piper, движок TTS переключён на Piper. "
                "Нажмите «Проверить голос (TTS)» или «Сохранить»." + extra,
            )
        else:
            QMessageBox.information(
                self, "Движок установлен",
                "piper.exe установлен в models/tts/piper/.\n"
                "Теперь можно скачать любой голос из списка и нажать «Проверить голос (TTS)».",
            )

    def _on_tts_dl_fail(self, message: str):
        self.tts_dl_progress.setRange(0, 100)
        self.tts_dl_progress.setValue(0)
        self.tts_dl_status.setText("Скачивание не завершено.")
        self._refresh_tts_download_table()
        if self._closing_action:
            return
        QMessageBox.warning(self, "Скачивание голоса", message)

    def _on_tts_dl_finished(self):
        w = self.sender()
        if w is self._tts_dl_worker:
            self._tts_dl_worker = None
        self._set_tts_downloading(False)
        if isinstance(w, TTSDownloadWorker):
            w.deleteLater()
        self._finish_closing_if_idle()

    # ---------- Live2D ----------
    def _build_live2d_tab(self):
        from .live2d_widget import Live2DWidget, is_encrypted_live2d_model, find_model3_json

        tab = QWidget()
        layout = QVBoxLayout(tab)

        self.live2d_enabled = QCheckBox("Включить Live2D-модель (VTube)")
        self.live2d_enabled.setChecked(bool(self.cfg.get("live2d", "enabled", default=True)))
        layout.addWidget(self.live2d_enabled)

        top = QHBoxLayout()

        # Left: model gallery/list
        left = QVBoxLayout()
        left.addWidget(QLabel("Модели (нажмите, чтобы посмотреть и выбрать):"))
        self.live2d_list = QListWidget()
        self.live2d_list.setMinimumWidth(320)
        left.addWidget(self.live2d_list, 1)

        btns = QHBoxLayout()
        btn_refresh = QPushButton("Обновить список")
        btn_refresh.clicked.connect(self._refresh_live2d_models)
        btn_open = QPushButton("Открыть папку models/live2d")
        btn_open.clicked.connect(lambda: self._open_folder(os.path.join(self.app_dir, "models", "live2d")))
        btns.addWidget(btn_refresh)
        btns.addWidget(btn_open)
        bw = QWidget(); bw.setLayout(btns)
        left.addWidget(bw)

        btn_open_model = QPushButton("Открыть папку выбранной модели")
        btn_open_model.clicked.connect(self._open_selected_live2d_model_folder)
        left.addWidget(btn_open_model)

        # hidden combo for compatibility with save logic
        self.live2d_model = QComboBox()
        self.live2d_model.setVisible(False)
        left.addWidget(self.live2d_model)

        # Right: preview/details
        right = QVBoxLayout()
        right.addWidget(QLabel("Предпросмотр (как модель выглядит/работает):"))
        self.live2d_preview = Live2DWidget("", self)
        self.live2d_preview.setMinimumSize(320, 420)
        right.addWidget(self.live2d_preview, 1)

        self.live2d_path_label = QLabel("")
        self.live2d_path_label.setWordWrap(True)
        self.live2d_path_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        right.addWidget(self.live2d_path_label)

        self.live2d_status_label = QLabel("")
        self.live2d_status_label.setWordWrap(True)
        self.live2d_status_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        right.addWidget(self.live2d_status_label)

        hint = QLabel(
            "Нажмите на модель слева — справа сразу появится предпросмотр. "
            "Затем нажмите «Сохранить» внизу окна, чтобы применить.\n"
            "Добавить модель: скопировать папку с *.model3.json в models/live2d и нажать «Обновить список»."
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#555;")
        right.addWidget(hint)

        left_w = QWidget(); left_w.setLayout(left)
        right_w = QWidget(); right_w.setLayout(right)
        top.addWidget(left_w, 2)
        top.addWidget(right_w, 3)
        top_w = QWidget(); top_w.setLayout(top)
        layout.addWidget(top_w, 1)

        self.live2d_list.currentItemChanged.connect(self._on_live2d_item_changed)
        self._refresh_live2d_models()

        self.tabs.addTab(tab, "Live2D (2D модель)")

    def _live2d_models_root(self) -> str:
        return os.path.join(self.app_dir, "models", "live2d")

    def _refresh_live2d_models(self):
        from .live2d_widget import is_encrypted_live2d_model, find_model3_json
        # keep selection
        current_rel = ""
        if hasattr(self, "live2d_model") and self.live2d_model.count() > 0:
            current_rel = str(self.live2d_model.currentData() or self.live2d_model.currentText() or "")
        if not current_rel:
            current_rel = str(self.cfg.get("live2d", "model_dir", default=""))

        self.live2d_model.blockSignals(True)
        self.live2d_model.clear()
        self.live2d_model.addItem("(не выбрано)", "")
        models_root = self._live2d_models_root()
        names = list_live2d_models(models_root)

        self.live2d_list.blockSignals(True)
        self.live2d_list.clear()
        for name in names:
            rel = os.path.join("models", "live2d", name)
            abs_dir = os.path.join(self.app_dir, rel)
            encrypted = is_encrypted_live2d_model(abs_dir)
            has_json = bool(find_model3_json(abs_dir))
            status = "✅ рабочая" if (has_json and not encrypted) else ("⚠️ зашифрована (moe-ai)" if has_json else "❌ нет model3.json")
            item = QListWidgetItem(f"{name}\n{status}\n{rel}")
            item.setData(256, rel)  # Qt.UserRole
            item.setToolTip(abs_dir)
            self.live2d_list.addItem(item)
            self.live2d_model.addItem(name, rel)

        # restore selection
        target = current_rel
        selected_item = None
        if target:
            for i in range(self.live2d_list.count()):
                it = self.live2d_list.item(i)
                if str(it.data(256)) == target:
                    selected_item = it
                    break
        if selected_item is None and self.live2d_list.count() > 0:
            selected_item = self.live2d_list.item(0)
        if selected_item:
            self.live2d_list.setCurrentItem(selected_item)

        self.live2d_list.blockSignals(False)
        self.live2d_model.blockSignals(False)
        self._on_live2d_item_changed(self.live2d_list.currentItem(), None)

    def _on_live2d_item_changed(self, current, _previous):
        if current is None:
            if hasattr(self, 'live2d_model'):
                self.live2d_model.setCurrentIndex(0)
            if hasattr(self, 'live2d_path_label'):
                self.live2d_path_label.setText("Папка: (не выбрано)")
                self.live2d_status_label.setText("Статус: модель не выбрана")
            return
        rel = str(current.data(256) or "")
        # sync hidden combo (used by save)
        idx = self.live2d_model.findData(rel)
        if idx >= 0:
            self.live2d_model.setCurrentIndex(idx)
        else:
            self.live2d_model.setEditText(rel)
        self._update_live2d_preview()

    def _current_live2d_model_dir(self) -> str:
        idx = self.live2d_model.currentIndex() if hasattr(self, "live2d_model") else -1
        data = self.live2d_model.itemData(idx) if idx >= 0 else ""
        val = str(data).strip() if data else (self.live2d_model.currentText().strip() if hasattr(self, "live2d_model") else "")
        if not val:
            # try list
            if hasattr(self, 'live2d_list') and self.live2d_list.currentItem():
                val = str(self.live2d_list.currentItem().data(256) or "")
        if not val:
            return ""
        if not os.path.isabs(val):
            val = os.path.join(self.app_dir, val)
        return os.path.normpath(val)

    def _open_selected_live2d_model_folder(self):
        path = self._current_live2d_model_dir()
        if not path:
            path = self._live2d_models_root()
        self._open_folder(path)

    def _update_live2d_preview(self, *_args):
        from .live2d_widget import is_encrypted_live2d_model, find_model3_json
        model_dir = self._current_live2d_model_dir()
        if not model_dir:
            self.live2d_path_label.setText("Папка: (не выбрано)")
            self.live2d_status_label.setText("Статус: модель не выбрана")
            return
        model_json = find_model3_json(model_dir)
        self.live2d_path_label.setText(f"Папка модели: {model_dir}\nФайл model3.json: {model_json or '(не найден)'}")
        if not model_json:
            self.live2d_status_label.setText("Статус: ❌ model3.json не найден")
        elif is_encrypted_live2d_model(model_dir):
            self.live2d_status_label.setText("Статус: ⚠️ Зашифрована (Ainimate/moe-ai). Для предпросмотра в стандартном viewer не подходит. Сохранена как оригинал.")
        else:
            self.live2d_status_label.setText("Статус: ✅ Рабочая модель. Нажмите «Сохранить» внизу, чтобы применить.")
        try:
            if model_dir:
                self.live2d_preview.load_model(model_dir)
        except Exception:
            pass
    # ---------- UI ----------
    def _build_ui_tab(self):
        tab = QWidget()
        form = QFormLayout(tab)
        self.always_on_top = QCheckBox("Поверх всех окон")
        self.always_on_top.setChecked(bool(self.cfg.get("ui", "always_on_top", default=True)))
        self.sprite_size = QSpinBox()
        self.sprite_size.setRange(96, 512)
        self.sprite_size.setValue(int(self.cfg.get("ui", "sprite_size", default=320)))
        self.bubble_width = QSpinBox()
        self.bubble_width.setRange(180, 700)
        self.bubble_width.setValue(int(self.cfg.get("ui", "bubble_width", default=320)))
        self.bubble_seconds = QSpinBox()
        self.bubble_seconds.setRange(3, 120)
        self.bubble_seconds.setValue(int(self.cfg.get("ui", "show_bubble_seconds", default=12)))

        form.addRow("", self.always_on_top)
        form.addRow("Размер персонажа (px):", self.sprite_size)
        form.addRow("Ширина облачка (px):", self.bubble_width)
        form.addRow("Показывать облачко (сек):", self.bubble_seconds)
        self.tabs.addTab(tab, "Интерфейс")

    # ---------- Интернет ----------
    def _build_internet_tab(self):
        tab = QWidget()
        form = QFormLayout(tab)

        self.internet_enabled = QCheckBox("Разрешить Моне выход в интернет")
        self.internet_enabled.setChecked(bool(self.cfg.get("internet", "enabled", default=True)))
        form.addRow("", self.internet_enabled)

        hint = QLabel(
            "Когда интернет включён, Мона умеет искать в сети, открывать сайты, "
            "включать интернет-радио и искать фильмы.\n\n"
            "Примеры команд (в чате или голосом):\n"
            "• «включи интернет» / «отключи интернет»\n"
            "• «найди в интернете погоду в Москве», «погугли рецепт борща»\n"
            "• «открой ютуб», «открой сайт kinopoisk.ru»\n"
            "• «включи радио Рекорд», «выключи радио»\n"
            "• «включи фильм Титаник»\n\n"
            "Выключение интернета не затрагивает нейросеть и озвучку — "
            "только сетевые действия."
        )
        hint.setWordWrap(True)
        form.addRow("", hint)

        self.internet_search_engine = QComboBox()
        for title, code in (("Яндекс", "yandex"), ("Google", "google"), ("Bing", "bing")):
            self.internet_search_engine.addItem(title, code)
        cur_engine = str(self.cfg.get("internet", "search_engine", default="yandex"))
        e_idx = self.internet_search_engine.findData(cur_engine)
        self.internet_search_engine.setCurrentIndex(e_idx if e_idx >= 0 else 0)
        form.addRow("Поисковик для браузера:", self.internet_search_engine)

        self.internet_open_browser = QCheckBox("Открывать результаты в браузере")
        self.internet_open_browser.setChecked(bool(self.cfg.get("internet", "open_browser", default=True)))
        form.addRow("", self.internet_open_browser)

        self.internet_max_results = QSpinBox()
        self.internet_max_results.setRange(1, 10)
        self.internet_max_results.setValue(int(self.cfg.get("internet", "max_results", default=5)))
        form.addRow("Результатов поиска в чате:", self.internet_max_results)

        self.internet_radio_volume = QSpinBox()
        self.internet_radio_volume.setRange(0, 100)
        self.internet_radio_volume.setSuffix(" %")
        self.internet_radio_volume.setValue(int(self.cfg.get("internet", "radio_volume", default=70)))
        form.addRow("Громкость радио:", self.internet_radio_volume)

        self.tabs.addTab(tab, "Интернет")

    def _build_vpn_tab(self):
        tab = QWidget()
        form = QFormLayout(tab)

        self.vpn_enabled = QCheckBox("Включить обход VPN")
        self.vpn_enabled.setChecked(bool(self.cfg.get("vpn_bypass", "enabled", default=False)))
        form.addRow("", self.vpn_enabled)

        self.vpn_strategy = QComboBox()
        self.vpn_strategy.addItem("Авто (автоподбор)", "auto")
        self.vpn_strategy.addItem("Прямое подключение (direct)", "direct")
        self.vpn_strategy.addItem("Через VPN (vpn)", "vpn")
        cur_strategy = str(self.cfg.get("vpn_bypass", "strategy", default="auto"))
        i = self.vpn_strategy.findData(cur_strategy)
        self.vpn_strategy.setCurrentIndex(i if i >= 0 else 0)
        form.addRow("Стратегия:", self.vpn_strategy)

        # Статус VPN bypass
        self.vpn_status_label = QLabel("Статус VPN bypass:")
        self.vpn_status_label.setStyleSheet("font-weight: bold; color:#2c3e50;")
        self.vpn_status = QLabel(str(self.cfg.get("vpn_bypass", "status", default="не активировано")))
        self.vpn_status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.vpn_status.setStyleSheet("color:#95a5a6; min-height: 24px;")
        form.addRow(self.vpn_status_label, self.vpn_status)

        # Чуть меньше emphasis для стратегии и подключения
        self.vpn_chosen = QLabel(self.cfg.get("vpn_bypass", "chosen_strategy", default=""))
        self.vpn_chosen.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.vpn_chosen.setStyleSheet("color:#555; min-height: 24px;")
        form.addRow("Стратегия:", self.vpn_chosen)

        self.vpn_connected = QLabel(self.cfg.get("vpn_bypass", "connected_to", default=""))
        self.vpn_connected.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.vpn_connected.setStyleSheet("color:#555; min-height: 24px;")
        form.addRow("Подключено к:", self.vpn_connected)

        hint = QLabel(
            "Обход VPN (VPN Bypass) позволяет определенным доменам идти напрямую, "
            "а остальным — через VPN-сервер.\n\n"
            "Как это работает:\n"
            "• Локальные домены (banques, гос. услуги) резолвятся через провайдера\n"
            "• Зарубежные/целевые домены получают виртуальный IP из подсети 198.18.0.0/15\n"
            "• Настройка требует прав администратора и установленного sing-box / dnsmasq\n\n"
            "После включения нажмите 'Применить стратегию' для настройки правил."
        )
        hint.setWordWrap(True)
        hint.setTextInteractionFlags(Qt.TextSelectableByMouse)
        hint.setStyleSheet("color:#555;")
        form.addRow("", hint)

        # Кнопки действий
        btns = QHBoxLayout()
        self.btn_apply_strategy = QPushButton("Применить стратегию")
        self.btn_apply_strategy.clicked.connect(self._apply_vpn_strategy)
        self.btn_test_connection = QPushButton("Проверить соединение")
        self.btn_test_connection.clicked.connect(self._test_vpn_connection)
        self.btn_toggle = QPushButton("Включить/выключить")
        self.btn_toggle.clicked.connect(self._toggle_vpn)
        btns.addWidget(self.btn_apply_strategy)
        btns.addWidget(self.btn_test_connection)
        btns.addWidget(self.btn_toggle)
        btns_w = QWidget(); btns_w.setLayout(btns)
        form.addRow("", btns_w)

        self.tabs.addTab(tab, "Обход VPN")

    # ---------- Память ----------
    def _build_memory_tab(self):
        tab = QWidget()
        form = QFormLayout(tab)
        self.max_history = QSpinBox()
        self.max_history.setRange(10, 5000)
        self.max_history.setValue(int(self.cfg.get("memory", "max_history_messages", default=40)))
        self.max_context = QSpinBox()
        self.max_context.setRange(2, 200)
        self.max_context.setValue(int(self.cfg.get("memory", "max_context_messages", default=20)))
        form.addRow("Хранить сообщений в истории:", self.max_history)
        form.addRow("Передавать в контекст LLM (последних):", self.max_context)
        hint = QLabel("История хранится локально в папке проекта (data/history.sqlite3).")
        hint.setStyleSheet("color:#555;")
        hint.setTextInteractionFlags(Qt.TextSelectableByMouse)
        form.addRow("", hint)
        self.tabs.addTab(tab, "Память")

    # ---------- Сохранение ----------
    def _save(self):
        workers = self._running_downloads()
        if workers:
            # Нельзя уничтожать окно, пока поток скачивания жив: сначала
            # сохраняем настройки, отменяем загрузку и ждём завершения потока.
            self._save_fields()
            self._closing_action = "accept"
            self.dl_status.setText("Сохраняю настройки и останавливаю скачивание...")
            self.tts_dl_status.setText("Сохраняю настройки и останавливаю скачивание...")
            for w in workers:
                w.cancel()
            return
        self._save_fields()
        self.accept()

    def _save_fields(self):
        # LLM
        self.cfg.set(self.llm_mode.currentData() or "api", "llm", "mode")
        self.cfg.set(self.base_url.text().strip(), "llm", "base_url")
        self.cfg.set(self.api_key.text().strip(), "llm", "api_key")
        self.cfg.set(self.model.text().strip(), "llm", "model")
        # local model: берём data (относительный путь) если есть, иначе текст
        lm_idx = self.local_model.currentIndex()
        lm_data = self.local_model.itemData(lm_idx)
        lm = str(lm_data).strip() if lm_data else self.local_model.currentText().strip()
        # если пользователь выбрал элемент с описанием — itemData уже rel; если вручную вписал — берём текст
        if not lm:
            lm = self.local_model.currentText().strip()
        # очистим display-описание если оно попало как текст
        if "  —  " in lm and not os.path.exists(os.path.join(self.models_llm_dir, lm)):
            # значит это display text, не путь
            lm = str(lm_data).strip() if lm_data else ""
        self.cfg.set(lm, "llm", "local_model")
        self.cfg.set(float(self.temperature.value()), "llm", "temperature")
        self.cfg.set(int(self.max_tokens.value()), "llm", "max_tokens")
        self.cfg.set(int(self.timeout_sec.value()), "llm", "timeout_sec")
        self.cfg.set(self.system_prompt.toPlainText().strip(), "llm", "system_prompt")

        # Live2D
        self.cfg.set(bool(self.live2d_enabled.isChecked()), "live2d", "enabled")
        ld_idx = self.live2d_model.currentIndex()
        ld_data = self.live2d_model.itemData(ld_idx)
        ld = str(ld_data).strip() if ld_data else self.live2d_model.currentText().strip()
        if not ld:
            ld = self.live2d_model.currentText().strip()
        self.cfg.set(ld, "live2d", "model_dir")

        # TTS
        self.cfg.set(bool(self.tts_enabled.isChecked()), "tts", "enabled")
        self.cfg.set(self.tts_engine.currentData() or "sapi", "tts", "engine")
        self.cfg.set(self._sapi_voice_value(), "tts", "sapi_voice")
        self.cfg.set(int(self.sapi_rate.value()), "tts", "sapi_rate")
        self.cfg.set(int(self.sapi_volume.value()), "tts", "sapi_volume")

        self.cfg.set(self._piper_model_value(), "tts", "piper_model")
        self.cfg.set(self.piper_exe.text().strip(), "tts", "piper_exe")
        self.cfg.set(float(self.piper_pitch.currentData() or 1.0), "tts", "piper_pitch")
        self.cfg.set(self.silero_model.text().strip(), "tts", "silero_model")
        self.cfg.set(self.silero_speaker.text().strip(), "tts", "silero_speaker")
        self.cfg.set(self.external_url.text().strip(), "tts", "external_url")
        self.cfg.set(self.external_voice.text().strip(), "tts", "external_voice")

        # UI
        self.cfg.set(bool(self.always_on_top.isChecked()), "ui", "always_on_top")
        self.cfg.set(int(self.sprite_size.value()), "ui", "sprite_size")
        self.cfg.set(int(self.bubble_width.value()), "ui", "bubble_width")
        self.cfg.set(int(self.bubble_seconds.value()), "ui", "show_bubble_seconds")

        # Интернет
        self.cfg.set(bool(self.internet_enabled.isChecked()), "internet", "enabled")
        self.cfg.set(self.internet_search_engine.currentData() or "yandex",
                     "internet", "search_engine")
        self.cfg.set(bool(self.internet_open_browser.isChecked()), "internet", "open_browser")
        self.cfg.set(int(self.internet_max_results.value()), "internet", "max_results")
        self.cfg.set(int(self.internet_radio_volume.value()), "internet", "radio_volume")

        # Обход VPN. status/chosen_strategy/connected_to — результат работы,
        # его пишут _toggle_vpn/_apply_vpn_strategy; текст из QLabel сюда не
        # сохраняем, иначе статус затирается надписью «Проверка соединения...».
        self.cfg.set(bool(self.vpn_enabled.isChecked()), "vpn_bypass", "enabled")
        self.cfg.set(self.vpn_strategy.currentData() or "auto", "vpn_bypass", "strategy")

        # Memory
        self.cfg.set(int(self.max_history.value()), "memory", "max_history_messages")
        self.cfg.set(int(self.max_context.value()), "memory", "max_context_messages")

        self.cfg.save()
        # окно закрывается в _save() (после остановки скачивания, если оно шло)

    def reject(self):
        # Esc / крестик во время скачивания: отменяем и закрываем после
        # фактического завершения фонового потока.
        workers = self._running_downloads()
        if workers:
            if not self._closing_action:
                self._closing_action = "reject"
                self.btn_dl_cancel.setEnabled(False)
                self.btn_tts_dl_cancel.setEnabled(False)
                self.dl_status.setText("Останавливаю скачивание...")
                self.tts_dl_status.setText("Останавливаю скачивание...")
                for w in workers:
                    w.cancel()
            return
        super().reject()

    def closeEvent(self, event):
        if self._running_downloads():
            self.reject()
            event.ignore()
            return
        super().closeEvent(event)

    def _toggle_vpn(self):
        """Включить/выключить обход VPN."""
        enabled = self.vpn_enabled.isChecked()
        result = toggle_vpn_bypass(enabled)
        self.cfg.set(bool(enabled), "vpn_bypass", "enabled")
        self.vpn_status.setText(result["status"])
        # Цветной индикатор статуса
        if enabled:
            self.vpn_status.setStyleSheet("color:#27ae60; font-weight: bold; min-height: 24px;")  # зеленый
        else:
            self.vpn_status.setStyleSheet("color:#95a5a6; min-height: 24px;")  # серый
        self.vpn_chosen.setText(result.get("chosen_strategy", ""))
        self.vpn_connected.setText(result.get("connected_to", ""))
        # сохраняем результат, чтобы «статус VPN» показывал его и после перезапуска
        self.cfg.set(str(result.get("status", "")), "vpn_bypass", "status")
        self.cfg.set(str(result.get("chosen_strategy", "")), "vpn_bypass", "chosen_strategy")
        self.cfg.set(str(result.get("connected_to", "")), "vpn_bypass", "connected_to")
        self.cfg.save()
        self.vpn_enabled.setChecked(bool(enabled))

    def _apply_vpn_strategy(self):
        """Применить выбранную стратегию VPN."""
        strategy = str(self.vpn_strategy.currentData() or "auto")
        result = apply_vpn_strategy(strategy)
        self.vpn_status.setText(result["status"])
        # Цветной индикатор статуса
        if self.vpn_enabled.isChecked():
            self.vpn_status.setStyleSheet("color:#27ae60; font-weight: bold; min-height: 24px;")  # зеленый
        else:
            self.vpn_status.setStyleSheet("color:#95a5a6; min-height: 24px;")  # серый
        self.vpn_chosen.setText(result.get("chosen_strategy", strategy))
        self.vpn_connected.setText(result.get("connected_to", ""))
        self.cfg.set(strategy, "vpn_bypass", "strategy")
        self.cfg.set(str(result.get("status", "")), "vpn_bypass", "status")
        self.cfg.set(str(result.get("chosen_strategy", "")), "vpn_bypass", "chosen_strategy")
        self.cfg.set(str(result.get("connected_to", "")), "vpn_bypass", "connected_to")
        self.cfg.save()

    def _test_vpn_connection(self):
        """Проверить соединение VPN."""
        self.vpn_status.setText("Проверка соединения...")
        # Здесь можно реализовать проверку соединения
        # Показываем информацию
        QMessageBox.information(
            self, "VPN Bypass",
            "Функция проверки соединения требует установленного sing-box и правил nftables.\n"
            "Убедитесь, что сервер VPN доступен, а правила таблиц маршрутизации настроены верно."
        )
        self.vpn_status.setText(self.cfg.get("vpn_bypass", "status", default="не активировано"))

    def _test_llm(self):
        from .llm_client import LLMClient, LLMError, chat_local_server
        mode = self.llm_mode.currentData() or "api"
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            if mode == "local":
                lm_idx = self.local_model.currentIndex()
                lm_data = self.local_model.itemData(lm_idx)
                lm = str(lm_data).strip() if lm_data else self.local_model.currentText().strip()
                if not lm:
                    raise LLMError("Не выбрана локальная модель.")
                model_path = lm if os.path.isabs(lm) else os.path.join(self.models_llm_dir, lm)
                if os.path.isdir(model_path):
                    ggufs = [f for f in os.listdir(model_path) if f.lower().endswith(".gguf")]
                    if not ggufs:
                        raise LLMError(f"В папке нет .gguf файлов: {model_path}")
                    model_path = os.path.join(model_path, sorted(ggufs)[0])
                ans = chat_local_server(
                    model_path=model_path,
                    messages=[{"role": "user", "content": "Ответь одним словом по-русски: работает?"}],
                    system_prompt="Ты проверка связи. Отвечай кратко по-русски.",
                    temperature=float(self.temperature.value()),
                    max_tokens=min(64, int(self.max_tokens.value())),
                    models_llm_dir=self.models_llm_dir,
                )
            else:
                client = LLMClient(
                    base_url=self.base_url.text().strip(),
                    api_key=self.api_key.text().strip(),
                    model=self.model.text().strip(),
                    temperature=float(self.temperature.value()),
                    max_tokens=min(64, int(self.max_tokens.value())),
                    timeout_sec=int(self.timeout_sec.value()),
                )
                ans = client.test_connection()
            QMessageBox.information(self, "Проверка LLM", f"Ответ модели:\n\n{ans}")
        except LLMError as e:
            QMessageBox.warning(self, "Ошибка LLM", str(e))
        except Exception as e:
            QMessageBox.critical(self, "Ошибка", str(e))
        finally:
            QApplication.restoreOverrideCursor()

    def _test_tts(self):
        # временно применяем текущие значения в копию конфига
        from .tts import speak_text
        tmp = deepcopy(self.cfg.data)
        try:
            self.cfg.set(bool(self.tts_enabled.isChecked()), "tts", "enabled")
            self.cfg.set(self.tts_engine.currentData() or "sapi", "tts", "engine")
            self.cfg.set(self._sapi_voice_value(), "tts", "sapi_voice")
            self.cfg.set(int(self.sapi_rate.value()), "tts", "sapi_rate")
            self.cfg.set(int(self.sapi_volume.value()), "tts", "sapi_volume")
            self.cfg.set(self._piper_model_value(), "tts", "piper_model")
            self.cfg.set(self.piper_exe.text().strip(), "tts", "piper_exe")
            self.cfg.set(float(self.piper_pitch.currentData() or 1.0), "tts", "piper_pitch")
            self.cfg.set(self.silero_model.text().strip(), "tts", "silero_model")
            self.cfg.set(self.silero_speaker.text().strip(), "tts", "silero_speaker")
            self.cfg.set(self.external_url.text().strip(), "tts", "external_url")
            self.cfg.set(self.external_voice.text().strip(), "tts", "external_voice")

            speak_text("Привет! Это проверка русской озвучки.", self.cfg, self.models_tts_dir)
            QMessageBox.information(self, "Проверка TTS", "Команда озвучки выполнена.")
        except Exception as e:
            QMessageBox.warning(self, "Ошибка TTS", str(e))
        finally:
            self.cfg.data = tmp
            self._refresh_tts_status()
