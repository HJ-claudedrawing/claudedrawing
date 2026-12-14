"""Drawing template discovery and analysis.

    python template.py list                 -> candidate templates (from SolidWorks' own settings)
    python template.py info <tpl.drwdot>    -> sheet size, title-block fields, frame and blocked areas (cached)
    python template.py choose <w> <h>       -> template whose free area holds w x h mm of views

Which templates: preferences 'template' (a path) wins. Otherwise the folders SolidWorks itself uses
for document templates (registry ExtReferences\\Document Template Folders) plus the default drawing
template; names containing 'template_keyword' are preferred.

Frame / title block geometry is not reliably exposed by the API (it lives in blocks), so a blank
copy of the template is printed once and its vector lines are read back. Results are cached in
~/.claude/claudedrawing/templates.json (keyed by path + mtime).
"""
import glob
import hashlib
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import numpy as np
from swconn import G, get_sw, save_as, close, live
import job as jobmod
import pdfout

CACHE = os.path.join(jobmod.PREFS_DIR, "templates.json")
BLANK_DIR = os.path.join(jobmod.PREFS_DIR, "_templates")     # blank prints the layout check subtracts
SIZE_RE = re.compile(r"(?<![A-Z0-9])A([0-4])(?![0-9])", re.I)


def _sw_year(sw):
    return int(str(G(sw, "RevisionNumber")).split(".")[0]) + 1992


def _reg(path, name):
    import winreg
    try:
        k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, path)
        return winreg.QueryValueEx(k, name)[0]
    except OSError:
        return None


def candidates(sw, prefs):
    if prefs.get("template") and str(prefs["template"]).lower() != "auto":
        return [prefs["template"]]
    base = r"Software\SolidWorks\SOLIDWORKS %d" % _sw_year(sw)
    folders = []
    for v in (_reg(base + r"\ExtReferences", "Document Template Folders"), G(sw, "GetSearchFolders", 0)):
        for f in str(v or "").split(";"):
            if f.strip() and os.path.isdir(f.strip()) and f.strip() not in folders:
                folders.append(f.strip())
    default = G(sw, "GetUserPreferenceStringValue", 10)
    files = []
    for f in folders:
        files += glob.glob(os.path.join(f, "*.drwdot")) + glob.glob(os.path.join(f, "*", "*.drwdot"))
    if default and os.path.exists(default):
        files.append(default)
    seen, out = set(), []
    for f in files:
        k = os.path.normcase(os.path.abspath(f))
        if k not in seen:
            seen.add(k)
            out.append(f)
    kw = str(prefs.get("template_keyword") or "")

    def rank(f):
        name = os.path.basename(f)
        custom = not os.path.normcase(f).startswith(os.path.normcase(os.environ.get("ProgramData", "C:\\ProgramData")))
        return (0 if kw and kw in name else 1, 0 if SIZE_RE.search(name) else 1, 0 if custom else 1, name)
    return sorted(out, key=rank)


def _cache():
    try:
        return json.load(open(CACHE, encoding="utf-8"))
    except Exception:
        return {}


def _segments(page, calib):
    segs = []
    for g in page.get_drawings():
        for it in g["items"]:
            if it[0] == "l":
                pts = [it[1], it[2]]
            elif it[0] == "re":
                r = it[1]
                pts = [r.tl, r.tr, r.br, r.bl, r.tl]
            else:
                continue
            for a, b in zip(pts, pts[1:]):
                x1, y1 = pdfout.to_sheet(calib, a.x / pdfout.PT, a.y / pdfout.PT)
                x2, y2 = pdfout.to_sheet(calib, b.x / pdfout.PT, b.y / pdfout.PT)
                segs.append((x1, y1, x2, y2))
    return np.array(segs) if segs else np.zeros((0, 4))


def _clusters(boxes, gap=1.0):
    boxes = [list(b) for b in boxes]
    changed = True
    while changed:
        changed = False
        out = []
        for b in boxes:
            for o in out:
                if b[0] <= o[2] + gap and o[0] <= b[2] + gap and b[1] <= o[3] + gap and o[1] <= b[3] + gap:
                    o[0], o[1], o[2], o[3] = min(o[0], b[0]), min(o[1], b[1]), max(o[2], b[2]), max(o[3], b[3])
                    changed = True
                    break
            else:
                out.append(b)
        boxes = out
    return boxes


def analyse(sw, path):
    """open the template, read fields, print it blank and read frame / blocked areas from the PDF"""
    with live(sw):                                  # note extents as SolidWorks displays them
        return _analyse(sw, path)


def _analyse(sw, path):
    import pymupdf
    d = G(sw, "NewDocument", path, 0, 0, 0)
    if d is None:
        raise RuntimeError("cannot open template %s" % path)
    props = list(G(G(d, "GetCurrentSheet"), "GetProperties2"))
    W, H = props[5] * 1000, props[6] * 1000
    fields, tb_notes = [], []
    v = G(d, "GetFirstView")
    for n in (G(v, "GetNotes") or []):
        try:
            link = G(n, "PropertyLinkedText") or ""
            ext = np.array(G(n, "GetExtent") or [0] * 6) * 1000
            pos = np.array(G(G(n, "GetAnnotation"), "GetPosition")[:2]) * 1000
            m = re.findall(r'\$PRP(SHEET)?:"([^"]+)"', link)
            for sheet_flag, name in m:
                fields.append({"name": name, "source": "model" if sheet_flag else "drawing", "x": round(pos[0], 2), "y": round(pos[1], 2)})
            tb_notes.append([ext[0], ext[1], ext[3], ext[4]])
        except Exception:
            pass
    work = BLANK_DIR                                   # with the settings, not in TEMP: a temp clean-up or another work
    os.makedirs(work, exist_ok=True)                   # folder must not leave the cache pointing at a missing print
    stem = re.sub(r"[^\w.-]+", "_", os.path.splitext(os.path.basename(path))[0])
    stem += "_" + hashlib.sha1(os.path.normcase(os.path.abspath(path)).encode("utf-8")).hexdigest()[:6]   # same name, other folder
    drw = save_as(d, os.path.join(work, stem + "_blank.SLDDRW"))
    close(sw, d)
    pdf = os.path.join(work, stem + "_blank.pdf")
    calib = pdfout.print_pdf(sw, drw, pdf)
    doc = pymupdf.open(pdf)
    page = doc[0]
    S = _segments(page, calib)
    L = np.hypot(S[:, 2] - S[:, 0], S[:, 3] - S[:, 1])
    hor = np.abs(S[:, 3] - S[:, 1]) < 0.3
    ver = np.abs(S[:, 2] - S[:, 0]) < 0.3
    lv = S[ver & (L > 0.8 * H)]                 # frame / sheet-border edges run almost the whole sheet
    lh = S[hor & (L > 0.8 * W)]
    xs = (lv[:, 0] + lv[:, 2]) / 2 if len(lv) else np.array([])
    ys = (lh[:, 1] + lh[:, 3]) / 2 if len(lh) else np.array([])
    left = max([x for x in xs if x < W / 2], default=10.0)
    right = min([x for x in xs if x > W / 2], default=W - 10.0)
    bottom = max([y for y in ys if y < H / 2], default=10.0)
    top = min([y for y in ys if y > H / 2], default=H - 10.0)
    inner = []
    for (x1, y1, x2, y2), l, h_, v_ in zip(S, L, hor, ver):
        if (h_ and l > 0.8 * W) or (v_ and l > 0.8 * H):
            continue
        if min(x1, x2) < left - 0.5 or max(x1, x2) > right + 0.5 or min(y1, y2) < bottom - 0.5 or max(y1, y2) > top + 0.5:
            continue
        inner.append([min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2)])
    labels = []
    for b in page.get_text("dict")["blocks"]:
        x0, y0, x1, y1 = b["bbox"]
        a = pdfout.to_sheet(calib, x0 / pdfout.PT, y1 / pdfout.PT)
        c = pdfout.to_sheet(calib, x1 / pdfout.PT, y0 / pdfout.PT)
        if left <= a[0] <= right and bottom <= a[1] <= top:
            inner.append([a[0], a[1], c[0], c[1]])
        for ln in b.get("lines", []):
            for sp in ln.get("spans", []):
                t = sp.get("text", "").strip()
                if not t:
                    continue
                sx0, sy0, sx1, sy1 = sp["bbox"]
                p = pdfout.to_sheet(calib, sx0 / pdfout.PT, sy1 / pdfout.PT)
                q = pdfout.to_sheet(calib, sx1 / pdfout.PT, sy0 / pdfout.PT)
                labels.append({"text": t, "box": [round(p[0], 2), round(p[1], 2), round(q[0], 2), round(q[1], 2)]})
    inner += tb_notes
    clusters = []
    for r in _clusters(inner, gap=1.5):
        w, h = r[2] - r[0], r[3] - r[1]
        touches = r[0] - left < 1 or right - r[2] < 1 or r[1] - bottom < 1 or top - r[3] < 1
        if w * h < 30 and touches:          # centring ticks on the frame
            continue
        clusters.append([round(x, 2) for x in r])
    title = max((b for b in clusters if right - b[2] < 2 and b[1] - bottom < 2), key=lambda b: (b[2] - b[0]) * (b[3] - b[1]), default=None)
    # a title block is usually a staircase, not a rectangle: split each cluster touching the bottom edge
    # into vertical strips whose top is the highest horizontal line over that strip
    blocked = []
    hseg = [s for s, h_ in zip(S, hor) if h_]
    for b in clusters:
        if b[1] - bottom > 2:
            blocked.append(b)
            continue
        hs = [s for s in hseg if abs(s[2] - s[0]) >= 5 and b[0] - 0.5 <= min(s[0], s[2]) and max(s[0], s[2]) <= b[2] + 0.5
              and b[1] - 0.5 <= s[1] <= b[3] + 0.5]
        xs = sorted(set([b[0], b[2]] + [round(min(s[0], s[2]), 1) for s in hs] + [round(max(s[0], s[2]), 1) for s in hs]))
        strips = []
        for x0, x1 in zip(xs, xs[1:]):
            xm = (x0 + x1) / 2
            tops = [s[1] for s in hs if min(s[0], s[2]) - 0.05 <= xm <= max(s[0], s[2]) + 0.05]
            t = max(tops) if tops else b[3]
            if strips and abs(strips[-1][3] - t) < 0.3:
                strips[-1][2] = x1
            else:
                strips.append([x0, b[1], x1, t])
        blocked += [[round(v, 2) for v in s] for s in strips] or [b]
    doc.close()
    return {"path": path, "mtime": os.path.getmtime(path), "sheet": [round(W, 2), round(H, 2)], "paper": calib["paper"],
            "frame": [round(left, 2), round(bottom, 2), round(right, 2), round(top, 2)], "title_block": title,
            "blocked": blocked, "fields": fields, "labels": labels, "blank_pdf": pdf}


def info(sw, path, refresh=False):
    c = _cache()
    k = os.path.normcase(os.path.abspath(path))
    if not refresh and k in c and abs(c[k]["mtime"] - os.path.getmtime(path)) < 1 and blank_ok(c[k]):
        return c[k]
    r = analyse(sw, path)
    c[k] = r
    os.makedirs(os.path.dirname(CACHE), exist_ok=True)
    json.dump(c, open(CACHE, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return r


def blank_ok(t):
    """the cached record's blank print is still there and readable (it lived in TEMP before 2026-12-14)"""
    p = t.get("blank_pdf") or ""
    if not os.path.isfile(p):
        return False
    try:
        return bool(pdfout.read_meta(p))
    except Exception:
        return False


def size_hint(path):
    m = SIZE_RE.search(os.path.basename(path))
    return "A" + m.group(1) if m else None


def free_box(t):
    """largest view area: frame minus the title block, as (x0, y0, x1, y1). Other blocked boxes are
    returned by info()['blocked'] and must also be avoided."""
    x0, y0, x1, y1 = t["frame"]
    return [x0 + 3, y0 + 3, x1 - 3, y1 - 3]


def choose(sw, prefs, need_w=0, need_h=0):
    """smallest preferred template whose frame (minus title block height on one side) holds need_w x need_h"""
    cands = candidates(sw, prefs)
    order = [str(s).upper() for s in prefs.get("sheet_order", ["A3", "A2", "A1", "A0"])]
    kw = str(prefs.get("template_keyword") or "")
    pool = [c for c in cands if kw and kw in os.path.basename(c)] or cands
    sized = [(order.index(size_hint(c)) if size_hint(c) in order else 99, c) for c in pool]
    sized.sort()
    for _, c in sized:
        t = info(sw, c)
        x0, y0, x1, y1 = t["frame"]
        tb = t["title_block"] or [x1, y0, x1, y0]
        usable_h = (y1 - y0) - (tb[3] - y0) * 0.0
        if (x1 - x0) >= need_w and usable_h >= need_h:
            return c, t
    c = sized[-1][1]
    return c, info(sw, c)


if __name__ == "__main__":
    sw, pid = get_sw()
    prefs = jobmod.load_prefs()
    cmd = sys.argv[1] if len(sys.argv) > 1 else "list"
    if cmd == "list":
        for c in candidates(sw, prefs):
            print(size_hint(c) or "--", c)
    elif cmd == "info":
        print(json.dumps(info(sw, sys.argv[2], refresh="--refresh" in sys.argv), ensure_ascii=False, indent=1))
    elif cmd == "choose":
        c, t = choose(sw, prefs, float(sys.argv[2]), float(sys.argv[3]))
        print(c)
        print(json.dumps(t, ensure_ascii=False, indent=1))
