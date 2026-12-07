  """Evaluate the plagiarism engine: detection accuracy, processing speed and reliability.

    python evaluate.py                       # built-in test dataset (about 100 documents)
    python evaluate.py --threshold 50        # flag threshold used for the confusion matrix
    python evaluate.py --dataset my_folder   # your own labelled files (see below)

Built-in dataset
  10 independent prose documents (sections of the Python documentation) and 10 independent source files
  (Python standard library modules).  Each original gets 4 plagiarised versions:
      copy         verbatim copy
      light edit   prose: ~7% of words dropped and ~14% swapped; code: every identifier renamed
      restructure  prose: sentences shuffled; code: comments/blank lines removed and functions reordered
      partial      half of the original joined with half of a different document
  Every pair of documents is labelled plagiarised (same original) or not (independent).

Your own dataset
  A folder with the documents and a labels.csv with the header  file_a,file_b,label   (label 1 = plagiarised,
  0 = not).  Only the pairs listed in labels.csv are scored.

The documents go through the REAL scanning code and a throw-away database; nothing in your live
data is touched.  Results are printed and written to evaluation_results.md and evaluation_pairs.csv.
"""
import argparse
import contextlib
import csv
import io
import os
import random
import re
import shutil
import statistics
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from app import create_app                      # noqa: E402
from app.db import connect, now, get_settings   # noqa: E402
from app.worker import scan_submission          # noqa: E402

METHODS = ["fingerprint", "cosine", "combined", "highest"]


# ============================================================ dataset construction
def sentences(text):
    return [s for s in re.split(r"(?<=[.!?])\s+", text) if s.strip()]


def light_edit_prose(t, rng):
    words, out, i = t.split(" "), [], 0
    while i < len(words):
        r = rng.random()
        if r < 0.07:
            i += 1
        elif r < 0.14 and i + 1 < len(words):
            out += [words[i + 1], words[i]]
            i += 2
        else:
            out.append(words[i])
            i += 1
    return " ".join(out)


def restructure_prose(t, rng):
    s = sentences(t)
    rng.shuffle(s)
    return " ".join(s)


def partial_prose(a, b):
    sa, sb = sentences(a), sentences(b)
    return " ".join(sa[:len(sa) // 2] + sb[len(sb) // 2:])


def rename_identifiers(src):
    import keyword
    import tokenize
    names, res, prev = {}, [], None
    try:
        for tok in tokenize.generate_tokens(io.StringIO(src).readline):
            s = tok.string
            if tok.type == tokenize.NAME and not keyword.iskeyword(s) and prev != ".":
                s = names.setdefault(s, "v%d" % len(names))
            res.append((tok.type, s))
            if tok.type not in (tokenize.NL, tokenize.COMMENT, tokenize.INDENT, tokenize.DEDENT):
                prev = tok.string
        return tokenize.untokenize(res)
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return re.sub(r"\b[a-z_][a-z0-9_]*\b", lambda m: "v%d" % (hash(m.group(0)) % 97), src)


def restructure_code(src, rng):
    lines = [l for l in src.split("\n") if l.strip() and not l.lstrip().startswith("#")]
    blocks, cur = [], []
    for l in lines:
        if re.match(r"(def|class) ", l) and cur:
            blocks.append(cur)
            cur = []
        cur.append(l)
    blocks.append(cur)
    head, rest = blocks[0], blocks[1:]
    rng.shuffle(rest)
    return "\n".join(head + [l for b in rest for l in b])


def partial_code(a, b):
    la, lb = a.split("\n"), b.split("\n")
    return "\n".join(la[:len(la) // 2] + lb[len(lb) // 2:])


def build_builtin(rng):
    import importlib.util
    import pydoc_data.topics as topics
    keys = sorted(k for k, v in topics.topics.items() if len(v) > 2500)
    rng.shuffle(keys)
    prose = []
    for k in keys[:10]:
        t = " ".join(topics.topics[k].split())          # collapse whitespace
        prose.append(("doc_" + re.sub(r"\W+", "_", k), t[:2600].rsplit(" ", 1)[0]))
    code = []
    for m in ["bisect", "heapq", "textwrap", "shlex", "fnmatch", "colorsys", "queue", "getpass", "glob", "netrc",
              "sched", "tabnanny", "keyword"]:
        spec = importlib.util.find_spec(m)
        if spec and spec.origin and spec.origin.endswith(".py"):
            with open(spec.origin, encoding="utf-8", errors="replace") as f:
                code.append(("mod_" + m, f.read()[:6000].rsplit("\n", 1)[0]))
        if len(code) == 10:
            break

    docs = []     # dict(name, text, ext, family, kind, also)
    for kind, originals, ext in (("prose", prose, "txt"), ("code", code, "py")):
        for i, (name, text) in enumerate(originals):
            other = originals[(i + 3) % len(originals)]
            fam = name
            docs.append(dict(name=name, text=text, ext=ext, family=fam, kind="original", also=None))
            if kind == "prose":
                variants = [("copy", text), ("light edit", light_edit_prose(text, rng)),
                            ("restructure", restructure_prose(text, rng)), ("partial", partial_prose(text, other[1]))]
            else:
                variants = [("copy", text), ("light edit", rename_identifiers(text)),
                            ("restructure", restructure_code(text, rng)), ("partial", partial_code(text, other[1]))]
            for vk, vt in variants:
                docs.append(dict(name="%s__%s" % (name, vk.replace(" ", "_")), text=vt, ext=ext, family=fam,
                                 kind=vk, also=other[0] if vk == "partial" else None))
    return docs


def truth_builtin(docs):
    truth = {}
    for i in range(len(docs)):
        for j in range(i + 1, len(docs)):
            a, b = docs[i], docs[j]
            if a["ext"] != b["ext"]:
                label, kind = 0, "independent (prose vs code)"
            elif a["family"] == b["family"]:
                label = 1
                kind = next((x["kind"] for x in (a, b) if x["kind"] != "original"), "original")
                if a["kind"] != "original" and b["kind"] != "original":
                    kind = "variant vs variant"
            elif a["also"] == b["family"] or b["also"] == a["family"]:
                continue                                   # partial copy of two sources: ambiguous, skipped
            else:
                label, kind = 0, "independent"
            truth[(i, j)] = (label, kind)
    return truth


def load_folder(folder):
    labels = os.path.join(folder, "labels.csv")
    if not os.path.exists(labels):
        sys.exit("labels.csv not found in " + folder)
    docs, index, truth = [], {}, {}
    with open(labels, newline="", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))

    def get(name):
        if name not in index:
            path = os.path.join(folder, name)
            if not os.path.exists(path):
                sys.exit("file listed in labels.csv not found: " + name)
            index[name] = len(docs)
            docs.append(dict(name=name, path=path, ext=name.rsplit(".", 1)[-1].lower()))
        return index[name]

    for r in rows:
        a, b = get(r["file_a"].strip()), get(r["file_b"].strip())
        truth[(min(a, b), max(a, b))] = (int(r["label"]), "labelled pair")
    return docs, truth


# ============================================================ metrics
def prf(pairs, scores, thr, labels):
    tp = fp = fn = tn = 0
    for p in pairs:
        pred = scores[p] >= thr
        if labels[p] and pred:
            tp += 1
        elif labels[p]:
            fn += 1
        elif pred:
            fp += 1
        else:
            tn += 1
    prec = tp / (tp + fp) if tp + fp else 0.0
    rec = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0.0
    acc = (tp + tn) / max(tp + tn + fp + fn, 1)
    return dict(tp=tp, fp=fp, fn=fn, tn=tn, precision=prec, recall=rec, f1=f1, accuracy=acc)


def md_table(headers, rows):
    out = ["| " + " | ".join(headers) + " |", "|" + "|".join("---" for _ in headers) + "|"]
    out += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    return "\n".join(out)


# ============================================================ main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--threshold", type=float, default=40.0)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--dataset")
    ap.add_argument("--out", default="evaluation_results.md")
    args = ap.parse_args()
    rng = random.Random(args.seed)

    work = tempfile.mkdtemp(prefix="plag_eval_")
    app = create_app({"DATABASE": os.path.join(work, "eval.db"), "UPLOAD_FOLDER": os.path.join(work, "up"),
                      "SECRET_KEY": "eval", "START_WORKER": False, "SCAN_MODE": "inline"})
    os.makedirs(os.path.join(work, "files"))

    if args.dataset:
        docs, truth = load_folder(args.dataset)
        for d in docs:
            with open(d["path"], "rb") as f:
                d["bytes"] = f.read()
        source = "your dataset in " + args.dataset
    else:
        docs = build_builtin(rng)
        truth = truth_builtin(docs)
        for d in docs:
            d["bytes"] = d["text"].encode("utf-8")
        source = "built-in dataset (seed %d)" % args.seed

    db = connect(app.config["DATABASE"])
    db.execute("INSERT INTO departments(code,name) VALUES('EV','Evaluation')")
    lec = db.execute("INSERT INTO users(role,username,full_name,password_hash,created_at) VALUES('lecturer','LEC','Lecturer','x',?)",
                     (now(),)).lastrowid
    cid = db.execute("INSERT INTO courses(code,title,lecturer_id) VALUES('EV1','Evaluation',?)", (lec,)).lastrowid
    aid = db.execute("INSERT INTO assignments(course_id,title,created_by,created_at) VALUES(?,?,?,?)",
                     (cid, "Evaluation set", lec, now())).lastrowid
    db.execute("UPDATE settings SET value='0' WHERE key='min_match'")     # keep every pair so all scores can be read
    db.execute("UPDATE settings SET value='combined' WHERE key='score_method'")

    def add_submission(name, data, i):
        uid = db.execute("INSERT INTO users(role,username,full_name,password_hash,created_at) VALUES('student',?,?,?,?)",
                         ("EV%04d" % i, "Student %d" % i, "x", now())).lastrowid
        path = os.path.join(work, "files", "%04d_%s" % (i, name))
        with open(path, "wb") as f:
            f.write(data)
        return db.execute("INSERT INTO submissions(assignment_id,student_id,submitted_at,filename,stored_path,scan_status) "
                          "VALUES(?,?,?,?,?, 'queued')", (aid, uid, now(), name, path)).lastrowid

    sids = [add_submission(d["name"] + ("" if "." in d["name"] else "." + d["ext"]), d["bytes"], i)
            for i, d in enumerate(docs)]
    db.commit()

    print("Scanning %d documents through the real scan engine ..." % len(docs))
    times = []
    for sid in sids:
        t0 = time.perf_counter()
        scan_submission(db, sid)
        times.append(time.perf_counter() - t0)

    # ---- scores for every labelled pair
    sid_index = {sid: i for i, sid in enumerate(sids)}
    comp = {}
    for r in db.execute("SELECT sub_a, sub_b, fp_score, cosine FROM matches"):
        a, b = sid_index[r["sub_a"]], sid_index[r["sub_b"]]
        comp[(min(a, b), max(a, b))] = (r["fp_score"] or 0.0, r["cosine"] or 0.0)
    pairs = sorted(truth)
    labels = {p: truth[p][0] for p in pairs}
    scores = {m: {} for m in METHODS}
    for p in pairs:
        fp, cs = comp.get(p, (0.0, 0.0))
        scores["fingerprint"][p] = fp
        scores["cosine"][p] = cs
        scores["combined"][p] = (fp + cs) / 2
        scores["highest"][p] = max(fp, cs)

    pos = sum(labels.values())
    out = ["# Plagiarism engine evaluation", "",
           "Dataset: %s. %d documents, %d labelled pairs (%d plagiarised, %d independent). Flag threshold %.0f%%." %
           (source, len(docs), len(pairs), pos, len(pairs) - pos, args.threshold), ""]

    # 1. accuracy
    rows = []
    for m in METHODS:
        r = prf(pairs, scores[m], args.threshold, labels)
        rows.append([m, "%.1f%%" % (100 * r["precision"]), "%.1f%%" % (100 * r["recall"]), "%.3f" % r["f1"],
                     "%.1f%%" % (100 * r["accuracy"]), r["tp"], r["fp"], r["fn"], r["tn"]])
    out += ["## 1. Detection accuracy at %.0f%%" % args.threshold, "",
            md_table(["Score method", "Precision", "Recall", "F1", "Accuracy", "TP", "FP", "FN", "TN"], rows), "",
            "Precision = flagged pairs that really were copies. Recall = copies that were flagged. "
            "The app's default method is `combined`.", ""]

    # 2. recall by kind of copying
    kinds = sorted({truth[p][1] for p in pairs if labels[p]})
    rows = []
    for k in kinds:
        ps = [p for p in pairs if labels[p] and truth[p][1] == k]
        rows.append([k, len(ps)] + ["%.0f%%" % (100 * sum(scores[m][p] >= args.threshold for p in ps) / len(ps))
                                    for m in METHODS])
    out += ["## 2. Share of copies detected, by type of copying", "",
            md_table(["Type of copy", "Pairs"] + METHODS, rows), ""]

    # 3. threshold sweep
    rows = []
    best = {}
    for thr in range(10, 100, 10):
        row = [thr]
        for m in METHODS:
            f1 = prf(pairs, scores[m], thr, labels)["f1"]
            row.append("%.3f" % f1)
            if f1 > best.get(m, (-1, 0))[0]:
                best[m] = (f1, thr)
        rows.append(row)
    out += ["## 3. F1 score at different thresholds", "", md_table(["Threshold %"] + METHODS, rows), "",
            "Best threshold per method: " + ", ".join("%s: %d%% (F1 %.3f)" % (m, best[m][1], best[m][0]) for m in METHODS),
            ""]

    # 4. speed
    total = sum(times)
    out += ["## 4. Processing speed", "",
            md_table(["Measure", "Value"], [
                ["Documents scanned", len(times)],
                ["Total time", "%.1f s" % total],
                ["Mean time per document", "%.0f ms" % (1000 * statistics.mean(times))],
                ["Median time per document", "%.0f ms" % (1000 * statistics.median(times))],
                ["Slowest document", "%.0f ms" % (1000 * max(times))],
                ["Throughput", "%.1f documents/second" % (len(times) / total)]]), "",
            "Each scan includes text extraction, fingerprinting, TF-IDF, and comparison with every document already "
            "stored, so later documents take longer than earlier ones.", ""]

    # 5. reliability
    print("Running reliability tests ...")
    edge = [("empty file", "empty.txt", b""), ("spaces only", "spaces.txt", b"   \n\n\t  \n"),
            ("random binary", "binary.txt", os.urandom(4096)), ("corrupt PDF", "bad.pdf", b"%PDF-1.4 not really a pdf" + os.urandom(200)),
            ("corrupt Word file", "bad.docx", b"PK\x03\x04garbage" + os.urandom(100)),
            ("3 words only", "tiny.txt", b"just three words"),
            ("2 MB text", "big.txt", (" ".join("word%d" % (i % 500) for i in range(300000))).encode()),
            ("Latin-1 text", "latin1.txt", ("café résumé naïve " * 60).encode("latin-1")),
            ("Unicode text", "unicode.txt", ("Ṡome ünïcode 日本語 текст " * 60).encode("utf-8"))]
    rows, handled = [], 0
    base = len(sids)
    for k, (label, fname, data) in enumerate(edge):
        sid = add_submission(fname, data, base + k)
        db.commit()
        crashed = False
        try:
            from app.worker import ScanWorker
            w = ScanWorker()
            w.db_path = app.config["DATABASE"]
            with contextlib.redirect_stderr(io.StringIO()):      # hide the expected stack traces
                w.drain()
        except Exception:                                 # an exception escaping here would stop the queue
            crashed = True
        r = db.execute("SELECT scan_status, scan_error FROM submissions WHERE id=?", (sid,)).fetchone()
        ok = (not crashed) and r["scan_status"] in ("done", "failed")
        handled += ok
        rows.append([label, r["scan_status"], (r["scan_error"] or "")[:60], "yes" if ok else "NO"])
    check = add_submission("after_edge_cases.txt", docs[0]["bytes"], base + len(edge))
    db.commit()
    w = ScanWorker()
    w.db_path = app.config["DATABASE"]
    with contextlib.redirect_stderr(io.StringIO()):
        w.drain()
    after = db.execute("SELECT scan_status FROM submissions WHERE id=?", (check,)).fetchone()[0]
    out += ["## 5. Reliability with awkward files", "",
            md_table(["Test file", "Result", "Message", "Handled without crashing"], rows), "",
            "%d of %d awkward files were handled cleanly (scanned, or marked failed with a message). "
            "A normal file scanned afterwards finished with status `%s`." % (handled, len(edge), after), ""]

    out += ["## Not measured here", "",
            "Usability needs real users (for example a short questionnaire after a class trial). "
            "Detection accuracy on real student work depends on your own labelled data; use `--dataset` to test it.", ""]

    text = "\n".join(out)
    with open(args.out, "w", encoding="utf-8") as f:
        f.write(text)
    with open("evaluation_pairs.csv", "w", newline="", encoding="utf-8") as f:
        wr = csv.writer(f)
        wr.writerow(["doc_a", "doc_b", "label", "type", "fingerprint", "cosine", "combined"])
        for p in pairs:
            wr.writerow([docs[p[0]]["name"], docs[p[1]]["name"], labels[p], truth[p][1],
                         round(scores["fingerprint"][p], 1), round(scores["cosine"][p], 1), round(scores["combined"][p], 1)])
    db.close()
    shutil.rmtree(work, ignore_errors=True)
    print(text)
    print("\nSaved: %s and evaluation_pairs.csv" % args.out)


if __name__ == "__main__":
    main()
