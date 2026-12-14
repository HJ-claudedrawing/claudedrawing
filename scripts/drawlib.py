"""Drawing builder used by the per-part build script that Claude writes.

    from drawlib import Drawing
    D = Drawing(job)                                   # opens the part read-only, picks the template
    F = D.base_view(sheet_x="+x", sheet_y="+z", at=(150, 150), scale=1)
    T = D.projected(F, at=(150, 230))                  # third-angle: above = top view
    e = D.L(F, "x", 0, "z", 10)                        # model edge: x = 0, spanning >= 10 along z
    D.dim(F, e1, e2, (x, y), "overall 120", "h", expect=120)
    D.hole_call(T, D.circle(T, 3.3, (8, 72, 30)), (x, y), n=4, dia=6.6)
    D.title({"도명": "...", "재질": "AL6061-T6"}, scale="1:1")
    D.notes([...]); D.save()

Several sheets: Drawing(job, sheets=3) makes copies of the template's blank first sheet (same format and
title block); D.goto(2) makes sheet 2 current for new views and notes. Annotating a view switches to its
sheet by itself. D.title() fills the title block of every sheet.

All model coordinates are part mm; all sheet coordinates are sheet mm (x right, y up).
Every dimension is checked against `expect` and logged; the log must show 0 MISMATCH.
Every annotation is recorded (view, kind, value, attached model geometry) for coverage.py.
"""
import functools
import json
import math
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import numpy as np
import pythoncom
from win32com.client import VARIANT
from swconn import G, E, EDV, bref, ob, dvec, get_sw, quiet_dims, open_readonly, activate, save_as, close, close_drawings, live
import geom
import job as jobmod
import template as tplmod

VIEW_NAMES = {1: ["*정면", "*Front"], 2: ["*후면", "*Back"], 3: ["*좌측면", "*Left"], 4: ["*우측면", "*Right"],
              5: ["*윗면", "*Top"], 6: ["*아랫면", "*Bottom"], 7: ["*등각 보기", "*Isometric"],
              8: ["*트리메트릭", "*Trimetric"], 9: ["*디메트릭", "*Dimetric"]}
AX = {"x": 0, "y": 1, "z": 2}
HOLE, SPOT, SINK, DEP, DEG = "<MOD-DIAM>", "<HOLE-SPOT>", "<HOLE-SINK>", "<HOLE-DEPTH>", "<MOD-DEG>"
nr = lambda a, b, t=0.05: abs(a - b) < t


def _axname(v):
    for k, i in AX.items():
        if abs(abs(v[i]) - 1) < 1e-4:
            return ("+" if v[i] > 0 else "-") + k
    return None


def standard_views(md):
    """{view id: (sheet_x, sheet_y)} for the 6 standard named views, e.g. {3: ('+x', '+z'), ...}"""
    out = {}
    for vid in range(1, 7):
        G(md, "ShowNamedView2", "", vid)
        R = np.array(G(G(G(md, "ActiveView"), "Orientation3"), "ArrayData"))[:9].reshape(3, 3)
        out[vid] = (_axname(R[:, 0]), _axname(R[:, 1]))
    return out


class SK:
    """a view-sketch entity (centre line, construction circle, point)"""

    def __init__(self, seg, geom=None):
        self.seg, self.geom = seg, geom


def _live(fn):
    """run a Drawing method with SolidWorks refreshing annotations after every call (swconn.live):
    these methods place a note and then measure it with GetExtent."""
    @functools.wraps(fn)
    def w(self, *a, **k):
        with live(self.sw):
            return fn(self, *a, **k)
    return w


class Drawing:
    def __init__(self, job, template=None, need=None, prefs=None, edit=False, sheets=1):
        """edit=True: open the job's existing drawing (a revision copy made by revise.py) instead of a new one.
        sheets=N: a new drawing gets N sheets, all copies of the template's blank first sheet"""
        self.job = job if isinstance(job, dict) else jobmod.load_job(job)
        why = jobmod.paths_changed(self.job)
        if why:
            raise RuntimeError(why)
        self._watch_failure()
        self.prefs = prefs or jobmod.load_prefs()
        self.sw, self.pid = get_sw()
        quiet_dims(self.sw)
        close_drawings(self.sw)
        self.part = self.job["part"]
        self.md = open_readonly(self.sw, self.part)
        activate(self.sw, self.md)
        self.std = standard_views(self.md)
        self.LOG, self.records, self.ECACHE = [], [], {}
        self._pattern = {}                         # view name -> N of its 'N x 등간격' note (pattern_note)
        self.edit = edit
        if edit:
            from swconn import open_rw
            p = self.job["drawing"]
            if os.path.exists(os.path.join(os.path.dirname(p), "~$" + os.path.basename(p))):
                raise RuntimeError("the drawing is open in another SolidWorks session (lock file): %s" % p)
            self.d = open_rw(self.sw, p)
            props = list(G(G(self.d, "GetCurrentSheet"), "GetProperties2"))
            W, H = props[5] * 1000, props[6] * 1000
            same = [t for t in tplmod._cache().values() if abs(t["sheet"][0] - W) < 0.5 and abs(t["sheet"][1] - H) < 0.5]
            want = os.path.normcase(os.path.abspath(self.job["template"])) if self.job.get("template") else None
            same.sort(key=lambda t: os.path.normcase(os.path.abspath(t["path"])) != want)   # the template it was built from first
            self.tinfo = same[0] if same else {"sheet": [W, H], "frame": [10, 10, W - 10, H - 10], "blocked": [], "fields": []}
            self.tpl = self.tinfo.get("path")
        elif template:
            self.tpl = template
            self.tinfo = tplmod.info(self.sw, template)
        else:
            self.tpl, self.tinfo = tplmod.choose(self.sw, self.prefs, *(need or (0, 0)))
        if not edit:
            self.d = G(self.sw, "NewDocument", self.tpl, 0, 0, 0)
        if self.d is None:
            raise RuntimeError("could not open / create the drawing")
        activate(self.sw, self.d)
        self.EXT, self.SM = G(self.d, "Extension"), G(self.d, "SketchManager")
        for tid in (189, 190, 308, 309, 402):           # no automatic centre marks / centre lines
            try:
                G(self.EXT, "SetUserPreferenceToggle", tid, 0, False)
            except Exception:
                pass
        self.sheet_names = list(G(self.d, "GetSheetNames") or [])
        self._active = G(G(self.d, "GetCurrentSheet"), "GetName")
        self._vsheet = {}
        if not edit and sheets > 1:
            self._add_sheets(sheets - len(self.sheet_names))
        self.log("template", self.tpl, "sheet", self.tinfo["sheet"], "frame", self.tinfo["frame"],
                 "sheets", self.sheet_names)
        self.log("standard views (sheet x, sheet y):", {VIEW_NAMES[k][0]: v for k, v in self.std.items()})

    def _watch_failure(self):
        """if this build script dies with an exception, record it so finalize.py does not check the older drawing"""
        prev, work = sys.excepthook, self.job["work"]

        def hook(t, e, tb):
            try:
                jobmod.stamp_failed(work, "%s: %s" % (t.__name__, e))
            except Exception:
                pass
            prev(t, e, tb)
        sys.excepthook = hook

    # ------------------------------------------------------------------ logging
    def log(self, *a):
        s = " ".join(str(x) for x in a)
        print(s, flush=True)
        self.LOG.append(s)

    # ------------------------------------------------------------------ sheet / views
    def sheet(self):
        G(self.d, "ActivateSheet", G(G(self.d, "GetCurrentSheet"), "GetName"))

    def _add_sheets(self, n):
        """n more sheets with the first sheet's format (title block), size and scale. NewSheet4 opens the modal
        'sheet format / size' dialog in this SolidWorks whatever the options say, and the template's format
        path may not exist on this PC: the first sheet's format is saved to the job folder, the dialog of MY
        SolidWorks is cancelled while the sheet is added, and the saved format is loaded into the new sheet.
        (Copy + paste of the blank sheet also works but goes through the user's clipboard.)"""
        from swconn import dialog_guard
        first = self.sheet_names[0]
        sh = G(self.d, "GetCurrentSheet")
        props = list(G(sh, "GetProperties2"))
        fmt = os.path.join(self.job["work"], "_sheet_format.slddrt")
        G(sh, "SaveFormat", fmt)
        stem = re.sub(r"\d+$", "", first)
        with dialog_guard(self.pid, ("시트 형식", "sheet format")) as closed:
            for _ in range(n):
                nm = "%s%d" % (stem, len(self.sheet_names) + 1)
                G(self.d, "NewSheet4", nm, int(props[0]), 12, props[2], props[3], bool(props[4]), fmt, props[5], props[6],
                  "", 0, 0, 0, 0, 0, 0)
                if nm not in list(G(self.d, "GetSheetNames")):
                    raise RuntimeError("could not add sheet %s" % nm)
                new = G(self.d, "Sheet", nm)
                G(new, "SetTemplateName", fmt)
                G(new, "ReloadTemplate", False)
                G(self.d, "ActivateSheet", nm)
                if not (G(G(self.d, "GetFirstView"), "GetNotes") or []):
                    raise RuntimeError("sheet %s has no title block after loading %s" % (nm, fmt))
                self.sheet_names.append(nm)
        if closed:
            self.log("  (cancelled %d 'sheet format' dialog(s) of my SolidWorks while adding sheets)" % len(closed))
        G(self.d, "ActivateSheet", first)
        self._active = first

    def goto(self, k):
        """make sheet k (1 = first) current: new views and free notes (D.notes, D.note) go there"""
        nm = self.sheet_names[k - 1]
        G(self.d, "ActivateSheet", nm)
        if G(G(self.d, "GetCurrentSheet"), "GetName") != nm:
            raise RuntimeError("could not activate sheet %d (%s); sheets %s" % (k, nm, list(G(self.d, "GetSheetNames"))))
        self._active = nm
        self.log("sheet %d (%s)" % (k, nm))
        return nm

    def sheet_of(self, v):
        """name of the sheet that view v is on"""
        hit = self._vsheet.get(id(v))
        if hit is None:
            hit = (v, G(G(v, "Sheet"), "GetName"))
            self._vsheet[id(v)] = hit                    # keeps v alive, so its id is not reused
        return hit[1]

    def _on(self, v):
        """activate the sheet of view v: selecting its edges, sketching in it and dimensioning need it"""
        if len(self.sheet_names) < 2 or v is None or isinstance(v, SK):
            return
        nm = self.sheet_of(v)
        if nm != self._active:
            G(self.d, "ActivateSheet", nm)
            self._active = nm

    def _named(self, vid, x, y):
        for nm in VIEW_NAMES[vid]:
            v = G(self.d, "CreateDrawViewFromModelView3", self.part, nm, x / 1000, y / 1000, 0)
            if v is not None:
                return v
        raise RuntimeError("could not create standard view %s" % vid)

    def _scale(self, v, scale):
        v.UseSheetScale = False
        v.ScaleDecimal = float(scale)

    def base_view(self, sheet_x="+x", sheet_y="+z", at=(150, 150), scale=1.0):
        """main view chosen by orientation: the standard view whose sheet axes are (sheet_x, sheet_y)"""
        for vid, axes in self.std.items():
            if axes == (sheet_x, sheet_y):
                v = self._named(vid, *at)
                self._scale(v, scale)
                G(self.d, "ForceRebuild3", False)
                self.log("base view", VIEW_NAMES[vid][0], "sheet x", sheet_x, "sheet y", sheet_y, "scale", scale)
                return v
        # same viewing direction, rotated in the sheet plane: rotate the drawing view
        vec = lambda s: np.eye(3)[AX[s[1]]] * (1 if s[0] == "+" else -1)
        sx, sy = vec(sheet_x), vec(sheet_y)
        for vid, (ax_, ay_) in self.std.items():
            if not ax_ or not ay_:
                continue
            a, b = vec(ax_), vec(ay_)
            if not np.allclose(np.cross(a, b), np.cross(sx, sy)):
                continue
            ang = -math.atan2(np.dot(sx, b), np.dot(sx, a))          # bring model sheet_x onto the sheet +x axis
            v = self._named(vid, *at)
            self._scale(v, scale)
            v.Angle = ang
            G(self.d, "ForceRebuild3", False)
            got = self.axes(v)
            self.log("base view", VIEW_NAMES[vid][0], "rotated %.0f deg -> sheet axes %s" % (math.degrees(ang), got))
            if got != (sheet_x, sheet_y):
                raise RuntimeError("view rotation gave %s, wanted %s/%s" % (got, sheet_x, sheet_y))
            return v
        raise RuntimeError("no standard view looks along %s; available %s" % (np.cross(sx, sy), self.std))

    def named_view(self, vid, at, scale=1.0):
        v = self._named(vid, *at)
        self._scale(v, scale)
        G(self.d, "ForceRebuild3", False)
        return v

    def iso(self, at, scale=0.5):
        return self.named_view(7, at, scale)

    def projected(self, parent, at):
        self._on(parent)
        G(self.d, "ClearSelection2", True)
        self.EXT.SelectByID2(G(parent, "Name"), "DRAWINGVIEW", 0, 0, 0, False, 0, EDV(), 0)
        v = G(self.d, "CreateUnfoldedViewAt3", at[0] / 1000, at[1] / 1000, 0, False)
        G(self.d, "ForceRebuild3", False)
        return v

    def view_sketch(self, v):
        self._on(v)
        G(self.d, "ActivateView", G(v, "Name"))
        sk = G(v, "GetSketch")
        T = np.array(G(G(sk, "ModelToSketchTransform"), "ArrayData"))
        return (lambda p: (np.array([p[0], p[1], 0.0]) @ T[:9].reshape(3, 3)) * T[12] + T[9:12]), T[12]

    def section(self, parent, p0, p1, at, label, up=None, scale=None, slice=False):
        """cutting line from model point p0 to p1 (mm) in the parent view.
        up='+z' (etc.): the model direction that must point up on the sheet. SolidWorks decides the
        section orientation from the cut direction: upside down -> the cut direction is reversed;
        `up` lying along the sheet's x axis (a cut across a plan view: the section is drawn turned
        by 90 degrees, beside the parent) -> the view is turned by 90 degrees and placed at `at`.
        scale: the section's own scale (default: the parent's).
        slice=True: only the cut faces, nothing behind the cutting plane (a profile through an arm
        would otherwise show the whole body behind it)."""
        s2k, _ = self.view_sketch(parent)
        a, b = s2k(self.m2s(parent, p0)), s2k(self.m2s(parent, p1))
        self.SM.AddToDB = True
        ln = self.SM.CreateLine(a[0], a[1], 0, b[0], b[1], 0)
        self.SM.AddToDB = False
        G(self.d, "ClearSelection2", True)
        ln.Select4(False, EDV())
        v = G(self.d, "CreateSectionViewAt5", at[0] / 1000, at[1] / 1000, 0, label, 0, EDV(), 0)
        G(self.d, "ForceRebuild3", False)
        self.sheet()
        if v is None:
            self.log("section", label, "failed")
            return None
        if slice:
            try:
                E(E(v, "IView").GetSection(), "IDrSection").SetDisplayOnlySurfaceCut(True)
            except Exception as ex:
                self.log("  section %s: surface cut only failed: %s" % (label, ex))
        if scale:
            self._scale(v, scale)
        if slice or scale:
            G(self.d, "ForceRebuild3", False)
        got = self.axes(v)
        neg = lambda a_: ("-" if a_[0] == "+" else "+") + a_[1]
        if up and got[1] == neg(up):                         # upside down: reverse the cut direction in place
            try:
                sec = E(v, "IView").GetSection()
                sec = E(sec, "IDrSection")
                sec.SetReversedCutDirection(not sec.GetReversedCutDirection())
                G(self.d, "ForceRebuild3", False)
                self.place(v, at)                            # reversing mirrors the geometry about the view origin
                self.ECACHE.pop(G(v, "Name"), None)
            except Exception as ex:
                self.log("  section flip failed:", ex)
            got2 = self.axes(v)
            self.log("section", label, "sheet axes", got, "-> reversed cut ->", got2)
        elif up and got[0] in (up, neg(up)):                 # lying on its side: turn it by 90 degrees
            try:
                E(v, "IView").RemoveAlignment()
            except Exception:
                pass
            v.Angle = (G(v, "Angle") or 0.0) + (math.pi / 2 if got[0] == up else -math.pi / 2)
            G(self.d, "ForceRebuild3", False)
            self.place(v, at)
            self.ECACHE.pop(G(v, "Name"), None)
            got2 = self.axes(v)
            self.log("section", label, "sheet axes", got, "-> turned 90 deg ->", got2)
        else:
            got2 = got
            self.log("section", label, "sheet axes", got)
        if up and got2[1] != up:
            self.log("  !! section %s has %s up (wanted %s); try the cutting line the other way" % (label, got2[1], up))
        if scale:                                            # rescaled: the label stayed where the small view had it
            self.label_below(v)
        return v

    def detail(self, parent, center, r, at, scale, label):
        s2k, ks = self.view_sketch(parent)
        kc = s2k(self.m2s(parent, center))
        rk = r / 1000 * self.vxf(parent)[2] * ks
        self.SM.AddToDB = True
        c = self.SM.CreateCircleByRadius(kc[0], kc[1], 0, rk)
        self.SM.AddToDB = False
        G(self.d, "ClearSelection2", True)
        c.Select4(False, EDV())
        v = G(self.d, "CreateDetailViewAt4", at[0] / 1000, at[1] / 1000, 0, 0, float(scale), 1.0, label, 0, True, False, False, 5)
        self.log("detail", label, v is not None)
        G(self.d, "ForceRebuild3", False)
        self.sheet()
        return v

    def label_below(self, v, gap=1.5):
        """put the view's label ('A-A (1 : 1)', a note whose own text is blank) centred under its outline.
        A section made at the parent's scale and then rescaled keeps the label where the small view had it,
        on top of its own geometry."""
        o = self.outline(v)
        for n in (G(v, "GetNotes") or []):
            try:
                if (G(n, "GetText") or "").strip():
                    continue
                an = G(n, "GetAnnotation")
                G(an, "SetPosition2", (o[0] + o[2]) / 2000, (o[1] - gap) / 1000, 0)
            except Exception:
                pass

    def place(self, v, at):
        """unalign a view and move it so that its outline centre is at `at` (sheet mm); e.g. a section
        view that SolidWorks lined up with its parent but that belongs elsewhere on the sheet"""
        o = self.outline(v)
        pos = np.array(G(v, "Position")) * 1000
        self.move(v, (pos[0] + at[0] - (o[0] + o[2]) / 2, pos[1] + at[1] - (o[1] + o[3]) / 2), unalign=True)

    def move(self, v, at, unalign=False):
        if unalign:
            try:
                E(v, "IView").RemoveAlignment()
            except Exception:
                pass
        v.Position = VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_R8, [at[0] / 1000, at[1] / 1000])
        G(self.d, "ForceRebuild3", False)

    def outline(self, v):
        return [x * 1000 for x in G(v, "GetOutline")]

    def vxf(self, v):
        a = np.array(G(G(v, "ModelToViewTransform"), "ArrayData"))
        return a[:9].reshape(3, 3), a[9:12], a[12]

    def m2s(self, v, p):
        """model mm -> sheet metres (3)"""
        R, t, s = self.vxf(v)
        return (np.array(p, float) / 1000) @ R * s + t

    def S(self, v, p):
        """model mm -> sheet mm (x, y)"""
        return self.m2s(v, p)[:2] * 1000

    def axes(self, v):
        R = self.vxf(v)[0]
        return _axname(R[:, 0]), _axname(R[:, 1])

    # ------------------------------------------------------------------ model edges in a view
    def edges(self, v):
        k = G(v, "Name")
        if k not in self.ECACHE:
            self._on(v)
            out = []
            for e in (E(v, "IView").GetVisibleEntities2(None, 1) or []):
                Ed = E(e, "IEdge")
                C = E(Ed.GetCurve(), "ICurve")
                cp = np.array(Ed.GetCurveParams2()[:6]) * 1000
                if C.IsCircle():
                    p = list(C.CircleParams)
                    out.append(("arc", e, np.array(p[:3]) * 1000, p[6] * 1000, cp[:3], cp[3:6], np.array(p[3:6])))
                elif C.IsLine():
                    out.append(("line", e, cp[:3], cp[3:6], None, None, None))
                else:
                    out.append(("crv", e, cp[:3], cp[3:6], None, None, None))
            self.ECACHE[k] = out
        return self.ECACHE[k]

    def _first(self, v, hits, what):
        """the first matching edge; logs '?? ambiguous' when the matches sit at different places on the sheet
        (coincident back / front edges of one projected line are the same choice and stay quiet)"""
        if len(hits) > 1:
            mids = []
            for x in hits:
                a, b = (x[4], x[5]) if x[0] == "arc" else (x[2], x[3])
                mids.append(tuple(np.round(self.S(v, (np.array(a) + np.array(b)) / 2), 1)) + (round(float(x[3]), 3) if x[0] == "arc" else 0,))
            if len(set(mids)) > 1:
                self.log("  ?? ambiguous %s in %s: %d candidates at different sheet places, first taken %s; others %s" % (
                    what, G(v, "Name"), len(set(mids)), mids[0][:2], [m[:2] for m in sorted(set(mids) - {mids[0]})][:4]))
        return hits[0][1]

    def L(self, v, ax, val, span_ax=None, span_min=0.0, **fix):
        """line edge with constant `ax` = val (model mm), at least span_min long along span_ax, other coords fixed.
        fix values may be a number (= that coordinate at both ends) or a (lo, hi) range the whole edge lies in."""
        hits = []
        for x in self.edges(v):
            if x[0] != "line":
                continue
            p0, p1 = x[2], x[3]
            i = AX[ax]
            if not (nr(p0[i], val) and nr(p1[i], val)):
                continue
            if span_ax and abs(p1[AX[span_ax]] - p0[AX[span_ax]]) < span_min:
                continue
            if all((w[0] - 0.1 <= min(p0[AX[a]], p1[AX[a]]) and max(p0[AX[a]], p1[AX[a]]) <= w[1] + 0.1)
                   if isinstance(w, (tuple, list)) else (nr(p0[AX[a]], w, 0.1) and nr(p1[AX[a]], w, 0.1))
                   for a, w in fix.items()):
                hits.append(x)
        if hits:
            return self._first(v, hits, "line %s=%s %s" % (ax, val, fix or ""))
        self.log("  !! line not found", G(v, "Name"), ax, val, span_ax, fix)
        return None

    def Lp(self, v, pred, tag=""):
        hits = [x for x in self.edges(v) if x[0] == "line" and pred(x[2], x[3])]
        if hits:
            return self._first(v, hits, "line(pred) %s" % tag)
        self.log("  !! line(pred) not found", G(v, "Name"), tag)
        return None

    def Le(self, v, p0, p1, tol=0.15, tag=""):
        """line edge whose two end points are p0 and p1 (model mm, either order)"""
        a, b = np.array(p0, float), np.array(p1, float)
        for x in self.edges(v):
            if x[0] == "line" and ((np.allclose(x[2], a, atol=tol) and np.allclose(x[3], b, atol=tol)) or
                                   (np.allclose(x[2], b, atol=tol) and np.allclose(x[3], a, atol=tol))):
                return x[1]
        self.log("  !! line(ends) not found", G(v, "Name"), tag or (list(p0), list(p1)))
        return None

    def dump_edges(self, views, path=None, where=True):
        """write what each view shows to <work>/edges.json (or path): {name: {axes, outline, edges}} with every edge
        as [i, kind, a, b, c, d, e] in model mm (arc: centre, r, end a, end b, axis; line / crv: end a, end b).
        Look rows up with scripts/edges.py instead of reading the file whole. where=True also logs D.where()."""
        row = lambda x: [x[0]] + [None if a is None else (np.round(a, 4).tolist() if hasattr(a, "tolist") else round(float(a), 4)) for a in x[2:]]
        out = {}
        for nm, v in views.items():
            out[nm] = {"name": G(v, "Name"), "axes": list(self.axes(v)), "outline": [round(t, 2) for t in self.outline(v)],
                       "edges": [[i] + row(x) for i, x in enumerate(self.edges(v))]}
        path = path or os.path.join(self.job["work"], "edges.json")
        json.dump(out, open(path, "w", encoding="utf-8"), ensure_ascii=False)
        self.log("edges dumped: %s (%s)" % (path, ", ".join("%s %d" % (k, len(o["edges"])) for k, o in out.items())))
        if where:
            self.where(views)
        return path

    def A(self, v, r, end=None, tol=0.06, **c):
        """circle / arc edge of radius r whose centre has the given model coords; end= picks the piece with that end point"""
        hits = []
        for x in self.edges(v):
            if x[0] == "arc" and nr(x[3], r, 0.01) and all(nr(x[2][AX[a]], w, tol) for a, w in c.items()):
                if end is not None and not any(all(nr(pt[AX[a]], w, 0.15) for a, w in end.items()) for pt in (x[4], x[5])):
                    continue
                hits.append(x)
        if hits:
            return self._first(v, hits, "arc R%s %s" % (r, c or ""))
        self.log("  !! arc not found", G(v, "Name"), r, c)
        return None

    def circle(self, v, r, center, tol=0.06):
        """hole edge: circle of radius r whose centre lies on the hole axis through `center` (any depth)"""
        R = self.vxf(v)[0]
        look = R[:, 2]
        c0 = np.array(center, float)
        for x in self.edges(v):
            if x[0] != "arc" or not nr(x[3], r, 0.01):
                continue
            d = x[2] - c0
            d = d - np.dot(d, look) * look
            if np.linalg.norm(d) < tol:
                return x[1]
        self.log("  !! circle not found", G(v, "Name"), r, center)
        return None

    def Cv(self, v, p0, p1, tag=""):
        for x in self.edges(v):
            if x[0] == "crv" and ((np.allclose(x[2], p0, atol=0.15) and np.allclose(x[3], p1, atol=0.15)) or
                                  (np.allclose(x[2], p1, atol=0.15) and np.allclose(x[3], p0, atol=0.15))):
                return x[1]
        self.log("  !! curve not found", G(v, "Name"), tag)
        return None

    @staticmethod
    def describe(ent):
        """model geometry of an edge / sketch entity for the records"""
        if ent is None:
            return None
        if isinstance(ent, SK):
            return {"sketch": ent.geom}
        try:
            Ed = E(ent, "IEdge")
            C = E(Ed.GetCurve(), "ICurve")
            cp = np.round(np.array(Ed.GetCurveParams2()[:6]) * 1000, 4).tolist()
            if C.IsCircle():
                p = list(C.CircleParams)
                return {"edge": "arc", "c": np.round(np.array(p[:3]) * 1000, 4).tolist(), "r": round(p[6] * 1000, 4),
                        "ax": np.round(p[3:6], 4).tolist(), "a": cp[:3], "b": cp[3:]}
            return {"edge": "line" if C.IsLine() else "curve", "a": cp[:3], "b": cp[3:]}
        except Exception:
            return {"other": True}

    def select(self, v, ent, append):
        self._on(v)
        if isinstance(ent, SK):
            return bool(ent.seg.Select4(append, EDV()))
        return bool(E(v, "IView").SelectEntity(ent, append))

    # ------------------------------------------------------------------ dimensions
    def dim(self, v, e1, e2, at, label, kind="h", expect=None, prefix=None, suffix=None, below=None, above=None, prec2=None,
            covers=None, arc=("center", "center"), text_at=False):
        """kind: h | v | lin | ang | rad | dia. `covers` = list of coverage tags this dimension satisfies (optional).
        arc: where a linear dim ends on a circle: 'center' (default; SolidWorks otherwise picks min/max at random) | 'min' | 'max'.
        text_at: SolidWorks centres the text of a linear dim between its extension lines whatever x/y `at` has;
        True moves the text to `at` (e.g. off a centre line that runs through the middle)."""
        try:
            G(self.d, "ClearSelection2", True)
            if e1 is None:
                self.log("  DIM", label, "missing entity")
                return None
            ok = self.select(v, e1, False)
            if e2 is not None:
                ok = self.select(v, e2, True) and ok
            if not ok:
                self.log("  DIM", label, "select failed")
                return None
            f = {"lin": "AddDimension2", "ang": "AddDimension2", "h": "AddHorizontalDimension2", "v": "AddVerticalDimension2",
                 "rad": "AddRadialDimension2", "dia": "AddDiameterDimension2"}[kind]
            dd = G(self.d, f, at[0] / 1000, at[1] / 1000, 0)
            if dd is None:
                self.log("  DIM", label, f, "failed")
                return None
            dm = G(dd, "GetDimension2", 0)
            if kind in ("h", "v", "lin"):
                code = {"center": 0, "min": 2, "max": 3}
                Dm = E(dm, "IDimension")
                for idx, cond in ((1, arc[0]), (2, arc[1])):
                    try:
                        Dm.SetArcEndCondition(idx, code[cond])     # returns -4 when that end is not an arc
                    except Exception:
                        pass
                G(self.d, "EditRebuild3")
                if text_at:
                    G(G(dd, "GetAnnotation"), "SetPosition2", at[0] / 1000, at[1] / 1000, 0)
            val = G(dm, "SystemValue")
            val = math.degrees(val) if kind == "ang" else val * 1000
            if prec2 or (prec2 is None and kind != "ang" and abs(val * 10 - round(val * 10)) > 0.002):
                G(dd, "SetPrecision3", 2, 2, 2, 2)
            if prefix is not None:
                G(dd, "SetText", 1, prefix)
            if suffix:
                G(dd, "SetText", 2, suffix)
            if above:
                G(dd, "SetText", 3, above)
            if below:
                G(dd, "SetText", 4, below)
            bad = expect is not None and not nr(val, expect, 0.02)
            self.log("  DIM %-28s = %9.3f%s" % (label, val, "   <<< MISMATCH (expected %s)" % expect if bad else
                                                 "   <<< UNCHECKED (no expect=)" if expect is None else ""))
            self.records.append({"type": "dim", "view": G(v, "Name"), "kind": kind, "label": label, "value": round(val, 4),
                                 "expect": expect, "mismatch": bad, "at": [round(at[0], 2), round(at[1], 2)],
                                 "prefix": prefix, "suffix": suffix, "below": below, "covers": covers or [],
                                 "entities": [self.describe(e1), self.describe(e2)]})
            return dd
        except Exception as ex:
            self.log("  DIM", label, "EXC", repr(ex)[:160])
            return None

    def chain(self, v, items, at_fixed, tag, kind):
        """items [(entity, model_pt, expected_from_previous), ...]: dims between neighbours on one row/column"""
        for (e1, p1, _), (e2, p2, exp) in zip(items, items[1:]):
            if kind == "h":
                at = ((self.S(v, p1)[0] + self.S(v, p2)[0]) / 2, at_fixed)
            else:
                at = (at_fixed, (self.S(v, p1)[1] + self.S(v, p2)[1]) / 2)
            self.dim(v, e1, e2, at, "%s %s" % (tag, exp), kind, exp)

    def baseline(self, v, datum, items, first, step, tag, kind):
        """parallel dims: datum = (entity, model_pt); items [(entity, model_pt, expected_distance)].
        kind 'h': rows at sheet y = first, first+step, ... ; kind 'v': columns at sheet x = first + k*step.
        Nearest feature gets the row closest to the part."""
        e0, p0 = datum
        items = sorted(items, key=lambda it: abs(it[2]))
        for k, (e, p, exp) in enumerate(items):
            if kind == "h":
                at = ((self.S(v, p0)[0] + self.S(v, p)[0]) / 2, first + k * step)
            else:
                at = (first + k * step, (self.S(v, p0)[1] + self.S(v, p)[1]) / 2)
            self.dim(v, e0, e, at, "%s %s" % (tag, exp), kind, exp)

    def positions(self, v, datum, items, first, step, tag, kind, style=None, other=None, max_stack=None):
        """position dims in the user's preferred style (preferences dim_style: mixed | baseline | chain).
        mixed: measured from the datum, but each dim goes on the side of the view nearer to its feature
        (`first` = column/row on one side, `other` = on the opposite side, mirrored about the view if not
        given), at most `max_stack` (prefs, default 3) parallel dims per side; the rest on that side are
        chained from the previous feature in one extra column/row. Feature-local sizes and pitches are
        not position dims: give them with dim() next to the feature."""
        style = style or self.prefs.get("dim_style", "mixed")
        if style == "mixed":
            ms = max(1, int(max_stack or self.prefs.get("max_stack", 3)))
            o = self.outline(v)
            i = 0 if kind == "v" else 1                    # sheet axis that separates the two sides
            lo, hi = (o[0], o[2]) if kind == "v" else (o[1], o[3])
            mid = (lo + hi) / 2
            if other is None:
                other = lo - (first - hi) if first > mid else hi + (lo - first)
            sides = {True: (first, step, []), False: (other, -step, [])}
            first_is_high = first > mid
            for it in items:
                high = self.S(v, it[1])[i] > mid
                sides[high == first_is_high][2].append(it)
            for f0, st, its in sides.values():
                its.sort(key=lambda it: abs(it[2]))
                if its[:ms]:
                    self.baseline(v, datum, its[:ms], f0, st, tag, kind)
                if its[ms:]:
                    prev = its[ms - 1]
                    seq = [(prev[0], prev[1], None)] + [(e, p, round(abs(x) - abs(q[2]), 4))
                                                       for q, (e, p, x) in zip(its[ms - 1:], its[ms:])]
                    self.chain(v, seq, f0 + ms * st, tag, kind)
            return
        if style == "chain":
            seq = [(datum[0], datum[1], None)]
            prev = 0.0
            for e, p, exp in sorted(items, key=lambda it: abs(it[2])):
                seq.append((e, p, round(abs(exp) - prev, 4)))
                prev = abs(exp)
            self.chain(v, seq, first, tag, kind)
        else:
            if style == "ordinate":
                self.log("  note: ordinate style not implemented yet; using baseline")
            self.baseline(v, datum, items, first, step, tag, kind)

    # ------------------------------------------------------------------ callouts (user's format, from preferences)
    def _q(self, n):
        return self.prefs.get("qty_format", "{n}x ").replace("{n}", str(n)) if n > 1 else ""

    def qty(self, n):
        """the quantity prefix in the user's notation ('16x ' / '16-' ...), '' for 1: for a row's pitch dimension
        D.dim(v, e1, e2, at, 'pitch 16', 'h', 16, prefix=D.qty(16)) -> '16x 16' (coverage check 2 reads it as a row)"""
        return self._q(n)

    def _per(self, v, n):
        """the count to WRITE for n places in view v: in a view that shows one instance of an 'N x 등간격' pattern
        (pattern_note) and with count_per_instance on, n / N ('64' -> '4x R1'); otherwise n"""
        m = self._pattern.get(G(v, "Name"))
        if not m or not self.prefs.get("count_per_instance", True):
            return n
        if n % m:
            self.log("  note: %d is not a multiple of the %dx pattern in %s; written as is" % (n, m, G(v, "Name")))
            return n
        return n // m

    def pattern_text(self, n, pitch=None, name=""):
        """'톱니 16x 등간격 (22.5°)' in the user's pattern_format ({n} = count, {a} = pitch angle, default 360 / n)"""
        fmt = self.prefs.get("pattern_format", "{n}x 등간격 ({a}°)")
        t = fmt.replace("{n}", str(n)).replace("{a}", _num(pitch if pitch is not None else 360.0 / n))
        return ((name + " ") if name else "") + t

    def pattern_note(self, v, n, at, name="", pitch=None):
        """note under a view that shows ONE instance of an equal-spacing pattern ('톱니 16x 등간격 (22.5°)', top-left
        at `at` sheet mm). Call it before that view's callouts and pass them the TOTAL count: with count_per_instance
        on they read one instance ('4x R1' for 64 = 4 x 16), off the total ('64x R1'). Coverage reads it back."""
        self._pattern[G(v, "Name")] = int(n)
        note = self.note(self.pattern_text(n, pitch, name), at[0], at[1])
        if self.records and self.records[-1]["type"] == "note":
            self.records[-1]["pattern"] = {"view": G(v, "Name"), "n": int(n)}
        return note

    def hole_text(self, n, dia=None, thru=True, depth=None, cbore=None, csk=None, pcd=None, both_sides=False, tap=None):
        """returns (prefix, suffix, below) for a diameter dimension; tap -> use a leader note instead (see tap_call)"""
        word_thru = self.prefs.get("word_thru", "관통")
        dp = self.prefs.get("depth_prefix", "DP ")
        prefix = self._q(n) + HOLE
        suffix = " " + word_thru if thru else (" %s%s" % (dp, _num(depth)) if depth else "")
        lines = []
        if cbore:
            lines.append("%s %s%s %s %s%s" % (SPOT, HOLE, _num(cbore[0]), DEP, _num(cbore[1]), " (양면)" if both_sides else ""))
        if csk:
            lines.append("%s %s%s X %s%s" % (SINK, HOLE, _num(csk[0]), _num(csk[1]), DEG))
        if pcd:
            fmt = self.prefs.get("pcd_format", "P.C.D: Ø{d}, {a}°")
            lines.append(fmt.replace("Ø", HOLE).replace("°", DEG).replace("{d}", _num(pcd[0])).replace("{a}", _num(pcd[1])))
        return prefix, suffix, "\n".join(lines) if lines else None

    def hole_call(self, v, e, at, n, dia, thru=True, depth=None, cbore=None, csk=None, pcd=None, both_sides=False, label=None,
                  covers=None):
        """'8x Ø4.5 관통' / '4x Ø5 DP 10' / + '⌴ Ø8 ↧ 4.4' / 'P.C.D: Ø70, 120°' as one diameter dimension"""
        pre, suf, below = self.hole_text(self._per(v, n), dia, thru, depth, cbore, csk, pcd, both_sides)
        return self.dim(v, e, None, at, label or "call %dx Ø%s" % (n, _num(dia)), "dia", dia, prefix=pre, suffix=suf, below=below,
                        covers=covers or ["hole Ø%s" % _num(dia)])

    def radius_call(self, v, e, at, n, r, below=None, label=None, covers=None):
        pre = self._q(self._per(v, n)) + "R"
        return self.dim(v, e, None, at, label or "%dx R%s" % (n, _num(r)), "rad", r, prefix=pre, below=below,
                        covers=covers or ["R%s" % _num(r)])

    # ------------------------------------------------------------------ FeatureManager fillets / chamfers
    def survey(self):
        if getattr(self, "_S", None) is None:
            self._S = json.load(open(os.path.join(self.job["work"], "survey.json"), encoding="utf-8"))
        return self._S

    def fplace(self, pid):
        """(feature, place) of a fillet / chamfer place in survey.json by id, e.g. '필렛3#2'"""
        for key in ("fillet_features", "chamfer_features"):
            for f in self.survey().get(key, []):
                for c in f["chains"]:
                    if c["id"] == pid:
                        return f, c
        raise KeyError("no fillet / chamfer place %s in survey.json" % pid)

    def fedge(self, v, pid, quiet=False):
        """a visible edge of that place in view v: ('arc', edge) when its arc of the fillet radius is seen
        end-on (radius dimension possible), else ('line'|'crv'|'arc', edge) for a leader note, else (None, None)"""
        f, c = self.fplace(pid)
        r = f.get("r") or (c["r"][0] if c.get("r") else None)
        arcs, rest = [], []
        for x in self.edges(v):
            pts = [x[4], x[5]] if x[0] == "arc" else [x[2], x[3]]
            if not any(all(geom.on_surface(p, s) for p in pts) for s in c["surfaces"]):
                continue
            (arcs if x[0] == "arc" and r and nr(x[3], r, 0.01) else rest).append(x)
        if arcs:
            self._fx = arcs[0]
            return "arc", arcs[0][1]
        if rest:
            self._fx = rest[0]
            # a circle of another radius (e.g. the hole edge that a fillet runs around) cannot carry the
            # fillet's radius dimension: report it as a plain edge so fillet_call uses a leader note
            return ("edge" if rest[0][0] == "arc" else rest[0][0]), rest[0][1]
        if not quiet:
            self.log("  !! no visible edge of %s in %s" % (pid, G(v, "Name")))
        return None, None

    def where(self, views, kinds=("fillet_features", "chamfer_features")):
        """for every fillet / chamfer place: in which of `views` ({name: view}) it shows an edge, e.g.
        {'필렛3#2': {'T': 'arc', 'F': 'line'}}; logged so the build script can pick a view per place"""
        out = {}
        for key in kinds:
            for f in self.survey().get(key, []):
                for c in f["chains"]:
                    seen = {}
                    for nm, v in views.items():
                        k, e = self.fedge(v, c["id"], quiet=True)
                        if e is not None:
                            seen[nm] = k
                    out[c["id"]] = seen
                    self.log("  WHERE %-12s %-8s %s" % (c["id"], c["side"], seen or "NOT VISIBLE in any view: add a section / detail"))
        return out

    def _at_on_arc(self, v, x, at, place):
        """is the text point `at` (sheet) inside the arc's sweep as seen from its centre? If not, a radius
        dimension would draw an arc extension (a stray half circle), so a leader note reads better."""
        c, r, a, b = np.array(x[2]), float(x[3]), np.array(x[4]), np.array(x[5])
        if np.linalg.norm(a - b) < 1e-3:
            return True                                    # full circle
        u = (a - c) + (b - c)
        if np.linalg.norm(u) < 1e-6:
            u = np.cross(np.array(x[6]), a - c)
        u = u / np.linalg.norm(u)
        box = np.array(place["box"], float)
        inb = lambda p: all(box[i] - 0.2 <= p[i] <= box[3 + i] + 0.2 for i in range(3))
        m = c + r * u if inb(c + r * u) or not inb(c - r * u) else c - r * u     # mid point of the arc
        cs, ms, as_ = (np.array(self.S(v, p), float) for p in (c, m, a))
        ang = lambda p, q: math.degrees(math.acos(np.clip(np.dot(p, q) / (np.linalg.norm(p) * np.linalg.norm(q) + 1e-12), -1, 1)))
        return ang(np.array(at, float) - cs, ms - cs) <= ang(as_ - cs, ms - cs) + 2

    @staticmethod
    def edge_mid(e):
        """model mm point in the middle of an edge (by curve parameter), for a leader pick point"""
        try:
            Ed = E(e, "IEdge")
            cp = list(Ed.GetCurveParams2())
            p = E(Ed.GetCurve(), "ICurve").Evaluate2((cp[6] + cp[7]) / 2, 0)
            return np.array(p[:3]) * 1000
        except Exception:
            return None

    def select_at(self, v, e, p):
        """select edge e by clicking it at model point p, so the leader made next starts there (and stays
        attached; moving the tip afterwards detaches it). Falls back to a plain selection."""
        self._on(v)
        G(self.d, "ClearSelection2", True)
        if p is not None:
            s = self.S(v, p)
            try:
                if self.EXT.SelectByID2("", "EDGE", s[0] / 1000, s[1] / 1000, 0, False, 0, EDV(), 0):
                    obj = G(G(self.d, "SelectionManager"), "GetSelectedObject6", 1, -1)
                    same = np.allclose(np.array(E(obj, "IEdge").GetCurveParams2()[:6]),
                                       np.array(E(e, "IEdge").GetCurveParams2()[:6]), atol=1e-7)
                    if same:
                        return True
            except Exception:
                pass
            G(self.d, "ClearSelection2", True)
        return self.select(v, e, False)

    def fillet_call(self, v, pid, at, n=1, below=None, label=None, leader=False):
        """'Nx R3' on a FeatureManager fillet place: a radius dimension on its arc when the view sees it
        end-on and `at` is within the arc's sweep, otherwise (or leader=True) a leader note on one of its
        edges. Coverage counts it for that place (+ n-1 alike). n = places it stands for (in a pattern_note view:
        all of them, written per instance)."""
        f, c = self.fplace(pid)
        kind, e = self.fedge(v, pid)
        if e is None:
            return None
        r = f.get("r") or c["r"][0]
        if kind == "arc" and not leader and not self._at_on_arc(v, self._fx, at, c):
            self.log("  note: %s text is outside the arc's sweep -> leader note (no arc extension)" % pid)
            kind = "leader"
        if kind == "arc" and not leader:
            return self.radius_call(v, e, at, n, r, below=below, label=label or "%s %dx R%s" % (pid, n, _num(r)))
        txt = "%sR%s" % (self._q(self._per(v, n)), _num(r)) + ("\n" + below if below else "")
        return self.lnote(v, e, txt, at, label or "%s %dx R%s" % (pid, n, _num(r)), covers=["R%s" % _num(r)],
                          pick=self.edge_mid(e))

    def chamfer_call(self, v, pid, at, n=1, text=None, label=None):
        """'Nx C2' leader note on a FeatureManager chamfer place (text= for unequal or angled chamfers)"""
        f, c = self.fplace(pid)
        kind, e = self.fedge(v, pid)
        if e is None:
            return None
        d = [x["value"] for x in f["dims"] if not x.get("angle")]
        txt = text or "%sC%s" % (self._q(self._per(v, n)), _num(d[0]))
        return self.lnote(v, e, txt, at, label or "%s %s" % (pid, txt.splitlines()[0]), pick=self.edge_mid(e))

    def tap_call(self, v, e, at, n, size, depth=None, label=None):
        """'4x M4 탭 DP 8' as a leader note (the model has no thread data; the size comes from the user)"""
        tap = self.prefs.get("word_tap", "탭")
        dp = self.prefs.get("depth_prefix", "DP ")
        txt = "%s%s %s %s" % (self._q(self._per(v, n)), size, tap, (dp + _num(depth)) if depth else self.prefs.get("word_thru", "관통"))
        return self.lnote(v, e, txt, at, label or txt)

    def lnote(self, v, e, text, at, label, covers=None, pick=None):
        """leader note attached to edge e; pick = model mm point on e where the arrow should land
        (e.g. D.edge_mid(e)); default: where SolidWorks puts it, which can be an end of a long edge"""
        G(self.d, "ClearSelection2", True)
        if e is None:
            self.log("  NOTE", label, "missing entity")
            return None
        if pick is not None and not isinstance(e, SK):
            self.select_at(v, e, pick)
        else:
            self.select(v, e, False)
        n = G(self.d, "InsertNote", text)
        if n is None:
            self.log("  NOTE", label, "failed")
            return None
        try:
            G(n, "SetBalloon", 0, 0)
        except Exception:
            pass
        an = G(n, "GetAnnotation")
        G(an, "SetPosition2", at[0] / 1000, at[1] / 1000, 0)
        self._text_height(an)
        self.log("  NOTE %-26s leaders %s" % (label, G(an, "GetLeaderCount")))
        self.records.append({"type": "note", "view": G(v, "Name"), "label": label, "text": text, "at": list(at),
                             "covers": covers or [], "entities": [self.describe(e)]})
        return n

    def _text_height(self, an):
        try:
            tf = G(an, "GetTextFormat", 0)
            tf.CharHeight = float(self.prefs.get("text_height_mm", 3.2)) / 1000
            G(an, "SetTextFormat", 0, False, tf)
        except Exception as ex:
            self.log("  textformat", ex)

    @_live
    def note(self, text, left_x, top_y, covers=None):
        """free note (no leader) whose top-left corner is placed at (left_x, top_y) sheet mm"""
        self.sheet()
        G(self.d, "ClearSelection2", True)
        n = G(self.d, "InsertNote", text)
        if n is None:
            self.log("  NOTE failed")
            return None
        try:
            G(n, "SetBalloon", 0, 0)
        except Exception:
            pass
        an = G(n, "GetAnnotation")
        self._text_height(an)
        G(an, "SetPosition2", left_x / 1000, top_y / 1000, 0)
        ext = G(n, "GetExtent")
        if ext:
            p = G(an, "GetPosition")
            G(an, "SetPosition2", p[0] + left_x / 1000 - ext[0], p[1] + top_y / 1000 - ext[4], 0)
        self.records.append({"type": "note", "view": None, "label": text.splitlines()[0][:30], "text": text,
                             "at": [left_x, top_y], "covers": covers or []})
        return n

    def revision_table(self):
        """the 수정 내용 (revisions) table of the sheet format: the blocked box in the frame's top-right corner, or None"""
        fx0, fy0, fx1, fy1 = self.tinfo["frame"]
        tb = [b for b in self.tinfo.get("blocked", []) if fx1 - b[2] < 2 and fy1 - b[3] < 2 and b[1] - fy0 > 20]
        return max(tb, key=lambda b: (b[2] - b[0]) * (b[3] - b[1])) if tb else None

    def notes_anchor(self):
        """where notes() puts the block's top-left corner by default (sheet mm), or None = bottom-left of the frame.
        prefs notes_under_revision: left edge on the revision table's left line, notes_gap_mm below its bottom line.
        Keep this corner free of views."""
        if str(self.prefs.get("notes_under_revision", True)).strip().lower() in ("false", "no", "off", "0"):
            return None
        rt = self.revision_table()
        if rt is None:
            return None
        return rt[0], rt[1] - float(self.prefs.get("notes_gap_mm", 48))

    @_live
    def notes(self, lines, left_x=None, bottom_y=None):
        """the 주석 block. Default (notes_under_revision): under the revision table, on its left line.
        Otherwise, or when left_x / bottom_y are given: bottom-left of the frame, left of the title block"""
        text = "\n".join(lines)
        fx0, fy0, fx1, fy1 = self.tinfo["frame"]
        anc = self.notes_anchor() if left_x is None and bottom_y is None else None
        if anc is not None:
            n = self.note(text, anc[0], anc[1])
            if n is not None:
                ext = np.array(G(n, "GetExtent")) * 1000
                over = ext[3] - (fx1 - 3)
                if over > 0:                     # wider than the room right of the table's left line: pull it left
                    an = G(n, "GetAnnotation")
                    p = G(an, "GetPosition")
                    G(an, "SetPosition2", p[0] - over / 1000, p[1], 0)
                    self.log("  NOTES block %.0f mm wider than the room under the revision table: moved left" % over)
                self.log("  NOTES block %.0f x %.0f mm under the revision table, top-left (%.1f, %.1f)"
                         % (ext[3] - ext[0], ext[4] - ext[1], anc[0] - max(over, 0), anc[1]))
            return n
        n = self.note(text, left_x if left_x is not None else fx0 + 5, fy1 - 5)
        if n is not None and bottom_y is not False:
            ext = np.array(G(n, "GetExtent")) * 1000
            h = ext[4] - ext[1]
            by = bottom_y if bottom_y is not None else fy0 + 5
            an = G(n, "GetAnnotation")
            p = G(an, "GetPosition")
            G(an, "SetPosition2", p[0], p[1] + (by - ext[1]) / 1000, 0)
            self.log("  NOTES block %.0f x %.0f mm" % (ext[3] - ext[0], h))
        return n

    def datum_tag(self, v, e, letter, at):
        """e: a model edge (face datum) or a display dimension returned by dim()/hole_call() (axis datum on a Ø)"""
        self._on(v)
        G(self.d, "ClearSelection2", True)
        if e is not None and hasattr(e, "GetAnnotation"):
            # a datum on a dimension attaches where the dimension is picked: select it by name at x = at[0]
            # on its dimension line; afterwards only the offset across the dimension line can change
            an = G(e, "GetAnnotation")
            G(self.d, "ActivateView", G(v, "Name"))
            py = G(an, "GetPosition")[1]
            ok = bool(self.EXT.SelectByID2(G(e, "GetNameForSelection"), "DIMENSION", at[0] / 1000, py, 0, False, 0, EDV(), 0))
        else:
            ok = e is not None and self.select(v, e, False)
        if not ok:
            self.log("  DATUM", letter, "entity missing")
            return None
        dt = G(self.d, "InsertDatumTag2")
        if dt is None:
            self.log("  DATUM", letter, "failed")
            return None
        G(dt, "SetLabel", letter)
        an = G(dt, "GetAnnotation")
        G(an, "SetPosition2", at[0] / 1000, at[1] / 1000, 0)
        self.log("  DATUM", letter)
        self.records.append({"type": "datum", "view": G(v, "Name"), "label": letter, "at": list(at), "entities": [self.describe(e)]})
        return dt

    # ------------------------------------------------------------------ view-sketch helpers (centre lines, PCD circles, points)
    def sk_begin(self, v):
        s2k, ks = self.view_sketch(v)
        self.SM.AddToDB = True
        return (lambda p: s2k(self.m2s(v, p))), ks

    def sk_end(self):
        self.SM.AddToDB = False
        self.sheet()

    def cline(self, k, p0, p1):
        a, b = k(p0), k(p1)
        return SK(self.SM.CreateCenterLine(a[0], a[1], 0, b[0], b[1], 0), {"cline": [list(p0), list(p1)]})

    def ccircle(self, v, k, ks, c, r):
        cc = k(c)
        seg = self.SM.CreateCircleByRadius(cc[0], cc[1], 0, r / 1000 * self.vxf(v)[2] * ks)
        try:
            seg.Style = 4
        except Exception:
            pass
        return SK(seg, {"circle": list(c), "r": r})

    def carc3(self, k, p_start, p_end, p_mid):
        a, b, m = k(p_start), k(p_end), k(p_mid)
        seg = self.SM.Create3PointArc(a[0], a[1], 0, b[0], b[1], 0, m[0], m[1], 0)
        try:
            seg.Style = 4
        except Exception:
            pass
        return SK(seg, {"arc3": [list(p_start), list(p_end), list(p_mid)]})

    def spoint(self, k, p):
        a = k(p)
        return SK(self.SM.CreatePoint(a[0], a[1], 0), {"point": list(p)})

    def centermarks(self, v, edges):
        """centre marks on hole circles (auto centre marks are off; add them where they help)"""
        n = 0
        for e in edges:
            if e is None:
                continue
            G(self.d, "ClearSelection2", True)
            if self.select(v, e, False):
                try:
                    if G(self.d, "InsertCenterMark3", 0, False, True) is not None:
                        n += 1
                except Exception:
                    pass
        return n

    # ------------------------------------------------------------------ title block
    def title(self, values, scale=None):
        """Fill the title block without touching the part: the sheet-format notes that read the MODEL
        ($PRPSHEET) are re-linked to DRAWING properties ($PRP) and those are set on the drawing.
        Part property values are copied for fields the caller does not give."""
        part_props = {}
        try:
            cpm = G(G(self.md, "Extension"), "CustomPropertyManager", "")
            C = E(cpm, "ICustomPropertyManager")              # late-bound Get6 fails (out parameters)
            for nmn in (G(cpm, "GetNames") or []):
                r = C.Get6(nmn, False)                         # (status, raw, resolved, was_resolved, linked)
                part_props[nmn] = r[2] if isinstance(r, (tuple, list)) else str(r)
        except Exception as ex:
            self.log("  title: part properties not read:", ex)
        mp = G(G(self.md, "Extension"), "CreateMassProperty2")
        mp.UseSystemUnits = True
        # every part property is copied (resolved value) so that relinked fields keep showing what the
        # template showed before (e.g. the department); the caller's values win
        vals = {k: v for k, v in part_props.items() if v not in (None, "")}
        # profile (claudedrawing login): the drafter's own name/department, only where the part left the field empty
        try:
            import prefs_io
            prof = prefs_io.load_profile()
            names = {f["name"] for f in self.tinfo.get("fields", [])}
            for field, pk in prefs_io.TITLE_FROM_PROFILE.items():
                if prof.get(pk) and field in names and not vals.get(field) and field not in values:
                    vals[field] = prof[pk]
        except Exception as ex:
            self.log("  title: profile not used:", ex)
        vals.update({k: v for k, v in values.items() if v is not None})
        if "중량" not in values and any(f["name"] == "중량" for f in self.tinfo.get("fields", [])):
            vals["중량"] = "%.2fkg" % float(G(mp, "Mass"))
        relinked = 0
        was = self._active
        for nm in self.sheet_names or [None]:            # every sheet has its own copy of the title block
            try:
                if nm and len(self.sheet_names) > 1:
                    G(self.d, "ActivateSheet", nm)
                G(self.d, "EditTemplate")
                v = G(self.d, "GetFirstView")
                for n in (G(v, "GetNotes") or []):
                    link = G(n, "PropertyLinkedText") or ""
                    if "$PRPSHEET:" in link:
                        n.PropertyLinkedText = link.replace("$PRPSHEET:", "$PRP:")
                        relinked += 1
                G(self.d, "EditSheet")
            except Exception as ex:
                self.log("  title relink failed on %s:" % nm, ex)
        cpm = G(self.EXT, "CustomPropertyManager", "")
        for k, val in vals.items():
            cpm.Add3(k, 30, str(val), 2)
        G(self.d, "ForceRebuild3", False)
        self.log("  title: relinked %d fields on %d sheet(s) to drawing properties; set %s"
                 % (relinked, max(len(self.sheet_names), 1), sorted(vals)))
        if scale:
            # one scale for every sheet, or one per sheet (list in sheet order)
            scales = list(scale) if isinstance(scale, (list, tuple)) else [scale] * max(len(self.sheet_names), 1)
            for k, sc in enumerate(scales):
                if sc and len(self.sheet_names) > 1:
                    G(self.d, "ActivateSheet", self.sheet_names[k])
                    self._active = self.sheet_names[k]
                if sc:
                    self.scale_text(sc)
        if len(self.sheet_names) > 1:
            G(self.d, "ActivateSheet", was)
            self._active = was
        self.title_values = vals
        return vals

    @_live
    def scale_text(self, scale):
        """Write the scale into the title block. Templates that link a note to the sheet scale need nothing.
        Otherwise: preferences 'scale_note_xy' ("x, y" sheet mm) or, for title blocks with a unit / weight
        row (척도 | 단위 | 중량), one cell left of the unit value."""
        f = {x["name"]: x for x in self.tinfo.get("fields", [])}
        if any("scale" in k.lower() or "척도" in k for k in f):
            self.log("  scale: template links a note to the sheet scale")
            return
        xy = self.prefs.get("scale_note_xy")
        if isinstance(xy, str) and "," in xy:
            xy = [float(t) for t in xy.split(",")]
        if not xy:
            u = f.get("단위") or f.get("UNIT") or f.get("Unit")
            w = f.get("중량") or f.get("WEIGHT") or f.get("Weight")
            if u and w and abs(u["y"] - w["y"]) < 1:
                xy = (u["x"] - (w["x"] - u["x"]), u["y"])
        if not xy:
            self.log("  scale: no place found; set scale_note_xy in preferences or add it by hand")
            return
        self.sheet()
        G(self.d, "ClearSelection2", True)
        n = G(self.d, "InsertNote", scale)
        try:
            G(n, "SetBalloon", 0, 0)
        except Exception:
            pass
        an = G(n, "GetAnnotation")
        self._text_height(an)
        G(an, "SetPosition2", xy[0] / 1000, xy[1] / 1000, 0)
        ext = G(n, "GetExtent")                      # centre the text on the field anchor row (+0.4 mm)
        if ext:
            p = G(an, "GetPosition")
            cx, cy = (ext[0] + ext[3]) / 2, (ext[1] + ext[4]) / 2
            G(an, "SetPosition2", p[0] + xy[0] / 1000 - cx, p[1] + (xy[1] + 0.4) / 1000 - cy, 0)
        self.log("  scale %s at %s" % (scale, np.round(xy, 1).tolist()))
        return n

    # ------------------------------------------------------------------ editing an existing drawing (revisions)
    def views(self):
        """{name: view} over every sheet"""
        out = {}
        for k, nm in enumerate(self.sheet_names or [None]):
            if nm and len(self.sheet_names) > 1:
                G(self.d, "ActivateSheet", nm)
            v = G(self.d, "GetFirstView")
            while v is not None:
                out[G(v, "Name")] = v
                if nm:
                    self._vsheet[id(v)] = (v, nm)
                v = G(v, "GetNextView")
        if len(self.sheet_names) > 1:
            G(self.d, "ActivateSheet", self._active)
        return out

    def view(self, name):
        return self.views()[name]

    def ann(self, view_name, name):
        """annotation by (view name, annotation name) as listed by inventory.py / markup.py"""
        v = self.view(view_name)
        self._on(v)
        for an in (G(v, "GetAnnotations") or []):
            if G(an, "GetName") == name:
                return an
        raise KeyError("%s / %s not found" % (view_name, name))

    def move_ann(self, view_name, name, at):
        an = self.ann(view_name, name)
        G(an, "SetPosition2", at[0] / 1000, at[1] / 1000, 0)
        self.log("  MOVE %s/%s -> %s" % (view_name, name, list(at)))

    def delete_ann(self, view_name, name):
        an = self.ann(view_name, name)
        G(self.d, "ClearSelection2", True)
        G(an, "Select3", False, EDV())
        ok = G(self.d, "EditDelete")
        self.log("  DELETE %s/%s %s" % (view_name, name, ok))

    def set_dim_text(self, view_name, name, part, text):
        """part: 1 prefix, 2 suffix, 3 above, 4 below (the value itself always comes from the model)"""
        dd = G(self.ann(view_name, name), "GetSpecificAnnotation")
        G(dd, "SetText", part, text)
        self.log("  TEXT %s/%s [%d] = %r" % (view_name, name, part, text))

    def set_note_text(self, view_name, name, text):
        n = G(self.ann(view_name, name), "GetSpecificAnnotation")
        G(n, "SetText", text)
        self.log("  NOTE TEXT %s/%s = %r" % (view_name, name, text))

    # ------------------------------------------------------------------ save
    def save(self, path=None):
        why = jobmod.paths_changed(self.job)
        if why:
            raise RuntimeError(why)
        if path and os.path.normcase(os.path.abspath(path)) != os.path.normcase(os.path.abspath(self.job["drawing"])):
            raise RuntimeError("save(path) elsewhere is not allowed: the drawing goes to job.json's 'drawing' (%s)" % self.job["drawing"])
        path = path or self.job["drawing"]
        os.makedirs(os.path.dirname(path), exist_ok=True)
        in_place = self.edit and os.path.normcase(path) == os.path.normcase(self.job["drawing"])
        lock = os.path.join(os.path.dirname(path), "~$" + os.path.basename(path))
        if os.path.exists(lock) and not in_place:          # in edit mode the lock is our own
            raise RuntimeError("the drawing is open in the user's SolidWorks; use the next version instead: %s" % path)
        if len(self.sheet_names) > 1:                      # the file opens on sheet 1
            G(self.d, "ActivateSheet", self.sheet_names[0])
            self._active = self.sheet_names[0]
        self.sheet()
        G(self.d, "ForceRebuild3", False)
        if in_place:
            e, w = bref(), bref()
            if not G(self.d, "Save3", 1, e, w):
                raise RuntimeError("Save3 failed (err %s warn %s)" % (e.value, w.value))
        else:
            save_as(self.d, path)
        w = self.job["work"]
        if self.tpl and path == self.job["drawing"]:          # finalize prints it into the PDF: the layout check
            self.job["template"] = self.tpl                    # then removes exactly this template's content
            json.dump(self.job, open(os.path.join(w, "job.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        json.dump(self.records, open(os.path.join(w, "build_records.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        open(os.path.join(w, "build.log"), "w", encoding="utf-8").write("\n".join(self.LOG))
        jobmod.stamp_saved(w, path, jobmod.build_scripts(w))
        mism = sum(1 for r in self.records if r.get("mismatch"))
        miss = sum(1 for s in self.LOG if "not found" in s or "failed" in s or "missing" in s or " EXC " in s)
        unchecked = sum(1 for r in self.records if r["type"] == "dim" and r.get("expect") is None)
        self.log("saved %s   dims %d   MISMATCH %d   lookup/creation failures %d   unchecked (no expect=) %d" % (
            path, sum(1 for r in self.records if r["type"] == "dim"), mism, miss, unchecked))
        close(self.sw, self.d)
        return path


def _num(x):
    if x is None:
        return ""
    x = float(x)
    s = ("%.3f" % x).rstrip("0").rstrip(".")
    return s
