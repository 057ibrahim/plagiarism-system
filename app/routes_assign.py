import io
import os
import re
import uuid
import zipfile

from flask import (Blueprint, render_template, request, redirect, url_for, flash, abort, g,
                   send_file, jsonify)
from werkzeug.utils import secure_filename

from .db import get_db, now, get_settings
from .security import (login_required, staff_required, student_required, SUB_SELECT, staff_scope,
                       get_assignment, staff_can, student_can, get_submission, can_see_submission,
                       safe_next)
from .services import delete_submission, delete_submissions_where, queue_rescan
from .worker import worker

bp = Blueprint("assign", __name__)


# ------------------------------------------------------------------ file helpers
def _store(file, settings, subdir):
    """Validate + save an upload. Returns (original_name, stored_path) or raises ValueError."""
    if not file or not file.filename:
        raise ValueError("Choose a file to upload.")
    original = os.path.basename(file.filename.replace("\\", "/"))
    ext = original.rsplit(".", 1)[-1].lower() if "." in original else ""
    allowed = set(settings["allowed_ext"].split(","))
    if ext not in allowed:
        raise ValueError("File type .%s is not allowed. Allowed: %s." % (ext or "?", ", ".join(sorted(allowed))))
    file.stream.seek(0, os.SEEK_END)
    size = file.stream.tell()
    file.stream.seek(0)
    if size == 0:
        raise ValueError("That file is empty.")
    if size > int(settings["max_upload_mb"]) * 1024 * 1024:
        raise ValueError("File is larger than the %s MB limit." % settings["max_upload_mb"])
    folder = os.path.join(g_upload_folder(), subdir)
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, uuid.uuid4().hex + "." + ext)
    file.save(path)
    return secure_filename(original) or ("file." + ext), path


def g_upload_folder():
    from flask import current_app
    return current_app.config["UPLOAD_FOLDER"]


def _parse_deadline(value):
    value = (value or "").strip().replace("T", " ")
    if not value:
        return None
    if not re.match(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$", value):
        raise ValueError("Deadline is not a valid date and time.")
    return value


# ------------------------------------------------------------------ assignments
@bp.route("/assignments")
@staff_required
def assignments():
    cond, args = staff_scope(g.user)
    rows = get_db().execute(
        "SELECT a.*, c.code AS course_code, c.title AS course_title, "
        "(SELECT COUNT(*) FROM submissions s WHERE s.assignment_id=a.id) AS n_sub, "
        "(SELECT COUNT(*) FROM submissions s WHERE s.assignment_id=a.id AND s.scan_status='done' "
        " AND s.similarity>=a.threshold) AS n_flagged "
        "FROM assignments a JOIN courses c ON c.id=a.course_id WHERE " + cond + " ORDER BY a.id DESC", args
    ).fetchall()
    return render_template("assignments.html", rows=rows, now=now())


def _course_choices(db):
    if g.user["role"] == "admin":
        return db.execute("SELECT * FROM courses ORDER BY code").fetchall()
    return db.execute("SELECT * FROM courses WHERE lecturer_id=? ORDER BY code", (g.user["id"],)).fetchall()


def _assignment_form(assignment=None):
    db = get_db()
    settings = get_settings(db)
    courses = _course_choices(db)
    if request.method == "POST":
        f = request.form
        try:
            title = f.get("title", "").strip()
            course_id = int(f.get("course_id", "0") or 0)
            if not title:
                raise ValueError("Give the assignment a title.")
            if course_id not in {c["id"] for c in courses}:
                raise ValueError("Choose one of your courses.")
            deadline = _parse_deadline(f.get("deadline"))
            threshold = int(f.get("threshold") or settings["default_threshold"])
            if not 1 <= threshold <= 100:
                raise ValueError("Flag threshold must be between 1 and 100.")
            name = path = None
            file = request.files.get("instructions")
            if file and file.filename:
                name, path = _store(file, settings, "instructions")
            vals = (course_id, title, f.get("description", "").strip(), deadline,
                    1 if f.get("allow_late") else 0, 1 if f.get("show_feedback") else 0, threshold)
            if assignment is None:
                cur = db.execute(
                    "INSERT INTO assignments(course_id,title,description,deadline,allow_late,show_feedback,"
                    "threshold,instruction_name,instruction_path,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    vals + (name, path, g.user["id"], now()))
                aid = cur.lastrowid
                flash("Assignment created.", "ok")
            else:
                aid = assignment["id"]
                db.execute("UPDATE assignments SET course_id=?,title=?,description=?,deadline=?,allow_late=?,"
                           "show_feedback=?,threshold=? WHERE id=?", vals + (aid,))
                if path:
                    if assignment["instruction_path"] and os.path.exists(assignment["instruction_path"]):
                        os.remove(assignment["instruction_path"])
                    db.execute("UPDATE assignments SET instruction_name=?, instruction_path=? WHERE id=?",
                               (name, path, aid))
                    # the instruction text is excluded from matching, so existing scans are stale
                    queue_rescan(db, "assignment_id=?", (aid,))
                    worker.kick()
                flash("Assignment updated.", "ok")
            db.commit()
            return redirect(url_for("assign.view", aid=aid))
        except ValueError as e:
            flash(str(e), "error")
    return render_template("assignment_form.html", assignment=assignment, courses=courses, settings=settings)


@bp.route("/assignments/new", methods=["GET", "POST"])
@staff_required
def assignment_new():
    return _assignment_form()


@bp.route("/assignments/<int:aid>/edit", methods=["GET", "POST"])
@staff_required
def assignment_edit(aid):
    a = get_assignment(get_db(), aid)
    if not a or not staff_can(g.user, a):
        abort(404)
    return _assignment_form(a)


@bp.route("/assignments/<int:aid>/delete", methods=["POST"])
@staff_required
def assignment_delete(aid):
    db = get_db()
    a = get_assignment(db, aid)
    if not a or not staff_can(g.user, a):
        abort(404)
    delete_submissions_where(db, "assignment_id=?", (aid,))
    db.execute("DELETE FROM assignments WHERE id=?", (aid,))
    db.commit()
    if a["instruction_path"] and os.path.exists(a["instruction_path"]):
        os.remove(a["instruction_path"])
    flash("Assignment and its submissions were deleted.", "ok")
    return redirect(url_for("assign.assignments"))


@bp.route("/assignments/<int:aid>")
@login_required
def view(aid):
    db = get_db()
    a = get_assignment(db, aid)
    if not a:
        abort(404)
    if g.user["role"] == "student":
        if not student_can(g.user, a):
            abort(403)
        sub = db.execute(SUB_SELECT + " WHERE s.assignment_id=? AND s.student_id=?", (aid, g.user["id"])).fetchone()
        closed = bool(a["deadline"] and now() > a["deadline"] and not a["allow_late"])
        return render_template("assignment_student.html", a=a, sub=sub, closed=closed, now=now())
    if not staff_can(g.user, a):
        abort(403)
    subs = db.execute(SUB_SELECT + " WHERE s.assignment_id=? ORDER BY s.similarity DESC, s.id", (aid,)).fetchall()
    return render_template("assignment_staff.html", a=a, rows=subs, now=now())


@bp.route("/assignments/<int:aid>/instructions")
@login_required
def instructions(aid):
    a = get_assignment(get_db(), aid)
    if not a or not a["instruction_path"] or not os.path.exists(a["instruction_path"]):
        abort(404)
    if not (staff_can(g.user, a) or student_can(g.user, a)):
        abort(403)
    return send_file(a["instruction_path"], as_attachment=True, download_name=a["instruction_name"])


@bp.route("/assignments/<int:aid>/submit", methods=["POST"])
@student_required
def submit(aid):
    db = get_db()
    a = get_assignment(db, aid)
    if not a or not student_can(g.user, a):
        abort(403)
    late = bool(a["deadline"] and now() > a["deadline"])
    if late and not a["allow_late"]:
        flash("The deadline has passed, so this assignment is closed.", "error")
        return redirect(url_for("assign.view", aid=aid))
    existing = db.execute("SELECT * FROM submissions WHERE assignment_id=? AND student_id=?",
                          (aid, g.user["id"])).fetchone()
    if existing and existing["review_status"] == "approved":
        flash("Your submission was already approved, so it can't be replaced.", "error")
        return redirect(url_for("assign.view", aid=aid))
    try:
        name, path = _store(request.files.get("file"), get_settings(db), "submissions")
    except ValueError as e:
        flash(str(e), "error")
        return redirect(url_for("assign.view", aid=aid))
    if existing:
        delete_submission(db, existing["id"])
    db.execute("INSERT INTO submissions(assignment_id,student_id,submitted_at,filename,stored_path,is_late,"
               "scan_status) VALUES(?,?,?,?,?,?, 'queued')",
               (aid, g.user["id"], now(), name, path, 1 if late else 0))
    db.commit()
    worker.kick()          # the plagiarism check runs in the background worker
    flash("Submitted. Your file is in the queue and is being checked in the background.", "ok")
    return redirect(url_for("assign.view", aid=aid))


@bp.route("/assignments/<int:aid>/download-all")
@staff_required
def download_all(aid):
    db = get_db()
    a = get_assignment(db, aid)
    if not a or not staff_can(g.user, a):
        abort(404)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for s in db.execute(SUB_SELECT + " WHERE s.assignment_id=?", (aid,)):
            if os.path.exists(s["stored_path"]):
                z.write(s["stored_path"], "%s_%s" % (re.sub(r"[^\w.-]", "_", s["student_no"]), s["filename"]))
    buf.seek(0)
    return send_file(buf, as_attachment=True, mimetype="application/zip",
                     download_name="%s_%s_submissions.zip" % (a["course_code"], aid))


# ------------------------------------------------------------------ submissions
@bp.route("/submissions")
@staff_required
def submissions():
    cond, args = staff_scope(g.user)
    where = [cond]
    aid = request.args.get("assignment", type=int)
    flt = request.args.get("filter", "")
    if aid:
        where.append("s.assignment_id=?")
        args = args + [aid]
    if flt == "flagged":
        where.append("s.scan_status='done' AND s.similarity>=a.threshold")
    elif flt in ("pending", "approved", "rejected"):
        where.append("s.review_status='%s'" % flt)
    rows = get_db().execute(SUB_SELECT + " WHERE " + " AND ".join(where) + " ORDER BY s.id DESC LIMIT 1000",
                            args).fetchall()
    return render_template("submissions.html", rows=rows, flt=flt, aid=aid)


@bp.route("/my/submissions")
@student_required
def my_submissions():
    rows = get_db().execute(SUB_SELECT + " WHERE s.student_id=? ORDER BY s.id DESC", (g.user["id"],)).fetchall()
    return render_template("my_submissions.html", rows=rows)


@bp.route("/submissions/<int:sid>/download")
@login_required
def download(sid):
    s = get_submission(get_db(), sid)
    if not s or not can_see_submission(g.user, s) or not os.path.exists(s["stored_path"]):
        abort(404)
    return send_file(s["stored_path"], as_attachment=True, download_name=s["filename"])


@bp.route("/submissions/<int:sid>/review", methods=["POST"])
@staff_required
def review(sid):
    db = get_db()
    s = get_submission(db, sid)
    if not s or not can_see_submission(g.user, s):
        abort(404)
    decision = request.form.get("decision")
    if decision not in ("approved", "rejected", "pending"):
        abort(400)
    db.execute("UPDATE submissions SET review_status=?, review_comment=?, reviewed_by=?, reviewed_at=? WHERE id=?",
               (decision, request.form.get("comment", "").strip() or None,
                None if decision == "pending" else g.user["id"], None if decision == "pending" else now(), sid))
    db.commit()
    flash("Submission by %s marked %s." % (s["student_name"], decision), "ok")
    return redirect(safe_next(request.form.get("next")) or url_for("reports.submission", sid=sid))


@bp.route("/submissions/<int:sid>/rescan", methods=["POST"])
@staff_required
def rescan(sid):
    db = get_db()
    s = get_submission(db, sid)
    if not s or not can_see_submission(g.user, s):
        abort(404)
    queue_rescan(db, "id=?", (sid,))
    worker.kick()
    flash("Submission queued for a fresh plagiarism check.", "ok")
    return redirect(safe_next(request.form.get("next")) or url_for("reports.submission", sid=sid))


@bp.route("/api/submissions/status")
@login_required
def api_status():
    ids = [int(i) for i in request.args.get("ids", "").split(",") if i.strip().isdigit()][:100]
    out = {}
    worker.pump()      # with no background thread, polling is what keeps the queue moving
    if ids:
        for s in get_db().execute(SUB_SELECT + " WHERE s.id IN (%s)" % ",".join("?" * len(ids)), ids):
            if can_see_submission(g.user, s):
                out[s["id"]] = s["scan_status"] + ":" + s["review_status"]
    return jsonify(out)
