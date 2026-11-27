"""Read every annotation of a drawing with the model geometry it is attached to.

    python inventory.py <drawing.SLDDRW> [out.json]

Used by coverage.py (what is dimensioned), revise.py (before/after comparison) and markup.py
(which annotations sit inside a region the user circled).
Each item: view, type (dim|note|datum|other), text parts, value, sheet box (mm), attached entities
as model geometry, and for dims the model axis that a horizontal / vertical dim measures.
Every view and item has 'page': the 0-based index of its sheet (= its page in the printed PDF).
"""
import contextlib
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import numpy as np
from swconn import G, E, get_sw, open_readonly, close, close_drawings, live, each_sheet

ANN = {1: "cthread", 2: "datum", 3: "datum_target", 4: "dim", 5: "gtol", 6: "note", 7: "sfinish", 8: "weld", 9: "custom",
       10: "dowel", 11: "leader", 12: "block", 13: "centermark", 14: "table", 15: "centerline", 16: "datum_origin"}
AXN = "xyz"


def _view_xf(v):
    a = np.array(G(G(v, "ModelToViewTransform"), "ArrayData"))
    return a[:9].reshape(3, 3), a[9:12], a[12]


def _axis_of(vec):
    for i in range(3):
        if abs(abs(vec[i]) - 1) < 1e-4:
            return AXN[i], (1 if vec[i] > 0 else -1)
    return None, 0


def _entity(ent, ty, v, sk_inv):
    try:
        if ty in (1,):                                       # edge
            Ed = E(ent, "IEdge")
            C = E(Ed.GetCurve(), "ICurve")
            cp = np.array(Ed.GetCurveParams2()[:6]) * 1000
            if C.IsCircle():
                p = list(C.CircleParams)
                return {"kind": "arc", "c": np.round(np.array(p[:3]) * 1000, 4).tolist(), "r": round(p[6] * 1000, 4),
                        "ax": np.round(p[3:6], 4).tolist(), "a": np.round(cp[:3], 4).tolist(), "b": np.round(cp[3:], 4).tolist()}
            return {"kind": "line" if C.IsLine() else "curve", "a": np.round(cp[:3], 4).tolist(), "b": np.round(cp[3:], 4).tolist()}
        if ty == 3:                                          # vertex
            p = np.array(E(ent, "IVertex").GetPoint()) * 1000
            return {"kind": "vertex", "p": np.round(p, 4).tolist()}
        if ty == 2:
            return {"kind": "face"}
        if ty in (9, 10, 11, 12, 13):                        # sketch segment / point in the view sketch -> sheet mm
            pts = []
            try:
                for nm in ("GetStartPoint2", "GetEndPoint2"):
                    q = G(ent, nm)
                    pts.append(sk_inv((q.X, q.Y)))
            except Exception:
                try:
                    pts.append(sk_inv((G(ent, "X"), G(ent, "Y"))))
                except Exception:
                    pass
            return {"kind": "sketch", "sheet_pts": [np.round(p, 3).tolist() for p in pts]}
    except Exception as ex:
        return {"kind": "error", "err": str(ex)[:80]}
    return {"kind": "type%d" % ty}


def _sk_inverse(v):
    try:
        sk = G(v, "GetSketch")
        T = np.array(G(G(sk, "ModelToSketchTransform"), "ArrayData"))
        R, t, s = T[:9].reshape(3, 3), T[9:12], T[12]
        return lambda q: (((np.array([q[0], q[1], 0.0]) - t) / s) @ np.linalg.inv(R))[:2] * 1000
    except Exception:
        return lambda q: np.array([q[0], q[1]]) * 1000


def _bbox_from_display(an):
    """(text box, full box) in sheet mm from the display data: text only / text + dimension & leader lines"""
    tp, lp = [], []
    try:
        dd = G(an, "GetDisplayData")
        for i in range(G(dd, "GetTextCount") or 0):
            p = np.array(G(dd, "GetTextPositionAtIndex", i)[:2]) * 1000
            h = G(dd, "GetTextHeightAtIndex", i) * 1000
            txt = G(dd, "GetTextAtIndex", i) or ""
            w = sum(h * (1.0 if ord(ch) > 0x2E80 else 0.62) for ch in txt)
            tp += [p, p + [w, h]]
        for i in range(G(dd, "GetLineCount") or 0):
            ln = G(dd, "GetLineAtIndex3", i)
            lp += [np.array(ln[-6:-4]) * 1000, np.array(ln[-3:-1]) * 1000]
    except Exception:
        pass
    if not tp:
        try:
            p = np.array(G(an, "GetPosition")[:2]) * 1000
            tp = [p, p]
        except Exception:
            return None, None
    box = lambda P: np.round([np.min(P[:, 0]), np.min(P[:, 1]), np.max(P[:, 0]), np.max(P[:, 1])], 2).tolist()
    return box(np.array(tp)), box(np.array(tp + lp))


def _note_box(it, spec):
    ext = np.array(G(spec, "GetExtent")) * 1000
    it["box"] = np.round([ext[0], ext[1], ext[3], ext[4]], 2).tolist()
    fb = it.get("full_box") or it["box"]
    it["full_box"] = [min(fb[0], it["box"][0]), min(fb[1], it["box"][1]), max(fb[2], it["box"][2]), max(fb[3], it["box"][3])]


def read_open(d, boxes=True, sw=None):
    """boxes=True: every annotation's text box and full box from its display data (~40 ms each, run inside
    live()); markup.py and the revision comparison need them. boxes=False (finalize): no display data, so it
    runs at full speed; notes still get their GetExtent box, read live through `sw` afterwards (the
    notes-on-sheet check uses it). Every other field is the same either way (measured: 94 items)."""
    out = {"views": [], "items": [], "boxes": "all" if boxes else "notes"}
    for page, _ in each_sheet(d):
        _read_sheet(d, page, boxes, sw, out)
    return out


def _read_sheet(d, page, boxes, sw, out):
    """the active sheet's views and annotations into out"""
    notes = []
    v = G(d, "GetFirstView")
    while v is not None:
        name = G(v, "Name")
        is_sheet = G(v, "Type") == 1
        info = {"name": name, "sheet": is_sheet, "page": page}
        if not is_sheet:
            R, t, s = _view_xf(v)
            info.update(R=np.round(R, 6).tolist(), t=np.round(t * 1000, 4).tolist(), s=s,
                        outline=np.round(np.array(G(v, "GetOutline")) * 1000, 2).tolist(),
                        sheet_x=_axis_of(R[:, 0])[0], sheet_y=_axis_of(R[:, 1])[0],
                        sx_sign=_axis_of(R[:, 0])[1], sy_sign=_axis_of(R[:, 1])[1], type=G(v, "Type"))
        out["views"].append(info)
        sk_inv = _sk_inverse(v)
        for an in (G(v, "GetAnnotations") or []):
            try:
                ty = ANN.get(G(an, "GetType"), "type%s" % G(an, "GetType"))
                tbox, fbox = _bbox_from_display(an) if boxes else (None, None)
                it = {"view": name, "page": page, "type": ty, "name": G(an, "GetName"), "box": tbox, "full_box": fbox}
                try:
                    it["pos"] = np.round(np.array(G(an, "GetPosition")[:2]) * 1000, 3).tolist()
                except Exception:
                    pass
                spec = G(an, "GetSpecificAnnotation")
                if ty == "dim":
                    dm = G(spec, "GetDimension2", 0)
                    sv = G(dm, "SystemValue")
                    it["dim_type"] = G(spec, "Type2")
                    angular = it["dim_type"] in (3, 13)     # swDimensionType_e: 3 angular, 13 angular-running? (radians)
                    it["value"] = round(math.degrees(sv), 4) if angular else round(sv * 1000, 4)
                    it["text"] = {k: G(spec, "GetText", k) for k in (1, 2, 3, 4)}
                    it["display"] = None
                elif ty == "note":
                    it["text"] = G(spec, "GetText")
                    if boxes:
                        try:
                            _note_box(it, spec)
                        except Exception:
                            pass
                    else:
                        notes.append((it, spec))
                    it["linked"] = G(spec, "PropertyLinkedText") if is_sheet else None
                elif ty == "datum":
                    it["text"] = G(spec, "GetLabel")
                ents = G(an, "GetAttachedEntities3") or []
                tys = G(an, "GetAttachedEntityTypes") or []
                it["entities"] = [_entity(e, t_, v, sk_inv) for e, t_ in zip(ents, tys)]
                out["items"].append(it)
            except Exception as ex:
                out["items"].append({"view": name, "page": page, "type": "error", "err": str(ex)[:120]})
        v = G(v, "GetNextView")
    if notes:
        with (live(sw) if sw is not None else contextlib.nullcontext()):   # GetExtent is stale while CommandInProgress
            for it, spec in notes:
                try:
                    _note_box(it, spec)
                except Exception:
                    pass


def read(sw, drawing, boxes=True):
    """open the drawing read-only, read it, close it (see read_open for `boxes`)"""
    with (live(sw) if boxes else contextlib.nullcontext()):    # display-data boxes as SolidWorks displays them
        close_drawings(sw)
        d = open_readonly(sw, drawing)
        try:
            return read_open(d, boxes, sw)
        finally:
            close(sw, d)


if __name__ == "__main__":
    sw, pid = get_sw()
    inv = read(sw, sys.argv[1])
    out = sys.argv[2] if len(sys.argv) > 2 else os.path.splitext(sys.argv[1])[0] + "_inventory.json"
    json.dump(inv, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    n = {}
    for it in inv["items"]:
        n[it["type"]] = n.get(it["type"], 0) + 1
    print("views", [v["name"] for v in inv["views"]], "items", n, "->", out)
