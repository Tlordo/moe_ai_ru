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
