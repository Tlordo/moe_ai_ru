# -*- coding: utf-8 -*-
"""VPN в интерфейсе: фоновая служба (без зависаний окна) и вкладка настроек."""
from __future__ import annotations

import threading
from typing import List, Optional

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
    QPlainTextEdit, QPushButton, QRadioButton, QSpinBox, QVBoxLayout, QWidget,
)

from .config import Config
from .vpn import DEFAULT_PORT, Server, VpnError, VpnManager, fetch_subscription, parse_many


class VpnService(QObject):
    """Управляет VpnManager в фоновом потоке и сообщает о статусе сигналами."""

    status_changed = Signal(str, bool)   # текст статуса, включён ли VPN
    busy_changed = Signal(bool)

    def __init__(self, cfg: Config, app_dir: str):
        super().__init__()
        self.cfg = cfg
        self.mgr = VpnManager(app_dir)
        self._busy = False
        self._lock = threading.Lock()
        try:
            self.mgr.recover()
        except Exception:
            pass

    # --- данные ---
    def servers(self) -> List[Server]:
        return parse_many("\n".join(self.cfg.get("vpn", "links", default=[]) or []))[0]

    def selected_server(self) -> Optional[Server]:
        servers = self.servers()
        if not servers:
            return None
        idx = int(self.cfg.get("vpn", "selected", default=0) or 0)
        return servers[idx if 0 <= idx < len(servers) else 0]

    @property
    def available(self) -> bool:
        return self.mgr.available

    @property
    def busy(self) -> bool:
        return self._busy

    def is_running(self) -> bool:
        return self.mgr.is_running()

    def status_text(self) -> str:
        return self.mgr.status.text()

    # --- действия (в фоне) ---
    def _run(self, fn) -> bool:
        with self._lock:
            if self._busy:
                return False
            self._busy = True
        self.busy_changed.emit(True)

        def work():
            try:
                fn()
            except VpnError as e:
                self.mgr.status.error = str(e)
            except Exception as e:  # не роняем программу из-за сети
                self.mgr.status.error = f"Ошибка VPN: {e}"
            finally:
                self._busy = False
                self.busy_changed.emit(False)
                self.status_changed.emit(self.mgr.status.text(), self.mgr.is_running())

        threading.Thread(target=work, name="moeai-vpn", daemon=True).start()
        return True

    def connect_vpn(self) -> str:
        """Включить VPN с текущими настройками. Возвращает текст для ответа пользователю."""
        if not self.available:
            return "VPN-клиент не установлен. Запустите install.cmd — он скачает sing-box."
        server = self.selected_server()
        if server is None:
            return "Сначала добавьте VPN-ключ: Настройки → вкладка «VPN»."
        mode = str(self.cfg.get("vpn", "mode", default="proxy"))
        ru = bool(self.cfg.get("vpn", "ru_direct", default=True))
        port = int(self.cfg.get("vpn", "port", default=DEFAULT_PORT) or DEFAULT_PORT)
        if not self._run(lambda: self.mgr.start(server, mode, ru, port)):
            return "VPN уже переключается, подождите."
        return ("Подключаю VPN… Windows спросит разрешение администратора." if mode == "tun"
                else "Подключаю VPN…")

    def disconnect_vpn(self) -> str:
        if not self.mgr.is_running():
            return "VPN и так выключен."
        self._run(self.mgr.stop)
        return "Отключаю VPN…"

    def check(self) -> None:
        self._run(self.mgr.refresh_status)

    def shutdown(self) -> None:
        """Выход из программы: VPN выключаем, системный прокси возвращаем."""
        try:
            self.mgr.stop()
        except Exception:
            pass


class VpnTab(QWidget):
    """Вкладка «VPN» в настройках. Ключи сохраняются вместе с остальными настройками."""

    def __init__(self, cfg: Config, service: Optional[VpnService], parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.service = service
        root = QVBoxLayout(self)

        intro = QLabel(
            "Настоящий VPN на основе sing-box. Нужен ключ от VPN-сервиса или своего сервера: "
            "vless:// (в т.ч. Reality), vmess://, trojan://, ss:// (Outline), hysteria2://, tuic:// — "
            "или ссылка-подписка. Ключи хранятся только в этом компьютере (config.json), "
            "не передавайте этот файл другим."
        )
        intro.setWordWrap(True)
        root.addWidget(intro)

        form = QFormLayout()
        self.links = QPlainTextEdit()
        self.links.setPlaceholderText("Вставьте ключ (или несколько — по одному в строке)")
        self.links.setPlainText("\n".join(cfg.get("vpn", "links", default=[]) or []))
        self.links.setFixedHeight(90)
        self.links.textChanged.connect(self._refresh_servers)
        form.addRow("Ключи:", self.links)

        sub_row = QHBoxLayout()
        self.sub_url = QLineEdit(str(cfg.get("vpn", "subscription", default="") or ""))
        self.sub_url.setPlaceholderText("https://… ссылка-подписка (необязательно)")
        self.btn_sub = QPushButton("Загрузить подписку")
        self.btn_sub.clicked.connect(self._load_subscription)
        sub_row.addWidget(self.sub_url, 1)
        sub_row.addWidget(self.btn_sub)
        form.addRow("Подписка:", sub_row)

        self.server_box = QComboBox()
        form.addRow("Сервер:", self.server_box)
        self.parse_info = QLabel("")
        self.parse_info.setWordWrap(True)
        form.addRow("", self.parse_info)

        mode_row = QHBoxLayout()
        self.mode_proxy = QRadioButton("Системный прокси (браузеры и большинство программ, без прав администратора)")
        self.mode_tun = QRadioButton("Весь компьютер — все программы и игры (Windows спросит права администратора)")
        (self.mode_tun if cfg.get("vpn", "mode", default="proxy") == "tun" else self.mode_proxy).setChecked(True)
        mode_col = QVBoxLayout()
        mode_col.addWidget(self.mode_proxy)
        mode_col.addWidget(self.mode_tun)
        mode_row.addLayout(mode_col)
        form.addRow("Режим:", mode_row)

        self.ru_direct = QCheckBox("Российские сайты (.ru, .рф, .su) и локальная сеть — напрямую, мимо VPN")
        self.ru_direct.setChecked(bool(cfg.get("vpn", "ru_direct", default=True)))
        form.addRow("", self.ru_direct)
        self.autostart = QCheckBox("Включать VPN при запуске Моны")
        self.autostart.setChecked(bool(cfg.get("vpn", "autostart", default=False)))
        form.addRow("", self.autostart)
        self.port = QSpinBox()
        self.port.setRange(1024, 65535)
        self.port.setValue(int(cfg.get("vpn", "port", default=DEFAULT_PORT) or DEFAULT_PORT))
        form.addRow("Порт прокси:", self.port)
        root.addLayout(form)

        btns = QHBoxLayout()
        self.btn_connect = QPushButton("Подключить")
        self.btn_disconnect = QPushButton("Отключить")
        self.btn_check = QPushButton("Проверить IP")
        for b in (self.btn_connect, self.btn_disconnect, self.btn_check):
            btns.addWidget(b)
        btns.addStretch(1)
        root.addLayout(btns)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        root.addWidget(self.status)
        root.addStretch(1)

        self.btn_connect.clicked.connect(self._connect)
        self.btn_disconnect.clicked.connect(self._disconnect)
        self.btn_check.clicked.connect(lambda: self.service and self.service.check())
        if service is not None:
            service.status_changed.connect(self._on_status)
            service.busy_changed.connect(self._on_busy)
            self._on_status(service.status_text(), service.is_running())
            self._on_busy(service.busy)
            if not service.available:
                self.status.setText("❌ VPN-клиент sing-box не найден. Запустите install.cmd.")
        else:
            for b in (self.btn_connect, self.btn_disconnect, self.btn_check):
                b.setEnabled(False)
        self._refresh_servers()
        sel = int(cfg.get("vpn", "selected", default=0) or 0)
        if 0 <= sel < self.server_box.count():
            self.server_box.setCurrentIndex(sel)

    # --- ключи ---
    def _link_lines(self) -> List[str]:
        return [l.strip() for l in self.links.toPlainText().splitlines() if l.strip()]

    def _refresh_servers(self):
        servers, errors = parse_many("\n".join(self._link_lines()))
        cur = self.server_box.currentIndex()
        self.server_box.clear()
        for s in servers:
            self.server_box.addItem(f"{s.name} — {s.kind}, {s.address}")
        if 0 <= cur < self.server_box.count():
            self.server_box.setCurrentIndex(cur)
        info = []
        if servers:
            info.append(f"✅ Серверов: {len(servers)}")
        if errors:
            info.append("⚠ Не распознано: " + "; ".join(errors[:3]) + ("…" if len(errors) > 3 else ""))
        if not servers and not errors:
            info.append("Ключей пока нет.")
        self.parse_info.setText("\n".join(info))

    def _load_subscription(self):
        url = self.sub_url.text().strip()
        if not url.lower().startswith(("http://", "https://")):
            QMessageBox.warning(self, "VPN", "Ссылка-подписка должна начинаться с https://")
            return
        self.btn_sub.setEnabled(False)
        self.btn_sub.setText("Загружаю…")
        try:
            body = fetch_subscription(url)
            servers, errors = parse_many(body)
            if not servers:
                raise VpnError("В подписке нет поддерживаемых ключей." + (f" ({errors[0]})" if errors else ""))
            self.links.setPlainText("\n".join(s.link for s in servers))
            QMessageBox.information(self, "VPN", f"Загружено серверов: {len(servers)}.")
        except VpnError as e:
            QMessageBox.warning(self, "VPN", str(e))
        finally:
            self.btn_sub.setEnabled(True)
            self.btn_sub.setText("Загрузить подписку")

    # --- сохранение ---
    def save_to_cfg(self):
        self.cfg.set(self._link_lines(), "vpn", "links")
        self.cfg.set(self.sub_url.text().strip(), "vpn", "subscription")
        self.cfg.set(max(0, self.server_box.currentIndex()), "vpn", "selected")
        self.cfg.set("tun" if self.mode_tun.isChecked() else "proxy", "vpn", "mode")
        self.cfg.set(bool(self.ru_direct.isChecked()), "vpn", "ru_direct")
        self.cfg.set(bool(self.autostart.isChecked()), "vpn", "autostart")
        self.cfg.set(int(self.port.value()), "vpn", "port")

    def _connect(self):
        if self.service is None:
            return
        self.save_to_cfg()
        try:
            self.cfg.save()
        except Exception:
            pass
        self.status.setText(self.service.connect_vpn())

    def _disconnect(self):
        if self.service is not None:
            self.status.setText(self.service.disconnect_vpn())

    def _on_status(self, text: str, running: bool):
        self.status.setText(text)
        self.btn_disconnect.setEnabled(running and not (self.service and self.service.busy))

    def _on_busy(self, busy: bool):
        self.btn_connect.setEnabled(not busy)
        self.btn_check.setEnabled(not busy)
        self.btn_disconnect.setEnabled(not busy and bool(self.service and self.service.is_running()))
        if busy:
            self.status.setText("⏳ Подождите…")
