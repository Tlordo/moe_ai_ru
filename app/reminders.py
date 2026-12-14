# -*- coding: utf-8 -*-
"""Парсинг напоминаний/будильников из свободного текста.

Поддерживает, например:
    «Напомни через час сходить в магазин»
    «Напомни через 2 часа принять лекарство»
    «Разбуди меня в семь утра с фразой пора на работу»
    «Поставь будильник на 6:30 со словами доброе утро»
    «в 10:00 физкультура»
    «через 10 минут принять таблетки, в 14:10 выпить чай, а через 20 минут идти в спортзал»

Возвращает задачи (delay в секундах, текст).
"""
from __future__ import annotations

import math
import re
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import List, Optional, Tuple

# --- числа словами ---
_WORD_NUM = {
    "ноль": 0,
    "один": 1,
    "одну": 1,
    "одна": 1,
    "два": 2,
    "две": 2,
    "пару": 2,
    "пара": 2,
    "три": 3,
    "четыре": 4,
    "пять": 5,
    "шесть": 6,
    "семь": 7,
    "восемь": 8,
    "девять": 9,
    "десять": 10,
    "одиннадцать": 11,
    "двенадцать": 12,
    "тринадцать": 13,
    "четырнадцать": 14,
    "пятнадцать": 15,
    "шестнадцать": 16,
    "семнадцать": 17,
    "восемнадцать": 18,
    "девятнадцать": 19,
    "двадцать": 20,
    "тридцать": 30,
    "сорок": 40,
    "пятьдесят": 50,
    "шестьдесят": 60,
}

# единицы -> секунды
_UNIT_SEC = {
    "секунд": 1, "секунду": 1, "секунды": 1, "секунда": 1, "сек": 1,
    "минут": 60, "минуту": 60, "минуты": 60, "минута": 60, "мин": 60,
    "час": 3600, "часа": 3600, "часов": 3600,
    "день": 86400, "дня": 86400, "дней": 86400,
    "сутки": 86400, "суток": 86400,
    "неделю": 604800, "недели": 604800, "недель": 604800, "неделя": 604800,
}

_UNIT_PATTERN = "|".join(sorted((re.escape(k) for k in _UNIT_SEC.keys()), key=len, reverse=True))
_NUM_WORD_PATTERN = "|".join(sorted((re.escape(k) for k in _WORD_NUM.keys()), key=len, reverse=True))

_HALF_RE = re.compile(
    r"через\s+(?:полтора|полторы)\s+(часа|час|часов|минуты|минут|минуту|дня|день|дней)",
    re.IGNORECASE,
)
_HALFHOUR_RE = re.compile(r"через\s+полчаса", re.IGNORECASE)
_NUM_RE = re.compile(
    rf"через\s+(?:(\d+)|({_NUM_WORD_PATTERN}))\s*({_UNIT_PATTERN})\b",
    re.IGNORECASE,
)
_BARE_RE = re.compile(rf"через\s+({_UNIT_PATTERN})\b", re.IGNORECASE)

_REQUEST_RE = re.compile(
    r"\b(напомни|напоминай|напоминание|напомнить|напомнишь|разбуди|разбудить|будильник|напомянуть|сообщи|предупреди|подскажи)\b",
    re.IGNORECASE,
)
_WAKE_RE = re.compile(r"\b(разбуди\w*|будильник\w*)\b", re.IGNORECASE)
_INTENT_RE = re.compile(r"\b(надо|нужно|должен|должна|должно|не забудь|незабудь)\b", re.IGNORECASE)


@dataclass
class ReminderTask:
    """Задача: сколько секунд от текущего момента, какой текст озвучить/показать."""
    delay: int
    text: str


def _parse_num(token: Optional[str], word: Optional[str]) -> Optional[int]:
    if token is not None:
        try:
            return int(token)
        except Exception:
            return None
    if word is not None:
        return _WORD_NUM.get(word.lower())
    return None


def _unit_seconds(unit: str) -> int:
    return _UNIT_SEC.get((unit or "").lower(), 0)


@dataclass
class _Match:
    seconds: int
    start: int
    end: int
    text: str


def _collect_matches(text: str) -> List[_Match]:
    src = text or ""
    found: List[_Match] = []
    occupied: List[Tuple[int, int]] = []

    def overlaps(s: int, e: int) -> bool:
        return any(not (e <= os or s >= oe) for os, oe in occupied)

    for m in _HALF_RE.finditer(src):
        if overlaps(m.start(), m.end()):
            continue
        unit = m.group(1).lower()
        base = _unit_seconds(unit)
        sec = int(base * 1.5) if base else 0
        if sec > 0:
            found.append(_Match(sec, m.start(), m.end(), m.group(0)))
            occupied.append((m.start(), m.end()))

    for m in _HALFHOUR_RE.finditer(src):
        if overlaps(m.start(), m.end()):
            continue
        found.append(_Match(30 * 60, m.start(), m.end(), m.group(0)))
        occupied.append((m.start(), m.end()))

    for m in _NUM_RE.finditer(src):
        if overlaps(m.start(), m.end()):
            continue
        num = _parse_num(m.group(1), m.group(2))
        sec = (num or 0) * _unit_seconds(m.group(3))
        if sec > 0:
            found.append(_Match(sec, m.start(), m.end(), m.group(0)))
            occupied.append((m.start(), m.end()))

    for m in _BARE_RE.finditer(src):
        if overlaps(m.start(), m.end()):
            continue
        sec = _unit_seconds(m.group(1))
        if sec > 0:
            found.append(_Match(sec, m.start(), m.end(), m.group(0)))
            occupied.append((m.start(), m.end()))

    found.sort(key=lambda x: x.start)
    # расширяем составные ("через 1 час 30 минут")
    extended: List[_Match] = []
    for m in found:
        extended.append(_extend_match(m, src))
    extended.sort(key=lambda x: (x.start, -(x.end - x.start)))
    filtered: List[_Match] = []
    last_end = -1
    for m in extended:
        if m.start < last_end:
            continue
        filtered.append(m)
        last_end = m.end
    return _merge_adjacent(filtered, src)


_TAIL_RE = re.compile(
    rf"^[\s,и]+(?:(\d+)|({_NUM_WORD_PATTERN}))\s*({_UNIT_PATTERN})\b",
    re.IGNORECASE,
)


def _extend_match(m: _Match, src: str) -> _Match:
    total = m.seconds
    end = m.end
    while True:
        tail = src[end:]
        tm = _TAIL_RE.match(tail)
        if not tm:
            break
        num = _parse_num(tm.group(1), tm.group(2))
        sec = (num or 0) * _unit_seconds(tm.group(3))
        if sec <= 0:
            break
        total += sec
        end += tm.end()
    if end != m.end:
        return _Match(total, m.start, end, src[m.start:end].strip())
    return m


def _merge_adjacent(matches: List[_Match], src: str) -> List[_Match]:
    if not matches:
        return []
    merged: List[_Match] = []
    i = 0
    while i < len(matches):
        cur = matches[i]
        total = cur.seconds
        end = cur.end
        j = i + 1
        while j < len(matches):
            nxt = matches[j]
            gap = src[end:nxt.start]
            if re.fullmatch(r"[\s,и]+", gap or ""):
                total += nxt.seconds
                end = nxt.end
                j += 1
            else:
                break
        merged.append(_Match(total, cur.start, end, src[cur.start:end].strip()))
        i = j
    return merged


def _extract_explicit_message(text: str) -> str:
    """Достаёт явное сообщение: 'с фразой ...', 'со словами ...', 'и скажи ...', 'с текстом ...'"""
    src = (text or "").strip()
    patterns = [
        r"\b(?:с\s+фразой|со\s+словами|с\s+текстом|с\s+сообщением)\s+(.+)$",
        r"\b(?:и\s+скажи|скажи|и\s+произнеси|произнеси|и\s+сообщи)\s+(.+)$",
    ]
    for p in patterns:
        m = re.search(p, src, re.IGNORECASE)
        if m:
            msg = _clean(m.group(1))
            if msg:
                return msg
    return ""


def _clean(text: str) -> str:
    t = (text or "").strip()
    t = re.sub(r"^(?:пожалуйста\s*[,.]?\s*)+", "", t, flags=re.IGNORECASE)
    # «сегодня/завтра/послезавтра» — это дата, а не текст самой задачи
    t = re.sub(r"^(?:послезавтра|завтра|сегодня)\b[\s,]*", "", t, flags=re.IGNORECASE)
    t = re.sub(
        r"^(?:напомни(?:\s+мне)?|напоминай|напомнить|разбуди(?:\s+меня)?|разбудить|поставь\s+будильник(?:\s+на)?|сообщи(?:\s+мне)?|предупреди(?:\s+меня)?|подскажи(?:\s+мне)?)\s*[,:-]?\s*",
        "",
        t,
        flags=re.IGNORECASE,
    )
    t = re.sub(r"^(?:мне\s+)?(?:нужно\s+)?(?:надо\s+)?(?:пожалуйста\s+)?", "", t, flags=re.IGNORECASE)
    t = re.sub(r"^(?:я\s+)?должен\s+(?:буду\s+)?", "", t, flags=re.IGNORECASE)
    t = re.sub(r"^(?:что\s+)", "", t, flags=re.IGNORECASE)
    t = re.sub(r"^(?:мне\s+)?(?:нужно\s+)?(?:надо\s+)?", "", t, flags=re.IGNORECASE)
    t = re.sub(r"^(?:а\s+потом\s+)", "", t, flags=re.IGNORECASE)
    t = re.sub(r"\b(?:напомни|напоминай|напомнить|разбуди|разбудить|сообщи|предупреди|подскажи|будильник)\b", "", t, flags=re.IGNORECASE)
    t = re.sub(r"\s{2,}", " ", t)
    t = re.sub(r"\s+([,.;!?])", r"\1", t)
    t = re.sub(r"([,;])\s*([,;])+", r"\1", t)
    t = t.strip(" ,;.-:!?\n\t")
    t = re.sub(r"\b(?:а|и)$", "", t, flags=re.IGNORECASE).strip(" ,;.-:!?\n\t")
    if not t or t.lower() in {"что", "чтобы", "про", "о"}:
        return ""
    return t[:200].strip()


def find_relative_times(text: str) -> List[Tuple[int, str, int]]:
    out = []
    for m in _collect_matches(text or ""):
        out.append((m.seconds, m.text, m.start))
    return out


def _leading_text(source: str, pos: int) -> str:
    """Текст перед позицией pos без слов-дат («сегодня/завтра/послезавтра»)."""
    lead = source[:pos]
    lead = re.sub(r"\b(?:послезавтра|завтра|сегодня)\b", " ", lead, flags=re.IGNORECASE)
    return lead.strip(" ,.;:-\t\n")


def parse_reminder_requests(text: str, lenient: bool = False) -> List[ReminderTask]:
    """Если текст просит напоминание/будильник — разобрать на задачи (delay, text).

    Без слов «напомни/разбуди/будильник» фраза считается напоминанием, только
    если начинается со времени («через 20 минут чай»). Так обычные фразы в
    чате («я приду через час») не превращаются в напоминания.
    lenient=True (окно расписания) разрешает и «принять лекарство через 2 часа».
    Фраза без указания времени напоминанием не считается — её получит нейросеть.
    """
    source = (text or "").strip()
    if not source:
        return []

    matches = _collect_matches(source)
    if not matches:
        return []
    has_trigger = bool(_REQUEST_RE.search(source))
    if not has_trigger:
        if "?" in source:
            return []
        if not lenient and _leading_text(source, matches[0].start):
            return []

    tasks: List[ReminderTask] = []
    seen = set()
    abs_marks = find_absolute_times(source)
    explicit = _extract_explicit_message(source)

    boundaries = sorted([(m.start, m.end, "rel", m) for m in matches] +
                        [(s, e, "abs", (ts, s, e)) for ts, s, e in abs_marks], key=lambda x: x[0])

    for i, (s, e, kind, payload) in enumerate(boundaries):
        if kind != "rel":
            continue
        mm = payload
        right_limit = boundaries[i + 1][0] if i + 1 < len(boundaries) else len(source)
        right = source[e:right_limit]
        left_limit = boundaries[i - 1][1] if i - 1 >= 0 else 0
        left = source[left_limit:s]

        action = explicit or _clean(right)
        if not action:
            action = _clean(left)
        if not action:
            action = _clean(source[:s] + " " + source[e:])

        if action and action.lower() not in seen:
            seen.add(action.lower())
            tasks.append(ReminderTask(int(mm.seconds), action))

    if not tasks and matches:
        fallback = explicit or _clean(source)
        for mm in matches:
            fallback = fallback.replace(mm.text, " ")
        fallback = _clean(fallback) or explicit
        if fallback:
            tasks.append(ReminderTask(matches[0].seconds, fallback))
        else:
            tasks.append(ReminderTask(matches[0].seconds, "Напоминание"))

    # нормализация
    out: List[ReminderTask] = []
    seen2 = set()
    for t in tasks:
        delay = max(0, int(t.delay))
        text_out = (t.text or "").strip()
        k = (delay, text_out.lower())
        if not text_out or k in seen2:
            continue
        seen2.add(k)
        out.append(ReminderTask(delay, text_out))
    out.sort(key=lambda t: (t.delay, t.text.lower()))
    return out


# --- расписание по абсолютным часам ---

_ABS_RE = re.compile(
    r"\b(?:(?:в|к|на)\s+)?(\d{1,2})(?::(\d{2}))\s*(?:час(?:ов|а)?\.?)?\s*(утра|вечера|дня|ночи)?\b",
    re.IGNORECASE,
)
_ABS_HOUR_RE = re.compile(
    r"\b(?:в|к|на)\s+(\d{1,2})\s*(?:час(?:ов|а)?\.?)?\s*(утра|вечера|дня|ночи)?\b",
    re.IGNORECASE,
)
_ABS_SPACE_RE = re.compile(
    r"\b(?:в|к|на)\s+(\d{1,2})[\s\-.](\d{2})\b",
    re.IGNORECASE,
)
_ABS_WORD_RE = re.compile(
    rf"\b(?:в|к|на)\s+({_NUM_WORD_PATTERN}|час)\s*(?:час(?:ов|а)?\.?)?\s*(утра|вечера|дня|ночи)?\b",
    re.IGNORECASE,
)
_NOON_RE = re.compile(r"\b(?:в|к|на)\s+полдень\b", re.IGNORECASE)
_MIDNIGHT_RE = re.compile(r"\b(?:в|к|на)\s+полночь\b", re.IGNORECASE)


def _word_to_hour(token: str) -> Optional[int]:
    t = (token or "").strip().lower()
    if t == "час":
        return 1
    return _WORD_NUM.get(t)


def _resolve_absolute(hour: int, minute: int, day_part: Optional[str], now: datetime,
                      day_offset: int = 0) -> Optional[datetime]:
    if minute < 0 or minute > 59 or hour < 0 or hour > 23:
        return None
    dp = (day_part or "").lower()
    h = hour
    if dp in {"вечера", "дня"}:
        if h < 12:
            h += 12
    elif dp in {"ночи"}:
        if h == 12:
            h = 0
        elif h >= 9 and h < 12:
            h = h + 12
    elif dp == "утра":
        if h == 12:
            h = 0

    if h > 23:
        h = h % 24
    try:
        target = now.replace(hour=h, minute=minute, second=0, microsecond=0)
    except ValueError:
        return None
    if day_offset:
        # «завтра» / «послезавтра»: дата задана явно, а не «ближайшее время»
        target = target + timedelta(days=day_offset)
    elif target <= now:
        target = target + timedelta(days=1)
    return target


def find_absolute_times(text: str, day_offset: int = 0,
                        allow_bare_hour: bool = False) -> List[Tuple[float, int, int]]:
    """Все абсолютные времена -> [(момент epoch, позиция_начала, позиция_конца)]."""
    out: List[Tuple[float, int, int]] = []
    src = text or ""
    now = datetime.now()
    occupied: List[Tuple[int, int]] = []

    def overlaps(s: int, e: int) -> bool:
        return any(not (e <= os or s >= oe) for os, oe in occupied)

    for m in _ABS_RE.finditer(src):
        if overlaps(m.start(), m.end()):
            continue
        h = int(m.group(1))
        mi = int(m.group(2)) if m.group(2) is not None else 0
        dp = m.group(3)
        if h > 23:
            continue
        target = _resolve_absolute(h, mi, dp, now, day_offset)
        if target is None:
            continue
        out.append((target.timestamp(), m.start(), m.end()))
        occupied.append((m.start(), m.end()))

    for m in _ABS_HOUR_RE.finditer(src):
        if overlaps(m.start(), m.end()):
            continue
        h = int(m.group(1))
        dp = m.group(2)
        tail = m.group(0).lower()
        # "в 3 раза больше" — это не время: нужен маркер "час"/"утра"/"дня" и т.п.
        if not (dp or "час" in tail or allow_bare_hour):
            continue
        if h > 23:
            continue
        target = _resolve_absolute(h, 0, dp, now, day_offset)
        if target is None:
            continue
        out.append((target.timestamp(), m.start(), m.end()))
        occupied.append((m.start(), m.end()))

    for m in _ABS_SPACE_RE.finditer(src):
        if overlaps(m.start(), m.end()):
            continue
        h = int(m.group(1))
        mi = int(m.group(2))
        if h > 23 or mi > 59:
            continue
        target = _resolve_absolute(h, mi, None, now, day_offset)
        if target is None:
            continue
        out.append((target.timestamp(), m.start(), m.end()))
        occupied.append((m.start(), m.end()))

    for m in _ABS_WORD_RE.finditer(src):
        if overlaps(m.start(), m.end()):
            continue
        h = _word_to_hour(m.group(1))
        if h is None or h > 23:
            continue
        dp = m.group(2)
        tail = m.group(0).lower()
        if not (dp or "час" in tail or allow_bare_hour):
            # "в три раза больше" и подобное — не время, а количество
            continue
        target = _resolve_absolute(h, 0, dp, now, day_offset)
        if target is None:
            continue
        out.append((target.timestamp(), m.start(), m.end()))
        occupied.append((m.start(), m.end()))

    for m in _NOON_RE.finditer(src):
        if overlaps(m.start(), m.end()):
            continue
        target = _resolve_absolute(12, 0, None, now, day_offset)
        if target:
            out.append((target.timestamp(), m.start(), m.end()))
            occupied.append((m.start(), m.end()))

    for m in _MIDNIGHT_RE.finditer(src):
        if overlaps(m.start(), m.end()):
            continue
        target = _resolve_absolute(0, 0, None, now, day_offset)
        if target:
            out.append((target.timestamp(), m.start(), m.end()))
            occupied.append((m.start(), m.end()))

    out.sort(key=lambda x: x[1])
    return out


def _day_offset_from_text(text: str) -> int:
    """Смещение даты из слов «сегодня/завтра/послезавтра» (в днях)."""
    m = re.search(r"\b(послезавтра|завтра|сегодня)\b", text or "", re.IGNORECASE)
    if not m:
        return 0
    off = {"сегодня": 0, "завтра": 1, "послезавтра": 2}[m.group(1).lower()]
    # до 4 утра «завтра» — это наступающее утро (человек ещё не ложился спать)
    if off > 0 and datetime.now().hour < 4:
        off -= 1
    return off


def parse_absolute_reminders(text: str, force: bool = False) -> List[ReminderTask]:
    """Задачи по абсолютным часам (например «в 1:00 дня», «в семь утра»).

    force=True — фраза уже признана расписанием (в ней есть «через N минут»),
    поэтому проверка на слова-триггеры не нужна.
    """
    source = (text or "").strip()
    if not source:
        return []
    day_offset = _day_offset_from_text(source)
    explicit_request = bool(_REQUEST_RE.search(source))
    has_trigger = force or explicit_request or bool(_INTENT_RE.search(source))
    if not has_trigger:
        if "?" in source:
            return []
        times = find_absolute_times(source, day_offset)
        # без слов-триггеров («напомни», «надо», ...) принимаем только явное
        # время в начале фразы: «14:30 созвон», «в семь утра зарядка»,
        # «завтра в 9:00 зарядка». Иначе обычный текст («сколько будет
        # 2:30 плюс 3») стал бы напоминанием.
        if not times:
            return []
        lead = source[:times[0][1]]
        if lead.strip() and not re.fullmatch(
                r"\s*(?:послезавтра|завтра|сегодня)[\s,]*", lead, re.IGNORECASE):
            return []
        tmp = source
        for _ts, s, e in times:
            tmp = tmp[:s] + " " + tmp[e:]
        tmp = _clean(tmp)
        if len(tmp) < 2:
            return []
        if len(source) > 160:
            return []

    # «напомни в 9 позвонить» — при явной просьбе «в 9» без слова «часов» тоже время
    matches = find_absolute_times(source, day_offset, allow_bare_hour=explicit_request)
    if not matches:
        return []
    tasks: List[ReminderTask] = []
    seen = set()
    now = time.time()
    rel_matches = _collect_matches(source)
    explicit = _extract_explicit_message(source)

    for target, start, end in matches:
        delay = max(0, math.ceil(target - now))
        left_bound = 0
        right_bound = len(source)
        for _t2, s2, e2 in matches:
            if e2 <= start and e2 > left_bound:
                left_bound = e2
            if s2 >= end and s2 < right_bound:
                right_bound = s2
        for rm in rel_matches:
            if rm.end <= start and rm.end > left_bound:
                left_bound = rm.end
            if rm.start >= end and rm.start < right_bound:
                right_bound = rm.start
        left_part = source[left_bound:start]
        right_part = source[end:right_bound]
        m_then = None
        for m in re.finditer(r"\b(?:а\s+потом|потом|затем|а\s+затем|и\s+потом|и\s+затем|а|и)\b", left_part, re.IGNORECASE):
            if len(left_part) - m.end() <= 6:
                m_then = m
        if m_then:
            left_part = left_part[m_then.end():]
        right_clean = right_part
        left_clean = left_part
        for rm in rel_matches:
            right_clean = right_clean.replace(rm.text, " ")
            left_clean = left_clean.replace(rm.text, " ")
        action = explicit or _clean(right_clean)
        if not action:
            action = _clean(left_clean)
        if not action:
            around = (source[:start] + " " + source[end:]).strip()
            for rm in rel_matches:
                around = around.replace(rm.text, " ")
            action = explicit or _clean(around)
        if not action and _REQUEST_RE.search(source):
            action = explicit or ("Подъём! Пора вставать." if _WAKE_RE.search(source) else "Напоминание")
        if action and action.lower() not in seen:
            seen.add(action.lower())
            tasks.append(ReminderTask(delay, action))
    tasks.sort(key=lambda t: (t.delay, t.text.lower()))
    return tasks


def format_delay_ru(seconds: int) -> str:
    sec = max(0, int(seconds))
    if sec < 60:
        n = sec
        unit = "секунд"
        if n % 10 == 1 and n % 100 != 11:
            unit = "секунду"
        elif n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
            unit = "секунды"
        return f"{n} {unit}"
    if sec < 3600:
        n = sec // 60
        unit = "минут"
        if n % 10 == 1 and n % 100 != 11:
            unit = "минуту"
        elif n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
            unit = "минуты"
        return f"{n} {unit}"
    h = sec // 3600
    m = (sec % 3600) // 60
    h_unit = "часов"
    if h % 10 == 1 and h % 100 != 11:
        h_unit = "час"
    elif h % 10 in (2, 3, 4) and h % 100 not in (12, 13, 14):
        h_unit = "часа"
    if m:
        m_unit = "минут"
        if m % 10 == 1 and m % 100 != 11:
            m_unit = "минуту"
        elif m % 10 in (2, 3, 4) and m % 100 not in (12, 13, 14):
            m_unit = "минуты"
        return f"{h} {h_unit} {m} {m_unit}"
    return f"{h} {h_unit}"


def format_when_ru(delay_seconds: int, now_ts: Optional[float] = None) -> str:
    now_ts = time.time() if now_ts is None else now_ts
    target = datetime.fromtimestamp(now_ts + max(0, int(delay_seconds)))
    return target.strftime("%H:%M")


def parse_simple_line(line: str) -> Optional[ReminderTask]:
    """Совместимый парсер одной строки ('10:00 текст' / 'через 20 минут текст')."""
    src = (line or "").strip()
    if not src:
        return None
    rel = parse_reminder_requests(src)
    if rel:
        return rel[0]
    abs_ = parse_absolute_reminders(src)
    if abs_:
        return abs_[0]
    # fallback: "HH:MM текст" без слова "в"
    m = re.match(r"^(\d{1,2}):(\d{2})\s+(.+)$", src)
    if m:
        h, mi = int(m.group(1)), int(m.group(2))
        now = datetime.now()
        target = _resolve_absolute(h, mi, None, now)
        if target is None:
            return None
        action = _clean(m.group(3))
        if not action:
            return None
        return ReminderTask(max(0, math.ceil(target.timestamp() - time.time())), action)
    return None


def parse_schedule(text: str, lenient: bool = False) -> List[ReminderTask]:
    """Все задачи из фразы: относительные («через час») и по часам («в 14:10»).

    lenient=True — для окна расписания, где каждая строка заведомо задача.
    """
    rel = parse_reminder_requests(text, lenient=lenient)
    tasks: List[ReminderTask] = list(rel)
    for t in parse_absolute_reminders(text, force=bool(rel) or lenient):
        if all(t.text.lower() != x.text.lower() for x in tasks):
            tasks.append(t)
    if not tasks and lenient:
        simple = parse_simple_line(text)
        if simple is not None:
            tasks.append(simple)
    tasks.sort(key=lambda t: t.delay)
    return tasks


_ASK_RE = re.compile(r"^\s*(?:пожалуйста[\s,]*)?(?:напомни|разбуди|поставь\s+будильник)\b", re.IGNORECASE)


def is_reminder_without_time(text: str) -> bool:
    """«Напомни купить хлеб» — просьба о напоминании, но без времени."""
    src = (text or "").strip()
    return bool(_ASK_RE.search(src)) and "?" not in src and not parse_schedule(src)
