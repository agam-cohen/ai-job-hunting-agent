"""SQLite storage: seen jobs, scores, prepared material, status tracker, run log."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from jobagent.models import STATUSES, Job, MatchResult, Tailored

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    job_id            TEXT PRIMARY KEY,
    company           TEXT NOT NULL,
    external_id       TEXT NOT NULL,
    title             TEXT NOT NULL,
    location          TEXT,
    url               TEXT,
    description       TEXT,
    posted_at         TEXT,
    first_seen        TEXT NOT NULL,
    last_seen         TEXT NOT NULL,
    passed_prefilter  INTEGER DEFAULT 0,
    score             INTEGER,
    score_method      TEXT,
    why_fit           TEXT,      -- JSON list
    gaps              TEXT,      -- JSON list
    status            TEXT NOT NULL DEFAULT 'New',
    status_updated    TEXT,
    cv_md_path        TEXT,
    cv_docx_path      TEXT,
    cv_pdf_path       TEXT,
    cv_changes        TEXT,      -- JSON list
    recruiter_note    TEXT,
    linkedin_links    TEXT,      -- JSON dict
    linkedin_connect  TEXT,
    linkedin_followup TEXT,
    notified_at       TEXT,
    notes             TEXT,
    UNIQUE(company, external_id)
);
CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status);
CREATE INDEX IF NOT EXISTS idx_jobs_first_seen ON jobs(first_seen);

CREATE TABLE IF NOT EXISTS status_history (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id     TEXT NOT NULL REFERENCES jobs(job_id),
    old_status TEXT,
    new_status TEXT NOT NULL,
    changed_at TEXT NOT NULL,
    note       TEXT
);

CREATE TABLE IF NOT EXISTS runs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at  TEXT NOT NULL,
    finished_at TEXT,
    n_listed    INTEGER DEFAULT 0,
    n_new       INTEGER DEFAULT 0,
    n_scored    INTEGER DEFAULT 0,
    n_prepared  INTEGER DEFAULT 0,
    source_health TEXT,          -- JSON {company: {"ok": bool, "count": n, "error": str}}
    notified    INTEGER DEFAULT 0,
    error       TEXT
);
"""


def now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


class DB:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path))
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self):
        self.conn.close()

    # ---------------- jobs ----------------
    def is_seen(self, job: Job) -> bool:
        r = self.conn.execute("SELECT 1 FROM jobs WHERE job_id=?", (job.job_id,)).fetchone()
        return r is not None

    def touch(self, job: Job):
        self.conn.execute("UPDATE jobs SET last_seen=? WHERE job_id=?", (now(), job.job_id))

    def insert_job(self, job: Job, passed_prefilter: bool, status: str = "New"):
        ts = now()
        self.conn.execute(
            """INSERT OR IGNORE INTO jobs(job_id, company, external_id, title, location, url, description,
                   posted_at, first_seen, last_seen, passed_prefilter, status, status_updated)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (job.job_id, job.company, job.external_id, job.title, job.location, job.url, job.description,
             job.posted_at, ts, ts, int(passed_prefilter), status, ts),
        )

    def update_description(self, job: Job):
        self.conn.execute("UPDATE jobs SET description=?, location=COALESCE(NULLIF(?, ''), location) WHERE job_id=?",
                          (job.description, job.location, job.job_id))

    def save_match(self, job_id: str, m: MatchResult):
        self.conn.execute(
            "UPDATE jobs SET score=?, score_method=?, why_fit=?, gaps=? WHERE job_id=?",
            (m.score, m.method, json.dumps(m.why_fit, ensure_ascii=False), json.dumps(m.gaps, ensure_ascii=False), job_id),
        )

    def save_tailored(self, job_id: str, t: Tailored):
        self.conn.execute(
            """UPDATE jobs SET cv_md_path=?, cv_docx_path=?, cv_pdf_path=?, cv_changes=?, recruiter_note=?,
                   linkedin_links=?, linkedin_connect=?, linkedin_followup=? WHERE job_id=?""",
            (t.cv_md_path, t.cv_docx_path, t.cv_pdf_path, json.dumps(t.changes, ensure_ascii=False), t.recruiter_note,
             json.dumps(t.linkedin_links, ensure_ascii=False), t.linkedin_connect, t.linkedin_followup, job_id),
        )

    def set_status(self, job_id: str, status: str, note: str = "") -> bool:
        if status not in STATUSES:
            raise ValueError(f"status must be one of {STATUSES}")
        row = self.conn.execute("SELECT status FROM jobs WHERE job_id=?", (job_id,)).fetchone()
        if not row:
            return False
        ts = now()
        self.conn.execute("UPDATE jobs SET status=?, status_updated=?, notes=COALESCE(?, notes) WHERE job_id=?",
                          (status, ts, note or None, job_id))
        self.conn.execute("INSERT INTO status_history(job_id, old_status, new_status, changed_at, note) VALUES (?,?,?,?,?)",
                          (job_id, row["status"], status, ts, note))
        self.conn.commit()
        return True

    def mark_notified(self, job_ids: list[str]):
        ts = now()
        self.conn.executemany("UPDATE jobs SET notified_at=? WHERE job_id=?", [(ts, j) for j in job_ids])
        self.conn.commit()

    def get(self, job_id: str) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM jobs WHERE job_id=? OR job_id LIKE ?", (job_id, job_id + "%")).fetchone()

    def list(self, status: str | None = None, limit: int = 50) -> list[sqlite3.Row]:
        if status:
            return self.conn.execute("SELECT * FROM jobs WHERE status=? ORDER BY score DESC, first_seen DESC LIMIT ?",
                                     (status, limit)).fetchall()
        return self.conn.execute(
            "SELECT * FROM jobs WHERE passed_prefilter=1 ORDER BY first_seen DESC, score DESC LIMIT ?", (limit,)).fetchall()

    def pending_digest(self) -> list[sqlite3.Row]:
        """Prepared jobs never notified (covers runs where email failed)."""
        return self.conn.execute(
            "SELECT * FROM jobs WHERE status='Prepared' AND notified_at IS NULL ORDER BY score DESC").fetchall()

    def low_matches_since(self, since_iso: str, limit: int) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM jobs WHERE status='Low match' AND first_seen>=? ORDER BY score DESC LIMIT ?",
            (since_iso, limit)).fetchall()

    def followups_due(self, days: int) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM jobs WHERE status='Applied' AND julianday('now') - julianday(status_updated) >= ? "
            "ORDER BY status_updated", (days,)).fetchall()

    def counts_by_status(self) -> dict:
        return {r["status"]: r["n"] for r in self.conn.execute(
            "SELECT status, COUNT(*) n FROM jobs WHERE passed_prefilter=1 GROUP BY status")}

    # ---------------- runs ----------------
    def start_run(self) -> int:
        cur = self.conn.execute("INSERT INTO runs(started_at) VALUES (?)", (now(),))
        self.conn.commit()
        return cur.lastrowid

    def finish_run(self, run_id: int, **fields):
        fields["finished_at"] = now()
        if "source_health" in fields and not isinstance(fields["source_health"], str):
            fields["source_health"] = json.dumps(fields["source_health"], ensure_ascii=False)
        cols = ", ".join(f"{k}=?" for k in fields)
        self.conn.execute(f"UPDATE runs SET {cols} WHERE id=?", (*fields.values(), run_id))
        self.conn.commit()

    def commit(self):
        self.conn.commit()
