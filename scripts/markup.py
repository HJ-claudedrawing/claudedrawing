"""Read the user's markup on a returned drawing PDF and find what each mark points at.

    python markup.py <annotated.pdf> [--drawing X.SLDDRW] [--out markup.json]

Supported marks (any PDF viewer: Acrobat, Edge, Foxit, Xodo, ...): circle / ellipse, rectangle,
pen (ink), polygon, cloud -> a REGION; sticky note, text box, callout -> a COMMENT. A comment typed
into a shape's own pop-up belongs to that shape; a separate comment is attached to the nearest region
(or becomes its own small region when nothing is near). Marks made by claudedrawing (red CNC circles)
are ignored. Handwriting on a scan is NOT supported: the PDF must carry real annotations.

For each region the output lists the drawing annotations (dims, notes, datum tags) whose box touches
it and the model edges of each view that fall inside it, so the edit can be limited to them.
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


def read_marks(pdf, calib=None):
    import pymupdf
    c = calib or pdfout.read_meta(pdf)
    if not c:
        raise SystemExit("this PDF has no claudedrawing calibration; pass --drawing so the sheet size can be read")
    doc = pymupdf.open(pdf)
    page = doc[0]
    regions, comments = [], []
    for a in page.annots() or []:
        info = a.info or {}
        if (info.get("title") or "") == "claudedrawing":
            continue
        typ = a.type[1]
        r = a.rect
        p0 = pdfout.to_sheet(c, r.x0 / pdfout.PT, r.y1 / pdfout.PT)
        p1 = pdfout.to_sheet(c, r.x1 / pdfout.PT, r.y0 / pdfout.PT)
        box = [round(p0[0], 2), round(p0[1], 2), round(p1[0], 2), round(p1[1], 2)]
        text = (info.get("content") or "").strip()
        try:
            if a.has_popup and not text:
                text = (a.popup_info or {}).get("content", "") if hasattr(a, "popup_info") else text
        except Exception:
            pass
        if typ in REGION_TYPES:
            regions.append({"type": typ, "box": box, "comment": text, "author": info.get("title", "")})
        elif typ in COMMENT_TYPES:
            comments.append({"type": typ, "box": box, "comment": text, "author": info.get("title", "")})
    doc.close()
    for cm in comments:
        cx, cy = (cm["box"][0] + cm["box"][2]) / 2, (cm["box"][1] + cm["box"][3]) / 2
        best, bd = None, 1e9
        for rg in regions:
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
            regions.append({"type": "comment-only", "box": [b[0] - 5, b[1] - 5, b[2] + 5, b[3] + 5], "comment": cm["comment"],
                            "author": cm["author"]})
    for k, rg in enumerate(regions, 1):
        rg["id"] = "M%d" % k
    return regions, c


def _touch(a, b, grow=1.0):
    return a[0] <= b[2] + grow and b[0] <= a[2] + grow and a[1] <= b[3] + grow and b[1] <= a[3] + grow


def locate(regions, inv, edges_by_view=None):
    """attach inventory items (and visible model edges) to each region"""
    for rg in regions:
        b = rg["box"]
        rg["annotations"], rg["lines_through"] = [], []
        for it in inv["items"]:
            if it["view"] == inv["views"][0]["name"] and it.get("linked"):
                continue                                     # title-block fields
            rec = {"view": it["view"], "name": it.get("name"), "type": it["type"], "value": it.get("value"),
                   "text": it.get("text"), "box": it.get("box")}
            if it.get("box") and _touch(it["box"], b):
                rg["annotations"].append(rec)                # its text is inside the mark
            elif it.get("full_box") and _touch(it["full_box"], b, 0):
                rg["lines_through"].append(rec)              # only its dimension / extension lines pass by
        rg["views"] = [v["name"] for v in inv["views"] if v.get("outline") and _touch(v["outline"], b, 0)]
        if edges_by_view:
            rg["edges"] = []
            for vn, lst in edges_by_view.items():
                for e in lst:
                    if _touch(e["sheet_box"], b, 0):
                        rg["edges"].append({"view": vn, **{k: v for k, v in e.items() if k != "sheet_box"}})
    return regions


def view_edges(sw, drawing):
    """visible model edges per view with their sheet boxes (for 'what geometry is inside the circle')"""
    from swconn import G, E, open_readonly, close, close_drawings
    close_drawings(sw)
    d = open_readonly(sw, drawing)
    out = {}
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
    close(sw, d)
    return out


def run(pdf, drawing=None, out=None):
    from swconn import get_sw
    import inventory
    regions, c = read_marks(pdf)
    drawing = drawing or c.get("drawing")
    sw, pid = get_sw()
    inv = inventory.read(sw, drawing)
    ev = view_edges(sw, drawing)
    locate(regions, inv, ev)
    res = {"pdf": os.path.abspath(pdf), "drawing": drawing, "regions": regions}
    out = out or os.path.splitext(pdf)[0] + "_markup.json"
    json.dump(res, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return res, out


if __name__ == "__main__":
    a = sys.argv
    res, out = run(a[1], a[a.index("--drawing") + 1] if "--drawing" in a else None, a[a.index("--out") + 1] if "--out" in a else None)
    if not res["regions"]:
        print("no user marks found in %s (only PDF annotations are read; a scan of a hand-marked print is not supported)" % a[1])
    for rg in res["regions"]:
        print("%s %-12s box %s  comment: %s" % (rg["id"], rg["type"], rg["box"], rg["comment"].replace("\n", " / ") or "(none)"))
        for an in rg["annotations"]:
            t = an["text"]
            t = " ".join(str(x) for x in t.values() if x) if isinstance(t, dict) else t
            print("     %-5s %-10s %-14s value=%s text=%s" % (an["type"], an["view"], an["name"], an["value"], (t or "")[:50]))
        print("     views: %s, model edges inside: %d" % (rg["views"], len(rg.get("edges", []))))
    print("->", out)
