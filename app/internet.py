# -*- coding: utf-8 -*-
"""Интернет-возможности Моны: веб-поиск, открытие сайтов и каталог радио.

Все сетевые функции здесь блокирующие — в графическом интерфейсе их нужно
вызывать из фонового потока (см. app/actions.py → SearchWorker).
Модуль не зависит от PySide6, поэтому его легко проверить отдельно.
"""

from __future__ import annotations

import base64
import html
import re
import webbrowser
from dataclasses import dataclass
from typing import List, Optional, Tuple
from urllib.parse import parse_qs, quote, urlparse, urlencode
from urllib.request import Request, urlopen

try:  # requests уже лежит в lib/ и используется остальным приложением
    import requests  # type: ignore
except Exception:  # pragma: no cover - резервный путь через стандартную библиотеку
    requests = None


USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
_HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.7",
}

# Страницы поиска, которые открываются в браузере.
SEARCH_ENGINES = {
    "yandex": "https://yandex.ru/search/?text={query}",
    "google": "https://www.google.com/search?q={query}",
    "bing": "https://www.bing.com/search?q={query}",
}


class InternetError(RuntimeError):
    """Ошибка интернет-запроса (нет сети, сайт недоступен и т.п.)."""


@dataclass
class SearchResult:
    title: str
    url: str
    snippet: str = ""


@dataclass(frozen=True)
class RadioStation:
    name: str
    url: str
    aliases: Tuple[str, ...] = ()


# Проверенные прямые ссылки на потоки (доступны из России без авторизации).
RADIO_STATIONS: Tuple[RadioStation, ...] = (
    RadioStation(
        "Европа Плюс",
        "https://ep128.hostingradio.ru:8030/ep128",
        ("европа плюс", "европа", "европу плюс", "европу", "europa plus", "europa"),
    ),
    RadioStation(
        "Русское радио",
        "https://rusradio.hostingradio.ru/rusradio96.aacp",
        ("русское", "русское радио", "russian radio"),
    ),
    RadioStation(
        "DFM",
        "https://dfm.hostingradio.ru/dfm96.aacp",
        ("dfm", "дфм"),
    ),
    RadioStation(
        "Рекорд",
        "https://radiorecord.hostingradio.ru/rr_main96.aacp",
        ("рекорд", "record", "радио рекорд"),
    ),
    RadioStation(
        "Наше радио",
        "https://nashe1.hostingradio.ru/nashe-128.mp3",
        ("наше", "наше радио", "nashe"),
    ),
    RadioStation(
        "Ретро FM",
        "https://retroserver.streamr.ru:8043/retro256.mp3",
        ("ретро", "ретро фм", "retro", "retro fm"),
    ),
    RadioStation(
        "Maximum",
        "https://maximum.hostingradio.ru/maximum96.aacp",
        ("максимум", "максимум радио", "maximum"),
    ),
    RadioStation(
        "Дорожное радио",
        "http://dorognoe.hostingradio.ru/radio",
        ("дорожное", "дорожное радио", "дорога"),
    ),
)

DEFAULT_STATION_NAME = "Европа Плюс"


# ---------------------------------------------------------------------------
# Включение / выключение интернета
# ---------------------------------------------------------------------------
def is_internet_enabled(cfg) -> bool:
    return bool(cfg.get("internet", "enabled", default=True))


def set_internet_enabled(cfg, enabled: bool) -> None:
    cfg.set(bool(enabled), "internet", "enabled")
    cfg.save()


# ---------------------------------------------------------------------------
# Радио
# ---------------------------------------------------------------------------
def _norm(text: str) -> str:
    t = (text or "").strip().lower().replace("ё", "е")
    t = re.sub(r"[«»\"'`]", " ", t)
    t = re.sub(r"\s+", " ", t)
    return t.strip(" .,!?;:-")


def find_station(query: str) -> Optional[RadioStation]:
    """Найти радиостанцию по свободному названию («европа», «рекорд», «dfm»)."""
    q = _norm(query)
    if not q:
        return None
    names = {_norm(st.name): st for st in RADIO_STATIONS}
    if q in names:
        return names[q]
    for st in RADIO_STATIONS:
        for alias in st.aliases:
            if q == _norm(alias):
                return st
    # самое длинное вхождение названия/алиаса в строку
    best: Optional[RadioStation] = None
    best_len = 0
    for st in RADIO_STATIONS:
        for alias in (st.name, *st.aliases):
            a = _norm(alias)
            if len(a) >= 3 and a in q and len(a) > best_len:
                best = st
                best_len = len(a)
    return best


def station_by_name(name: str) -> Optional[RadioStation]:
    return find_station(name)


def default_station() -> RadioStation:
    return find_station(DEFAULT_STATION_NAME) or RADIO_STATIONS[0]


def station_names_ru() -> str:
    return ", ".join(st.name for st in RADIO_STATIONS)


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------
def _http_text(url: str, params: Optional[dict] = None, timeout: float = 12.0,
               max_bytes: int = 2_000_000) -> str:
    if requests is not None:
        try:
            resp = requests.get(url, params=params, headers=_HEADERS, timeout=timeout,
                                stream=True)
        except Exception as e:
            raise InternetError(str(e)) from e
        try:
            if resp.status_code >= 400:
                raise InternetError(f"HTTP {resp.status_code}")
            # читаем не больше лимита (+1 байт, чтобы понять, что ответ обрезан),
            # иначе огромная страница целиком оседает в памяти
            raw = resp.raw.read(max_bytes + 1, decode_content=True) or b""
            truncated = len(raw) > max_bytes
            resp._content = raw[:max_bytes]  # для resp.text / apparent_encoding
            if truncated:
                charset = resp.encoding or resp.apparent_encoding or "utf-8"
                return resp._content.decode(charset, "replace")
            return resp.text
        finally:
            resp.close()

    full = url
    if params:
        full += ("&" if "?" in url else "?") + urlencode(params)
    try:
        req = Request(full, headers=_HEADERS)
        with urlopen(req, timeout=timeout) as resp:  # noqa: S310 - только http(s)
            raw = resp.read(max_bytes)
            charset = resp.headers.get_content_charset() or "utf-8"
            return raw.decode(charset, "replace")
    except Exception as e:
        raise InternetError(str(e)) from e


def _strip_tags(fragment: str) -> str:
    text = re.sub(r"<[^>]+>", " ", fragment or "")
    text = html.unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    # Bing добавляет в конец сниппета ссылку «Подробнее»
    return re.sub(r"\s*(?:…|\.\.\.)?\s*Подробнее\s*$", "", text, flags=re.I).strip()


def _bing_url(href: str) -> str:
    """Bing заворачивает ссылки в /ck/a?...&u=a1<base64>."""
    href = html.unescape(href or "")
    if "bing.com/ck/a" not in href:
        return href
    try:
        qs = parse_qs(urlparse(href).query)
        u = (qs.get("u") or [""])[0]
    except Exception:
        return ""
    if not u:
        return ""
    if u.startswith("a1"):
        u = u[2:]
    u += "=" * (-len(u) % 4)
    try:
        return base64.urlsafe_b64decode(u).decode("utf-8", "replace")
    except Exception:
        return ""


def _parse_bing(body: str) -> List[SearchResult]:
    out: List[SearchResult] = []
    blocks = re.split(r'<li class="b_algo"', body or "")[1:]
    for block in blocks:
        m = re.search(
            r'<h2[^>]*>\s*<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>',
            block, re.S,
        )
        if not m:
            continue
        url = _bing_url(m.group(1))
        if not url.startswith("http"):
            continue
        title = _strip_tags(m.group(2))
        snippet = ""
        p = re.search(r"<p[^>]*>(.*?)</p>", block, re.S)
        if p:
            snippet = _strip_tags(p.group(1))
        else:
            p = re.search(r'<div class="b_caption"[^>]*>(.*?)</div>', block, re.S)
            if p:
                snippet = _strip_tags(p.group(1))
        out.append(SearchResult(title or url, url, snippet))
    return out


def _parse_ddg(body: str) -> List[SearchResult]:
    out: List[SearchResult] = []
    pattern = re.compile(
        r'<a[^>]*class="[^"]*result__a[^"]*"[^>]*href="([^"]+)"[^>]*>(.*?)</a>',
        re.S,
    )
    for m in pattern.finditer(body or ""):
        href = html.unescape(m.group(1))
        if "uddg=" in href:
            try:
                href = parse_qs(urlparse(href).query).get("uddg", [href])[0]
            except Exception:
                pass
        if href.startswith("//"):
            href = "https:" + href
        if not href.startswith("http"):
            continue
        title = _strip_tags(m.group(2))
        out.append(SearchResult(title or href, href))
    return out


def web_search(query: str, max_results: int = 5, timeout: float = 12.0) -> List[SearchResult]:
    """Найти страницы в интернете. Возвращает до max_results результатов."""
    query = (query or "").strip()
    if not query:
        raise InternetError("Пустой поисковый запрос")
    limit = max(1, min(int(max_results or 5), 10))

    errors: List[str] = []
    try:
        body = _http_text(
            "https://www.bing.com/search",
            params={"q": query, "setlang": "ru", "count": str(limit)},
            timeout=timeout,
        )
        results = _parse_bing(body)
        if results:
            return _dedupe(results)[:limit]
    except InternetError as e:
        errors.append(f"Bing: {e}")

    try:
        body = _http_text(
            "https://html.duckduckgo.com/html/",
            params={"q": query, "kl": "ru-ru"},
            timeout=timeout,
        )
        results = _parse_ddg(body)
        if results:
            return _dedupe(results)[:limit]
    except InternetError as e:
        errors.append(f"DuckDuckGo: {e}")

    if errors:
        raise InternetError("; ".join(errors))
    return []


def _dedupe(results: List[SearchResult]) -> List[SearchResult]:
    seen = set()
    out: List[SearchResult] = []
    for r in results:
        key = r.url.split("#", 1)[0]
        if key in seen:
            continue
        seen.add(key)
        out.append(r)
    return out


def search_page_url(query: str, engine: str = "yandex") -> str:
    tpl = SEARCH_ENGINES.get((engine or "").strip().lower(), SEARCH_ENGINES["yandex"])
    return tpl.format(query=quote((query or "").strip()))


def normalize_url(url: str) -> str:
    url = (url or "").strip()
    if not url:
        return ""
    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", url):
        url = "https://" + url.lstrip("/")
    return url


def open_url(url: str) -> bool:
    """Открыть ссылку в браузере по умолчанию."""
    url = normalize_url(url)
    if not url:
        return False
    try:
        return bool(webbrowser.open(url))
    except Exception:
        return False


# ---------------------------------------------------------------------------
# VPN Bypass
# ---------------------------------------------------------------------------

VPN_FAKE_IP_RANGE = "198.18.0.0/15"
VPN_MARK_VALUE = 0x1
VPN_TCP_PORT = 7893
VPN_UDP_PORT = 7893

# Гео-сайты для разделения трафика
# Локальные домены (провайдер)
GEOSITE_LOCAL = [
    "geosite:ru",
    "geosite:cn",
    "geosite:geolocation-!cn",  # inverse - foreign only
]

# Целевые домены
GEOSITE_TARGET = [
    "geosite:geolocation-!cn",
]


def is_vpn_bypass_enabled(cfg) -> bool:
    """Проверяет, включен ли обход VPN."""
    return bool(cfg.get("vpn_bypass", "enabled", default=False))


def set_vpn_bypass_enabled(cfg, enabled: bool) -> None:
    """Включает или выключает обход VPN."""
    cfg.set(bool(enabled), "vpn_bypass", "enabled")


def get_vpn_strategy(cfg) -> str:
    """Получает текущую стратегию VPN bypass."""
    return str(cfg.get("vpn_bypass", "strategy", default="auto"))


def set_vpn_strategy(cfg, strategy: str) -> None:
    """Устанавливает стратегию VPN bypass."""
    cfg.set(strategy, "vpn_bypass", "strategy")


def get_vpn_status(cfg) -> dict:
    """Получает статус VPN bypass."""
    return {
        "status": str(cfg.get("vpn_bypass", "status", default="не активировано")),
        "chosen_strategy": str(cfg.get("vpn_bypass", "chosen_strategy", default="")),
        "connected_to": str(cfg.get("vpn_bypass", "connected_to", default="")),
    }


def auto_select_strategy(cfg=None) -> str:
    """
    Автоматический выбор стратегии.
    Анализирует текущую сеть и решает: direct или vpn.
    Возвращает строку с выбранной стратегией.

    Аргумент cfg не используется, но сохранён для совместимости с вызовами.
    """
    import socket
    try:
        # Проверяем, можем ли мы определить текущий IP
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            # Try to determine external IP by connecting to DNS
            s.connect(("8.8.8.8", 80))
            external_ip = s.getsockname()[0]
        except Exception:
            external_ip = "unknown"
        finally:
            s.close()

        # Простая эвристика:
        # Если IP начинается с 192.168.x.x или 10.x.x.x или 172.16-31.x.x - локальная сеть
        # То есть используем direct (прямое подключение)
        # Иначе - через VPN
        if external_ip != "unknown":
            parts = external_ip.split(".")
            if len(parts) == 4:
                try:
                    first = int(parts[0])
                    second = int(parts[1])
                    # 192.168.x.x, 10.x.x.x, 172.16-31.x.x
                    if first == 192 and second == 168:
                        return "direct"
                    if first == 10:
                        return "direct"
                    if first == 172 and 16 <= second <= 31:
                        return "direct"
                except ValueError:
                    pass

        # По умолчанию - авто/VPN
        return "vpn"
    except Exception:
        return "auto"


def apply_vpn_strategy(strategy: str, cfg=None) -> dict:
    """
    Применяет выбранную стратегию VPN bypass.
    Возвращает словарь с результатом (статус, что выбрато, что подключено).
    
    ВНИМАНИЕ: Для реальной настройки нужны права root и установленные:
    - sing-box
    - dnsmasq
    - nftables
    - iproute2 (ip rule / ip route)
    """
    result = {
        "status": "запуск",
        "chosen_strategy": strategy,
        "connected_to": "",
    }

    if strategy == "direct":
        result["status"] = "прямое подключение (direct)"
        result["connected_to"] = "нет (прямое подключение)"
        # Здесь будут правила nftables для прямого соединения
        # - Локальные домены идут через провайдера
        # - VPN трафик не перенаправляется
    elif strategy == "vpn":
        result["status"] = "настройка VPN tunnel"
        result["connected_to"] = "ожидание подключения к VPN-серверу"
        # Здесь будут правила nftables для VPN обхода:
        # - geosite:ru, банки, гос. услуги -> локальный провайдер (mark 0x1 -> table 100 -> lo)
        # - Остальное -> VPN сервер (tproxy to :7893)
        # - sing-box устанавливает SO_MARK = 0xff для своих сокетов
    elif strategy == "auto":
        result["status"] = "авто-выбор"
        if cfg is not None:
            selected = get_vpn_strategy(cfg)
        else:
            selected = auto_select_strategy()
        result["chosen_strategy"] = selected
        result["connected_to"] = "выбирается автоматически"

    return result


def toggle_vpn_bypass(enabled: bool) -> dict:
    """
    Включает/выключает обход VPN.
    Возвращает словарь с результатом.
    """
    result = {
        "status": "выключено" if not enabled else "включено",
        "chosen_strategy": "",
        "connected_to": "",
    }
    if enabled:
        result["status"] = "авто-определение стратегии..."
        strategy = auto_select_strategy()
        result["chosen_strategy"] = strategy
        result["connected_to"] = "определено автоматически"
    else:
        # Сбрасываем правила при выключении
        result["status"] = "правила сброшены"
    return result


def get_vpn_info() -> str:
    """Возвращает информационную строку о VPN bypass."""
    return (
        "Обход VPN (VPN Bypass) — функция перенаправления трафика через sing-box / dnsmasq.\n"
        "Требует прав администратора и правильной настройки сети.\n"
        "Локальные домены (ru, банки, гос. услуги) идут через провайдера,\n"
        "остальные — через виртуальный IP 198.18.0.0/15 и VPN-туннель."
    )


# ---------------------------------------------------------------------------
# Команды из командной строки
# ---------------------------------------------------------------------------

def _cli_toggle_vpn(enabled: bool = None) -> dict:
    """CLI toggle for VPN bypass.
    
    Args:
        enabled: True/False/None (None = toggle current state)
    
    Returns:
        dict with result status
    """
    from .config import Config
    import os
    
    cfg = Config(os.path.join(os.path.dirname(__file__), '..', 'config.json')).load()
    current = is_vpn_bypass_enabled(cfg)
    
    if enabled is None:
        enabled = not current
    
    result = toggle_vpn_bypass(enabled)
    set_vpn_bypass_enabled(cfg, enabled)
    cfg.save()
    
    return result


def _cli_apply_strategy(strategy: str) -> dict:
    """CLI apply strategy for VPN bypass."""
    from .config import Config
    import os
    
    cfg = Config(os.path.join(os.path.dirname(__file__), '..', 'config.json')).load()
    set_vpn_strategy(cfg, strategy)
    result = apply_vpn_strategy(strategy, cfg)
    cfg.save()
    
    return result


def _cli_status() -> dict:
    """CLI status for VPN bypass."""
    from .config import Config
    import os
    
    cfg = Config(os.path.join(os.path.dirname(__file__), '..', 'config.json')).load()
    return get_vpn_status(cfg)


def main_cli() -> None:
    """Точка входа CLI для управления обходом VPN."""
    import sys
    
    if len(sys.argv) < 2:
        print("Usage: python -m app.internet vpn <command> [args]")
        print("Commands:")
        print("  vpn toggle       - Включить/выключить обход VPN")
        print("  vpn strategy <auto|direct|vpn> - Установить стратегию")
        print("  vpn apply        - Применить текущую стратегию")
        print("  vpn status       - Показать текущий статус")
        print("  vpn info         - Показать информацию о VPN bypass")
        sys.exit(1)
    
    command = sys.argv[1].lower()
    
    if command == "vpn":
        if len(sys.argv) < 3:
            print("Usage: python -m app.internet vpn <toggle|strategy|apply|status|info>")
            sys.exit(1)
        sub = sys.argv[2].lower()
        
        if sub == "toggle":
            # Toggle current state
            from .config import Config
            import os
            cfg = Config(os.path.join(os.path.dirname(__file__), '..', 'config.json')).load()
            current = is_vpn_bypass_enabled(cfg)
            new_state = not current
            result = toggle_vpn_bypass(new_state)
            set_vpn_bypass_enabled(cfg, new_state)
            cfg.save()
            print(f"VPN bypass {'включен' if new_state else 'выключен'}")
            print(f"Статус: {result['status']}")
            print(f"Стратегия: {result.get('chosen_strategy', '')}")
            print(f"Подключено к: {result.get('connected_to', '')}")
            
        elif sub == "strategy":
            if len(sys.argv) < 4:
                print("Usage: python -m app.internet vpn strategy <auto|direct|vpn>")
                sys.exit(1)
            strategy = sys.argv[3].lower()
            valid = ["auto", "direct", "vpn"]
            if strategy not in valid:
                print(f"Неверная стратегия. Допустимые: {', '.join(valid)}")
                sys.exit(1)
            result = _cli_apply_strategy(strategy)
            print(f"Стратегия применена: {strategy}")
            print(f"Статус: {result['status']}")
            print(f"Выбрано: {result.get('chosen_strategy', '')}")
            print(f"Подключено к: {result.get('connected_to', '')}")
            
        elif sub == "apply":
            # Apply current strategy from config
            from .config import Config
            import os
            cfg = Config(os.path.join(os.path.dirname(__file__), '..', 'config.json')).load()
            strategy = get_vpn_strategy(cfg)
            result = apply_vpn_strategy(strategy, cfg)
            print(f"Применена стратегия: {strategy}")
            print(f"Статус: {result['status']}")
            print(f"Выбрано: {result.get('chosen_strategy', '')}")
            print(f"Подключено к: {result.get('connected_to', '')}")
            
        elif sub == "status":
            result = _cli_status()
            print(f"Статус: {result['status']}")
            print(f"Выбранная стратегия: {result['chosen_strategy']}")
            print(f"Подключено к: {result['connected_to']}")
            
        elif sub == "info":
            print(get_vpn_info())
            
        else:
            print(f"Неизвестная подкоманда: {sub}")
            print("Доступные: toggle, strategy, apply, status, info")
            sys.exit(1)
            
    elif command == "info":
        print(get_vpn_info())
    else:
        print(f"Неизвестная команда: {command}")
        print("Используйте: python -m app.internet vpn <command>")
        sys.exit(1)
