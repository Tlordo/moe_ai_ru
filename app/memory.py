# -*- coding: utf-8 -*-
"""Хранилище истории диалога (SQLite) — память персонажа."""

from __future__ import annotations

import json
import os
import sqlite3
import time
from contextlib import contextmanager
from typing import Dict, Iterator, List, Optional


class MemoryStore:
    def __init__(self, db_path: str):
        self.db_path = db_path
        os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
        self._init_db()

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        """Соединение на операцию: коммит при успехе, закрытие всегда."""
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._conn() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts REAL NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    meta TEXT
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS facts (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    ts REAL NOT NULL
                )
                """
            )
            conn.commit()

    def add_message(self, role: str, content: str, meta: Optional[Dict] = None) -> int:
        ts = time.time()
        with self._conn() as conn:
            cur = conn.execute(
                "INSERT INTO messages(ts, role, content, meta) VALUES (?, ?, ?, ?)",
                (ts, role, content, json.dumps(meta or {}, ensure_ascii=False)),
            )
            conn.commit()
            return int(cur.lastrowid)

    def get_recent_messages(self, limit: int = 40) -> List[Dict]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT id, ts, role, content, meta FROM messages ORDER BY id DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
        items = []
        for r in reversed(rows):
            meta = {}
            try:
                meta = json.loads(r["meta"] or "{}")
            except Exception:
                meta = {}
            items.append({
                "id": r["id"],
                "ts": r["ts"],
                "role": r["role"],
                "content": r["content"],
                "meta": meta,
            })
        return items

    def get_context_messages(self, limit: int = 20) -> List[Dict[str, str]]:
        """Формат для LLM API: [{"role":..., "content":...}, ...]."""
        msgs = self.get_recent_messages(limit=limit)
        return [{"role": m["role"], "content": m["content"]} for m in msgs if m.get("content")]

    def clear_history(self) -> None:
        with self._conn() as conn:
            conn.execute("DELETE FROM messages")
            conn.commit()

    def export_json(self, out_path: str, limit: int = 2000) -> str:
        msgs = self.get_recent_messages(limit=limit)
        os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(msgs, f, ensure_ascii=False, indent=2)
        return out_path
