"""SQLite storage. One database file per project."""

from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS interviews (
    id            INTEGER PRIMARY KEY,
    number        INTEGER NOT NULL UNIQUE,
    code          TEXT NOT NULL UNIQUE,
    title         TEXT NOT NULL,
    date          TEXT,
    notes         TEXT,
    source_file   TEXT NOT NULL,
    stored_file   TEXT NOT NULL,
    source_format TEXT NOT NULL,
    duration_s    REAL,
    status        TEXT NOT NULL DEFAULT 'needs_speakers',
    created_at    TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS speakers (
    interview_id INTEGER NOT NULL REFERENCES interviews(id) ON DELETE CASCADE,
    label        TEXT NOT NULL,
    role         TEXT NOT NULL CHECK (role IN ('interviewer', 'participant', 'other')),
    pseudonym    TEXT NOT NULL,
    ord          INTEGER NOT NULL,
    PRIMARY KEY (interview_id, label)
);

CREATE TABLE IF NOT EXISTS turns (
    id            INTEGER PRIMARY KEY,
    interview_id  INTEGER NOT NULL REFERENCES interviews(id) ON DELETE CASCADE,
    idx           INTEGER NOT NULL,
    speaker_label TEXT NOT NULL,
    start_s       REAL,
    end_s         REAL,
    text          TEXT NOT NULL,
    words         INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS turns_by_interview ON turns(interview_id, idx);

-- Retrieval units, rebuilt by the index job.
CREATE TABLE IF NOT EXISTS passages (
    id            INTEGER PRIMARY KEY,
    interview_id  INTEGER NOT NULL REFERENCES interviews(id) ON DELETE CASCADE,
    speaker_label TEXT NOT NULL,
    role          TEXT NOT NULL,
    turn_first    INTEGER NOT NULL,
    turn_last     INTEGER NOT NULL,
    start_s       REAL,
    end_s         REAL,
    question      TEXT,
    text          TEXT NOT NULL,
    header        TEXT,
    words         INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS passages_by_interview ON passages(interview_id);

CREATE TABLE IF NOT EXISTS passage_vectors (
    passage_id INTEGER NOT NULL REFERENCES passages(id) ON DELETE CASCADE,
    model      TEXT NOT NULL,
    vector     BLOB NOT NULL,
    PRIMARY KEY (passage_id, model)
);

-- Lakota terms curated by the researcher.
CREATE TABLE IF NOT EXISTS lexicon (
    id        INTEGER PRIMARY KEY,
    canonical TEXT NOT NULL UNIQUE,
    variants  TEXT NOT NULL DEFAULT '[]',
    gloss     TEXT NOT NULL DEFAULT '',
    category  TEXT NOT NULL DEFAULT '',
    notes     TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS term_hits (
    term_id    INTEGER NOT NULL REFERENCES lexicon(id) ON DELETE CASCADE,
    passage_id INTEGER NOT NULL REFERENCES passages(id) ON DELETE CASCADE,
    surface    TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS term_hits_by_term ON term_hits(term_id);
CREATE INDEX IF NOT EXISTS term_hits_by_passage ON term_hits(passage_id);

-- Questions asked and their answers. Passages are stored as snapshots, since the
-- index rebuilds passages; turn ids stay valid for links into the transcripts.
CREATE TABLE IF NOT EXISTS queries (
    id           INTEGER PRIMARY KEY,
    created_at   TEXT NOT NULL DEFAULT (datetime('now')),
    question     TEXT NOT NULL,
    mode         TEXT NOT NULL,
    model        TEXT,
    filters      TEXT,
    plan         TEXT,
    passages     TEXT,
    coverage     TEXT,
    answer       TEXT,
    verification TEXT,
    stats        TEXT,
    pinned       INTEGER NOT NULL DEFAULT 0
);

-- Interview sweep results, cached per question and interview content.
CREATE TABLE IF NOT EXISTS findings (
    question_hash TEXT NOT NULL,
    interview_id  INTEGER NOT NULL REFERENCES interviews(id) ON DELETE CASCADE,
    content_hash  TEXT NOT NULL,
    model         TEXT NOT NULL,
    result        TEXT NOT NULL,
    created_at    TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (question_hash, interview_id, content_hash, model)
);

-- Theme coding. Assignments are keyed by passage text hash, so they survive index rebuilds.
CREATE TABLE IF NOT EXISTS codes (
    id         INTEGER PRIMARY KEY,
    name       TEXT NOT NULL UNIQUE,
    definition TEXT NOT NULL DEFAULT '',
    status     TEXT NOT NULL DEFAULT 'proposed' CHECK (status IN ('proposed', 'approved')),
    seed       INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS open_codes (
    text_hash TEXT NOT NULL,
    label     TEXT NOT NULL,
    PRIMARY KEY (text_hash, label)
);

CREATE TABLE IF NOT EXISTS code_aliases (
    label   TEXT PRIMARY KEY,
    code_id INTEGER NOT NULL REFERENCES codes(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS coding (
    text_hash TEXT NOT NULL,
    code_id   INTEGER NOT NULL REFERENCES codes(id) ON DELETE CASCADE,
    source    TEXT NOT NULL CHECK (source IN ('open', 'applied', 'researcher')),
    rationale TEXT NOT NULL DEFAULT '',
    accepted  INTEGER,
    PRIMARY KEY (text_hash, code_id)
);

-- Model-written passage headers, reused across index rebuilds while the passage text is unchanged.
CREATE TABLE IF NOT EXISTS header_cache (
    text_hash TEXT PRIMARY KEY,
    model     TEXT NOT NULL,
    header    TEXT NOT NULL
);
"""


def get_meta(conn: sqlite3.Connection, key: str, default: str | None = None) -> str | None:
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row[0] if row else default


def set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )


def mark_index_stale(conn: sqlite3.Connection) -> None:
    set_meta(conn, "index_stale", "1")


def connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.executescript(SCHEMA)
    return conn
