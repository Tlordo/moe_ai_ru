# -*- coding: utf-8 -*-
"""Настоящий VPN на основе sing-box (tools/sing-box/sing-box.exe).

Поддерживаются ключи vless:// (в т.ч. Reality), vmess://, trojan://, ss://,
hysteria2:// (hy2://), tuic:// и ссылки-подписки (http/https).

Режимы:
  * proxy — локальный прокси 127.0.0.1:<порт> + системный прокси Windows.
    Права администратора не нужны. Работают браузеры и большинство программ.
  * tun   — виртуальный сетевой адаптер: через VPN идёт весь трафик компьютера.
    Нужны права администратора (Windows спросит разрешение).

Статус проверяется по-настоящему: запрос к сервису определения IP через VPN.
"""
from __future__ import annotations

import base64
import json
import logging
import os
import re
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple
from urllib.parse import parse_qs, unquote, urlsplit

log = logging.getLogger("moeai.vpn")

DEFAULT_PORT = 10808
_RU_SUFFIXES = ["ru", "su", "xn--p1ai", "xn--d1acj3b", "xn--80asehdb"]  # .ru .su .рф .дети .онлайн


class VpnError(RuntimeError):
    """Понятная пользователю ошибка VPN."""


# ---------------------------------------------------------------------------
# Разбор ключей
# ---------------------------------------------------------------------------
@dataclass
class Server:
    name: str
    outbound: Dict
    link: str = ""

    @property
    def address(self) -> str:
        return f"{self.outbound.get('server', '?')}:{self.outbound.get('server_port', '?')}"

    @property
    def kind(self) -> str:
        t = self.outbound.get("type", "?")
        if (self.outbound.get("tls") or {}).get("reality", {}).get("enabled"):
            t += "+reality"
        return t


def _b64decode(s: str) -> bytes:
    s = (s or "").strip().replace("-", "+").replace("_", "/")
    s = re.sub(r"\s+", "", s)
    return base64.b64decode(s + "=" * (-len(s) % 4))


def _q(qs: Dict[str, List[str]], *names: str, default: str = "") -> str:
    for n in names:
        if n in qs and qs[n] and qs[n][0] != "":
            return qs[n][0]
    return default


def _truthy(v: str) -> bool:
    return str(v).strip().lower() in ("1", "true", "yes", "on")


def _port(v) -> int:
    try:
        p = int(v)
    except (TypeError, ValueError):
        raise VpnError(f"Неверный порт сервера: {v!r}")
    if not 0 < p < 65536:
        raise VpnError(f"Неверный порт сервера: {p}")
    return p


def _tls_block(security: str, qs: Dict[str, List[str]], host: str) -> Optional[Dict]:
    security = (security or "").lower()
    if security in ("", "none"):
        return None
    tls: Dict = {"enabled": True}
    sni = _q(qs, "sni", "peer", "serverName", "host") if security == "reality" else _q(qs, "sni", "peer", "serverName")
    tls["server_name"] = sni or host
    if _truthy(_q(qs, "allowInsecure", "insecure", "allow_insecure", default="0")):
        tls["insecure"] = True
    alpn = _q(qs, "alpn")
    if alpn:
        tls["alpn"] = [a for a in unquote(alpn).split(",") if a]
    fp = _q(qs, "fp", "fingerprint")
    if security == "reality":
        pbk = _q(qs, "pbk", "publicKey", "public_key")
        if not pbk:
            raise VpnError("В ключе Reality нет открытого ключа (pbk).")
        tls["reality"] = {"enabled": True, "public_key": pbk, "short_id": _q(qs, "sid", "shortId", "short_id")}
        fp = fp or "chrome"  # Reality без uTLS не работает
    if fp:
        tls["utls"] = {"enabled": True, "fingerprint": fp}
    return tls


def _transport(net: str, qs: Dict[str, List[str]], host_hdr: str = "", path: str = "") -> Optional[Dict]:
    net = (net or "tcp").lower()
    path = unquote(path or _q(qs, "path", default=""))
    host_hdr = host_hdr or _q(qs, "host")
    if net in ("tcp", "raw", ""):
        return None
    if net == "ws":
        t: Dict = {"type": "ws", "path": path or "/"}
        m = re.search(r"[?&]ed=(\d+)", t["path"])
        if m:  # ранние данные (Xray-формат ?ed=2048)
            t["path"] = re.sub(r"[?&]ed=\d+", "", t["path"]) or "/"
            t["max_early_data"] = int(m.group(1))
            t["early_data_header_name"] = "Sec-WebSocket-Protocol"
        if host_hdr:
            t["headers"] = {"Host": host_hdr}
        return t
    if net == "grpc":
        return {"type": "grpc", "service_name": unquote(_q(qs, "serviceName", "service_name", default=path.strip("/")))}
    if net in ("http", "h2"):
        t = {"type": "http"}
        if host_hdr:
            t["host"] = [h for h in host_hdr.split(",") if h]
        if path:
            t["path"] = path
        return t
    if net == "httpupgrade":
        t = {"type": "httpupgrade", "path": path or "/"}
        if host_hdr:
            t["host"] = host_hdr
        return t
    if net in ("xhttp", "splithttp"):
        raise VpnError("Транспорт XHTTP не поддерживается sing-box. Попросите у сервиса ключ с TCP, WS или gRPC.")
    if net == "kcp" or net == "mkcp":
        raise VpnError("Транспорт mKCP не поддерживается sing-box.")
    raise VpnError(f"Неизвестный транспорт: {net}")


def _host_port(netloc: str) -> Tuple[str, str, int]:
    """user@host:port → (user, host, port); IPv6 в [скобках] тоже понимает."""
    user, _, hp = netloc.rpartition("@")
    m = re.match(r"^\[([^\]]+)\]:(\d+)$", hp) or re.match(r"^([^:]+):(\d+)$", hp)
    if not m:
        raise VpnError("В ключе нет адреса сервера и порта.")
    return unquote(user), m.group(1), _port(m.group(2))


def parse_link(link: str) -> Server:
    """Ключ (одна строка) → Server. Бросает VpnError с понятным текстом."""
    link = (link or "").strip()
    if "://" not in link:
        raise VpnError("Это не похоже на VPN-ключ: он должен начинаться с vless://, vmess://, trojan://, ss://, hysteria2:// или tuic://.")
    scheme = link.split("://", 1)[0].lower()

    if scheme == "vmess":
        try:
            j = json.loads(_b64decode(link[8:].split("#", 1)[0]).decode("utf-8"))
        except Exception:
            raise VpnError("Ключ vmess:// повреждён (не удалось прочитать).")
        host = str(j.get("add", "")).strip()
        qs = {k: [str(v)] for k, v in j.items() if v not in (None, "")}
        ob: Dict = {
            "type": "vmess", "server": host, "server_port": _port(j.get("port")),
            "uuid": str(j.get("id", "")), "alter_id": int(j.get("aid") or 0),
            "security": str(j.get("scy") or "auto"),
        }
        tls = _tls_block("tls" if str(j.get("tls", "")).lower() in ("tls", "reality") else "", qs, host)
        if tls:
            tls["server_name"] = str(j.get("sni") or j.get("host") or host)
            ob["tls"] = tls
        tr = _transport(str(j.get("net") or "tcp"), qs, str(j.get("host") or ""), str(j.get("path") or ""))
        if tr:
            if tr["type"] == "grpc":
                tr["service_name"] = str(j.get("path") or "")
            ob["transport"] = tr
        return Server(str(j.get("ps") or host), ob, link)

    u = urlsplit(link)
    name = unquote(u.fragment) if u.fragment else ""
    qs = parse_qs(u.query, keep_blank_values=True)

    if scheme == "vless":
        uuid, host, port = _host_port(u.netloc)
        ob = {"type": "vless", "server": host, "server_port": port, "uuid": uuid}
        flow = _q(qs, "flow")
        if flow:
            ob["flow"] = flow
        tls = _tls_block(_q(qs, "security", default="none"), qs, host)
        if tls:
            ob["tls"] = tls
        tr = _transport(_q(qs, "type", default="tcp"), qs)
        if tr:
            ob["transport"] = tr
        ob["packet_encoding"] = "xudp"
        return Server(name or host, ob, link)

    if scheme == "trojan":
        pwd, host, port = _host_port(u.netloc)
        ob = {"type": "trojan", "server": host, "server_port": port, "password": pwd}
        ob["tls"] = _tls_block(_q(qs, "security", default="tls"), qs, host) or {"enabled": True, "server_name": host}
        if (_q(qs, "security") or "tls").lower() == "none":
            ob.pop("tls")
        tr = _transport(_q(qs, "type", default="tcp"), qs)
        if tr:
            ob["transport"] = tr
        return Server(name or host, ob, link)

    if scheme == "ss":
        body = link[5:].split("#", 1)[0]
        query = ""
        if "?" in body:
            body, query = body.split("?", 1)
        body = body.rstrip("/")
        if "@" in body:
            userinfo, hp = body.rsplit("@", 1)
            userinfo = unquote(userinfo)
            if ":" not in userinfo:
                try:
                    userinfo = _b64decode(userinfo).decode("utf-8")
                except Exception:
                    raise VpnError("Ключ ss:// повреждён.")
        else:  # весь ключ в base64: method:password@host:port
            try:
                userinfo, hp = _b64decode(body).decode("utf-8").rsplit("@", 1)
            except Exception:
                raise VpnError("Ключ ss:// повреждён.")
        method, _, password = userinfo.partition(":")
        _, host, port = _host_port("x@" + hp)
        ob = {"type": "shadowsocks", "server": host, "server_port": port, "method": method, "password": password}
        plugin = parse_qs(query).get("plugin", [""])[0]
        if plugin:
            p_name, _, p_opts = unquote(plugin).partition(";")
            if p_name in ("obfs-local", "simple-obfs"):
                ob["plugin"], ob["plugin_opts"] = "obfs-local", p_opts
            elif p_name in ("v2ray-plugin",):
                ob["plugin"], ob["plugin_opts"] = "v2ray-plugin", p_opts
            else:
                raise VpnError(f"Плагин Shadowsocks «{p_name}» не поддерживается.")
        return Server(name or host, ob, link)

    if scheme in ("hysteria2", "hy2"):
        auth, host, port = _host_port(u.netloc)
        ob = {"type": "hysteria2", "server": host, "server_port": port, "password": auth,
              "tls": {"enabled": True, "server_name": _q(qs, "sni", "peer") or host, "alpn": ["h3"]}}
        if _truthy(_q(qs, "insecure", "allowInsecure", default="0")):
            ob["tls"]["insecure"] = True
        if _q(qs, "obfs") == "salamander":
            ob["obfs"] = {"type": "salamander", "password": _q(qs, "obfs-password", "obfs_password")}
        ports = _q(qs, "mport")
        if ports:
            ob["server_ports"] = [p.replace("-", ":") for p in ports.split(",")]
        return Server(name or host, ob, link)

    if scheme == "tuic":
        cred, host, port = _host_port(u.netloc)
        uuid, _, pwd = cred.partition(":")
        ob = {"type": "tuic", "server": host, "server_port": port, "uuid": uuid, "password": pwd,
              "congestion_control": _q(qs, "congestion_control", "congestion", default="bbr"),
              "udp_relay_mode": _q(qs, "udp_relay_mode", default="native"),
              "tls": {"enabled": True, "server_name": _q(qs, "sni") or host,
                      "alpn": [a for a in (_q(qs, "alpn") or "h3").split(",") if a]}}
        if _truthy(_q(qs, "allow_insecure", "insecure", "allowInsecure", default="0")):
            ob["tls"]["insecure"] = True
        return Server(name or host, ob, link)

    if scheme in ("http", "https"):
        raise VpnError("Это ссылка-подписка. Нажмите «Загрузить подписку».")
    raise VpnError(f"Протокол {scheme}:// не поддерживается.")


def parse_many(text: str) -> Tuple[List[Server], List[str]]:
    """Несколько ключей (по строке) или base64-подписка → (серверы, ошибки)."""
    text = (text or "").strip()
    if text and "://" not in text:
        try:  # подписка в base64
            text = _b64decode(text).decode("utf-8", "replace")
        except Exception:
            pass
    servers: List[Server] = []
    errors: List[str] = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "://" not in line:
            continue
        try:
            servers.append(parse_link(line))
        except VpnError as e:
            errors.append(f"{line[:40]}… — {str(e).rstrip('.')}")
    return servers, errors


def fetch_subscription(url: str, timeout: int = 20) -> str:
    """Скачать подписку (список ключей). Ходим напрямую, мимо VPN."""
    import requests
    try:
        r = requests.get(url, timeout=timeout, headers={"User-Agent": "v2rayN/7.0"}, proxies={"http": None, "https": None})
        r.raise_for_status()
    except Exception as e:
        raise VpnError(f"Не удалось загрузить подписку: {e}")
    body = r.text.strip()
    if body.startswith("{") or body.lower().startswith(("proxies:", "port:", "mixed-port:")):
        raise VpnError("Подписка в формате JSON/Clash не поддерживается. Нужна подписка-список ключей (обычный формат v2rayN).")
    return body


# ---------------------------------------------------------------------------
# Конфигурация sing-box
# ---------------------------------------------------------------------------
def build_config(server: Server, mode: str = "proxy", port: int = DEFAULT_PORT,
                 ru_direct: bool = True, log_path: str = "") -> Dict:
    out = dict(server.outbound)
    out["tag"] = "proxy"
    direct_rules = [{"ip_is_private": True, "outbound": "direct"}]
    if ru_direct:
        direct_rules.append({"domain_suffix": _RU_SUFFIXES, "outbound": "direct"})
    inbounds: List[Dict] = [{"type": "mixed", "tag": "mixed-in", "listen": "127.0.0.1", "listen_port": int(port)}]
    if mode == "tun":
        inbounds.append({
            "type": "tun", "tag": "tun-in", "interface_name": "MoeAI-VPN",
            "address": ["172.19.0.1/30"], "mtu": 9000,
            "auto_route": True, "strict_route": True, "stack": "mixed",
        })
    return {
        "log": {"level": "info", "timestamp": True, **({"output": log_path} if log_path else {})},
        "dns": {
            "servers": [
                {"type": "https", "tag": "remote", "server": "1.1.1.1", "detour": "proxy"},
                {"type": "local", "tag": "local"},
            ],
            "rules": ([{"domain_suffix": _RU_SUFFIXES, "server": "local"}] if ru_direct else []),
            "final": "remote",
            "strategy": "prefer_ipv4",
        },
        "inbounds": inbounds,
        "outbounds": [out, {"type": "direct", "tag": "direct"}],
        "route": {
            "rules": [
                {"action": "sniff"},
                {"protocol": "dns", "action": "hijack-dns"},
                *direct_rules,
            ],
            "final": "proxy",
            "auto_detect_interface": True,
            "default_domain_resolver": "local",
        },
    }


# ---------------------------------------------------------------------------
# Системный прокси Windows
# ---------------------------------------------------------------------------
_INET_KEY = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"
_BYPASS = "localhost;127.*;10.*;172.16.*;172.17.*;172.18.*;172.19.*;172.2*;172.30.*;172.31.*;192.168.*;<local>"


def _inet_refresh() -> None:
    try:
        import ctypes
        wininet = ctypes.windll.wininet
        wininet.InternetSetOptionW(None, 39, None, 0)  # INTERNET_OPTION_SETTINGS_CHANGED
        wininet.InternetSetOptionW(None, 37, None, 0)  # INTERNET_OPTION_REFRESH
    except Exception:
        pass


def get_system_proxy() -> Dict:
    if os.name != "nt":
        return {}
    import winreg
    out = {}
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _INET_KEY) as k:
        for name in ("ProxyEnable", "ProxyServer", "ProxyOverride"):
            try:
                out[name] = winreg.QueryValueEx(k, name)[0]
            except FileNotFoundError:
                out[name] = None
    return out


def set_system_proxy(settings: Dict) -> None:
    """settings: ProxyEnable/ProxyServer/ProxyOverride; None — удалить значение."""
    if os.name != "nt":
        return
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _INET_KEY, 0, winreg.KEY_SET_VALUE) as k:
        for name, val in settings.items():
            if val is None:
                try:
                    winreg.DeleteValue(k, name)
                except FileNotFoundError:
                    pass
            elif name == "ProxyEnable":
                winreg.SetValueEx(k, name, 0, winreg.REG_DWORD, int(val))
            else:
                winreg.SetValueEx(k, name, 0, winreg.REG_SZ, str(val))
    _inet_refresh()


# ---------------------------------------------------------------------------
# Управление
# ---------------------------------------------------------------------------
@dataclass
class VpnStatus:
    running: bool = False
    mode: str = ""
    server: str = ""
    ip: str = ""
    country: str = ""
    error: str = ""
    checked_at: float = 0.0

    def text(self) -> str:
        if self.error:
            return "❌ " + self.error
        if not self.running:
            return "VPN выключен"
        where = "весь компьютер" if self.mode == "tun" else "системный прокси"
        s = f"🛡 VPN включён ({where}): {self.server}"
        if self.ip:
            s += f"\nВаш IP в интернете: {self.ip}" + (f" ({self.country})" if self.country else "")
        return s


def _hidden_kwargs() -> Dict:
    if os.name != "nt":
        return {}
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = 0
    return {"startupinfo": si, "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}


def check_ip(proxy_port: Optional[int] = None, timeout: int = 10) -> Tuple[str, str]:
    """Узнать внешний IP и страну. proxy_port — через локальный прокси VPN."""
    import requests
    proxies = ({"http": f"http://127.0.0.1:{proxy_port}", "https": f"http://127.0.0.1:{proxy_port}"}
               if proxy_port else {"http": None, "https": None})
    last = None
    for url in ("https://www.cloudflare.com/cdn-cgi/trace", "https://ipinfo.io/json", "https://api.ip.sb/geoip"):
        try:
            r = requests.get(url, timeout=timeout, proxies=proxies, headers={"User-Agent": "Mozilla/5.0"})
            r.raise_for_status()
            if "trace" in url:
                kv = dict(line.split("=", 1) for line in r.text.splitlines() if "=" in line)
                return kv.get("ip", ""), kv.get("loc", "")
            j = r.json()
            return str(j.get("ip", "")), str(j.get("country") or j.get("country_code") or "")
        except Exception as e:
            last = e
    raise VpnError(f"Нет связи через VPN: {last}")


class VpnManager:
    """Запуск/остановка sing-box и системного прокси. Потокобезопасный."""

    def __init__(self, app_dir: str):
        self.app_dir = app_dir
        self.exe = os.path.join(app_dir, "tools", "sing-box", "sing-box.exe")
        self.work = os.path.join(app_dir, "data", "vpn")
        os.makedirs(self.work, exist_ok=True)
        self.config_path = os.path.join(self.work, "config.json")
        self.log_path = os.path.join(self.work, "sing-box.log")
        self.state_path = os.path.join(self.work, "state.json")
        self.stop_flag = os.path.join(self.work, "tun.stop")
        self.tun_marker = os.path.join(self.work, "tun.running")
        self._proc: Optional[subprocess.Popen] = None
        self._lock = threading.RLock()
        self.status = VpnStatus()
        self.port = DEFAULT_PORT

    # --- состояние на диске: для восстановления прокси после сбоя ---
    def _save_state(self, data: Dict) -> None:
        with open(self.state_path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)

    def _load_state(self) -> Dict:
        try:
            with open(self.state_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}

    def recover(self) -> None:
        """При запуске программы: если прошлый раз она упала с включённым прокси — вернуть настройки."""
        st = self._load_state()
        prev = st.get("prev_proxy")
        if prev is not None:
            cur = get_system_proxy()
            if str(cur.get("ProxyServer") or "") == st.get("our_proxy"):
                log.info("Восстанавливаю системный прокси после прошлого запуска")
                set_system_proxy(prev)
        if os.path.exists(self.tun_marker):
            open(self.stop_flag, "w").close()  # остановить «осиротевший» TUN
        self._save_state({})

    @property
    def available(self) -> bool:
        return os.path.isfile(self.exe)

    def is_running(self) -> bool:
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                return True
            return self.status.mode == "tun" and os.path.exists(self.tun_marker)

    def _check_config(self) -> None:
        r = subprocess.run([self.exe, "check", "-c", self.config_path], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=30, **_hidden_kwargs())
        if r.returncode != 0:
            msg = (r.stderr or r.stdout).strip().splitlines()
            raise VpnError("Ошибка в настройках VPN: " + (msg[-1] if msg else "неизвестно"))

    def _wait_started(self, timeout: float) -> None:
        """Ждём строку «sing-box started» в журнале (или ошибку)."""
        t0 = time.time()
        while time.time() - t0 < timeout:
            try:
                with open(self.log_path, "r", encoding="utf-8", errors="replace") as f:
                    text = f.read()
            except FileNotFoundError:
                text = ""
            if "sing-box started" in text:
                return
            fatal = re.findall(r"(?:FATAL|ERROR)\[\d+\]\s*(.+)", text)
            if fatal:
                raise VpnError("sing-box не запустился: " + fatal[-1])
            if self._proc is not None and self._proc.poll() is not None:
                raise VpnError("sing-box завершился сразу после запуска. Подробности: " + self.log_path)
            time.sleep(0.2)
        raise VpnError("sing-box не запустился за отведённое время.")

    def start(self, server: Server, mode: str = "proxy", ru_direct: bool = True,
              port: int = DEFAULT_PORT, verify: bool = True) -> VpnStatus:
        if not self.available:
            raise VpnError("Не найден tools\\sing-box\\sing-box.exe. Запустите install.cmd.")
        with self._lock:
            self.stop()
            self.port = int(port)
            cfg = build_config(server, mode, self.port, ru_direct, self.log_path)
            with open(self.config_path, "w", encoding="utf-8") as f:
                json.dump(cfg, f, ensure_ascii=False, indent=2)
            for p in (self.log_path, self.stop_flag):
                try:
                    os.remove(p)
                except FileNotFoundError:
                    pass
            self._check_config()
            self.status = VpnStatus(running=False, mode=mode, server=server.name)
            if mode == "tun":
                self._start_tun()
            else:
                self._proc = subprocess.Popen([self.exe, "run", "-c", self.config_path, "-D", self.work],
                                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                              stderr=subprocess.DEVNULL, **_hidden_kwargs())
            try:
                self._wait_started(60 if mode == "tun" else 15)
            except VpnError:
                self.stop()
                raise
            if mode == "proxy":
                prev = get_system_proxy()
                our = f"127.0.0.1:{self.port}"
                self._save_state({"prev_proxy": prev, "our_proxy": our})
                set_system_proxy({"ProxyEnable": 1, "ProxyServer": our, "ProxyOverride": _BYPASS})
            self.status.running = True
        if verify:
            self.refresh_status()
        return self.status

    def _start_tun(self) -> None:
        """Запустить sing-box с правами администратора через PowerShell-обёртку."""
        import ctypes
        script = os.path.join(self.app_dir, "tools", "vpn_tun.ps1")
        args = (f'-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "{script}" '
                f'-SingBox "{self.exe}" -Config "{self.config_path}" -WorkDir "{self.work}" '
                f'-ParentPid {os.getpid()} -StopFile "{self.stop_flag}" -Marker "{self.tun_marker}"')
        rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", "powershell.exe", args, None, 0)
        if rc <= 32:
            raise VpnError("Для режима «весь компьютер» нужны права администратора, а Windows их не дала."
                           if rc == 5 else f"Не удалось запустить VPN (код {rc}).")

    def stop(self) -> None:
        with self._lock:
            st = self._load_state()
            if st.get("prev_proxy") is not None:
                set_system_proxy(st["prev_proxy"])
                self._save_state({})
            if self._proc is not None:
                if self._proc.poll() is None:
                    self._proc.terminate()
                    try:
                        self._proc.wait(5)
                    except subprocess.TimeoutExpired:
                        self._proc.kill()
                self._proc = None
            if os.path.exists(self.tun_marker):
                open(self.stop_flag, "w").close()
                t0 = time.time()
                while os.path.exists(self.tun_marker) and time.time() - t0 < 8:
                    time.sleep(0.2)
            self.status = VpnStatus()

    def refresh_status(self) -> VpnStatus:
        """Проверить по-настоящему: какой IP видит интернет."""
        if not self.is_running():
            if self.status.running:
                self.status = VpnStatus(error="VPN неожиданно остановился. Журнал: data\\vpn\\sing-box.log")
            return self.status
        try:
            ip, cc = check_ip(self.port if self.status.mode == "proxy" else None)
            self.status.ip, self.status.country, self.status.error = ip, cc, ""
        except VpnError as e:
            self.status.error = str(e)
        self.status.checked_at = time.time()
        return self.status


def load_servers(cfg) -> List[Server]:
    servers, _ = parse_many("\n".join(cfg.get("vpn", "links", default=[]) or []))
    return servers


if __name__ == "__main__":  # быстрый разбор ключа: python -m app.vpn "vless://..."
    for arg in sys.argv[1:]:
        print(json.dumps(parse_link(arg).outbound, ensure_ascii=False, indent=2))
