"""End-to-end smoke test:  python tests/smoke_test.py
Runs the real app (with its background scan worker) against a throw-away database."""
import io
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import create_app          # noqa: E402
import seed_demo                    # noqa: E402

tmp = tempfile.mkdtemp()
app = create_app({"DATABASE": os.path.join(tmp, "t.db"), "UPLOAD_FOLDER": os.path.join(tmp, "up"),
                  "SECRET_KEY": "test"})
seed_demo.main(app)


def client():
    return app.test_client()


def token(c, path="/login"):
    c.get(path)
    with c.session_transaction() as s:
        return s["_csrf"]


def login(user, pw, follow=True):
    c = client()
    t = token(c)
    r = c.post("/login", data={"username": user, "password": pw, "_csrf": t}, follow_redirects=follow)
    return c, r


def ok(r, what):
    assert r.status_code == 200, "%s -> %s" % (what, r.status_code)
    print("ok ", what)


def post(c, path, data=None, files=None, **kw):
    t = token(c, "/account")
    d = dict(data or {})
    d["_csrf"] = t
    if files:
        d.update(files)
    return c.post(path, data=d, content_type="multipart/form-data" if files else None, **kw)


# ---- CSRF + login
c = client()
assert c.post("/login", data={"username": "admin", "password": "admin123"}).status_code == 400
print("ok  CSRF blocks forged POST")
c, r = login("admin", "wrong")
assert b"Incorrect" in r.data
print("ok  wrong password rejected")

# ---- admin
c, r = login("admin", "admin123")
assert b"new password" in r.data, "forced password change"
r = post(c, "/account", {"action": "password", "current": "admin123", "new": "Sup3rSecret!", "confirm": "Sup3rSecret!"},
         follow_redirects=True)
ok(r, "admin changes initial password")
for path in ["/dashboard", "/admin/users/student", "/admin/users/lecturer", "/admin/users/student/new",
             "/admin/departments", "/admin/courses", "/admin/settings", "/assignments", "/submissions",
             "/reports", "/reports/assignment/1", "/reports/submission/1", "/reports/compare/1/2", "/account"]:
    ok(c.get(path), "admin GET " + path)
r = post(c, "/admin/users/student/new", {"username": "CS-99", "full_name": "New Kid", "department_id": "1"},
         follow_redirects=True)
assert b"temporary password" in r.data
print("ok  admin registers student")
post(c, "/admin/departments", {"code": "MATH", "name": "Mathematics"})
post(c, "/admin/courses", {"code": "MA101", "title": "Calculus", "department_id": "2"})
ok(c.get("/admin/courses"), "course added")
r = post(c, "/admin/settings", {"system_name": "Plagiarism System", "compare_scope": "all", "k_prose": "5",
                                 "k_code": "10", "window": "4", "default_threshold": "40", "min_match": "10",
                                 "min_shared": "3", "max_upload_mb": "10", "allowed_ext": "txt,py,pdf,docx",
                                 "allow_registration": "on", "score_method": "combined", "max_compare_docs": "3000"},
         follow_redirects=True)
assert b"Settings saved" in r.data
print("ok  settings saved")

# ---- lecturer
lc, r = login("EMP-001", "password123")
ok(r, "lecturer login")
for path in ["/dashboard", "/assignments", "/assignments/1", "/assignments/new", "/assignments/1/edit",
             "/submissions", "/submissions?filter=flagged", "/reports", "/reports/assignment/1",
             "/reports/submission/2", "/reports/compare/1/2", "/reports/compare/1/3", "/assignments/1/download-all",
             "/submissions/1/download", "/assignments/1/instructions"]:
    ok(lc.get(path), "lecturer GET " + path)
page = lc.get("/reports/assignment/1").data.decode()
assert "4 students" in page, "group of 4 must be reported"
for n in ("Sarah Chen", "Mike Ross", "Priya Nair", "Tomas Berg"):
    assert n in page, n
assert "Omar Haddad" in page and "Group 1" in page
print("ok  assignment report lists all 4 students of the copying group")
page = lc.get("/reports/submission/1").data.decode()
assert "Copying group: 4 students" in page
print("ok  submission report lists the group's identities")
page = lc.get("/reports/compare/1/2").data.decode()
assert "<mark>" in page or 'class="ln hit"' in page
print("ok  comparison page highlights matching text")
r = post(lc, "/submissions/1/review", {"decision": "rejected", "comment": "Copied"}, follow_redirects=True)
ok(r, "lecturer rejects submission")
assert client().get("/admin/settings").status_code == 302
assert lc.get("/admin/settings").status_code == 403
print("ok  lecturer cannot open admin pages")

# ---- student (asynchronous submit -> queue -> worker)
sc, r = login("CS-21B-70", "password123")
ok(r, "student login")
ok(sc.get("/dashboard"), "student dashboard")
ok(sc.get("/assignments/1"), "student assignment page")
ok(sc.get("/assignments/1/instructions"), "student downloads instructions")
assert sc.get("/reports/assignment/1").status_code == 403
assert sc.get("/submissions/1/download").status_code == 404
print("ok  student blocked from reports and others' files")
copied = open(os.path.join(os.path.dirname(__file__), "..", "seed_demo.py")).read().split("BASE = '''")[1].split("'''")[0]
copied = copied.format(**seed_demo.NAMES["sarah"]).replace("LinkedList", "Roll")
r = post(sc, "/assignments/1/submit", files={"file": (io.BytesIO(copied.encode()), "hannah_list.py")},
         follow_redirects=True)
assert b"in the queue" in r.data
sid = None
with app.app_context():
    from app.db import get_db
    sid = get_db().execute("SELECT id FROM submissions WHERE assignment_id=1 AND student_id=("
                           "SELECT id FROM users WHERE username='CS-21B-70')").fetchone()[0]
for _ in range(60):
    st = sc.get("/api/submissions/status?ids=%d" % sid).get_json()[str(sid)]
    if st.startswith("done"):
        break
    time.sleep(0.25)
assert st.startswith("done"), st
print("ok  background worker scanned the new submission (%s)" % st)
page = sc.get("/assignments/1").data.decode()
assert "very high similarity" in page.lower() or "high similarity" in page.lower()
print("ok  student sees plagiarism feedback")
# the new copy joined the group -> now 5 students
page = lc.get("/reports/assignment/1").data.decode()
assert "5 students" in page, "new submission must join the existing group"
print("ok  new submission was matched against the whole database and joined the group (5 students)")
r = post(sc, "/assignments/2/submit", files={"file": (io.BytesIO(b"MZ\x00bad"), "x.exe")}, follow_redirects=True)
assert b"not allowed" in r.data
print("ok  disallowed file type rejected")
ok(sc.get("/my/submissions"), "student my submissions")
# feedback hidden on assignment 2
r = post(sc, "/assignments/2/submit", files={"file": (io.BytesIO(b"Quick sort partitions around a pivot element so smaller values go left."), "e.txt")},
         follow_redirects=True)
assert b"in the queue" in r.data
print("ok  resubmission/ new submission on assignment 2")

# ---- self registration
c = client()
t = token(c, "/register")
r = c.post("/register", data={"username": "CS-NEW", "full_name": "Reg Student", "email": "r@x.edu", "department_id": "1",
                              "password": "longenough1", "confirm": "longenough1", "_csrf": t}, follow_redirects=True)
assert b"Account created" in r.data
print("ok  student self-registration")
print("\nALL CHECKS PASSED")
