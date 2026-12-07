"""Plagiarism reports: per-assignment groups, per-submission matches, side-by-side comparison."""
from flask import Blueprint, render_template, abort, g, url_for

from . import engine
from .db import get_db, get_settings
from .security import (staff_required, SUB_SELECT, staff_scope, get_assignment, staff_can, get_submission,
                       can_see_submission, staff_assignment_ids)

bp = Blueprint("reports", __name__, url_prefix="/reports")

CHUNK = 400


def _chunks(seq, n=CHUNK):
    seq = list(seq)
    for i in range(0, len(seq), n):
        yield seq[i:i + n]


def matches_touching(db, ids, min_score=0):
    """All match rows with at least one endpoint in ids."""
    seen = {}
    for part in _chunks(ids):
        q = ",".join("?" * len(part))
        for col in ("sub_a", "sub_b"):
            for r in db.execute("SELECT * FROM matches WHERE %s IN (%s) AND score>=?" % (col, q),
                                part + [min_score]):
                seen[r["id"]] = r
    return list(seen.values())


def matches_among(db, ids, min_score=0):
    ids = set(ids)
    return [m for m in matches_touching(db, ids, min_score) if m["sub_a"] in ids and m["sub_b"] in ids]


def sub_info(db, ids):
    out = {}
    for part in _chunks(ids):
        for s in db.execute(SUB_SELECT + " WHERE s.id IN (%s)" % ",".join("?" * len(part)), part):
            out[s["id"]] = s
    return out


def component(db, start, min_score, limit=300):
    """Everyone connected to `start` through matches >= min_score (the copying group)."""
    seen, frontier = {start}, [start]
    while frontier and len(seen) < limit:
        nxt = []
        for m in matches_touching(db, frontier, min_score):
            for x in (m["sub_a"], m["sub_b"]):
                if x not in seen:
                    seen.add(x)
                    nxt.append(x)
        frontier = nxt
    return seen


def build_graph(db, node_ids, focus=(), groups=None, edge_min=0, height=320):
    node_ids = list(node_ids)
    info = sub_info(db, node_ids)
    allowed = staff_assignment_ids(db, g.user)
    nodes = []
    for i in node_ids:
        s = info.get(i)
        if not s:
            continue
        nodes.append({
            "id": i, "name": s["student_name"], "sub": "%s · %s" % (s["student_no"], s["course_code"]),
            "tip": "%s (%s) — %s, %s" % (s["student_name"], s["student_no"], s["assignment_title"], s["course_code"]),
            "focus": i in focus, "group": (groups or {}).get(i, 0),
            "url": url_for("reports.submission", sid=i) if s["assignment_id"] in allowed else None,
        })
    edges = [{"a": m["sub_a"], "b": m["sub_b"], "score": m["score"],
              "url": url_for("reports.compare", a=m["sub_a"], b=m["sub_b"])}
             for m in matches_among(db, node_ids, edge_min)]
    return {"nodes": nodes, "edges": edges, "height": height}


def people(db, ids):
    """Identity list for a set of submissions."""
    info = sub_info(db, ids)
    allowed = staff_assignment_ids(db, g.user)
    rows = []
    for i in ids:
        s = info.get(i)
        if s:
            rows.append({"id": i, "name": s["student_name"], "no": s["student_no"], "course": s["course_code"],
                         "assignment": s["assignment_title"], "similarity": s["similarity"],
                         "url": url_for("reports.submission", sid=i) if s["assignment_id"] in allowed else None})
    return sorted(rows, key=lambda r: -r["similarity"])


# ------------------------------------------------------------------ pages
@bp.route("")
@staff_required
def index():
    cond, args = staff_scope(g.user)
    rows = get_db().execute(
        "SELECT a.id, a.title, a.threshold, c.code AS course_code, "
        "COUNT(s.id) AS n_sub, "
        "SUM(CASE WHEN s.scan_status='done' THEN 1 ELSE 0 END) AS n_done, "
        "SUM(CASE WHEN s.scan_status='done' AND s.similarity>=a.threshold THEN 1 ELSE 0 END) AS n_flagged, "
        "COALESCE(MAX(s.similarity),0) AS top "
        "FROM assignments a JOIN courses c ON c.id=a.course_id LEFT JOIN submissions s ON s.assignment_id=a.id "
        "WHERE " + cond + " GROUP BY a.id ORDER BY a.id DESC", args).fetchall()
    return render_template("reports.html", rows=rows)


@bp.route("/assignment/<int:aid>")
@staff_required
def assignment(aid):
    db = get_db()
    a = get_assignment(db, aid)
    if not a or not staff_can(g.user, a):
        abort(404)
    subs = db.execute(SUB_SELECT + " WHERE s.assignment_id=? ORDER BY s.similarity DESC", (aid,)).fetchall()
    own = {s["id"] for s in subs}
    edges = matches_touching(db, own, a["threshold"])

    parent = {}

    def find(x):
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for m in edges:
        parent[find(m["sub_a"])] = find(m["sub_b"])
    comps = {}
    for x in list(parent):
        comps.setdefault(find(x), []).append(x)
    score_of = {}
    for m in edges:
        score_of.setdefault(find(m["sub_a"]), []).append(m["score"])

    clusters = []
    for root, members in sorted(comps.items(), key=lambda kv: (-len(kv[1]), -max(score_of[kv[0]]))):
        sc = score_of[root]
        clusters.append({"members": people(db, members), "size": len(members), "max": max(sc),
                         "avg": sum(sc) / len(sc), "edges": len(sc)})
    group_of = {}
    for gi, c in enumerate(clusters):
        for p in c["members"]:
            group_of[p["id"]] = gi
    for c, gi in zip(clusters, range(len(clusters))):
        c["index"] = gi + 1

    graph = None
    if group_of:
        graph = build_graph(db, group_of.keys(), groups=group_of, edge_min=a["threshold"], height=420)
    top_pairs = []
    info = sub_info(db, {x for m in edges for x in (m["sub_a"], m["sub_b"])})
    for m in sorted(edges, key=lambda m: -m["score"])[:30]:
        top_pairs.append({"a": info[m["sub_a"]], "b": info[m["sub_b"]], "score": m["score"], "m": m})
    return render_template("report_assignment.html", a=a, subs=subs, clusters=clusters, graph=graph,
                           pairs=top_pairs, in_group=set(group_of))


@bp.route("/submission/<int:sid>")
@staff_required
def submission(sid):
    db = get_db()
    s = get_submission(db, sid)
    if not s or not can_see_submission(g.user, s):
        abort(404)
    ms = db.execute("SELECT *, CASE WHEN sub_a=? THEN sub_b ELSE sub_a END AS other FROM matches "
                    "WHERE sub_a=? OR sub_b=? ORDER BY score DESC", (sid, sid, sid)).fetchall()
    info = sub_info(db, [m["other"] for m in ms])
    allowed = staff_assignment_ids(db, g.user)
    matched = [{"m": m, "o": info[m["other"]], "can": info[m["other"]]["assignment_id"] in allowed}
               for m in ms if m["other"] in info]
    refs = db.execute("SELECT m.*, r.title, r.filename FROM ref_matches m JOIN references_docs r ON r.id=m.ref_id "
                      "WHERE m.sub_id=? ORDER BY m.score DESC", (sid,)).fetchall()
    group = component(db, sid, s["threshold"])
    group_people = people(db, group) if len(group) > 1 else []
    nodes = [sid] + [m["m"]["other"] for m in matched[:24]]
    graph = build_graph(db, nodes, focus={sid}, groups={x: 1 for x in group}, edge_min=0)
    return render_template("report_submission.html", s=s, matched=matched, group=group_people, graph=graph, refs=refs,
                           flagged=s["scan_status"] == "done" and s["similarity"] >= s["threshold"])


@bp.route("/compare/<int:a>/<int:b>")
@staff_required
def compare(a, b):
    db = get_db()
    if a == b:
        abort(404)
    sa, sb = get_submission(db, a), get_submission(db, b)
    if not sa or not sb or not (can_see_submission(g.user, sa) or can_see_submission(g.user, sb)):
        abort(404)
    lo, hi = min(a, b), max(a, b)
    row = db.execute("SELECT * FROM matches WHERE sub_a=? AND sub_b=?", (lo, hi)).fetchone()
    fp_part = cos_part = None
    if row:
        score, shared = row["score"], row["shared"]
        fp_part, cos_part = row["fp_score"], row["cosine"]
        if fp_part is None and cos_part is None:        # row written by the previous version
            fp_part = score
    else:
        fa = {r[0] for r in db.execute("SELECT hash FROM fingerprints WHERE submission_id=?", (a,))}
        fb = {r[0] for r in db.execute("SELECT hash FROM fingerprints WHERE submission_id=?", (b,))}
        shared = len(fa & fb)
        score = round(100.0 * shared / min(len(fa), len(fb)), 1) if fa and fb else 0.0
        fp_part = score
    hl = None
    if sa["content"] is not None and sb["content"] is not None:
        hl = engine.highlight_pair(sa["content"], engine.file_ext(sa["filename"]),
                                   sb["content"], engine.file_ext(sb["filename"]), get_settings(db))
    # graph: both students plus everyone else either of them matches
    nodes = {a, b}
    for x in (a, b):
        rows = db.execute("SELECT CASE WHEN sub_a=? THEN sub_b ELSE sub_a END AS o FROM matches "
                          "WHERE sub_a=? OR sub_b=? ORDER BY score DESC LIMIT 8", (x, x, x)).fetchall()
        nodes.update(r["o"] for r in rows)
    graph = build_graph(db, nodes, focus={a, b}, groups={x: 1 for x in nodes})
    return render_template("compare.html", sa=sa, sb=sb, score=score, shared=shared, hl=hl, graph=graph,
                           fp_part=fp_part, cos_part=cos_part)


@bp.route("/compare-ref/<int:sid>/<int:rid>")
@staff_required
def compare_ref(sid, rid):
    db = get_db()
    s = get_submission(db, sid)
    r = db.execute("SELECT * FROM references_docs WHERE id=?", (rid,)).fetchone()
    if not s or not r or not can_see_submission(g.user, s):
        abort(404)
    row = db.execute("SELECT * FROM ref_matches WHERE sub_id=? AND ref_id=?", (sid, rid)).fetchone()
    hl = None
    if s["content"] is not None and r["content"] is not None:
        hl = engine.highlight_pair(s["content"], engine.file_ext(s["filename"]),
                                   r["content"], engine.file_ext(r["filename"]), get_settings(db))
    pseudo = {"id": None, "student_name": "Reference: " + r["title"], "student_no": "reference document",
              "filename": r["filename"], "assignment_title": r["title"], "assignment_id": None}
    return render_template("compare.html", sa=s, sb=pseudo, score=row["score"] if row else 0,
                           shared=row["shared"] if row else 0, hl=hl, graph=None,
                           fp_part=row["fp_score"] if row else None, cos_part=row["cosine"] if row else None)
