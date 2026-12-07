"""Reference documents: model answers, textbook extracts or past work that every
new submission (and, after upload, every existing one) is also compared against."""
import json
import os

from flask import Blueprint, render_template, request, redirect, url_for, flash, abort, g, send_file

from . import engine
from .db import get_db, get_settings, now
from .routes_assign import _store
from .security import staff_required
from .services import delete_reference, queue_rescan
from .worker import worker

bp = Blueprint("refs", __name__, url_prefix="/references")


def _courses(db):
    if g.user["role"] == "admin":
        return db.execute("SELECT * FROM courses ORDER BY code").fetchall()
    return db.execute("SELECT * FROM courses WHERE lecturer_id=? ORDER BY code", (g.user["id"],)).fetchall()


def _can_manage(ref):
    if g.user["role"] == "admin":
        return True
    return ref["course_id"] is not None and ref["lecturer_id"] == g.user["id"]


@bp.route("")
@staff_required
def index():
    db = get_db()
    rows = db.execute(
        "SELECT r.id, r.title, r.filename, r.course_id, r.token_count, r.created_at, c.code AS course_code, "
        "c.lecturer_id AS lecturer_id, "
        "(SELECT COUNT(*) FROM ref_matches m WHERE m.ref_id=r.id) AS n_hits "
        "FROM references_docs r LEFT JOIN courses c ON c.id=r.course_id ORDER BY r.id DESC").fetchall()
    if g.user["role"] != "admin":     # lecturers see global references (read-only) and their own
        rows = [r for r in rows if r["course_id"] is None or r["lecturer_id"] == g.user["id"]]
    return render_template("references.html", rows=rows, courses=_courses(db), can_manage=_can_manage)


@bp.route("/add", methods=["POST"])
@staff_required
def add():
    db = get_db()
    title = request.form.get("title", "").strip()
    course_id = request.form.get("course_id") or None
    allowed = {str(c["id"]) for c in _courses(db)}
    try:
        if not title:
            raise ValueError("Give the reference document a title.")
        if course_id is None and g.user["role"] != "admin":
            raise ValueError("Choose one of your courses.")
        if course_id is not None and course_id not in allowed:
            raise ValueError("Choose one of your courses.")
        st = get_settings(db)
        name, path = _store(request.files.get("file"), st, "references")
        ext = engine.file_ext(name)
        text = engine.extract_text(path, name)
        tokens, fps = engine.analyze(text, ext, st)
        if not fps and tokens < 10:
            os.remove(path)
            raise ValueError("No readable text was found in that file.")
        rid = db.execute(
            "INSERT INTO references_docs(title,course_id,filename,stored_path,content,token_count,fp_count,tf_json,"
            "created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (title, course_id, name, path, text, tokens, len(fps), json.dumps(engine.terms(text, ext)),
             g.user["id"], now())).lastrowid
        db.executemany("INSERT OR IGNORE INTO ref_fingerprints(ref_id,hash) VALUES(?,?)", [(rid, h) for h in fps])
        db.commit()
        # existing submissions must be checked against the new reference too
        if course_id:
            queue_rescan(db, "assignment_id IN (SELECT id FROM assignments WHERE course_id=?)", (course_id,))
        else:
            queue_rescan(db)
        worker.kick()
        flash("Reference document added. Existing submissions are being re-checked against it.", "ok")
    except ValueError as e:
        flash(str(e), "error")
    except Exception:
        flash("That file could not be read. Try a text, PDF or Word file.", "error")
    return redirect(url_for("refs.index"))


def _get(db, rid):
    r = db.execute("SELECT r.*, c.lecturer_id AS lecturer_id FROM references_docs r "
                   "LEFT JOIN courses c ON c.id=r.course_id WHERE r.id=?", (rid,)).fetchone()
    if not r:
        abort(404)
    return r


@bp.route("/<int:rid>/delete", methods=["POST"])
@staff_required
def delete(rid):
    db = get_db()
    r = _get(db, rid)
    if not _can_manage(r):
        abort(403)
    delete_reference(db, rid)
    flash("Reference document removed.", "ok")
    return redirect(url_for("refs.index"))


@bp.route("/<int:rid>/download")
@staff_required
def download(rid):
    r = _get(get_db(), rid)
    if not os.path.exists(r["stored_path"]):
        abort(404)
    return send_file(r["stored_path"], as_attachment=True, download_name=r["filename"])
