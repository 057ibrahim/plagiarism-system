"""SQLite access layer + schema."""
import os
import sqlite3
from datetime import datetime

from flask import g, current_app
from werkzeug.security import generate_password_hash

DEFAULT_SETTINGS = {
    "system_name": "Plagiarism System",
    "allow_registration": "1",      # students may create their own account
    "compare_scope": "all",         # all | course | assignment
    "k_prose": "5",                 # words per k-gram for documents
    "k_code": "10",                 # tokens per k-gram for source code
    "window": "4",                  # winnowing window
    "min_match": "10",              # matches below this % are not stored
    "min_shared": "3",              # min shared fingerprints to count as a match
    "default_threshold": "40",      # % at which a submission is flagged
    "max_upload_mb": "10",
    "allowed_ext": "txt,md,py,java,c,cpp,h,js,html,css,sql,pdf,docx",
    "score_method": "combined",     # combined | fingerprint | cosine | highest
    "max_compare_docs": "3000",     # newest N stored documents used for TF-IDF cosine
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS departments(
  id INTEGER PRIMARY KEY,
  code TEXT UNIQUE NOT NULL COLLATE NOCASE,
  name TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY,
  role TEXT NOT NULL CHECK(role IN ('admin','lecturer','student')),
  username TEXT UNIQUE NOT NULL COLLATE NOCASE,      -- staff ID / student ID / admin login
  full_name TEXT NOT NULL,
  email TEXT,
  password_hash TEXT NOT NULL,
  department_id INTEGER REFERENCES departments(id) ON DELETE SET NULL,
  active INTEGER NOT NULL DEFAULT 1,
  must_change_password INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS courses(
  id INTEGER PRIMARY KEY,
  code TEXT UNIQUE NOT NULL COLLATE NOCASE,
  title TEXT NOT NULL,
  department_id INTEGER REFERENCES departments(id) ON DELETE SET NULL,
  lecturer_id INTEGER REFERENCES users(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS assignments(
  id INTEGER PRIMARY KEY,
  course_id INTEGER NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
  title TEXT NOT NULL,
  description TEXT,
  instruction_name TEXT,
  instruction_path TEXT,
  deadline TEXT,
  allow_late INTEGER NOT NULL DEFAULT 0,
  show_feedback INTEGER NOT NULL DEFAULT 1,
  threshold INTEGER NOT NULL DEFAULT 40,
  created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS submissions(
  id INTEGER PRIMARY KEY,
  assignment_id INTEGER NOT NULL REFERENCES assignments(id) ON DELETE CASCADE,
  student_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  submitted_at TEXT NOT NULL,
  filename TEXT NOT NULL,
  stored_path TEXT NOT NULL,
  content TEXT,
  token_count INTEGER NOT NULL DEFAULT 0,
  fp_count INTEGER NOT NULL DEFAULT 0,
  tf_json TEXT,                                  -- term counts used for TF-IDF cosine similarity
  similarity REAL NOT NULL DEFAULT 0,
  scan_status TEXT NOT NULL DEFAULT 'queued',   -- queued | processing | done | failed
  scan_error TEXT,
  scan_started TEXT,
  scanned_at TEXT,
  review_status TEXT NOT NULL DEFAULT 'pending', -- pending | approved | rejected
  review_comment TEXT,
  reviewed_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
  reviewed_at TEXT,
  is_late INTEGER NOT NULL DEFAULT 0,
  UNIQUE(assignment_id, student_id)
);
CREATE INDEX IF NOT EXISTS idx_sub_status ON submissions(scan_status);

-- inverted index of winnowed k-gram fingerprints (the "database" every new file is compared with)
CREATE TABLE IF NOT EXISTS fingerprints(
  submission_id INTEGER NOT NULL REFERENCES submissions(id) ON DELETE CASCADE,
  hash INTEGER NOT NULL,
  PRIMARY KEY(submission_id, hash)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS idx_fp_hash ON fingerprints(hash);

-- pairwise matches (one row per unordered pair)
CREATE TABLE IF NOT EXISTS matches(
  id INTEGER PRIMARY KEY,
  sub_a INTEGER NOT NULL REFERENCES submissions(id) ON DELETE CASCADE,
  sub_b INTEGER NOT NULL REFERENCES submissions(id) ON DELETE CASCADE,
  score REAL NOT NULL,                           -- final score (see Settings > score method)
  shared INTEGER NOT NULL,
  fp_score REAL,                                 -- fingerprint overlap %
  cosine REAL,                                   -- TF-IDF cosine similarity %
  UNIQUE(sub_a, sub_b),
  CHECK(sub_a < sub_b)
);
CREATE INDEX IF NOT EXISTS idx_match_a ON matches(sub_a);
CREATE INDEX IF NOT EXISTS idx_match_b ON matches(sub_b);

-- reference documents (model answers, textbook extracts, past work) every submission is also checked against
CREATE TABLE IF NOT EXISTS references_docs(
  id INTEGER PRIMARY KEY,
  title TEXT NOT NULL,
  course_id INTEGER REFERENCES courses(id) ON DELETE CASCADE,   -- NULL = applies to every course
  filename TEXT NOT NULL,
  stored_path TEXT NOT NULL,
  content TEXT,
  token_count INTEGER NOT NULL DEFAULT 0,
  fp_count INTEGER NOT NULL DEFAULT 0,
  tf_json TEXT,
  created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ref_fingerprints(
  ref_id INTEGER NOT NULL REFERENCES references_docs(id) ON DELETE CASCADE,
  hash INTEGER NOT NULL,
  PRIMARY KEY(ref_id, hash)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS idx_reffp_hash ON ref_fingerprints(hash);
CREATE TABLE IF NOT EXISTS ref_matches(
  sub_id INTEGER NOT NULL REFERENCES submissions(id) ON DELETE CASCADE,
  ref_id INTEGER NOT NULL REFERENCES references_docs(id) ON DELETE CASCADE,
  score REAL NOT NULL,
  fp_score REAL,
  cosine REAL,
  shared INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY(sub_id, ref_id)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS idx_refm_ref ON ref_matches(ref_id);
"""


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def connect(path):
    conn = sqlite3.connect(path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA journal_mode=%s" % os.environ.get("PLAG_JOURNAL", "WAL"))
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


def get_db():
    if "db" not in g:
        g.db = connect(current_app.config["DATABASE"])
    return g.db


def close_db(_exc=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def _columns(conn, table):
    return {r[1] for r in conn.execute("PRAGMA table_info(%s)" % table)}


def _migrate(conn):
    """Bring a database created by an older version up to date (keeps all data)."""
    if "tf_json" not in _columns(conn, "submissions"):
        conn.execute("ALTER TABLE submissions ADD COLUMN tf_json TEXT")
        # earlier scans have no TF-IDF vectors yet: queue them once so the worker fills them in
        conn.execute("UPDATE submissions SET scan_status='queued' WHERE scan_status='done'")
    for col in ("fp_score", "cosine"):
        if col not in _columns(conn, "matches"):
            conn.execute("ALTER TABLE matches ADD COLUMN %s REAL" % col)


def init_db(path):
    conn = connect(path)
    conn.executescript(SCHEMA)
    _migrate(conn)
    for k, v in DEFAULT_SETTINGS.items():
        conn.execute("INSERT OR IGNORE INTO settings(key,value) VALUES(?,?)", (k, v))
    if conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
        conn.execute(
            "INSERT INTO users(role,username,full_name,email,password_hash,must_change_password,created_at) "
            "VALUES('admin','admin','System Administrator','admin@example.com',?,1,?)",
            (generate_password_hash("admin123"), now()),
        )
    conn.commit()
    conn.close()


def get_settings(db):
    s = dict(DEFAULT_SETTINGS)
    for r in db.execute("SELECT key,value FROM settings"):
        s[r["key"]] = r["value"]
    return s


def set_setting(db, key, value):
    db.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
               (key, str(value)))
