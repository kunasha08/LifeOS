"""Thin data-access layer over SQLite.

Kept deliberately small: a handful of generic helpers plus JSON column
handling. Everything above this module talks in plain dicts, so swapping
to PostgreSQL/Supabase means re-implementing this file only.
"""
from __future__ import annotations

import json
import re
import sqlite3
import threading
import unicodedata
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

SCHEMA = Path(__file__).with_name("schema.sql")

JSON_COLUMNS = {
    "value", "requirements", "log", "usage", "attributes", "config", "themes",
    "finding_ids", "breakdown", "payload",
}


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def new_id(prefix: str = "") -> str:
    return f"{prefix}{uuid.uuid4().hex[:12]}"


def normalize_name(name: str) -> str:
    """Name key used for duplicate detection across sources.

    'Rimple & Harpreet Narula Couture' and 'Rimple and Harpreet Narula'
    collapse to the same key.
    """
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    s = s.replace("&", " and ")
    s = re.sub(r"[^a-z0-9 ]+", " ", s)
    stop = {"the", "store", "flagship", "studio", "couture", "label", "by", "official",
            "boutique", "fashions", "fashion", "design", "designs", "india", "delhi", "and"}
    tokens = [t for t in s.split() if t not in stop]
    return " ".join(tokens) or s.strip()


class Store:
    def __init__(self, path: str | Path = ":memory:"):
        self.path = str(path)
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(self.path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.executescript(SCHEMA.read_text())

    # -- helpers -----------------------------------------------------------
    @staticmethod
    def _encode(row: dict) -> dict:
        out = {}
        for k, v in row.items():
            if k in JSON_COLUMNS and not isinstance(v, str) and v is not None:
                v = json.dumps(v, ensure_ascii=False)
            elif isinstance(v, bool):
                v = int(v)
            out[k] = v
        return out

    @staticmethod
    def _decode(row: sqlite3.Row | None) -> dict | None:
        if row is None:
            return None
        d = dict(row)
        for k in JSON_COLUMNS & d.keys():
            if isinstance(d[k], str):
                try:
                    d[k] = json.loads(d[k])
                except json.JSONDecodeError:
                    pass
        return d

    def insert(self, table: str, row: dict, *, or_ignore: bool = False) -> dict:
        row = dict(row)
        row.setdefault("id", new_id())
        row.setdefault("created_at", now())
        cols = self._columns(table)
        if "updated_at" in cols:
            row.setdefault("updated_at", row["created_at"])
        enc = self._encode({k: v for k, v in row.items() if k in cols})
        verb = "INSERT OR IGNORE" if or_ignore else "INSERT"
        sql = f"{verb} INTO {table} ({','.join(enc)}) VALUES ({','.join('?' * len(enc))})"
        with self._lock:
            self.conn.execute(sql, list(enc.values()))
            self.conn.commit()
        return row

    def update(self, table: str, id: str, changes: dict) -> dict | None:
        cols = self._columns(table)
        changes = {k: v for k, v in changes.items() if k in cols and k != "id"}
        if "updated_at" in cols:
            changes["updated_at"] = now()
        if changes:
            enc = self._encode(changes)
            sql = f"UPDATE {table} SET {','.join(f'{k}=?' for k in enc)} WHERE id=?"
            with self._lock:
                self.conn.execute(sql, [*enc.values(), id])
                self.conn.commit()
        return self.get(table, id)

    def get(self, table: str, id: str) -> dict | None:
        return self.one(f"SELECT * FROM {table} WHERE id=?", [id])

    def one(self, sql: str, params: Iterable[Any] = ()) -> dict | None:
        with self._lock:
            return self._decode(self.conn.execute(sql, list(params)).fetchone())

    def all(self, sql: str, params: Iterable[Any] = ()) -> list[dict]:
        with self._lock:
            return [self._decode(r) for r in self.conn.execute(sql, list(params)).fetchall()]

    def execute(self, sql: str, params: Iterable[Any] = ()) -> None:
        with self._lock:
            self.conn.execute(sql, list(params))
            self.conn.commit()

    def _columns(self, table: str) -> set[str]:
        cache = self.__dict__.setdefault("_colcache", {})
        if table not in cache:
            with self._lock:
                cache[table] = {r[1] for r in self.conn.execute(f"PRAGMA table_info({table})")}
        return cache[table]
