"""Small shared DB operations used by both the web routes and the scan worker."""
import os


def recalc_similarity(db, ids):
    """Overall similarity of a submission = its highest pairwise match."""
    ids = list({i for i in ids if i})
    for i in ids:
        db.execute(
            "UPDATE submissions SET similarity = MAX("
            "COALESCE((SELECT MAX(score) FROM matches WHERE sub_a=? OR sub_b=?), 0), "
            "COALESCE((SELECT MAX(score) FROM ref_matches WHERE sub_id=?), 0)) WHERE id=?",
            (i, i, i, i),
        )


def delete_submission(db, sid, remove_file=True):
    row = db.execute("SELECT stored_path FROM submissions WHERE id=?", (sid,)).fetchone()
    if not row:
        return
    others = [r[0] for r in db.execute(
        "SELECT CASE WHEN sub_a=? THEN sub_b ELSE sub_a END FROM matches WHERE sub_a=? OR sub_b=?",
        (sid, sid, sid))]
    db.execute("DELETE FROM submissions WHERE id=?", (sid,))   # cascades fingerprints + matches
    recalc_similarity(db, others)
    db.commit()
    if remove_file:
        try:
            os.remove(row["stored_path"])
        except OSError:
            pass


def delete_submissions_where(db, where, args):
    for r in db.execute("SELECT id FROM submissions WHERE " + where, args).fetchall():
        delete_submission(db, r["id"])


def queue_rescan(db, where="1=1", args=()):
    db.execute("UPDATE submissions SET scan_status='queued', scan_error=NULL WHERE " + where, args)
    db.commit()


def delete_reference(db, rid):
    row = db.execute("SELECT stored_path FROM references_docs WHERE id=?", (rid,)).fetchone()
    if not row:
        return
    affected = [r[0] for r in db.execute("SELECT sub_id FROM ref_matches WHERE ref_id=?", (rid,))]
    db.execute("DELETE FROM references_docs WHERE id=?", (rid,))      # cascades fingerprints + matches
    recalc_similarity(db, affected)
    db.commit()
    try:
        os.remove(row["stored_path"])
    except OSError:
        pass
