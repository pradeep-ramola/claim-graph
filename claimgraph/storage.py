import json
import sqlite3
from pathlib import Path

from .models import Report


class Store:
    def __init__(self, path: str):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        with self.connect() as db:
            db.execute("CREATE TABLE IF NOT EXISTS reports (id TEXT PRIMARY KEY, body TEXT NOT NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP)")

    def connect(self):
        return sqlite3.connect(self.path, timeout=10)

    def save(self, report: Report):
        with self.connect() as db:
            db.execute("INSERT INTO reports(id, body) VALUES (?, ?)", (report.id, report.model_dump_json()))

    def update(self, report: Report):
        with self.connect() as db:
            db.execute("UPDATE reports SET body=? WHERE id=?", (report.model_dump_json(), report.id))

    def get(self, identifier: str):
        with self.connect() as db:
            row = db.execute("SELECT body FROM reports WHERE id=?", (identifier,)).fetchone()
        return Report.model_validate_json(row[0]) if row else None

    def list(self, limit: int, offset: int):
        with self.connect() as db:
            rows = db.execute(
                "SELECT id, created_at, body FROM reports ORDER BY created_at DESC, id LIMIT ? OFFSET ?",
                (limit, offset),
            ).fetchall()
        items = []
        for identifier, created_at, body in rows:
            try:
                claim = json.loads(body).get("claim") or "Untitled investigation"
            except (json.JSONDecodeError, TypeError, AttributeError):
                claim = "Untitled investigation"
            items.append({"id": identifier, "claim": claim, "created_at": created_at})
        return items
