"""Read the user's markup on a returned drawing PDF and find what each mark points at.

    python markup.py <annotated.pdf> [--drawing X.SLDDRW] [--ref original.pdf] [--out markup.json]

Supported marks (any PDF viewer: Acrobat, Edge, Foxit, Xodo, ...): circle / ellipse, rectangle,
pen (ink), polygon, cloud -> a REGION; sticky note, text box, callout -> a COMMENT. A comment typed
into a shape's own pop-up belongs to that shape; a separate comment is attached to the nearest region
(or becomes its own small region when nothing is near). Marks made by claudedrawing (red CNC circles)
are ignored. Handwriting on a scan is NOT supported: the PDF must carry the marks as vector data.

Flattened marks: Edge / Chrome save pen strokes INTO the page (filled paths, no annotation) and drop our
calibration metadata. Then the original claudedrawing PDF is found among earlier jobs (or given with
--ref); coloured paths the original does not have become regions, new words become comments.

For each region the output lists the drawing annotations (dims, notes, datum tags) whose box touches
it and the model edges of each view that fall inside it, so the edit can be limited to them.
Every page is read; a region has 'page' (0-based = sheet index) and only meets that sheet's annotations.
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import numpy as np
import pdfout

REGION_TYPES = {"Circle", "Square", "Ink", "Polygon", "PolyLine", "Highlight", "Underline", "StrikeOut", "Squiggly", "Line"}
COMMENT_TYPES = {"Text", "FreeText", "Caret", "Stamp"}


def _saturated(col):
    """a real colour (red pen, blue marker), not black / grey line work"""
    return col is not None and len(col) == 3 and max(col) - min(col) > 0.3


def _wordset(page):
    """words with their rounded position: two versions of one drawing differ where something moved"""
    return {(w[4], round(w[0]), round(w[1])) for w in page.get_text("words")}


def find_reference(pdf):
    """The claudedrawing PDF that a re-saved copy came from. Saving from Edge / Chrome (PDFium) drops our
    calibration metadata, so the copy is matched to the PDFs of earlier jobs by page size and placed words."""
    import glob
    import pymupdf
    import job as jobmod
    doc = pymupdf.open(pdf)
    pg = doc[0]
    size = (round(pg.rect.width), round(pg.rect.height))
    words = _wordset(pg)
    doc.close()
    best, bs, key = None, 0.0, (0.0, 0.0)
    for jf in [f for r in jobmod.work_roots() for f in glob.glob(os.path.join(r, "*", "job.json"))]:
        try:
            cand = json.load(open(jf, encoding="utf-8")).get("pdf")
        except Exception:
            continue
        if not cand or not os.path.exists(cand) or os.path.abspath(cand) == os.path.abspath(pdf) or not pdfout.read_meta(cand):
            continue
        d = pymupdf.open(cand)
        p = d[0]
        if (round(p.rect.width), round(p.rect.height)) == size:
            w2 = _wordset(p)
            score = len(words & w2) / max(len(words | w2), 1)  # placed words in common (v1 vs v2 differ where things moved)
            k = (round(score, 4), os.path.getmtime(cand))       # a tie (same drawing printed twice): the newest
            if k > key:
                best, bs, key = cand, score, k
        d.close()
    return (best, round(bs, 3)) if best and bs > 0.8 else (None, round(bs, 3))


def _content(path):
    """(doc without its annotations, {page: our own mark boxes}). get_drawings() / get_text() also return
    what annotations draw, so a real circle annotation or our CNC circle would look like flattened ink;
    the annotations are removed from this in-memory copy only."""
    import pymupdf
    doc = pymupdf.open(path)
    own = {}
    for pno in range(doc.page_count):
        page = doc[pno]
        own[pno] = []
        for a in list(page.annots() or []):
            if ((a.info or {}).get("title") or "") == "claudedrawing":
                own[pno].append(pymupdf.Rect(a.rect) + (-2, -2, 2, 2))     # our red CNC / MDL circles and labels
            page.delete_annot(a)
    return doc, own


def flat_marks(page, ref_page=None, own=(), grow=3.0):
    """User ink that the viewer FLATTENED into the page (Edge / Chrome pen + 'save' turns each stroke into
    a filled path and keeps no annotation). Coloured paths of the page content that the original page
    does not have become regions; strokes that touch are merged (a circle drawn in two strokes, a circle
    plus an arrow). Our own red circles, flattened by the same save, lie inside `own` (the original's
    claudedrawing annotation boxes) and are skipped."""
    import pymupdf
    known = set()
    if ref_page is not None:
        for x in ref_page.get_drawings():
            if _saturated(x.get("color")) or _saturated(x.get("fill")):
                known.add(tuple(round(v) for v in x["rect"]))
    boxes = []
    for x in page.get_drawings():
        col = x.get("color") if _saturated(x.get("color")) else (x.get("fill") if _saturated(x.get("fill")) else None)
        if col is None:
            continue
        r = pymupdf.Rect(x["rect"])
        if tuple(round(v) for v in r) in known or any(o.contains(r) for o in own):
            continue
        boxes.append([r.x0, r.y0, r.x1, r.y1])
    merged = True
    while merged:
        merged = False
        for i in range(len(boxes)):
            for j in range(i + 1, len(boxes)):
                a, b = boxes[i], boxes[j]
                if a[0] <= b[2] + grow and b[0] <= a[2] + grow and a[1] <= b[3] + grow and b[1] <= a[3] + grow:
                    boxes[i] = [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]
                    del boxes[j]
                    merged = True
                    break
            if merged:
                break
    return [pymupdf.Rect(b) for b in boxes]


def flat_text(page, ref_page, own=()):
    """words typed on the page and flattened (not in the original): [(text, Rect)] per line"""
    import pymupdf
    if ref_page is None:
        return []
    have = _wordset(ref_page)
    lines = {}
    for w in page.get_text("words"):
        mid = pymupdf.Point((w[0] + w[2]) / 2, (w[1] + w[3]) / 2)       # baked label glyphs overhang the box
        if (w[4], round(w[0]), round(w[1])) in have or any(o.contains(mid) for o in own):
            continue
        lines.setdefault((w[5], w[6]), []).append(w)
    out = []
    for ws in lines.values():
        r = pymupdf.Rect(ws[0][:4])
        for w in ws[1:]:
            r |= pymupdf.Rect(w[:4])
        out.append((" ".join(w[4] for w in ws), r))
    return out


def read_marks(pdf, calib=None, ref=None):
    """regions and comments of the user's marks, in sheet mm. `ref` = the original claudedrawing PDF (found
    automatically when the marked copy lost our metadata)."""
    import pymupdf
    c = calib or pdfout.read_meta(pdf)
    if ref is None and not c:
        ref, score = find_reference(pdf)
        if ref:
            print("calibration from the original PDF %s (placed-word match %.3f)" % (ref, score))
    if ref and not c:
        c = pdfout.read_meta(ref)
    if not c:
        raise SystemExit("this PDF has no claudedrawing calibration and no earlier claudedrawing PDF matches it; "
                         "pass --ref <the original PDF>")
    c = dict(c)
    if ref:
        c["ref_pdf"] = os.path.abspath(ref)
    doc = pymupdf.open(pdf)
    cdoc, own = _content(pdf)
    rdoc, rown = _content(ref) if ref else (None, {})
    regions, comments = [], []

    def sheet_box(r):
        p0 = pdfout.to_sheet(c, r.x0 / pdfout.PT, r.y1 / pdfout.PT)
        p1 = pdfout.to_sheet(c, r.x1 / pdfout.PT, r.y0 / pdfout.PT)
        return [round(p0[0], 2), round(p0[1], 2), round(p1[0], 2), round(p1[1], 2)]

    for pno in range(doc.page_count):
        rpage = rdoc[pno] if rdoc is not None and pno < rdoc.page_count else None
        mine = own.get(pno, []) + rown.get(pno, [])
        for r in flat_marks(cdoc[pno], rpage, mine):
            regions.append({"type": "Ink(flattened)", "page": pno, "box": sheet_box(r), "comment": "", "author": ""})
        for t, r in flat_text(cdoc[pno], rpage, mine):
            comments.append({"type": "Text(flattened)", "page": pno, "box": sheet_box(r), "comment": t, "author": ""})
        for a in doc[pno].annots() or []:
            info = a.info or {}
            if (info.get("title") or "") == "claudedrawing":
                continue
            typ = a.type[1]
            box = sheet_box(a.rect)
            text = (info.get("content") or "").strip()
            try:
                if a.has_popup and not text:
                    text = (a.popup_info or {}).get("content", "") if hasattr(a, "popup_info") else text
            except Exception:
                pass
            if typ in REGION_TYPES:
                regions.append({"type": typ, "page": pno, "box": box, "comment": text, "author": info.get("title", "")})
            elif typ in COMMENT_TYPES:
                comments.append({"type": typ, "page": pno, "box": box, "comment": text, "author": info.get("title", "")})
    cdoc.close()
    if rdoc:
        rdoc.close()
    doc.close()
    for cm in comments:
        cx, cy = (cm["box"][0] + cm["box"][2]) / 2, (cm["box"][1] + cm["box"][3]) / 2
        best, bd = None, 1e9
        for rg in regions:
            if rg["page"] != cm["page"]:
                continue
            b = rg["box"]
            dx = max(b[0] - cx, 0, cx - b[2])
            dy = max(b[1] - cy, 0, cy - b[3])
            d = (dx * dx + dy * dy) ** 0.5
            if d < bd:
                best, bd = rg, d
        if best is not None and bd < 40:
            best["comment"] = (best["comment"] + "\n" + cm["comment"]).strip()
        else:
            b = cm["box"]
            regions.append({"type": "comment-only", "page": cm["page"], "box": [b[0] - 5, b[1] - 5, b[2] + 5, b[3] + 5],
                            "comment": cm["comment"], "author": cm["author"]})
    for k, rg in enumerate(regions, 1):
        rg["id"] = "M%d" % k
    return regions, c


def _touch(a, b, grow=1.0):
    return a[0] <= b[2] + grow and b[0] <= a[2] + grow and a[1] <= b[3] + grow and b[1] <= a[3] + grow


def locate(regions, inv, edges_by_view=None):
    """attach inventory items (and visible model edges) of the region's sheet to each region"""
    sheet_views = {v["name"] for v in inv["views"] if v.get("sheet")}
    vpage = {v["name"]: v.get("page", 0) for v in inv["views"]}
    for rg in regions:
        b = rg["box"]
        pg = rg.get("page", 0)
        rg["annotations"], rg["lines_through"] = [], []
        for it in inv["items"]:
            if it.get("page", 0) != pg:
                continue
            if it["view"] in sheet_views and it.get("linked"):
                continue                                     # title-block fields
            rec = {"view": it["view"], "name": it.get("name"), "type": it["type"], "value": it.get("value"),
                   "text": it.get("text"), "box": it.get("box")}
            if it.get("box") and _touch(it["box"], b):
                rg["annotations"].append(rec)                # its text is inside the mark
            elif it.get("full_box") and _touch(it["full_box"], b, 0):
                rg["lines_through"].append(rec)              # only its dimension / extension lines pass by
        rg["views"] = [v["name"] for v in inv["views"] if v.get("page", 0) == pg and v.get("outline") and _touch(v["outline"], b, 0)]
        if edges_by_view:
            rg["edges"] = []
            for vn, lst in edges_by_view.items():
                if vpage.get(vn, 0) != pg:
                    continue
                for e in lst:
                    if _touch(e["sheet_box"], b, 0):
                        rg["edges"].append({"view": vn, **{k: v for k, v in e.items() if k != "sheet_box"}})
    return regions


def view_edges(sw, drawing):
    """visible model edges per view with their sheet boxes (for 'what geometry is inside the circle')"""
    from swconn import open_readonly, close, close_drawings
    close_drawings(sw)
    d = open_readonly(sw, drawing)
    try:
        return view_edges_open(d)
    finally:
        close(sw, d)


def view_edges_open(d):
    from swconn import each_sheet
    out = {}
    for _ in each_sheet(d):
        _sheet_edges(d, out)
    return out


def _sheet_edges(d, out):
    from swconn import G, E
    v = G(d, "GetFirstView")
    while v is not None:
        if G(v, "Type") != 1:
            a = np.array(G(G(v, "ModelToViewTransform"), "ArrayData"))
            R, t, s = a[:9].reshape(3, 3), a[9:12], a[12]
            lst = []
            for e in (E(v, "IView").GetVisibleEntities2(None, 1) or []):
                Ed = E(e, "IEdge")
                C = E(Ed.GetCurve(), "ICurve")
                cp = np.array(Ed.GetCurveParams2()[:6])
                pts = np.array([cp[:3], cp[3:]])
                d_ = {"kind": "line" if C.IsLine() else ("arc" if C.IsCircle() else "curve"),
                      "a": np.round(cp[:3] * 1000, 3).tolist(), "b": np.round(cp[3:] * 1000, 3).tolist()}
                try:                                         # which features made the two faces of this edge
                    d_["features"] = sorted({G(E(fc, "IFace2").GetFeature(), "Name") for fc in (Ed.GetTwoAdjacentFaces2() or [])
                                             if fc is not None})
                except Exception:
                    pass
                if C.IsCircle():
                    p = list(C.CircleParams)
                    d_.update(c=np.round(np.array(p[:3]) * 1000, 3).tolist(), r=round(p[6] * 1000, 3))
                    ax = np.array(p[3:6])
                    u = np.cross(ax, [1, 0, 0]) if abs(ax[0]) < 0.9 else np.cross(ax, [0, 1, 0])
                    u /= np.linalg.norm(u)
                    w = np.cross(ax, u)
                    ang = np.linspace(0, 2 * np.pi, 13)
                    pts = np.array(p[:3]) + p[6] * (np.outer(np.cos(ang), u) + np.outer(np.sin(ang), w))
                q = (pts @ R * s + t) * 1000
                d_["sheet_box"] = [q[:, 0].min(), q[:, 1].min(), q[:, 0].max(), q[:, 1].max()]
                lst.append(d_)
            out[G(v, "Name")] = lst
        v = G(v, "GetNextView")


def run(pdf, drawing=None, out=None, ref=None, with_inventory=False):
    """with_inventory=True also returns the drawing's full inventory (revise.py keeps it as 'before')"""
    from swconn import get_sw, open_readonly, close, close_drawings, live
    import inventory
    regions, c = read_marks(pdf, ref=ref)
    drawing = drawing or c.get("drawing")
    if c.get("ref_pdf") and not (drawing and os.path.exists(drawing)):
        drawing = os.path.splitext(c["ref_pdf"])[0] + ".SLDDRW"
    import job as jobmod
    drawing = jobmod.locate(drawing)                 # the drawing may have been moved since it was printed
    sw, pid = get_sw()
    close_drawings(sw)
    d = open_readonly(sw, drawing)                   # one open for the annotations and the model edges
    try:
        with live(sw):                               # annotation boxes as SolidWorks displays them
            inv = inventory.read_open(d, True, sw)
        ev = view_edges_open(d)
    finally:
        close(sw, d)
    locate(regions, inv, ev)
    res = {"pdf": os.path.abspath(pdf), "drawing": drawing, "ref_pdf": c.get("ref_pdf"), "regions": regions}
    out = out or os.path.splitext(pdf)[0] + "_markup.json"
    json.dump(res, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return (res, out, inv) if with_inventory else (res, out)


if __name__ == "__main__":
    a = sys.argv
    res, out = run(a[1], a[a.index("--drawing") + 1] if "--drawing" in a else None, a[a.index("--out") + 1] if "--out" in a else None,
                   a[a.index("--ref") + 1] if "--ref" in a else None)
    if not res["regions"]:
        print("no user marks found in %s (only PDF annotations are read; a scan of a hand-marked print is not supported)" % a[1])
    for rg in res["regions"]:
        print("%s %-12s sheet %d box %s  comment: %s" % (rg["id"], rg["type"], rg.get("page", 0) + 1, rg["box"],
                                                          rg["comment"].replace("\n", " / ") or "(none)"))
        for an in rg["annotations"]:
            t = an["text"]
            t = " ".join(str(x) for x in t.values() if x) if isinstance(t, dict) else t
            print("     %-5s %-10s %-14s value=%s text=%s" % (an["type"], an["view"], an["name"], an["value"], (t or "")[:50]))
        print("     views: %s, model edges inside: %d" % (rg["views"], len(rg.get("edges", []))))
        for e in rg.get("edges", []):
            print("       %-8s %-5s %s -> %s  faces by %s" % (e["view"], e["kind"], e["a"], e["b"], ", ".join(e.get("features", []))))
    print("->", out)
