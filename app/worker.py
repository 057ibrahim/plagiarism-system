"""Scan engine + job runner.

A submission is saved with scan_status='queued'. A scan then:
  1. extracts the text, builds winnowed k-gram fingerprints and TF-IDF term counts;
  2. compares it with EVERY stored submission (inverted fingerprint index + TF-IDF cosine)
     and with the lecturer's reference documents;
  3. writes matches, the overall similarity and the status back to the database.

Two ways of running scans (config SCAN_MODE / env PLAG_SCAN_MODE):
  thread  - a background thread drains the queue (default; used on your own PC / a VPS)
  inline  - no thread: the web request that needs it drains the queue for a few seconds.
            Use this on hosts such as PythonAnywhere where threads are unreliable.
The database is the source of truth, so queued work survives restarts.
"""
import json
import os
import queue
import threading
import time
import traceback
from datetime import datetime, timedelta

from . import engine
from .db import connect, get_settings, now
from .services import recalc_similarity

CHUNK = 500
MIN_TERMS = 10


def _chunks(seq, n=CHUNK):
    seq = list(seq)
    for i in range(0, len(seq), n):
        yield seq[i:i + n]


def scan_submission(db, sid):
    st = get_settings(db)
    sub = db.execute(
        "SELECT s.*, a.course_id, a.instruction_path, a.instruction_name FROM submissions s "
        "JOIN assignments a ON a.id=s.assignment_id WHERE s.id=?", (sid,)).fetchone()
    if not sub:
        return
    method = st["score_method"]
    min_match, min_shared = float(st["min_match"]), int(st["min_shared"])
    ext = engine.file_ext(sub["filename"])
    text = engine.extract_text(sub["stored_path"], sub["filename"])

    # text that comes from the lecturer's own instructions/starter code is not plagiarism
    template = set()
    if sub["instruction_path"] and os.path.exists(sub["instruction_path"]):
        try:
            t_text = engine.extract_text(sub["instruction_path"], sub["instruction_name"])
            template = engine.analyze(t_text, engine.file_ext(sub["instruction_name"]), st)[1]
        except Exception:
            template = set()

    tokens, fps = engine.analyze(text, ext, st)
    fps = fps - template
    terms = engine.terms(text, ext)

    old_others = [r[0] for r in db.execute(
        "SELECT CASE WHEN sub_a=? THEN sub_b ELSE sub_a END FROM matches WHERE sub_a=? OR sub_b=?",
        (sid, sid, sid))]
    db.execute("DELETE FROM matches WHERE sub_a=? OR sub_b=?", (sid, sid))
    db.execute("DELETE FROM ref_matches WHERE sub_id=?", (sid,))
    db.execute("DELETE FROM fingerprints WHERE submission_id=?", (sid,))
    db.executemany("INSERT OR IGNORE INTO fingerprints(submission_id,hash) VALUES(?,?)",
                   [(sid, h) for h in fps])
    err = None if fps else "No comparable text found (file too short, empty, or a scanned image)."
    db.execute("UPDATE submissions SET content=?, token_count=?, fp_count=?, tf_json=? WHERE id=?",
               (text, tokens, len(fps), json.dumps(terms), sid))
    db.commit()   # our fingerprints become visible to other scans before we start comparing

    # ---------------------------------------------------------------- scope of the comparison
    scope = st["compare_scope"]
    extra, extra_args = "", []
    if scope == "assignment":
        extra, extra_args = " AND s.assignment_id=?", [sub["assignment_id"]]
    elif scope == "course":
        extra, extra_args = " AND a.course_id=?", [sub["course_id"]]

    # ---------------------------------------------------------------- (a) fingerprint overlap
    shared = {}
    for chunk in _chunks(fps):
        q = ("SELECT f.submission_id AS sid, COUNT(*) AS c FROM fingerprints f "
             "JOIN submissions s ON s.id=f.submission_id JOIN assignments a ON a.id=s.assignment_id "
             "WHERE f.hash IN (%s) AND f.submission_id!=? AND s.student_id!=?%s GROUP BY f.submission_id"
             % (",".join("?" * len(chunk)), extra))
        for r in db.execute(q, chunk + [sid, sub["student_id"]] + extra_args):
            shared[r["sid"]] = shared.get(r["sid"], 0) + r["c"]

    shared_ref = {}
    for chunk in _chunks(fps):
        q = ("SELECT rf.ref_id AS rid, COUNT(*) AS c FROM ref_fingerprints rf "
             "JOIN references_docs r ON r.id=rf.ref_id WHERE rf.hash IN (%s) "
             "AND (r.course_id IS NULL OR r.course_id=?) GROUP BY rf.ref_id" % ",".join("?" * len(chunk)))
        for r in db.execute(q, chunk + [sub["course_id"]]):
            shared_ref[r["rid"]] = shared_ref.get(r["rid"], 0) + r["c"]

    # ---------------------------------------------------------------- (b) TF-IDF cosine
    cos = {}
    if method != "fingerprint" and len(terms) >= MIN_TERMS:
        docs = []
        rows = db.execute(
            "SELECT s.id, s.tf_json FROM submissions s JOIN assignments a ON a.id=s.assignment_id "
            "WHERE s.id!=? AND s.student_id!=? AND s.tf_json IS NOT NULL" + extra +
            " ORDER BY s.id DESC LIMIT ?",
            [sid, sub["student_id"]] + extra_args + [int(st["max_compare_docs"])])
        for r in rows:
            docs.append(("s%d" % r["id"], json.loads(r["tf_json"])))
        for r in db.execute("SELECT id, tf_json FROM references_docs WHERE tf_json IS NOT NULL "
                            "AND (course_id IS NULL OR course_id=?)", (sub["course_id"],)):
            docs.append(("r%d" % r["id"], json.loads(r["tf_json"])))
        cos = engine.tfidf_cosines(terms, docs, MIN_TERMS)

    # ---------------------------------------------------------------- combine -> matches
    cand = set(shared) | {int(k[1:]) for k in cos if k[0] == "s"}
    sizes = {}
    for part in _chunks(cand):
        for r in db.execute("SELECT id, fp_count FROM submissions WHERE id IN (%s)" % ",".join("?" * len(part)), part):
            sizes[r["id"]] = r["fp_count"]
    new_others = []
    for other in cand:
        c = shared.get(other, 0)
        denom = min(len(fps), sizes.get(other, 0))
        fp_score = round(100.0 * c / denom, 1) if denom > 0 and c >= min_shared else 0.0
        cs = round(100.0 * cos["s%d" % other], 1) if ("s%d" % other) in cos else None
        final = round(engine.combine(method, fp_score, cs), 1)
        if final < min_match:
            continue
        a, b = (sid, other) if sid < other else (other, sid)
        db.execute("INSERT OR REPLACE INTO matches(sub_a,sub_b,score,shared,fp_score,cosine) VALUES(?,?,?,?,?,?)",
                   (a, b, min(final, 100.0), c, min(fp_score, 100.0), cs))
        new_others.append(other)

    ref_ids = set(shared_ref) | {int(k[1:]) for k in cos if k[0] == "r"}
    for rid in ref_ids:
        r = db.execute("SELECT fp_count FROM references_docs WHERE id=?", (rid,)).fetchone()
        if not r:
            continue
        c = shared_ref.get(rid, 0)
        denom = min(len(fps), r["fp_count"])
        fp_score = round(100.0 * c / denom, 1) if denom > 0 and c >= min_shared else 0.0
        cs = round(100.0 * cos["r%d" % rid], 1) if ("r%d" % rid) in cos else None
        final = round(engine.combine(method, fp_score, cs), 1)
        if final < min_match:
            continue
        db.execute("INSERT OR REPLACE INTO ref_matches(sub_id,ref_id,score,fp_score,cosine,shared) VALUES(?,?,?,?,?,?)",
                   (sid, rid, min(final, 100.0), min(fp_score, 100.0), cs, c))

    recalc_similarity(db, [sid] + old_others + new_others)
    db.execute("UPDATE submissions SET scan_status='done', scan_error=?, scanned_at=? WHERE id=?",
               (err, now(), sid))
    db.commit()


class ScanWorker:
    def __init__(self):
        self.q = queue.Queue()
        self.thread = None
        self.db_path = None
        self.mode = "thread"
        self._lock = threading.Lock()

    # ------------------------------------------------------------ setup
    def configure(self, app):
        self.db_path = app.config["DATABASE"]
        self.mode = app.config.get("SCAN_MODE", "thread")

    def start(self, app):
        """Start the background thread (thread mode only). Safe to call repeatedly."""
        self.configure(app)
        if self.mode != "thread" or self._threaded():
            return
        conn = connect(self.db_path)          # jobs interrupted by a restart go back to the queue
        conn.execute("UPDATE submissions SET scan_status='queued' WHERE scan_status='processing'")
        conn.commit()
        conn.close()
        self.thread = threading.Thread(target=self._run, name="scan-worker", daemon=True)
        self.thread.start()
        self.wake()

    def _threaded(self):
        return self.thread is not None and self.thread.is_alive()

    # ------------------------------------------------------------ triggers used by the web routes
    def wake(self):
        self.q.put(1)

    def kick(self, budget=20):
        """A scan was just queued: wake the thread, or (no thread available) scan right now."""
        if self._threaded():
            self.q.put(1)
        else:
            self.drain(budget)

    def pump(self, budget=8):
        """Called by status polling: keeps the queue moving when there is no background thread."""
        if not self._threaded():
            self.drain(budget)

    # ------------------------------------------------------------ running jobs
    def _run(self):
        while True:
            try:
                self.q.get(timeout=5)
            except queue.Empty:
                pass
            while not self.q.empty():
                try:
                    self.q.get_nowait()
                except queue.Empty:
                    break
            try:
                self.drain()
            except Exception:
                traceback.print_exc()

    def drain(self, budget=None):
        if not self.db_path or not self._lock.acquire(blocking=False):
            return
        try:
            self._drain(budget)
        finally:
            self._lock.release()

    def _drain(self, budget):
        deadline = time.time() + budget if budget else None
        conn = connect(self.db_path)
        try:
            stale = (datetime.now() - timedelta(minutes=10)).strftime("%Y-%m-%d %H:%M:%S")
            conn.execute("UPDATE submissions SET scan_status='queued' "
                         "WHERE scan_status='processing' AND scan_started<?", (stale,))
            conn.commit()
            while not (deadline and time.time() > deadline):
                row = conn.execute(
                    "SELECT id FROM submissions WHERE scan_status='queued' ORDER BY id LIMIT 1").fetchone()
                if not row:
                    break
                cur = conn.execute(
                    "UPDATE submissions SET scan_status='processing', scan_started=? "
                    "WHERE id=? AND scan_status='queued'", (now(), row["id"]))
                conn.commit()
                if cur.rowcount != 1:
                    continue
                try:
                    scan_submission(conn, row["id"])
                except Exception as exc:          # never let one bad file stop the queue
                    conn.rollback()
                    traceback.print_exc()
                    conn.execute("UPDATE submissions SET scan_status='failed', scan_error=?, scanned_at=? "
                                 "WHERE id=?", (str(exc)[:300], now(), row["id"]))
                    conn.commit()
        finally:
            conn.close()


worker = ScanWorker()
