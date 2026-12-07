import secrets
import sqlite3

from flask import Blueprint, render_template, request, redirect, url_for, flash, abort, g
from werkzeug.security import generate_password_hash

from .db import get_db, now, get_settings, set_setting
from .security import admin_required
from .services import delete_submissions_where, queue_rescan
from .worker import worker

bp = Blueprint("admin", __name__, url_prefix="/admin")

ROLES = {"student": "Students", "lecturer": "Lecturers"}


# ------------------------------------------------------------------ users
@bp.route("/users/<role>")
@admin_required
def users(role):
    if role not in ROLES:
        abort(404)
    rows = get_db().execute(
        "SELECT u.*, d.name AS dept_name, "
        "(SELECT COUNT(*) FROM submissions s WHERE s.student_id=u.id) AS n_sub, "
        "(SELECT COUNT(*) FROM courses c WHERE c.lecturer_id=u.id) AS n_courses "
        "FROM users u LEFT JOIN departments d ON d.id=u.department_id WHERE u.role=? ORDER BY u.full_name",
        (role,)).fetchall()
    return render_template("admin/users.html", rows=rows, role=role, title=ROLES[role])


def _user_form(role, user=None):
    db = get_db()
    departments = db.execute("SELECT * FROM departments ORDER BY name").fetchall()
    if request.method == "POST":
        f = request.form
        username, name = f.get("username", "").strip(), f.get("full_name", "").strip()
        email, dept = f.get("email", "").strip(), f.get("department_id") or None
        pw = f.get("password", "").strip()
        label = "Student ID" if role == "student" else "Staff ID"
        if not username or not name:
            flash(f"{label} and full name are required.", "error")
        elif pw and len(pw) < 8:
            flash("Password must be at least 8 characters (or leave it blank to generate one).", "error")
        else:
            try:
                if user is None:
                    temp = pw or secrets.token_urlsafe(6)
                    db.execute("INSERT INTO users(role,username,full_name,email,password_hash,department_id,"
                               "must_change_password,created_at) VALUES(?,?,?,?,?,?,1,?)",
                               (role, username, name, email, generate_password_hash(temp), dept, now()))
                    db.commit()
                    flash(f"{name} registered. {label}: {username} — temporary password: {temp} "
                          "(they must change it at first login).", "ok")
                else:
                    db.execute("UPDATE users SET username=?, full_name=?, email=?, department_id=? WHERE id=?",
                               (username, name, email, dept, user["id"]))
                    db.commit()
                    flash("Account updated.", "ok")
                return redirect(url_for("admin.users", role=role))
            except sqlite3.IntegrityError:
                flash(f"That {label} is already in use.", "error")
    return render_template("admin/user_form.html", user=user, role=role, departments=departments,
                           title=ROLES[role])


@bp.route("/users/<role>/new", methods=["GET", "POST"])
@admin_required
def user_new(role):
    if role not in ROLES:
        abort(404)
    return _user_form(role)


@bp.route("/users/<int:uid>/edit", methods=["GET", "POST"])
@admin_required
def user_edit(uid):
    user = get_db().execute("SELECT * FROM users WHERE id=? AND role!='admin'", (uid,)).fetchone()
    if not user:
        abort(404)
    return _user_form(user["role"], user)


def _target(uid):
    u = get_db().execute("SELECT * FROM users WHERE id=? AND role!='admin'", (uid,)).fetchone()
    if not u:
        abort(404)
    return u


@bp.route("/users/<int:uid>/toggle", methods=["POST"])
@admin_required
def user_toggle(uid):
    u = _target(uid)
    db = get_db()
    db.execute("UPDATE users SET active=? WHERE id=?", (0 if u["active"] else 1, uid))
    db.commit()
    flash(f"{u['full_name']} {'disabled' if u['active'] else 'enabled'}.", "ok")
    return redirect(url_for("admin.users", role=u["role"]))


@bp.route("/users/<int:uid>/reset", methods=["POST"])
@admin_required
def user_reset(uid):
    u = _target(uid)
    temp = secrets.token_urlsafe(6)
    db = get_db()
    db.execute("UPDATE users SET password_hash=?, must_change_password=1 WHERE id=?",
               (generate_password_hash(temp), uid))
    db.commit()
    flash(f"New temporary password for {u['full_name']}: {temp}", "ok")
    return redirect(url_for("admin.users", role=u["role"]))


@bp.route("/users/<int:uid>/delete", methods=["POST"])
@admin_required
def user_delete(uid):
    u = _target(uid)
    db = get_db()
    delete_submissions_where(db, "student_id=?", (uid,))
    db.execute("DELETE FROM users WHERE id=?", (uid,))
    db.commit()
    flash(f"{u['full_name']} deleted (with their submissions).", "ok")
    return redirect(url_for("admin.users", role=u["role"]))


# ------------------------------------------------------------------ departments
@bp.route("/departments", methods=["GET", "POST"])
@admin_required
def departments():
    db = get_db()
    if request.method == "POST":
        code, name = request.form.get("code", "").strip(), request.form.get("name", "").strip()
        if not code or not name:
            flash("Department code and name are required.", "error")
        else:
            try:
                db.execute("INSERT INTO departments(code,name) VALUES(?,?)", (code, name))
                db.commit()
                flash("Department added.", "ok")
            except sqlite3.IntegrityError:
                flash("That department code already exists.", "error")
        return redirect(url_for("admin.departments"))
    rows = db.execute(
        "SELECT d.*, (SELECT COUNT(*) FROM courses c WHERE c.department_id=d.id) AS n_courses, "
        "(SELECT COUNT(*) FROM users u WHERE u.department_id=d.id AND u.role='student') AS n_students, "
        "(SELECT COUNT(*) FROM users u WHERE u.department_id=d.id AND u.role='lecturer') AS n_lecturers "
        "FROM departments d ORDER BY d.name").fetchall()
    return render_template("admin/departments.html", rows=rows)


@bp.route("/departments/<int:did>/update", methods=["POST"])
@admin_required
def department_update(did):
    db = get_db()
    try:
        db.execute("UPDATE departments SET code=?, name=? WHERE id=?",
                   (request.form.get("code", "").strip(), request.form.get("name", "").strip(), did))
        db.commit()
        flash("Department updated.", "ok")
    except sqlite3.IntegrityError:
        flash("That department code already exists.", "error")
    return redirect(url_for("admin.departments"))


@bp.route("/departments/<int:did>/delete", methods=["POST"])
@admin_required
def department_delete(did):
    db = get_db()
    if db.execute("SELECT 1 FROM courses WHERE department_id=?", (did,)).fetchone():
        flash("Remove or move this department's courses first.", "error")
    else:
        db.execute("DELETE FROM departments WHERE id=?", (did,))
        db.commit()
        flash("Department deleted.", "ok")
    return redirect(url_for("admin.departments"))


# ------------------------------------------------------------------ courses
@bp.route("/courses", methods=["GET", "POST"])
@admin_required
def courses():
    db = get_db()
    if request.method == "POST":
        f = request.form
        code, title = f.get("code", "").strip(), f.get("title", "").strip()
        if not code or not title:
            flash("Course code and title are required.", "error")
        else:
            try:
                db.execute("INSERT INTO courses(code,title,department_id,lecturer_id) VALUES(?,?,?,?)",
                           (code, title, f.get("department_id") or None, f.get("lecturer_id") or None))
                db.commit()
                flash("Course added.", "ok")
            except sqlite3.IntegrityError:
                flash("That course code already exists.", "error")
        return redirect(url_for("admin.courses"))
    rows = db.execute(
        "SELECT c.*, d.name AS dept_name, u.full_name AS lecturer_name, "
        "(SELECT COUNT(*) FROM assignments a WHERE a.course_id=c.id) AS n_assign "
        "FROM courses c LEFT JOIN departments d ON d.id=c.department_id "
        "LEFT JOIN users u ON u.id=c.lecturer_id ORDER BY c.code").fetchall()
    departments = db.execute("SELECT * FROM departments ORDER BY name").fetchall()
    lecturers = db.execute("SELECT id, full_name, username FROM users WHERE role='lecturer' AND active=1 "
                           "ORDER BY full_name").fetchall()
    return render_template("admin/courses.html", rows=rows, departments=departments, lecturers=lecturers)


@bp.route("/courses/<int:cid>/update", methods=["POST"])
@admin_required
def course_update(cid):
    f, db = request.form, get_db()
    try:
        db.execute("UPDATE courses SET code=?, title=?, department_id=?, lecturer_id=? WHERE id=?",
                   (f.get("code", "").strip(), f.get("title", "").strip(), f.get("department_id") or None,
                    f.get("lecturer_id") or None, cid))
        db.commit()
        flash("Course updated.", "ok")
    except sqlite3.IntegrityError:
        flash("That course code already exists.", "error")
    return redirect(url_for("admin.courses"))


@bp.route("/courses/<int:cid>/delete", methods=["POST"])
@admin_required
def course_delete(cid):
    db = get_db()
    if db.execute("SELECT 1 FROM assignments WHERE course_id=?", (cid,)).fetchone():
        flash("This course still has assignments. Delete them first.", "error")
    else:
        db.execute("DELETE FROM courses WHERE id=?", (cid,))
        db.commit()
        flash("Course deleted.", "ok")
    return redirect(url_for("admin.courses"))


# ------------------------------------------------------------------ system
@bp.route("/settings", methods=["GET", "POST"])
@admin_required
def settings_page():
    db = get_db()
    if request.method == "POST":
        f = request.form
        try:
            ints = {"k_prose": (2, 20), "k_code": (3, 40), "window": (1, 20), "min_match": (0, 100),
                    "min_shared": (1, 100), "default_threshold": (1, 100), "max_upload_mb": (1, 50),
                    "max_compare_docs": (50, 20000)}
            for key, (lo, hi) in ints.items():
                v = int(f.get(key, ""))
                if not lo <= v <= hi:
                    raise ValueError(f"{key} must be between {lo} and {hi}")
                set_setting(db, key, v)
            scope = f.get("compare_scope")
            if scope not in ("all", "course", "assignment"):
                raise ValueError("Invalid comparison scope")
            set_setting(db, "compare_scope", scope)
            method = f.get("score_method")
            if method not in ("combined", "fingerprint", "cosine", "highest"):
                raise ValueError("Invalid score method")
            set_setting(db, "score_method", method)
            set_setting(db, "allow_registration", "1" if f.get("allow_registration") else "0")
            exts = ",".join(sorted({e.strip().lower().lstrip(".") for e in f.get("allowed_ext", "").split(",")
                                    if e.strip()}))
            if not exts:
                raise ValueError("Allowed file types cannot be empty")
            set_setting(db, "allowed_ext", exts)
            name = f.get("system_name", "").strip()
            if name:
                set_setting(db, "system_name", name)
            db.commit()
            flash("Settings saved. Changes to detection settings apply to new scans — use “Rescan all” "
                  "to apply them to existing submissions.", "ok")
        except ValueError as e:
            db.rollback()
            flash(str(e) if "must" in str(e) or "Invalid" in str(e) or "cannot" in str(e)
                  else "Please enter whole numbers for the numeric settings.", "error")
        return redirect(url_for("admin.settings_page"))
    queue = {r["scan_status"]: r["n"] for r in db.execute(
        "SELECT scan_status, COUNT(*) AS n FROM submissions GROUP BY scan_status")}
    totals = {
        "fingerprints": db.execute("SELECT COUNT(*) FROM fingerprints").fetchone()[0],
        "matches": db.execute("SELECT COUNT(*) FROM matches").fetchone()[0],
    }
    return render_template("admin/settings.html", queue=queue, totals=totals)


@bp.route("/settings/rescan", methods=["POST"])
@admin_required
def rescan_all():
    queue_rescan(get_db())
    worker.kick()
    flash("All submissions were added to the scan queue.", "ok")
    return redirect(url_for("admin.settings_page"))
