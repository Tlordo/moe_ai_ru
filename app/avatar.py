# -*- coding: utf-8 -*-
"""Управление аватаром моделью: служебные теги в ответе, эмоции и жесты.

Модель дописывает в конец ответа теги вида::

    Привет! Я рада тебя видеть. [emo:happy] [motion:wave]

Здесь они разбираются, вырезаются из текста (чтобы не попали в чат и озвучку)
и превращаются в команды для аватара.
"""

from __future__ import annotations

import re
from typing import Dict, List, Tuple

# Канонические эмоции (совпадают с тем, что понимает Live2D/спрайты).
EMOTIONS: Tuple[str, ...] = (
    "neutral", "happy", "sad", "angry", "surprised", "shy", "thinking", "talk",
)

MOTIONS: Tuple[str, ...] = (
    "nod", "shake", "wave", "tap", "dance", "jump", "walk",
)

_DIRECTIONS: Tuple[str, ...] = ("left", "right", "up", "down", "center")

_EMOTION_KEYS: Dict[str, Tuple[str, ...]] = {
    "happy": (
        "happy", "joy", "smile", "glad", "cheer",
        "весел", "радост", "рад", "счаст", "улыб", "довол", "приветств", "восторг",
    ),
    "sad": (
        "sad", "sorrow", "cry", "груст", "печаль", "жаль", "тоск", "сочувств", "плач", "уныл",
    ),
    "angry": (
        "angry", "anger", "mad", "зл", "злой", "злая", "злит", "сердит", "раздраж", "бесит", "ненавиж", "возмущ",
    ),
    "surprised": (
        "surprised", "surprise", "wow", "удив", "вау", "вот это", "серьезно", "неужели", "ого",
    ),
    "shy": (
        "shy", "blush", "стесн", "смущ", "красне", "застенч", "робк",
    ),
    "thinking": (
        "thinking", "think", "hmm", "дума", "интересн", "размышл", "возможно", "сложн", "задум",
    ),
    "talk": (
        "talk", "speak", "говор", "рассказ", "бесед",
    ),
    "neutral": (
        "neutral", "calm", "idle", "спокой", "нейтрал", "обычн", "ровн",
    ),
}

_MOTION_KEYS: Dict[str, Tuple[str, ...]] = {
    "nod": ("nod", "кив", "соглас", "да"),
    "shake": ("shake", "отказ", "мота", "кача", "нет"),
    "wave": ("wave", "помаш", "маха", "машет", "машут", "рукой", "привет"),
    "tap": ("tap", "touch", "косн", "дотрон", "похлоп", "хлоп"),
    "dance": ("dance", "танц", "весели", "пляс"),
    "jump": ("jump", "прыг", "подпрыг", "скач"),
    "walk": ("walk", "идти", "шаг", "пройди", "подойди", "отойди"),
}

# Короткие слова, которые нельзя искать по началу слова (иначе «давай» = «да»).
_EXACT_ONLY = {"да", "нет", "зл", "ого", "mad"}

_KIND_ALIASES: Dict[str, str] = {
    "emo": "emotion", "emotion": "emotion", "эмоция": "emotion", "настроение": "emotion",
    "motion": "motion", "gesture": "motion", "жест": "motion", "движение": "motion",
    "action": "motion", "анимация": "motion",
    "move": "move", "walk": "move", "идти": "move", "перемещение": "move",
}

# [ ... ] с телом до 120 символов, без переносов строк.
_TAG_RE = re.compile(r"\[\s*(?P<body>[^\[\]\n]{1,120}?)\s*\]")
# Пары "kind:value" внутри одного тега, в т.ч. "emo:happy motion:wave".
_PAIR_RE = re.compile(
    r"(?P<kind>[A-Za-zА-Яа-яЁё]+)\s*[:=]\s*(?P<value>[^,;]+?)"
    r"(?=\s+[A-Za-zА-Яа-яЁё]+\s*[:=]|[,;]|$)",
    re.DOTALL,
)


def _words(text: str) -> List[str]:
    return re.findall(r"[a-zа-яё0-9]+", text.lower())


def _matches(text_low: str, words: List[str], keywords: Tuple[str, ...]) -> bool:
    for key in keywords:
        if key in _EXACT_ONLY:
            if key in words:
                return True
        elif len(key) == 3:
            # основа слова: «кив» → «кивни», «маха» → «машет»
            if key in words or any(w.startswith(key) for w in words):
                return True
        elif len(key) < 3:
            if key in words:
                return True
        elif key in text_low:
            return True
    return False


def normalize_emotion(value: str) -> str:
    low = (value or "").strip().lower()
    if not low:
        return ""
    words = _words(low)
    for canon, keys in _EMOTION_KEYS.items():
        if _matches(low, words, keys):
            return canon
    return ""


def normalize_motion(value: str) -> str:
    low = (value or "").strip().lower()
    if not low:
        return ""
    words = _words(low)
    for canon, keys in _MOTION_KEYS.items():
        if _matches(low, words, keys):
            return canon
    return ""


def normalize_direction(value: str) -> str:
    low = (value or "").strip().lower()
    if not low:
        return ""
    words = _words(low)
    if _matches(low, words, ("left", "влево", "налево", "слева")):
        return "left"
    if _matches(low, words, ("right", "вправо", "направо", "справа")):
        return "right"
    if _matches(low, words, ("up", "вверх", "выше", "наверх")):
        return "up"
    if _matches(low, words, ("down", "вниз", "ниже")):
        return "down"
    if _matches(low, words, ("center", "centre", "центр", "середин")):
        return "center"
    return ""


def _parse_tag_body(body: str) -> List[Tuple[str, str]]:
    """Разобрать тело тега, вернуть [(kind, value), ...] только для известных kind."""
    commands: List[Tuple[str, str]] = []
    for m in _PAIR_RE.finditer(body or ""):
        kind = _KIND_ALIASES.get(m.group("kind").strip().lower())
        if not kind:
            continue
        value = (m.group("value") or "").strip().strip(".,;:!?—- ")
        if not value:
            continue
        commands.append((kind, value))
    return commands


def parse_avatar_commands(text: str) -> Tuple[str, List[Tuple[str, str]]]:
    """Вырезать служебные теги из ответа и вернуть (чистый текст, команды).

    Обычные скобки/квадратные скобки, не похожие на команды, остаются в тексте.
    """
    source = text or ""
    out: List[str] = []
    commands: List[Tuple[str, str]] = []
    last = 0
    for m in _TAG_RE.finditer(source):
        parsed = _parse_tag_body(m.group("body"))
        if not parsed:
            continue
        out.append(source[last:m.start()])
        last = m.end()
        commands.extend(parsed)
    out.append(source[last:])
    clean = "".join(out)

    # аккуратно убираем следы вырезанных тегов
    clean = re.sub(r"[ \t]{2,}", " ", clean)
    clean = re.sub(r"[ \t]+([,.!?;:])", r"\1", clean)
    clean = re.sub(r"[ \t]+\n", "\n", clean)
    clean = re.sub(r"\n{3,}", "\n\n", clean).strip()
    clean = re.sub(r"^[,;:—-]+\s*", "", clean)
    return clean, commands


def infer_emotion(text: str) -> str:
    """Если модель не поставила тег — грубо угадать эмоцию по тексту ответа."""
    low = (text or "").lower()
    if not low:
        return ""
    words = _words(low)
    best = ""
    best_score = 0
    for canon, keys in _EMOTION_KEYS.items():
        if canon in ("neutral", "talk"):
            continue
        score = sum(1 for k in keys if _matches(low, words, (k,)))
        if score > best_score:
            best, best_score = canon, score
    return best if best_score > 0 else ""


def build_avatar_system_prompt(base_prompt: str) -> str:
    """Дописать к системному промпту инструкцию по управлению аватаром."""
    rules = (
        "У тебя есть аватар. В КОНЦЕ каждого ответа добавляй служебные теги "
        "(программа их скроет от пользователя):\n"
        "[emo:ЭМОЦИЯ] — выбери одну: neutral, happy, sad, angry, surprised, shy, thinking.\n"
        "[motion:ЖЕСТ] — по желанию, один из: nod, shake, wave, tap, dance, jump.\n"
        "[move:НАПРАВЛЕНИЕ] — редко, одно из: left, right, up, down, center.\n"
        "Пример: «Привет! Я очень рада тебя видеть. [emo:happy] [motion:wave]»\n"
        "Теги пиши только в самом конце, не объясняй их и не используй другие теги."
    )
    base = (base_prompt or "").strip()
    return f"{base}\n\n{rules}" if base else rules
