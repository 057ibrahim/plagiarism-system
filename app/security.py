"""Authentication decorators + access-control helpers + shared queries."""
from functools import wraps

from flask import g, redirect, url_for, request, abort, flash


def login_required(f):
    @wraps(f)
    def wrapper(*a, **kw):
        if g.user is None:
            return redirect(url_for("main.login", next=request.full_path.rstrip("?")))
        return f(*a, **kw)
    return wrapper


def roles_required(*roles):
    def deco(f):
        @wraps(f)
        @login_required
        def wrapper(*a, **kw):
            if g.user["role"] not in roles:
                abort(403)
            return f(*a, **kw)
        return wrapper
    return deco


staff_required = roles_required("admin", "lecturer")
admin_required = roles_required("admin")
student_required = roles_required("student")


# --------------------------------------------------------------- queries
SUB_SELECT = (
    "SELECT s.*, u.full_name AS student_name, u.username AS student_no, "
    "a.title AS assignment_title, a.threshold, a.show_feedback, a.course_id, "
    "c.code AS course_code, c.lecturer_id AS lecturer_id, a.created_by AS created_by "
    "FROM submissions s JOIN users u ON u.id=s.student_id "
    "JOIN assignments a ON a.id=s.assignment_id JOIN courses c ON c.id=a.course_id"
)


def staff_scope(user):
    """SQL condition limiting rows (needs aliases a=assignments, c=courses)."""
    if user["role"] == "admin":
        return "1=1", []
    return "(c.lecturer_id=? OR a.created_by=?)", [user["id"], user["id"]]


def get_assignment(db, aid):
    return db.execute(
        "SELECT a.*, c.code AS course_code, c.title AS course_title, c.lecturer_id, c.department_id "
        "FROM assignments a JOIN courses c ON c.id=a.course_id WHERE a.id=?", (aid,)).fetchone()


def staff_can(user, a):
    if user["role"] == "admin":
        return True
    return user["role"] == "lecturer" and (a["lecturer_id"] == user["id"] or a["created_by"] == user["id"])


def student_can(user, a):
    return (user["role"] == "student" and a["department_id"] is not None
            and a["department_id"] == user["department_id"])


def get_submission(db, sid):
    return db.execute(SUB_SELECT + " WHERE s.id=?", (sid,)).fetchone()


def can_see_submission(user, s):
    if user["role"] == "admin":
        return True
    if user["role"] == "lecturer":
        return s["lecturer_id"] == user["id"] or s["created_by"] == user["id"]
    return s["student_id"] == user["id"]


def staff_assignment_ids(db, user):
    cond, args = staff_scope(user)
    return {r[0] for r in db.execute(
        "SELECT a.id FROM assignments a JOIN courses c ON c.id=a.course_id WHERE " + cond, args)}


def safe_next(target):
    if target and target.startswith("/") and not target.startswith("//"):
        return target
    return None
