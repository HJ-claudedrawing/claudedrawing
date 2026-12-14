"""Layout lint on the printed PDF: overlapping text, lines through text, annotations in the title block.

    python check.py <drawing.pdf> [--png out.png]

Template content (frame, title-block labels) is removed first by comparing with the blank template
print made by template.py. Every page (sheet) is checked. Reports in sheet mm with the sheet number;
--png writes a picture per page with the problems boxed in red.
"""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import numpy as np
import pdfout
import template as tplmod


def _spans(page, c):
    out = []
    for b in page.get_text("dict")["blocks"]:
        for ln in b.get("lines", []):
            for sp in ln.get("spans", []):
                t = sp.get("text", "").strip()
                if not t:
                    continue
                x0, y0, x1, y1 = sp["bbox"]
                a = pdfout.to_sheet(c, x0 / pdfout.PT, y1 / pdfout.PT)
                q = pdfout.to_sheet(c, x1 / pdfout.PT, y0 / pdfout.PT)
                out.append({"text": t, "box": [a[0], a[1], q[0], q[1]]})
    return out


def _segs(page, c):
    S = []
    for g in page.get_drawings():
        for it in g["items"]:
            if it[0] == "l":
                pts = [it[1], it[2]]
            elif it[0] == "re":
                r = it[1]
                pts = [r.tl, r.tr, r.br, r.bl, r.tl]
            elif it[0] == "c":
                pts = [it[1], it[4]]
            else:
                continue
            for a, b in zip(pts, pts[1:]):
                p = pdfout.to_sheet(c, a.x / pdfout.PT, a.y / pdfout.PT)
                q = pdfout.to_sheet(c, b.x / pdfout.PT, b.y / pdfout.PT)
                S.append((p[0], p[1], q[0], q[1]))
    return np.array(S) if S else np.zeros((0, 4))


def _shrink(b, d):
    return [b[0] + d, b[1] + d, b[2] - d, b[3] - d]


def _overlap(a, b):
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    return w * h if w > 0 and h > 0 else 0.0


def _crosses(seg, box):
    """Liang-Barsky: does the segment pass through the box interior?"""
    x0, y0, x1, y1 = seg
    dx, dy = x1 - x0, y1 - y0
    p = [-dx, dx, -dy, dy]
    q = [x0 - box[0], box[2] - x0, y0 - box[1], box[3] - y0]
    u0, u1 = 0.0, 1.0
    for pi, qi in zip(p, q):
        if abs(pi) < 1e-12:
            if qi < 0:
                return False
        else:
            t = qi / pi
            if pi < 0:
                u0 = max(u0, t)
            else:
                u1 = min(u1, t)
    return u0 < u1 - 1e-9


def _crosses_many(S, box):
    """_crosses for every row of S (n x 4) against one box, as a bool array (same arithmetic, in numpy)"""
    if not len(S):
        return np.zeros(0, bool)
    x0, y0, x1, y1 = S[:, 0], S[:, 1], S[:, 2], S[:, 3]
    dx, dy = x1 - x0, y1 - y0
    u0, u1 = np.zeros(len(S)), np.ones(len(S))
    ok = np.ones(len(S), bool)
    with np.errstate(divide="ignore", invalid="ignore"):
        for p, q in zip((-dx, dx, -dy, dy), (x0 - box[0], box[2] - x0, y0 - box[1], box[3] - y0)):
            par = np.abs(p) < 1e-12
            ok &= ~(par & (q < 0))
            t = q / np.where(par, 1.0, p)
            u0 = np.where(~par & (p < 0), np.maximum(u0, t), u0)
            u1 = np.where(~par & (p >= 0), np.minimum(u1, t), u1)
    return ok & (u0 < u1 - 1e-9)


def template_for(c, spans=()):
    """The blank-template record for a printed drawing: the template recorded at build time (the calibration's
    'template'). Older PDFs carry none: then the cached template of that sheet size whose blank print has the
    most title-block words in common with the drawing (Korean and English A1 have the same size; subtracting
    the wrong blank would report its title-block text as problems or hide real intrusions)."""
    same = [t for t in tplmod._cache().values() if abs(t["sheet"][0] - c["sheet"][0]) < 0.5
            and abs(t["sheet"][1] - c["sheet"][1]) < 0.5 and os.path.exists(t.get("blank_pdf", ""))]
    want = c.get("template")
    if want:
        k = os.path.normcase(os.path.abspath(want))
        hit = [t for t in same if os.path.normcase(os.path.abspath(t["path"])) == k]
        if hit:
            return hit[0]
        print("!! layout check: the drawing's template %s has no blank print in the template cache "
              "(python template.py info <template> --refresh)" % want)
        return None                                       # never subtract another template's blank: lint() reports it
    if len(same) > 1:
        words = {s["text"] for s in spans}
        same.sort(key=lambda t: -len(words & {lb["text"] for lb in t.get("labels", [])}))
    return same[0] if same else None


def lint(pdf):
    """layout issues of every page; each issue has 'page' (0-based, = sheet index)"""
    import pymupdf
    c = pdfout.read_meta(pdf)
    if not c:
        raise SystemExit("no calibration in %s (print it with pdfout.py)" % pdf)
    doc = pymupdf.open(pdf)
    tinfo, blank = None, None
    issues = []
    for pno in range(doc.page_count):
        page = doc[pno]
        for a in list(page.annots() or []):              # comments (CNC circles, user markup) are not drawing content
            page.delete_annot(a)
        spans = _spans(page, c)
        segs = _segs(page, c)
        if pno == 0:                                     # every sheet carries the same template
            tinfo = template_for(c, spans)
            if not tinfo:                                # without the blank every title-block line and word would be
                doc.close()                              # reported (6295 'issues' on 2026-12-07): one clear failure instead
                return [{"kind": "no-template-blank", "page": 0, "box": [0.0, 0.0, 0.0, 0.0],
                         "texts": ["template blank print missing: python template.py info \"%s\" --refresh" % (c.get("template") or "<template>")]}], c
            if tinfo:
                bc = pdfout.read_meta(tinfo["blank_pdf"])
                bp = pymupdf.open(tinfo["blank_pdf"])[0]
                bseg = _segs(bp, bc)
                key = lambda s: tuple(np.round(s, 0))
                blank = (_spans(bp, bc), set(key(s) for s in bseg) | set(key((s[2], s[3], s[0], s[1])) for s in bseg), key)
        found = _lint_page(spans, segs, tinfo, blank)
        for it in found:
            it["page"] = pno
        issues += found
    doc.close()
    return issues, c


def _lint_page(spans, segs, tinfo, blank):
    if blank:                                            # template content
        bsp, tset, key = blank
        segs = np.array([s for s in segs if key(s) not in tset]) if len(segs) else segs
        spans = [s for s in spans if not any(s["text"] == b["text"] and _overlap(s["box"], b["box"]) > 0 for b in bsp)]
    fields = [(f["x"], f["y"]) for f in (tinfo or {}).get("fields", [])]
    blocked = (tinfo or {}).get("blocked", [])
    frame = (tinfo or {}).get("frame")
    issues = []
    # text vs text (every pair; one row of the pair table at a time)
    if spans:
        B = np.array([_shrink(s["box"], 0.3) for s in spans])
        for i in range(len(spans)):
            w = np.minimum(B[i, 2], B[i + 1:, 2]) - np.maximum(B[i, 0], B[i + 1:, 0])
            h = np.minimum(B[i, 3], B[i + 1:, 3]) - np.maximum(B[i, 1], B[i + 1:, 1])
            ov = np.where((w > 0) & (h > 0), w * h, 0.0)
            for j in np.nonzero(ov > 0.5)[0] + i + 1:
                a, b = spans[i], spans[j]
                issues.append({"kind": "text-text", "texts": [a["text"], b["text"]], "box": _union(a["box"], b["box"]),
                               "suggest": _free_shift(b["box"], segs, spans, frame, blocked, skip=(i, j))})
    # lines through text (all segments against one text box at a time)
    if len(segs):
        L = np.hypot(segs[:, 2] - segs[:, 0], segs[:, 3] - segs[:, 1])
        gx0, gx1 = np.minimum(segs[:, 0], segs[:, 2]), np.maximum(segs[:, 0], segs[:, 2])
        gy0, gy1 = np.minimum(segs[:, 1], segs[:, 3]), np.maximum(segs[:, 1], segs[:, 3])
        for s in spans:
            bx = s["box"]
            h = bx[3] - bx[1]
            inner = [bx[0] + 0.4, bx[1] + 0.3 * h, bx[2] - 0.4, bx[3] - 0.3 * h]
            if inner[2] <= inner[0] or inner[3] <= inner[1]:
                continue
            grow = [bx[0] - 1, bx[1] - 1, bx[2] + 1, bx[3] + 1]
            glyph = (grow[0] <= gx0) & (gx1 <= grow[2]) & (grow[1] <= gy0) & (gy1 <= grow[3]) & (L < 2.5 * h)
            hits = int(np.count_nonzero(~glyph & _crosses_many(segs, inner)))   # glyph: strokes of drawn symbols (⌴, ↧, Ø ...)
            if hits:
                issues.append({"kind": "line-through-text", "texts": [s["text"]], "lines": hits, "box": bx,
                               "suggest": _free_shift(bx, segs, spans, frame, blocked, skip=(spans.index(s),))})
    # annotations inside title block / revision table / outside the frame
    for s in spans:
        cx, cy = (s["box"][0] + s["box"][2]) / 2, (s["box"][1] + s["box"][3]) / 2
        near_field = any(abs(cx - fx) < 12 and abs(cy - fy) < 4 for fx, fy in fields) or \
            bool(re.match(r"^\d+(\.\d+)?\s*:\s*\d+(\.\d+)?$", s["text"]))        # the scale written into the title block
        for b in blocked:
            if _overlap(s["box"], b) > 0.5 and not near_field:     # also text wholly inside a box (checked on 30 real PDFs:
                                                                   # only the scale, which near_field already allows)
                issues.append({"kind": "text-on-template-box", "texts": [s["text"]], "box": s["box"]})
                break
        if frame and not _inside(s["box"], [frame[0] - 0.5, frame[1] - 0.5, frame[2] + 0.5, frame[3] + 0.5]):
            issues.append({"kind": "text-outside-frame", "texts": [s["text"]], "box": s["box"]})
    if len(segs) and blocked:
        hit = np.zeros(len(segs), bool)
        for b in blocked:
            hit |= _crosses_many(segs, _shrink(b, 0.8))
        for g in segs[hit]:                               # one issue per segment, in drawing order
            issues.append({"kind": "line-into-template-box", "texts": [], "box": [min(g[0], g[2]), min(g[1], g[3]), max(g[0], g[2]), max(g[1], g[3])]})
    for it in issues:
        it["box"] = [round(float(x), 1) for x in it["box"]]
    return issues


def _union(a, b):
    return [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]


def _inside(a, b):
    return a[0] >= b[0] and a[1] >= b[1] and a[2] <= b[2] and a[3] <= b[3]


SHIFTS = [(0, 3), (0, -3), (3, 0), (-3, 0), (0, 6), (0, -6), (6, 0), (-6, 0), (0, 9), (0, -9), (9, 0), (-9, 0),
          (6, 6), (-6, 6), (6, -6), (-6, -6)]


def _free_shift(box, segs, spans, frame, blocked, skip=()):
    """the smallest move (dx, dy) in sheet mm that puts this text box clear of every line, every other text,
    the template boxes and the frame edge, or None. A hint for the build script, never applied automatically
    (SolidWorks recentres linear-dimension text, and a move can create a new overlap the next check reports)."""
    others = [_shrink(t["box"], 0.3) for k, t in enumerate(spans) if k not in skip]
    for dx, dy in SHIFTS:
        b = [box[0] + dx, box[1] + dy, box[2] + dx, box[3] + dy]
        if frame and not _inside(b, frame):
            continue
        if any(_overlap(b, q) > 0 for q in blocked):
            continue
        if any(_overlap(_shrink(b, 0.3), q) > 0 for q in others):
            continue
        h = b[3] - b[1]
        inner = [b[0] + 0.4, b[1] + 0.3 * h, b[2] - 0.4, b[3] - 0.3 * h]
        if len(segs) and inner[2] > inner[0] and inner[3] > inner[1]:
            if np.count_nonzero(_crosses_many(segs, [inner[0] - 0.6, inner[1] - 0.6, inner[2] + 0.6, inner[3] + 0.6])):
                continue
        return [dx, dy]
    return None


def _num(x):
    return ("%.3f" % float(x)).rstrip("0").rstrip(".")


def attach_sources(issues, records):
    """name the build-script call behind each issue: the record (build_records.json) whose text holds the issue's
    words and whose requested position `at` is nearest; plus the `at` that the suggested move gives"""
    for it in issues:
        if not it.get("texts"):
            continue
        cx, cy = (it["box"][0] + it["box"][2]) / 2, (it["box"][1] + it["box"][3]) / 2
        best = None
        for r in records or []:
            if not r.get("at"):
                continue
            words = " ".join(str(r.get(k) or "") for k in ("label", "text", "prefix", "suffix", "below"))
            if r.get("value") is not None:
                words += " " + _num(r["value"])
            nums = [w for w in re.findall(r"\d+(?:\.\d+)?", words)]
            if not any(t.strip() and (t.strip() in words or any(n in re.findall(r"\d+(?:\.\d+)?", t) for n in nums))
                       for t in it["texts"]):
                continue
            d = float(np.hypot(r["at"][0] - cx, r["at"][1] - cy))
            if d < 40 and (best is None or d < best[0]):
                best = (d, r)
        if best:
            r = best[1]
            it["source"] = {"label": r.get("label"), "view": r.get("view"), "at": r.get("at")}
            if it.get("suggest"):
                it["source"]["at_suggest"] = [round(r["at"][0] + it["suggest"][0], 1), round(r["at"][1] + it["suggest"][1], 1)]
    return issues


def describe(it):
    """one line per issue for the finalize summary"""
    s = "%-22s %-30s sheet %d box %s" % (it["kind"], " | ".join(it.get("texts") or [])[:30], it.get("page", 0) + 1, it["box"])
    if it.get("source"):
        s += "  <- %s (%s, at %s)" % (it["source"]["label"], it["source"]["view"], it["source"]["at"])
    if it.get("suggest"):
        s += "  free if moved %+g,%+g mm" % tuple(it["suggest"])
        if it.get("source", {}).get("at_suggest"):
            s += " (at=%s)" % (tuple(it["source"]["at_suggest"]),)
    elif it["kind"] in ("text-text", "line-through-text"):
        s += "  no free spot within 9 mm: move further or change the view layout"
    return s


def picture(pdf, issues, png, dpi=110):
    """issues boxed in red: page 1 -> png, page k > 1 -> <png stem>_k.png; returns the files written"""
    import pymupdf
    c = pdfout.read_meta(pdf)
    doc = pymupdf.open(pdf)
    out = []
    for pno in sorted({it.get("page", 0) for it in issues} | {0}):
        page = doc[pno]
        for it in issues:
            if it.get("page", 0) != pno:
                continue
            b = it["box"]
            ax, ay = pdfout.to_page(c, b[0] - 1, b[3] + 1)
            bx, by = pdfout.to_page(c, b[2] + 1, b[1] - 1)
            page.draw_rect(pymupdf.Rect(ax * pdfout.PT, ay * pdfout.PT, bx * pdfout.PT, by * pdfout.PT), color=(1, 0, 0), width=1.2)
        f = png if pno == 0 else "%s_%d%s" % (os.path.splitext(png)[0], pno + 1, os.path.splitext(png)[1])
        page.get_pixmap(dpi=dpi).save(f)
        out.append(f)
    doc.close()
    return out


if __name__ == "__main__":
    issues, c = lint(sys.argv[1])
    for it in issues:
        print("%-22s %-40s at sheet %d %s%s" % (it["kind"], " | ".join(it["texts"])[:40], it.get("page", 0) + 1, it["box"],
                                                 "  (%d lines)" % it["lines"] if it.get("lines") else ""))
    print("layout issues:", len(issues))
    if "--png" in sys.argv:
        print(picture(sys.argv[1], issues, sys.argv[sys.argv.index("--png") + 1]))
