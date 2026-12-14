# -*- coding: utf-8 -*-
"""Генерация простых спрайтов-заглушек (без внешних ассетов, чистый Python).

PNG создаётся без Pillow/Qt. Пользователь может заменить PNG в папке assets/ своими.
"""

from __future__ import annotations

import math
import os
import struct
import zlib
from typing import Dict, Tuple

EMOTIONS = {
    "idle":     {"title": "Ожидание",      "body": (255, 190, 210), "accent": (255, 140, 170), "mouth": "smile", "eyes": "open"},
    "talk":     {"title": "Разговор",      "body": (190, 225, 255), "accent": (120, 180, 255), "mouth": "open",  "eyes": "open"},
    "happy":    {"title": "Радость",       "body": (255, 235, 170), "accent": (255, 200,  90), "mouth": "grin",  "eyes": "happy"},
    "thinking": {"title": "Задумчивость",  "body": (220, 210, 255), "accent": (170, 150, 240), "mouth": "hmm",   "eyes": "side"},
}

Color = Tuple[int, int, int, int]


def _clamp(v: float) -> int:
    return 0 if v < 0 else 255 if v > 255 else int(v)


def _blend(dst: Color, src: Color) -> Color:
    sr, sg, sb, sa = src
    dr, dg, db, da = dst
    a = sa / 255.0
    ia = 1.0 - a
    out_a = sa + da * ia
    if out_a <= 0:
        return (0, 0, 0, 0)
    r = (sr * a + dr * da / 255.0 * ia) / (out_a / 255.0)
    g = (sg * a + dg * da / 255.0 * ia) / (out_a / 255.0)
    b = (sb * a + db * da / 255.0 * ia) / (out_a / 255.0)
    return (_clamp(r), _clamp(g), _clamp(b), _clamp(out_a))


def _set(px: list, size: int, x: int, y: int, c: Color) -> None:
    if 0 <= x < size and 0 <= y < size:
        i = (y * size + x) * 4
        px[i:i+4] = _blend(tuple(px[i:i+4]), c)  # type: ignore


def _fill_circle(px: list, size: int, cx: float, cy: float, r: float, c: Color) -> None:
    if r <= 0:
        return
    x0, x1 = int(cx - r - 1), int(cx + r + 2)
    y0, y1 = int(cy - r - 1), int(cy + r + 2)
    for y in range(y0, y1):
        for x in range(x0, x1):
            dx, dy = (x + 0.5 - cx) / r, (y + 0.5 - cy) / r
            d = dx * dx + dy * dy
            if d <= 1.0:
                edge = max(0.0, min(1.0, (1.0 - d) * r))
                alpha = int(c[3] * min(1.0, edge))
                _set(px, size, x, y, (c[0], c[1], c[2], alpha))


def _fill_ellipse(px: list, size: int, cx: float, cy: float, rx: float, ry: float, c: Color) -> None:
    if rx <= 0 or ry <= 0:
        return
    x0, x1 = int(cx - rx - 1), int(cx + rx + 2)
    y0, y1 = int(cy - ry - 1), int(cy + ry + 2)
    for y in range(y0, y1):
        for x in range(x0, x1):
            dx, dy = (x + 0.5 - cx) / rx, (y + 0.5 - cy) / ry
            d = dx * dx + dy * dy
            if d <= 1.0:
                edge = max(0.0, min(1.0, (1.0 - d) * min(rx, ry)))
                alpha = int(c[3] * min(1.0, edge))
                _set(px, size, x, y, (c[0], c[1], c[2], alpha))


def _fill_round_rect(px: list, size: int, x: float, y: float, w: float, h: float, rad: float, c: Color) -> None:
    for yy in range(int(y), int(y + h) + 1):
        for xx in range(int(x), int(x + w) + 1):
            px0 = x + rad
            px1 = x + w - rad
            py0 = y + rad
            py1 = y + h - rad
            cx = min(max(xx + 0.5, px0), px1)
            cy = min(max(yy + 0.5, py0), py1)
            dx = (xx + 0.5) - cx
            dy = (yy + 0.5) - cy
            if dx*dx + dy*dy <= rad*rad:
                _set(px, size, xx, yy, c)


def _line(px: list, size: int, x0: float, y0: float, x1: float, y1: float, thickness: float, c: Color) -> None:
    steps = int(max(abs(x1-x0), abs(y1-y0)) * 2) + 1
    for i in range(steps + 1):
        t = i / max(1, steps)
        x = x0 + (x1 - x0) * t
        y = y0 + (y1 - y0) * t
        _fill_circle(px, size, x, y, thickness / 2, c)


def _arc(px: list, size: int, cx: float, cy: float, r: float, a0: float, a1: float, thickness: float, c: Color) -> None:
    steps = max(24, int(abs(a1-a0) * r))
    for i in range(steps + 1):
        t = i / max(1, steps)
        a = a0 + (a1 - a0) * t
        x = cx + math.cos(a) * r
        y = cy + math.sin(a) * r
        _fill_circle(px, size, x, y, thickness / 2, c)


def _draw_sprite(emotion: str, size: int = 256) -> bytes:
    spec = EMOTIONS.get(emotion, EMOTIONS["idle"])
    px = [0] * (size * size * 4)
    cx, cy = size * 0.5, size * 0.56
    bw, bh = size * 0.62, size * 0.72
    body = tuple(spec["body"]) + (255,)
    accent = tuple(spec["accent"]) + (255,)
    outline = (90, 70, 80, 220)
    _fill_ellipse(px, size, cx, size * 0.90, bw * 0.34, size * 0.06, (0, 0, 0, 40))
    for sign in (-1, 1):
        ex = cx + sign * bw * 0.28
        ey = cy - bh * 0.35
        _fill_circle(px, size, ex, ey, 24, accent)
        _fill_circle(px, size, ex, ey + 4, 16, (255, 220, 230, 220))
    _fill_ellipse(px, size, cx, cy, bw * 0.46, bh * 0.46, body)
    _fill_ellipse(px, size, cx, cy, bw * 0.46 + 2, bh * 0.46 + 2, outline)
    _fill_ellipse(px, size, cx, cy, bw * 0.46 - 1, bh * 0.46 - 1, body)
    hair = (110, 75, 90, 255)
    _fill_ellipse(px, size, cx, cy - bh * 0.25, bw * 0.38, bh * 0.20, hair)
    _fill_ellipse(px, size, cx, cy - bh * 0.10, bw * 0.34, bh * 0.16, body)
    eye_y = cy - bh * 0.02
    eye_dx = bw * 0.16
    white = (255, 255, 255, 255)
    dark = (70, 55, 65, 255)
    for sign in (-1, 1):
        ex = cx + sign * eye_dx
        if spec["eyes"] == "happy":
            _arc(px, size, ex, eye_y + 2, 10, math.pi, 2*math.pi, 3, dark)
        elif spec["eyes"] == "side":
            _fill_ellipse(px, size, ex + 4, eye_y, 5, 6, dark)
            if sign == 1:
                _line(px, size, ex - 10, eye_y - 16, ex + 10, eye_y - 20, 3, dark)
        else:
            _fill_ellipse(px, size, ex, eye_y, 11, 13, white)
            _fill_ellipse(px, size, ex + 1, eye_y + 1, 5, 7, dark)
            _fill_circle(px, size, ex + 3, eye_y - 3, 2, white)
    _fill_ellipse(px, size, cx - eye_dx - 8, eye_y + 18, 12, 7, (255, 120, 140, 90))
    _fill_ellipse(px, size, cx + eye_dx + 8, eye_y + 18, 12, 7, (255, 120, 140, 90))
    my = cy + bh * 0.16
    if spec["mouth"] == "open":
        _fill_ellipse(px, size, cx, my + 2, 10, 8, (200, 90, 110, 255))
    elif spec["mouth"] == "grin":
        _arc(px, size, cx, my - 2, 13, 0.1*math.pi, 0.9*math.pi, 3, (90, 60, 70, 255))
    elif spec["mouth"] == "hmm":
        _line(px, size, cx - 8, my + 2, cx + 10, my - 1, 3, (90, 60, 70, 255))
    else:
        _arc(px, size, cx, my - 4, 10, 0.15*math.pi, 0.85*math.pi, 3, (90, 60, 70, 255))
    bx, by, bw2, bh2 = int(size * 0.68), int(size * 0.07), int(size * 0.26), int(size * 0.12)
    _fill_round_rect(px, size, bx, by, bw2, bh2, 10, accent)
    labels = {"idle": 1, "talk": 2, "happy": 3, "thinking": 4}
    n = labels.get(emotion, 1)
    for i in range(n):
        _fill_circle(px, size, bx + bw2/2 + (i - (n-1)/2)*10, by + bh2/2, 3, (60, 40, 50, 220))
    _fill_ellipse(px, size, cx - 22, cy + bh*0.42, 14, 8, accent)
    _fill_ellipse(px, size, cx + 22, cy + bh*0.42, 14, 8, accent)
    return _encode_png_rgba(size, size, bytes(px))


def _encode_png_rgba(width: int, height: int, rgba: bytes) -> bytes:
    def chunk(t: bytes, d: bytes) -> bytes:
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    raw = bytearray()
    row_bytes = width * 4
    for y in range(height):
        raw.append(0)
        start = y * row_bytes
        raw.extend(rgba[start:start + row_bytes])
    comp = zlib.compress(bytes(raw), 9)
    out = bytearray(b"\x89PNG\r\n\x1a\n")
    out.extend(chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)))
    out.extend(chunk(b"IDAT", comp))
    out.extend(chunk(b"IEND", b""))
    return bytes(out)


def ensure_assets(assets_dir: str, size: int = 256) -> Dict[str, str]:
    os.makedirs(assets_dir, exist_ok=True)
    out: Dict[str, str] = {}
    for name in EMOTIONS.keys():
        path = os.path.join(assets_dir, f"{name}.png")
        if not os.path.exists(path) or os.path.getsize(path) == 0:
            data = _draw_sprite(name, size=size)
            with open(path, "wb") as f:
                f.write(data)
        out[name] = path
    return out


def load_pixmaps(assets_dir: str, size: int = 256):
    from PySide6.QtGui import QPixmap  # локальный импорт
    ensure_assets(assets_dir, size=size)
    result = {}
    for name in EMOTIONS.keys():
        path = os.path.join(assets_dir, f"{name}.png")
        pix = QPixmap(path)
        if pix.isNull():
            data = _draw_sprite(name, size=size)
            with open(path, "wb") as f:
                f.write(data)
            pix = QPixmap(path)
        result[name] = pix
    return result
