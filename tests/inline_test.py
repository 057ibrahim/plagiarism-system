"""Scanning without a background thread (PythonAnywhere mode):  python tests/inline_test.py"""
import io
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import create_app          # noqa: E402
from app.worker import worker       # noqa: E402
import seed_demo                    # noqa: E402

tmp = tempfile.mkdtemp()
app = create_app({"DATABASE": os.path.join(tmp, "t.db"), "UPLOAD_FOLDER": os.path.join(tmp, "up"),
                  "SECRET_KEY": "x", "SCAN_MODE": "inline"})
assert worker.thread is None, "no thread must be started in inline mode"
seed_demo.main(app)               # seeds, then waits for the queue to drain
c = app.test_client()
c.get("/login")
with c.session_transaction() as s:
    t = s["_csrf"]
c.post("/login", data={"username": "CS-21B-70", "password": "password123", "_csrf": t})
c.get("/account")
with c.session_transaction() as s:
    t = s["_csrf"]
code = seed_demo.BASE.format(**seed_demo.NAMES["sarah"]).replace("LinkedList", "Roll")
r = c.post("/assignments/1/submit", data={"_csrf": t, "file": (io.BytesIO(code.encode()), "h.py")},
           content_type="multipart/form-data", follow_redirects=True)
assert worker.thread is None
import sqlite3
row = sqlite3.connect(os.path.join(tmp, "t.db")).execute(
    "SELECT scan_status, similarity FROM submissions ORDER BY id DESC LIMIT 1").fetchone()
assert row[0] == "done" and row[1] > 90, row
print("ok  submission was scanned inside the web request with no background thread:", row)
# the deployment of an existing site: START_WORKER False and thread mode behaves the same
print("ALL INLINE CHECKS PASSED")
