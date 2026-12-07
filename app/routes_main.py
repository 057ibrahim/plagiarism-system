import secrets

from flask import (Blueprint, render_template, request, redirect, url_for, session, flash, g)
from werkzeug.security import check_password_hash, generate_password_hash

from .db import get_db, now
from .security import login_required, safe_next, SUB_SELECT, staff_scope

bp = Blueprint("main", __name__)


@bp.route("/")
def index():
    return redirect(url_for("main.dashboard" if g.user else "main.login"))


@bp.route("/login", methods=["GET", "POST"])
def login():
    if g.user:
        return redirect(url_for("main.dashboard"))
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        user = get_db().execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
        if user and check_password_hash(user["password_hash"], password):
            if not user["active"]:
                flash("This account is disabled. Contact the administrator.", "error")
            else:
                nxt = safe_next(request.args.get("next"))
                csrf = session.get("_csrf")
                session.clear()
                session["_csrf"] = csrf or secrets.token_hex(16)
                session["uid"] = user["id"]
                return redirect(nxt or url_for("main.dashboard"))
        else:
            flash("Incorrect ID or password.", "error")
    return render_template("login.html")


@bp.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("main.login"))


@bp.route("/register", methods=["GET", "POST"])
def register():
    db = get_db()
    if g.user:
        return redirect(url_for("main.dashboard"))
    if db.execute("SELECT value FROM settings WHERE key='allow_registration'").fetchone()["value"] != "1":
        flash("Self-registration is turned off. Ask the administrator to create your account.", "warn")
        return redirect(url_for("main.login"))
    departments = db.execute("SELECT * FROM departments ORDER BY name").fetchall()
    if request.method == "POST":
        f = request.form
        username, name = f.get("username", "").strip(), f.get("full_name", "").strip()
        email, pw = f.get("email", "").strip(), f.get("password", "")
        dept = f.get("department_id") or None
        if not username or not name or not dept:
            flash("Student ID, full name and department are required.", "error")
        elif len(pw) < 8:
            flash("Password must be at least 8 characters.", "error")
        elif pw != f.get("confirm", ""):
            flash("Passwords do not match.", "error")
        elif db.execute("SELECT 1 FROM users WHERE username=?", (username,)).fetchone():
            flash("That student ID is already registered.", "error")
        else:
            db.execute("INSERT INTO users(role,username,full_name,email,password_hash,department_id,created_at) "
                       "VALUES('student',?,?,?,?,?,?)",
                       (username, name, email, generate_password_hash(pw), dept, now()))
            db.commit()
            flash("Account created. You can log in now.", "ok")
            return redirect(url_for("main.login"))
    return render_template("register.html", departments=departments)


@bp.route("/account", methods=["GET", "POST"])
@login_required
def account():
    db = get_db()
    if request.method == "POST":
        f = request.form
        if f.get("action") == "profile":
            db.execute("UPDATE users SET full_name=?, email=? WHERE id=?",
                       (f.get("full_name", "").strip() or g.user["full_name"], f.get("email", "").strip(),
                        g.user["id"]))
            db.commit()
            flash("Profile updated.", "ok")
        else:
            new = f.get("new", "")
            if not check_password_hash(g.user["password_hash"], f.get("current", "")):
                flash("Current password is incorrect.", "error")
            elif len(new) < 8:
                flash("New password must be at least 8 characters.", "error")
            elif new != f.get("confirm", ""):
                flash("New passwords do not match.", "error")
            else:
                db.execute("UPDATE users SET password_hash=?, must_change_password=0 WHERE id=?",
                           (generate_password_hash(new), g.user["id"]))
                db.commit()
                flash("Password changed.", "ok")
                return redirect(url_for("main.dashboard"))
        return redirect(url_for("main.account"))
    return render_template("account.html")


@bp.route("/dashboard")
@login_required
def dashboard():
    db = get_db()
    role = g.user["role"]
    if role == "admin":
        one = lambda q: db.execute(q).fetchone()[0]
        stats = {
            "students": one("SELECT COUNT(*) FROM users WHERE role='student'"),
            "lecturers": one("SELECT COUNT(*) FROM users WHERE role='lecturer'"),
            "departments": one("SELECT COUNT(*) FROM departments"),
            "courses": one("SELECT COUNT(*) FROM courses"),
            "assignments": one("SELECT COUNT(*) FROM assignments"),
            "submissions": one("SELECT COUNT(*) FROM submissions"),
            "flagged": one("SELECT COUNT(*) FROM submissions s JOIN assignments a ON a.id=s.assignment_id "
                           "WHERE s.scan_status='done' AND s.similarity>=a.threshold"),
            "queue": one("SELECT COUNT(*) FROM submissions WHERE scan_status IN ('queued','processing')"),
        }
        recent = db.execute(SUB_SELECT + " ORDER BY s.id DESC LIMIT 8").fetchall()
        return render_template("dashboard_admin.html", stats=stats, recent=recent)

    if role == "lecturer":
        cond, args = staff_scope(g.user)
        base = (" FROM submissions s JOIN assignments a ON a.id=s.assignment_id "
                "JOIN courses c ON c.id=a.course_id WHERE " + cond)
        stats = {
            "assignments": db.execute("SELECT COUNT(*) FROM assignments a JOIN courses c ON c.id=a.course_id "
                                      "WHERE " + cond, args).fetchone()[0],
            "submissions": db.execute("SELECT COUNT(*)" + base, args).fetchone()[0],
            "flagged": db.execute("SELECT COUNT(*)" + base + " AND s.scan_status='done' AND s.similarity>=a.threshold",
                                  args).fetchone()[0],
            "pending": db.execute("SELECT COUNT(*)" + base + " AND s.review_status='pending'", args).fetchone()[0],
        }
        flagged = db.execute(SUB_SELECT + " WHERE " + cond + " AND s.scan_status='done' AND s.similarity>=a.threshold "
                             "ORDER BY s.similarity DESC LIMIT 10", args).fetchall()
        recent = db.execute(SUB_SELECT + " WHERE " + cond + " ORDER BY s.id DESC LIMIT 8", args).fetchall()
        return render_template("dashboard_lecturer.html", stats=stats, flagged=flagged, recent=recent)

    # student
    rows = db.execute(
        "SELECT a.*, c.code AS course_code, c.title AS course_title, "
        "s.id AS sub_id, s.submitted_at, s.scan_status, s.review_status, s.similarity, s.review_comment "
        "FROM assignments a JOIN courses c ON c.id=a.course_id "
        "LEFT JOIN submissions s ON s.assignment_id=a.id AND s.student_id=? "
        "WHERE c.department_id IS NOT NULL AND c.department_id=? ORDER BY a.deadline IS NULL, a.deadline",
        (g.user["id"], g.user["department_id"])).fetchall()
    return render_template("dashboard_student.html", rows=rows, now=now())
