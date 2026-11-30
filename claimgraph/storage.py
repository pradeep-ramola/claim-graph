# Annotations stay unevaluated: the Store.list method would otherwise shadow the builtin
# `list` in later annotations such as `list[dict]` and fail at import on Python 3.11-3.13.
from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path

from .models import Report

INTERRUPTED = "The server restarted before this investigation finished."


class Store:
    def __init__(self, path: str):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        with closing(self.connect()) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS reports (id TEXT PRIMARY KEY, body TEXT NOT NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP)")
            db.execute("CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, status TEXT NOT NULL, body TEXT NOT NULL, "
                       "updated_at TEXT DEFAULT CURRENT_TIMESTAMP)")
            # Human reviews are stored apart from reports and never change them.
            db.execute("CREATE TABLE IF NOT EXISTS reviews (id INTEGER PRIMARY KEY AUTOINCREMENT, report_id TEXT NOT NULL, "
                       "source TEXT NOT NULL, target TEXT NOT NULL, verdict TEXT NOT NULL, label TEXT, note TEXT, "
                       "reviewer TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP)")
            db.execute("CREATE INDEX IF NOT EXISTS reviews_by_report ON reviews(report_id)")
            # People's corrections of the claim check: is this page about the claim, and does it
            # report or dispute it? Stored with what the run decided, so accuracy needs no report.
            db.execute("CREATE TABLE IF NOT EXISTS claim_reviews (id INTEGER PRIMARY KEY AUTOINCREMENT, "
                       "report_id TEXT NOT NULL, url TEXT NOT NULL, title TEXT NOT NULL, claim TEXT NOT NULL, "
                       "about TEXT NOT NULL, position TEXT, predicted_about TEXT NOT NULL, predicted_position TEXT, "
                       "note TEXT, reviewer TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP)")
            db.execute("CREATE INDEX IF NOT EXISTS claim_reviews_by_report ON claim_reviews(report_id)")

    def connect(self):
        return sqlite3.connect(self.path, timeout=10)

    # ---- reports -------------------------------------------------------
    def save(self, report: Report):
        with closing(self.connect()) as db, db:
            db.execute("INSERT INTO reports(id, body) VALUES (?, ?)", (report.id, report.model_dump_json()))

    def update(self, report: Report):
        with closing(self.connect()) as db, db:
            db.execute("UPDATE reports SET body=? WHERE id=?", (report.model_dump_json(), report.id))

    def get(self, identifier: str):
        with closing(self.connect()) as db:
            row = db.execute("SELECT body FROM reports WHERE id=?", (identifier,)).fetchone()
        return Report.model_validate_json(row[0]) if row else None

    def delete(self, identifier: str) -> bool:
        with closing(self.connect()) as db, db:
            removed = db.execute("DELETE FROM reports WHERE id=?", (identifier,)).rowcount
            db.execute("DELETE FROM reviews WHERE report_id=?", (identifier,))
            db.execute("DELETE FROM claim_reviews WHERE report_id=?", (identifier,))
        return removed > 0

    def ids(self) -> list[str]:
        with closing(self.connect()) as db:
            return [row[0] for row in db.execute("SELECT id FROM reports ORDER BY created_at, id")]

    def list(self, limit: int, offset: int):
        with closing(self.connect()) as db:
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

    def find_by_claim(self, claim: str, limit: int = 5) -> list[dict]:
        """Earlier reports for the same claim, ignoring case and surrounding spaces."""
        wanted = " ".join(claim.split()).lower().rstrip(".")
        if not wanted:
            return []
        with closing(self.connect()) as db:
            rows = db.execute("SELECT id, created_at, body FROM reports ORDER BY created_at DESC, id").fetchall()
        found = []
        for identifier, created_at, body in rows:
            try:
                other = " ".join((json.loads(body).get("claim") or "").split()).lower().rstrip(".")
            except (json.JSONDecodeError, TypeError, AttributeError):
                continue
            if other == wanted:
                found.append({"id": identifier, "created_at": created_at})
                if len(found) >= limit:
                    break
        return found

    # ---- jobs ----------------------------------------------------------
    def save_job(self, job: dict):
        body = {key: value for key, value in job.items() if key != "report"}
        with closing(self.connect()) as db, db:
            db.execute("INSERT OR REPLACE INTO jobs(id, status, body, updated_at) VALUES (?, ?, ?, CURRENT_TIMESTAMP)",
                       (job["id"], job["status"], json.dumps(body)))

    def get_job(self, identifier: str) -> dict | None:
        with closing(self.connect()) as db:
            row = db.execute("SELECT body FROM jobs WHERE id=?", (identifier,)).fetchone()
        return json.loads(row[0]) if row else None

    def resumable_jobs(self, within_minutes: int = 60) -> list[dict]:
        """Unfinished jobs that may start again after a restart.

        Only jobs that kept their request, changed in the last ``within_minutes`` and have not
        already been started again once: a restart days later, or a crash loop, never spends
        provider credits on its own.
        """
        with closing(self.connect()) as db:
            rows = db.execute("SELECT body FROM jobs WHERE status IN ('queued', 'running') "
                              "AND updated_at >= datetime('now', ?)", (f"-{int(within_minutes)} minutes",)).fetchall()
        jobs = [json.loads(body) for (body,) in rows]
        return [job for job in jobs if job.get("request") and not job.get("resumed")]

    def interrupt_jobs(self, keep: set[str] | frozenset[str] = frozenset()) -> int:
        """Mark jobs that were still running when the server stopped as failed, except those in ``keep``."""
        with closing(self.connect()) as db, db:
            rows = [(identifier, body) for identifier, body in
                    db.execute("SELECT id, body FROM jobs WHERE status IN ('queued', 'running')").fetchall()
                    if identifier not in keep]
            for identifier, body in rows:
                job = json.loads(body)
                job.update(status="failed", error=INTERRUPTED)
                db.execute("UPDATE jobs SET status='failed', body=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                           (json.dumps(job), identifier))
        return len(rows)

    # ---- reviews -------------------------------------------------------
    def add_review(self, report_id: str, review: dict) -> dict:
        with closing(self.connect()) as db, db:
            cursor = db.execute(
                "INSERT INTO reviews(report_id, source, target, verdict, label, note, reviewer) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (report_id, review["source"], review["target"], review["verdict"], review.get("label"),
                 review.get("note") or "", review.get("reviewer") or ""))
            row = db.execute("SELECT id, report_id, source, target, verdict, label, note, reviewer, created_at "
                             "FROM reviews WHERE id=?", (cursor.lastrowid,)).fetchone()
        return self._review(row)

    def reviews(self, report_id: str | None = None) -> list[dict]:
        query = "SELECT id, report_id, source, target, verdict, label, note, reviewer, created_at FROM reviews"
        with closing(self.connect()) as db:
            rows = (db.execute(query + " WHERE report_id=? ORDER BY id", (report_id,)) if report_id
                    else db.execute(query + " ORDER BY id")).fetchall()
        return [self._review(row) for row in rows]

    CLAIM_REVIEW_KEYS = ("id", "report_id", "url", "title", "claim", "about", "position", "predicted_about",
                         "predicted_position", "note", "reviewer", "created_at")

    def add_claim_review(self, report_id: str, review: dict) -> dict:
        with closing(self.connect()) as db, db:
            cursor = db.execute(
                "INSERT INTO claim_reviews(report_id, url, title, claim, about, position, predicted_about, "
                "predicted_position, note, reviewer) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (report_id, review["url"], review["title"], review["claim"], review["about"], review.get("position"),
                 review["predicted_about"], review.get("predicted_position"), review.get("note") or "",
                 review.get("reviewer") or ""))
            row = db.execute(f"SELECT {', '.join(self.CLAIM_REVIEW_KEYS)} FROM claim_reviews WHERE id=?",
                             (cursor.lastrowid,)).fetchone()
        return dict(zip(self.CLAIM_REVIEW_KEYS, row, strict=True))

    def claim_reviews(self, report_id: str | None = None) -> list[dict]:
        query = f"SELECT {', '.join(self.CLAIM_REVIEW_KEYS)} FROM claim_reviews"
        with closing(self.connect()) as db:
            rows = (db.execute(query + " WHERE report_id=? ORDER BY id", (report_id,)) if report_id
                    else db.execute(query + " ORDER BY id")).fetchall()
        return [dict(zip(self.CLAIM_REVIEW_KEYS, row, strict=True)) for row in rows]

    @staticmethod
    def _review(row) -> dict:
        keys = ("id", "report_id", "source", "target", "verdict", "label", "note", "reviewer", "created_at")
        return dict(zip(keys, row, strict=False))
