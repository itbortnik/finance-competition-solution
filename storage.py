"""SQLite для общей работы модулей Б–Д."""

import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(os.environ.get("FINANCE_HOME", Path(__file__).parent / "runtime")).resolve()
DB_PATH = ROOT / "warehouse.sqlite"

SCHEMA = """
CREATE TABLE IF NOT EXISTS records (
  id TEXT PRIMARY KEY, issued TEXT NOT NULL, due TEXT NOT NULL, settled TEXT,
  kind TEXT NOT NULL CHECK(kind IN ('in','out')), branch TEXT NOT NULL,
  category TEXT NOT NULL, party TEXT NOT NULL, cents INTEGER NOT NULL,
  updated TEXT NOT NULL, source TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS records_settled ON records(settled, branch);
CREATE INDEX IF NOT EXISTS records_issued ON records(issued, branch);
CREATE TABLE IF NOT EXISTS jobs (
  id INTEGER PRIMARY KEY, started TEXT NOT NULL, finished TEXT, state TEXT NOT NULL,
  requested_by TEXT NOT NULL, message TEXT
);
CREATE TABLE IF NOT EXISTS imports (
  job_id INTEGER NOT NULL REFERENCES jobs(id), source TEXT NOT NULL,
  seen INTEGER NOT NULL, rejected INTEGER NOT NULL, duplicates INTEGER NOT NULL,
  changed INTEGER NOT NULL, problems TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS models (
  id INTEGER PRIMARY KEY, created TEXT NOT NULL, as_of TEXT NOT NULL, algorithm TEXT NOT NULL,
  training_signature TEXT NOT NULL, report TEXT NOT NULL, artifact BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS publications (
  id INTEGER PRIMARY KEY REFERENCES jobs(id), as_of TEXT NOT NULL,
  model_id INTEGER NOT NULL REFERENCES models(id), forecast TEXT NOT NULL, drift TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""

@contextmanager
def connect(path=DB_PATH):
    ROOT.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=20)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA foreign_keys=ON")
        with db:
            yield db
    finally:
        db.close()


def init_db():
    with connect() as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript(SCHEMA)


@contextmanager
def pipeline_lock():
    with connect(ROOT / "jobs-lock.sqlite") as lock:
        lock.execute("BEGIN IMMEDIATE")
        yield
