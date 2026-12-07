"""Text-based plagiarism detection engine.

Pipeline:  file -> text -> tokens -> k-gram hashes -> winnowed fingerprints
Comparison uses the fingerprint overlap (see worker.scan_submission); this module
also produces the side-by-side highlighting for the report screens.

* Prose (txt/pdf/docx/...): lower-cased words, k-gram of `k_prose` words.
* Source code: comments are ignored, identifiers -> ID and numbers -> NUM so
  renaming variables does not hide copying; k-gram of `k_code` tokens.
"""
import re
from hashlib import blake2b

CODE_EXT = {"py", "java", "c", "cpp", "h", "hpp", "js", "ts", "cs", "go", "rs",
            "php", "rb", "sql", "sh", "css", "html"}

COMMENTS = {}
_hash = re.compile(r"#[^\n]*")
_c = re.compile(r"//[^\n]*|/\*.*?\*/", re.S)
for _e in ("py", "sh", "rb"):
    COMMENTS[_e] = _hash
for _e in ("java", "c", "cpp", "h", "hpp", "js", "ts", "cs", "go", "rs", "php", "css"):
    COMMENTS[_e] = _c
COMMENTS["sql"] = re.compile(r"--[^\n]*")
COMMENTS["html"] = re.compile(r"<!--.*?-->", re.S)

_PY = set("""
and as assert async await break class continue def del elif else except finally for from global if import in is
lambda nonlocal not or pass raise return try while with yield None True False self cls
""".split())
_CLIKE = set("""
abstract boolean break byte case catch char class const continue default do double else enum extends final finally
float for goto if implements import instanceof int interface long native new null package private protected public
return short static super switch synchronized this throw throws transient true false try void volatile while var let
function typeof struct union typedef sizeof unsigned signed extern register using namespace include delete
""".split())
_SQL = set("""
select insert update delete create table where join from into values set and or not null order by group having
limit as on inner left right outer distinct union drop alter index primary key foreign references
""".split())
KEYWORDS = {"py": _PY, "sh": _PY, "rb": _PY, "sql": _SQL}


def keywords_for(ext):
    return KEYWORDS.get(ext, _CLIKE)

WORD_RE = re.compile(r"[^\W_]+(?:'[^\W_]+)?")
CODE_RE = re.compile(r"[^\W\d]\w*|\d+(?:\.\d+)?|\S")


def file_ext(name):
    return name.rsplit(".", 1)[-1].lower() if "." in name else ""


# ------------------------------------------------------------------ extraction
def extract_text(path, filename=None):
    ext = file_ext(filename or path)
    if ext == "pdf":
        from pypdf import PdfReader
        reader = PdfReader(path)
        if reader.is_encrypted:
            try:
                reader.decrypt("")
            except Exception:
                pass
        text = "\n".join((p.extract_text() or "") for p in reader.pages)
    elif ext == "docx":
        import docx
        d = docx.Document(path)
        parts = [p.text for p in d.paragraphs]
        for t in d.tables:
            for row in t.rows:
                parts.append(" ".join(c.text for c in row.cells))
        text = "\n".join(parts)
    else:
        with open(path, "rb") as f:
            raw = f.read()
        text = raw.decode("utf-8", errors="replace")
        if text.startswith("\ufeff"):
            text = text[1:]
    return text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")


# ------------------------------------------------------------------ tokens
def tokenize(text, ext):
    """Return [(normalised_token, start, end)]."""
    code = ext in CODE_EXT
    spans = []
    if code and ext in COMMENTS:
        spans = [(m.start(), m.end()) for m in COMMENTS[ext].finditer(text)]
    rx = CODE_RE if code else WORD_RE
    kw = keywords_for(ext) if code else None
    toks, ci = [], 0
    for m in rx.finditer(text):
        s = m.start()
        if spans:
            while ci < len(spans) and spans[ci][1] <= s:
                ci += 1
            if ci < len(spans) and spans[ci][0] <= s:
                continue
        t = m.group(0)
        if code:
            c = t[0]
            if c.isdigit():
                norm = "NUM"
            elif c.isalpha() or c == "_":
                norm = t if t in kw else "ID"
            else:
                norm = t
        else:
            norm = t.lower()
        toks.append((norm, s, m.end()))
    return toks


def _h(gram):
    return int.from_bytes(blake2b(gram.encode("utf-8"), digest_size=6).digest(), "big")


def gram_hashes(norms, k):
    if len(norms) < k:
        return []
    return [_h(" ".join(norms[i:i + k])) for i in range(len(norms) - k + 1)]


def winnow(hashes, w):
    if not hashes:
        return set()
    if len(hashes) <= w:
        return {min(hashes)}
    return {min(hashes[i:i + w]) for i in range(len(hashes) - w + 1)}


def k_for(ext, settings):
    return int(settings["k_code"] if ext in CODE_EXT else settings["k_prose"])


def analyze(text, ext, settings):
    """-> (token_count, fingerprint set)"""
    toks = tokenize(text, ext)
    hs = gram_hashes([t[0] for t in toks], k_for(ext, settings))
    return len(toks), winnow(hs, int(settings["window"]))


# ------------------------------------------------------------------ highlighting
def _ranges(toks, hs, k, common):
    cov = [False] * len(toks)
    for i, hv in enumerate(hs):
        if hv in common:
            for j in range(i, i + k):
                cov[j] = True
    ranges, start = [], None
    for i, c in enumerate(cov):
        if c and start is None:
            start = i
        elif not c and start is not None:
            ranges.append((toks[start][1], toks[i - 1][2]))
            start = None
    if start is not None:
        ranges.append((toks[start][1], toks[-1][2]))
    pct = 100.0 * sum(cov) / len(toks) if toks else 0.0
    return ranges, pct


def render_lines(text, ranges, limit=4000):
    lines, pos, ri = [], 0, 0
    for n, raw in enumerate(text.split("\n"), 1):
        if n > limit:
            lines.append({"no": "…", "segs": [("… document truncated …", False)], "hit": False})
            break
        ls, le = pos, pos + len(raw)
        pos = le + 1
        while ri < len(ranges) and ranges[ri][1] <= ls:
            ri += 1
        segs, cur, marked, j = [], ls, 0, ri
        while j < len(ranges) and ranges[j][0] < le:
            s, e = max(ranges[j][0], ls), min(ranges[j][1], le)
            if e > s:
                if s > cur:
                    segs.append((text[cur:s], False))
                seg = text[s:e]
                segs.append((seg, True))
                marked += len(seg.strip())
                cur = e
            j += 1
        if cur < le:
            segs.append((text[cur:le], False))
        if not segs:
            segs = [("", False)]
        body = len(raw.strip())
        lines.append({"no": n, "segs": segs, "hit": body > 0 and marked / body >= 0.6})
    return lines


def highlight_pair(text_a, ext_a, text_b, ext_b, settings):
    k = k_for(ext_a, settings)
    ta, tb = tokenize(text_a, ext_a), tokenize(text_b, ext_b)
    ha = gram_hashes([t[0] for t in ta], k)
    hb = gram_hashes([t[0] for t in tb], k)
    common = set(ha) & set(hb)
    ra, ca = _ranges(ta, ha, k, common)
    rb, cb = _ranges(tb, hb, k, common)
    return {"a": render_lines(text_a, ra), "b": render_lines(text_b, rb), "cov_a": ca, "cov_b": cb}


# ------------------------------------------------------------------ TF-IDF cosine similarity
import math
from collections import Counter

STOP = set("a an the and or but if of to in on at by for with from as is are was were be been it its this "
           "that these those i you he she we they not no so than then there their which who whom".split())


def terms(text, ext):
    """Term counts for TF-IDF: words for prose, 4-token shingles for source code."""
    norms = [t[0] for t in tokenize(text, ext)]
    if ext in CODE_EXT:
        n = 4
        return Counter(" ".join(norms[i:i + n]) for i in range(len(norms) - n + 1))
    return Counter(w for w in norms if len(w) > 1 and w not in STOP)


def tfidf_cosines(a, docs, min_terms=10):
    """Cosine similarity of document `a` (Counter) with every (key, term-dict) in `docs`.

    TF  = 1 + log(count)            (sub-linear term frequency)
    IDF = log((N + 1) / (df + 1)) + 1, computed over the stored documents plus `a`
    Returns {key: cosine in 0..1}.
    """
    if len(a) < min_terms:
        return {}
    n = len(docs) + 1
    df = Counter(a.keys())
    for _, d in docs:
        df.update(d.keys())
    idf = {t: math.log((n + 1) / (c + 1)) + 1 for t, c in df.items()}
    wa = {t: (1 + math.log(c)) * idf[t] for t, c in a.items()}
    na = math.sqrt(sum(w * w for w in wa.values()))
    out = {}
    if not na:
        return out
    for key, d in docs:
        if len(d) < min_terms:
            continue
        dot = nb = 0.0
        for t, c in d.items():
            w = (1 + math.log(c)) * idf[t]
            nb += w * w
            wt = wa.get(t)
            if wt:
                dot += wt * w
        out[key] = dot / (na * math.sqrt(nb)) if nb else 0.0
    return out


def combine(method, fp, cos):
    """Final similarity % from the fingerprint overlap and the TF-IDF cosine (both in %)."""
    cos = 0.0 if cos is None else cos
    fp = 0.0 if fp is None else fp
    if method == "fingerprint":
        return fp
    if method == "cosine":
        return cos
    if method == "highest":
        return max(fp, cos)
    return (fp + cos) / 2.0           # "combined"
