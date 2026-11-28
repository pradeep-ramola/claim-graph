"""A small on-disk cache for provider calls, so reruns are cheap and repeatable.

Keys are hashes of the request with the API key removed. Searches expire
sooner than extractions and model calls because news results change. Model
calls are keyed by their full input (instruction, model, claim and the exact
numbered sentences), so a cached answer is reused only for identical input.
Set ``CLAIMGRAPH_CACHE=0`` to disable the cache.
"""
import hashlib
import json
import os
import sqlite3
import time
from contextlib import closing
from pathlib import Path

DEFAULT_TTL_HOURS = {"search": 12, "extract": 24 * 7, "stance": 24 * 30, "classify": 24 * 30, "repair": 24 * 30}


def _enabled() -> bool:
    return os.environ.get("CLAIMGRAPH_CACHE", "1").strip().lower() not in ("0", "false", "no", "off")


class ProviderCache:
    def __init__(self, path: str | None = None):
        self.enabled = _enabled()
        self.path = path or os.environ.get("CLAIMGRAPH_CACHE_DB", "data/cache.sqlite3")
        self._ready = False

    def ttl_seconds(self, kind: str) -> float:
        override = os.environ.get(f"CLAIMGRAPH_CACHE_{kind.upper()}_HOURS")
        try:
            hours = float(override) if override else DEFAULT_TTL_HOURS[kind]
        except ValueError:
            hours = DEFAULT_TTL_HOURS[kind]
        return hours * 3600

    def _connect(self) -> sqlite3.Connection:
        if not self._ready:
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.path, timeout=10)
        if not self._ready:
            connection.execute("CREATE TABLE IF NOT EXISTS provider_cache (key TEXT PRIMARY KEY, kind TEXT NOT NULL, "
                               "value TEXT NOT NULL, created REAL NOT NULL)")
            connection.commit()
            self._ready = True
        return connection

    @staticmethod
    def key(kind: str, url: str, payload: dict) -> str:
        clean = {name: value for name, value in payload.items() if name != "api_key"}
        raw = json.dumps([kind, url, clean], sort_keys=True, ensure_ascii=False, default=str)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def get(self, kind: str | None, url: str, payload: dict):
        if not self.enabled or kind not in DEFAULT_TTL_HOURS:
            return None
        try:
            with closing(self._connect()) as connection:
                row = connection.execute("SELECT value, created FROM provider_cache WHERE key=?",
                                         (self.key(kind, url, payload),)).fetchone()
        except sqlite3.Error:
            return None
        if not row or time.time() - row[1] > self.ttl_seconds(kind):
            return None
        try:
            return json.loads(row[0])
        except ValueError:
            return None

    def put(self, kind: str | None, url: str, payload: dict, value) -> None:
        if not self.enabled or kind not in DEFAULT_TTL_HOURS:
            return
        try:
            with closing(self._connect()) as connection:
                connection.execute("INSERT OR REPLACE INTO provider_cache(key, kind, value, created) VALUES (?, ?, ?, ?)",
                                   (self.key(kind, url, payload), kind, json.dumps(value), time.time()))
                connection.commit()
        except (sqlite3.Error, TypeError, ValueError):
            pass
