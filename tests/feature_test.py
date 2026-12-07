"""Tests for TF-IDF cosine scores, reference documents and the upgrade migration:  python tests/feature_test.py"""
import io
import os
import sqlite3
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import create_app          # noqa: E402
from app.db import init_db          # noqa: E402
import seed_demo                    # noqa: E402

tmp = tempfile.mkdtemp()
dbp = os.path.join(tmp, "t.db")
app = create_app({"DATABASE": dbp, "UPLOAD_FOLDER": os.path.join(tmp, "up"), "SECRET_KEY": "x"})
seed_demo.main(app)


def q(sql, *a):
    c = sqlite3.connect(dbp)
    c.row_factory = sqlite3.Row
    try:
        return c.execute(sql, a).fetchall()
    finally:
        c.close()


# ---- 1. TF-IDF cosine is stored next to the fingerprint score
rows = q("SELECT * FROM matches WHERE cosine IS NOT NULL ORDER BY score DESC")
assert rows and all(r["fp_score"] is not None for r in rows)
top = rows[0]
assert top["cosine"] > 90 and top["fp_score"] > 90, dict(top)
print("ok  matches store both fingerprint overlap and TF-IDF cosine (top: fp=%s cos=%s final=%s)" %
      (top["fp_score"], top["cosine"], top["score"]))
essay = q("SELECT * FROM matches WHERE sub_a=7 AND sub_b=8")[0]
assert essay["score"] == round((essay["fp_score"] + essay["cosine"]) / 2, 1)
print("ok  final score = average of the two (essay pair: fp=%s cos=%s final=%s)" %
      (essay["fp_score"], essay["cosine"], essay["score"]))


def client(user, pw):
    c = app.test_client()
    c.get("/login")
    with c.session_transaction() as s:
        t = s["_csrf"]
    c.post("/login", data={"username": user, "password": pw, "_csrf": t})
    return c


def post(c, path, data=None, files=None):
    c.get("/account")
    with c.session_transaction() as s:
        d = dict(data or {})
        d["_csrf"] = s["_csrf"]
    if files:
        d.update(files)
    return c.post(path, data=d, content_type="multipart/form-data" if files else None, follow_redirects=True)


def wait_idle():
    for _ in range(120):
        if not q("SELECT 1 FROM submissions WHERE scan_status IN ('queued','processing')"):
            return
        time.sleep(0.25)
    raise AssertionError("queue did not drain")


lc = client("EMP-001", "password123")

# ---- 2. reference documents
ref_text = seed_demo.LENA          # pretend Lena's solution is the lecturer's model answer
r = post(lc, "/references/add", {"title": "Model answer A3", "course_id": "1"},
         files={"file": (io.BytesIO(ref_text.encode()), "model_answer.py")})
assert b"Reference document added" in r.data, r.data[:300]
wait_idle()
hits = q("SELECT * FROM ref_matches")
lena_sub = q("SELECT id, similarity FROM submissions WHERE student_id=(SELECT id FROM users WHERE username='CS-21B-61') "
             "AND assignment_id=1")[0]
assert any(h["sub_id"] == lena_sub["id"] and h["score"] > 90 for h in hits), [dict(h) for h in hits]
assert lena_sub["similarity"] > 90
print("ok  submission matching the reference document is detected (%.1f%%)" % lena_sub["similarity"])
page = lc.get("/reports/submission/%d" % lena_sub["id"]).data.decode()
assert "Matches with reference documents" in page and "Model answer A3" in page
assert lc.get("/reports/compare-ref/%d/1" % lena_sub["id"]).status_code == 200
assert lc.get("/references").status_code == 200
print("ok  reference matches shown in report; comparison page works")
r = post(lc, "/references/1/delete")
assert b"Reference document removed" in r.data
assert not q("SELECT 1 FROM ref_matches")
assert q("SELECT similarity FROM submissions WHERE id=?", lena_sub["id"])[0][0] < 40
print("ok  removing the reference recalculates similarity")

# a lecturer cannot add a global reference; admin can
r = post(lc, "/references/add", {"title": "x", "course_id": ""}, files={"file": (io.BytesIO(b"hello world " * 20), "g.txt")})
assert b"Choose one of your courses" in r.data
print("ok  lecturer limited to own courses")

# ---- 3. migration from the previous version's database layout
tmp2 = tempfile.mkdtemp()
old = os.path.join(tmp2, "old.db")
init_db(old)
c = sqlite3.connect(old)
for stmt in ("DROP TABLE ref_matches", "DROP TABLE ref_fingerprints", "DROP TABLE references_docs",
             "ALTER TABLE submissions DROP COLUMN tf_json", "ALTER TABLE matches DROP COLUMN fp_score",
             "ALTER TABLE matches DROP COLUMN cosine"):
    c.execute(stmt)
c.execute("INSERT INTO users(role,username,full_name,password_hash,created_at) VALUES('student','S1','Old Student','x','2026-01-01')")
c.execute("INSERT INTO departments(code,name) VALUES('D','D')")
c.execute("INSERT INTO courses(code,title) VALUES('C1','C')")
c.execute("INSERT INTO assignments(course_id,title,created_at) VALUES(1,'A','2026-01-01')")
c.execute("INSERT INTO submissions(assignment_id,student_id,submitted_at,filename,stored_path,scan_status,similarity) "
          "VALUES(1,1,'2026-01-01','f.txt','/x','done',12.5)")
c.commit()
c.close()
init_db(old)
c = sqlite3.connect(old)
cols = {r[1] for r in c.execute("PRAGMA table_info(submissions)")}
assert "tf_json" in cols
assert c.execute("SELECT similarity, scan_status FROM submissions").fetchone() == (12.5, "queued")
assert c.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 2     # admin + old student kept
init_db(old)                                                        # running it twice is harmless
print("ok  old database upgrades in place; existing data kept and old scans re-queued")
print("\nALL FEATURE CHECKS PASSED")
