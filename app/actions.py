# -*- coding: utf-8 -*-
"""Локальные команды Моны: интернет, поиск, сайты, радио и фильмы.

Парсер намеренно детерминированный (без LLM): маленькие локальные модели плохо
справляются с JSON-роутингом, а простые русские команды надёжнее разобрать
правилами. Всё, что не распознано, уходит в обычный диалог с LLM.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import List, Optional

from PySide6.QtCore import QThread, Signal

from .internet import (
    InternetError, RadioStation, SearchResult, find_station,
    search_page_url, set_vpn_bypass_enabled, toggle_vpn_bypass,
    get_vpn_status, is_vpn_bypass_enabled, web_search,
    get_vpn_info, station_names_ru,
)


# ---------------------------------------------------------------------------
# Разбор команд
# ---------------------------------------------------------------------------
@dataclass
class LocalCommand:
    kind: str                 # internet_on|internet_off|internet_status|radio_play|
                              # radio_stop|radio_status|search|movie|open_url
    query: str = ""
    station: Optional[RadioStation] = None
    url: str = ""


_SITE_SHORTCUTS = {
    "ютуб": "https://www.youtube.com",
    "youtube": "https://www.youtube.com",
    "вконтакте": "https://vk.com",
    "вк": "https://vk.com",
    "яндекс": "https://ya.ru",
    "yandex": "https://ya.ru",
    "гугл": "https://www.google.com",
    "google": "https://www.google.com",
    "почта": "https://mail.ru",
    "mail": "https://mail.ru",
    "википедия": "https://ru.wikipedia.org",
    "wikipedia": "https://ru.wikipedia.org",
    "телеграм": "https://web.telegram.org",
    "telegram": "https://web.telegram.org",
    "кинопоиск": "https://www.kinopoisk.ru",
    "rutube": "https://rutube.ru",
    "рутуб": "https://rutube.ru",
    "новости": "https://yandex.ru/news",
    "погода": "https://yandex.ru/pogoda",
    "авито": "https://www.avito.ru",
    "озон": "https://www.ozon.ru",
    "wildberries": "https://www.wildberries.ru",
    "вайлдберриз": "https://www.wildberries.ru",
    "госуслуги": "https://www.gosuslugi.ru",
    "сбер": "https://www.sberbank.ru",
}

_ENABLE_VERB = r"(?:включ\w*|включа\w*|вруб\w*|подключ\w*|разреш\w*|активир\w*|enable)"
_DISABLE_VERB = r"(?:выключ\w*|отключ\w*|запрет\w*|отруб\w*|убери|убрать|закрой|disable)"
_INTERNET_WORD = r"(?:интернет\w*|сеть|сети|сетью|web|онлайн|всемирн\w* паутин\w*)"
_RADIO_WORD = r"(?:радио|музык\w*|плеер\w*|станц\w*)"
_STOP_VERB = r"(?:выключ\w*|отключ\w*|останов\w*|стоп|прекрат\w*|хватит|замолч\w*|убери|убрать)"
_PLAY_VERB = r"(?:включ\w*|вруб\w*|запуст\w*|поставь|поставить|постав\w*|включай|играй|давай|хочу|включа\w*)"
_FILM_WORD = r"(?:фильм\w*|кино|сериал\w*|мультфильм\w*|мультик\w*)"
_SEARCH_VERB = r"(?:найд\w*|поищ\w*|ищ\w*|поиск\w*|узна\w*|погугл\w*|загугл\w*)"
_INET_PHRASE = r"(?:в интернете|в интернет|в сети|в нете|в инете|в вебе|онлайн)"


def _norm(text: str) -> str:
    t = (text or "").strip().lower().replace("ё", "е")
    t = re.sub(r"[«»\"'`]", " ", t)
    t = re.sub(r"\s+", " ", t)
    return t.strip(" .,!?;:-")


def _cut(text: str, patterns: List[str]) -> str:
    out = text
    for p in patterns:
        out = re.sub(rf"\b{p}\b", " ", out)
    return re.sub(r"\s+", " ", out).strip(" .,!?;:-")


def _site_url(target: str) -> str:
    target = (target or "").strip()
    if not target:
        return ""
    if re.match(r"^https?://\S+$", target):
        return target
    # домен вида example.ru или example.ru/page
    if re.match(r"^[a-zа-я0-9-]+(\.[a-zа-я0-9-]+)+(/\S*)?$", target):
        return "https://" + target
    # известные сайты: ищем самое длинное совпадение целым словом
    # (иначе «открой вкладку» находило «вк» внутри «вкладку»)
    best_key = ""
    low = target.lower()
    for key in _SITE_SHORTCUTS:
        if re.search(rf"(?<!\w){re.escape(key)}(?!\w)", low) and len(key) > len(best_key):
            best_key = key
    if best_key:
        return _SITE_SHORTCUTS[best_key]
    return ""


def parse_local_command(text: str) -> Optional[LocalCommand]:
    """Разобрать интернет-команду. None — если это обычная фраза для LLM."""
    t = _norm(text)
    if not t:
        return None

    # --- статус интернета (проверяем раньше включения: «интернет включен?») ---
    if re.search(rf"(?:статус|состояние|как дела с|что с|работает ли|доступен ли|"
                 rf"включен ли|включена ли|выключен ли)\b.*\b{_INTERNET_WORD}", t) or \
            re.search(rf"\b{_INTERNET_WORD}\b.*\b(?:включен|включена|выключен|выключена|"
                      rf"работает|доступен|подключен)\b", t):
        return LocalCommand("internet_status")

    # --- выключить интернет ---
    if re.search(rf"\b{_DISABLE_VERB}\b[^.!?]{{0,30}}\b{_INTERNET_WORD}\b", t) or \
            re.search(rf"\b{_INTERNET_WORD}\b[^.!?]{{0,20}}\b{_DISABLE_VERB}\b", t):
        return LocalCommand("internet_off")

    # --- включить/выключить обход VPN ---
    # без глагола/оборота «обход VPN» слово vpn в вопросе («что такое vpn?»)
    # не должно превращаться в команду
    if re.search(r"\b(?:vpn|vpnbypass|впн)\b", t) and re.search(
        rf"\b(?:{_ENABLE_VERB}|{_DISABLE_VERB}|обход\w*|статус\w*|состояни\w*|"
        rf"провер\w*|покаж\w*|включен\w*|выключен\w*)\b", t
    ):
        return LocalCommand("vpn_bypass")
    if re.search(r"\b(?:vpn|впн)\s+bypass\b", t) or \
            re.search(r"\bобход\w*\s+(?:vpn|впн)\b", t):
        return LocalCommand("vpn_bypass")

    # --- включить интернет ---
    if re.search(rf"(?<!не )\b{_ENABLE_VERB}\b[^.!?]{{0,30}}\b{_INTERNET_WORD}\b", t) or \
            re.search(rf"\b{_INTERNET_WORD}\b[^.!?]{{0,20}}\b{_ENABLE_VERB}\b", t):
        return LocalCommand("internet_on")

    # --- выключить радио ---
    if re.search(rf"\b{_STOP_VERB}\b[^.!?]{{0,20}}\b{_RADIO_WORD}\b", t) or \
            re.search(rf"\b{_RADIO_WORD}\b[^.!?]{{0,20}}\b{_STOP_VERB}\b", t):
        return LocalCommand("radio_stop")

    # --- что играет / какое радио ---
    if (re.search(r"\bиграет\b", t) and re.search(rf"\b{_RADIO_WORD}\b", t)) or \
            re.search(r"\bчто\b[^.!?]{0,20}\bиграет\b", t) or \
            re.search(rf"\b(?:какое|какая|какую|что)\s+{_RADIO_WORD}\b", t):
        return LocalCommand("radio_status")

    # --- фильм / кино (до радио: «включи фильм ...») ---
    film = re.search(rf"\b{_FILM_WORD}\b", t)
    if film and re.search(
        rf"\b(?:{_PLAY_VERB}|найд\w*|поищ\w*|посмотр\w*|смотр\w*|глян\w*|хочу)\b", t
    ):
        query = _cut(t[film.end():], [
            "смотреть", "посмотреть", "посмотрю", "онлайн", "бесплатно",
            "качестве", "хорошем", "пожалуйста", "мне", "найди", "поищи",
        ])
        return LocalCommand("movie", query=query)

    # --- включить радио ---
    station = find_station(_cut(t, [
        r"включ\w*", r"включа\w*", r"вруб\w*", r"запуст\w*", r"поставь", r"поставить",
        r"постав\w*", r"включай", r"играй", r"давай", r"хочу", r"мне", r"пожалуйста",
        r"радио", r"радиостанцию", r"музыку", r"музыка", r"волну", r"канал", r"плеер",
    ]))
    if re.search(rf"\b{_PLAY_VERB}\b", t) and re.search(rf"\b{_RADIO_WORD}\b", t):
        return LocalCommand("radio_play", station=station)
    if station and re.search(rf"\b{_PLAY_VERB}\b", t):
        return LocalCommand("radio_play", station=station)

    # --- открыть сайт ---
    if re.match(r"^(?:открой|открыть|открой-ка|перейди|перейти|зайди|зайти)\b", t):
        explicit = bool(re.search(r"\b(?:сайт\w*|страниц\w*|ссылк\w*)\b", t))
        target = _cut(t, [
            r"открой", r"открыть", r"открой-ка", r"перейди", r"перейти", r"зайди", r"зайти",
            r"сайт\w*", r"страниц\w*", r"ссылк\w*", r"в браузере", r"мне", r"пожалуйста",
            r"на", r"по",
        ])
        if target:
            url = _site_url(target)
            if url:
                return LocalCommand("open_url", url=url)
            if explicit:
                return LocalCommand("open_url", url=search_page_url(target))

    # --- поиск в интернете ---
    if re.search(r"\b(?:погугл\w*|загугл\w*)\b", t) or \
            re.search(r"\b(?:поищ\w*|ищи)\b", t) or \
            (re.search(rf"\b{_SEARCH_VERB}\b", t) and re.search(rf"\b{_INET_PHRASE}\b", t)):
        query = _cut(t, [
            r"погугл\w*", r"загугл\w*", r"поищ\w*", r"ищи", r"найд\w*", r"поиск\w*",
            r"узна\w*", r"в интернете", r"в интернет", r"в сети", r"в нете", r"в инете",
            r"в вебе", r"онлайн", r"пожалуйста", r"мне", r"пожалуйста",
        ])
        return LocalCommand("search", query=query)

    return None


# ---------------------------------------------------------------------------
# Тексты ответов
# ---------------------------------------------------------------------------
def _plural_ru(n: int, one: str, few: str, many: str) -> str:
    n = abs(int(n))
    if n % 10 == 1 and n % 100 != 11:
        return one
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return few
    return many


def reply_internet_on() -> str:
    return (
        "Интернет включён. Теперь я могу искать в сети, открывать сайты "
        "и включать радио. Скажи «выключи интернет», если захочешь это запретить."
    )


def reply_internet_off() -> str:
    return (
        "Интернет выключен: поиск, сайты и радио недоступны. "
        "Скажи «включи интернет», и я снова смогу выходить в сеть."
    )


def reply_internet_status(enabled: bool) -> str:
    return (
        "Интернет включён — поиск, сайты и радио работают."
        if enabled else
        "Интернет выключен — я не хожу в сеть. Скажи «включи интернет»."
    )


def reply_internet_disabled() -> str:
    return (
        "Интернет выключен, поэтому я не могу это сделать. "
        "Скажи «включи интернет» — и попробуем снова."
    )




def reply_vpn_bypass_toggle(enabled: bool, status: str, strategy: str = "", connected: str = "") -> str:
    """Текст ответа при включении/выключении VPN bypass."""
    if enabled:
        parts = ["Обход VPN включен"]
        if strategy:
            parts.append(f"стратегия: {strategy}")
        if connected:
            parts.append(f"подключено к: {connected}")
        return ". ".join(parts) + ". Скажи «выключи vpnbypass», чтобы отключить."
    else:
        return "Обход VPN выключен. Скажи «включи vpnbypass», чтобы включить снова."


def reply_vpn_bypass_status(status: str, chosen_strategy: str = "", connected_to: str = "") -> str:
    """Текст ответа со статусом VPN bypass."""
    parts = [f"Статус VPN bypass: {status}"]
    if chosen_strategy:
        parts.append(f"Выбрана стратегия: {chosen_strategy}")
    if connected_to:
        parts.append(f"Подключено к: {connected_to}")
    return ". ".join(parts) + "."


def reply_radio_stopped(was_playing: bool) -> str:
    return "Радио выключено." if was_playing else "Радио и так не играло."


def reply_radio_status(station_name: str = "") -> str:
    if station_name:
        return f"Сейчас играет «{station_name}». Скажи «выключи радио», чтобы остановить."
    return f"Сейчас радио не играет. Могу включить: {station_names_ru()}."


def reply_radio_unavailable() -> str:
    return (
        "Не получилось запустить плеер: в этой сборке недоступен QtMultimedia. "
        "Интернет-поиск и сайты при этом работают."
    )


def reply_need_query(what: str = "запрос") -> str:
    return f"Что именно {what}? Скажи, например: «найди в интернете погоду в Москве»."


def reply_need_movie() -> str:
    return "Какой фильм найти? Скажи, например: «включи фильм Титаник»."


def _format_results(query: str, results: List[SearchResult], title: str,
                    opened: bool) -> str:
    lines = [f"{title} «{query}»:"]
    for i, r in enumerate(results[:5], 1):
        snippet = (r.snippet or "").strip()
        if len(snippet) > 180:
            snippet = snippet[:177] + "..."
        line = f"{i}. {r.title}"
        if snippet:
            line += f" — {snippet}"
        lines.append(line)
        lines.append(f"   {r.url}")
    if opened:
        lines.append("Страница с результатами открыта в браузере.")
    return "\n".join(lines)


def format_search_answer(query: str, results: List[SearchResult],
                         opened: bool = False, for_voice: bool = False) -> str:
    if not results:
        base = f"По запросу «{query}» ничего не нашлось."
        if opened:
            base += " Открыла страницу поиска в браузере — можно посмотреть вручную."
        return base
    if for_voice:
        first = results[0]
        count = len(results)
        word = _plural_ru(count, "результат", "результата", "результатов")
        text = f"Нашла {count} {word} по запросу «{query}». Первый: {first.title}."
        if opened:
            text += " Открыла результаты в браузере."
        return text
    return _format_results(query, results, "Вот что я нашла по запросу", opened)


def format_movie_answer(query: str, results: List[SearchResult],
                        opened: bool = False, for_voice: bool = False) -> str:
    if for_voice:
        text = f"Ищу фильм «{query}»."
        if results:
            text += f" Первый вариант: {results[0].title}."
        if opened:
            text += " Открыла ссылки в браузере."
        return text
    if not results:
        base = f"По фильму «{query}» ничего не нашлось."
        if opened:
            base += " Открыла поиск в браузере — попробуй посмотреть там."
        return base
    return _format_results(query, results, "Вот где можно посмотреть", opened)


def reply_open_url(url: str, ok: bool) -> str:
    if ok:
        return f"Открываю в браузере: {url}"
    return f"Не получилось открыть браузер. Ссылка: {url}"


def reply_internet_error(err: str) -> str:
    short = (err or "").strip()
    if len(short) > 200:
        short = short[:197] + "..."
    return (
        f"Не получилось выйти в интернет: {short}. "
        "Проверь подключение к сети и попробуй ещё раз."
    )


# ---------------------------------------------------------------------------
# Фоновый поиск (чтобы не подвешивать интерфейс)
# ---------------------------------------------------------------------------
class SearchWorker(QThread):
    ok = Signal(str, list)   # запрос, список SearchResult
    err = Signal(str, str)   # запрос, текст ошибки

    def __init__(self, query: str, max_results: int = 5, parent=None):
        super().__init__(parent)
        self.query = query
        self.max_results = max_results

    def run(self):
        try:
            results = web_search(self.query, self.max_results)
        except InternetError as e:
            self.err.emit(self.query, str(e))
        except Exception as e:  # pragma: no cover - защита от неожиданностей
            self.err.emit(self.query, f"{type(e).__name__}: {e}")
        else:
            self.ok.emit(self.query, results)
