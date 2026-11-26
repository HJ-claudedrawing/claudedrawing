"""Build two synthetic demo parts for testing the skill (no company data).

    python make_demo_parts.py [out_dir]      (default: %TEMP%/claudedrawing/demo)

demo_bracket.SLDPRT  prismatic 120 x 80 x 30 (Z up, origin at a corner)
    - shoulder step on the right end (X 95..120, top at Z 18)
    - pocket 50 x 40 DP 10 with R6 corners           (machinable)
    - pocket 18 x 18 DP 8 with SHARP corners          (CNC check must flag)
    - slot 14 x 8 DP 6 with R0.5 corners              (CNC check must flag: < min tool R)
    - 4x Ø6.6 thru (2 on top, 2 on the shoulder)
    - 2x Ø5.5 thru with counterbore Ø9.5 deep 5.4
    - Ø5 blind DP 10 on the front face (Y = 0)
    - 2x R5 on the left vertical outer edges
demo_flange.SLDPRT   cylindrical: disc Ø100 x 12 + hub Ø50 up to 32, bore Ø25 thru
    - 6x Ø6.6 thru on P.C.D Ø80 starting at 0°
    - 4x Ø4.5 thru with counterbore Ø8 deep 4.4 on P.C.D Ø36 starting at 45°
"""
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "scripts"))
import numpy as np
from swconn import G, EDV, E, ob, get_sw, quiet_dims, save_as, close

OUT = os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 else os.path.join(os.environ.get("TEMP", "."), "claudedrawing", "demo")
os.makedirs(OUT, exist_ok=True)
sw, pid = get_sw()
quiet_dims(sw)
G(sw, "CloseAllDocuments", True)


def volume(m):
    mp = G(G(m, "Extension"), "CreateMassProperty2")
    mp.UseSystemUnits = True
    return float(G(mp, "Volume")) * 1e9


def bbox(m):
    b = G(m, "GetBodies2", 0, True)
    return np.round(np.array(E(b[0], "IBody2").GetBodyBox()) * 1000, 3) if b else None


def plane_by_normal(m, n):
    f = G(m, "FirstFeature")
    while f is not None:
        if G(f, "GetTypeName2") == "RefPlane":
            T = np.array(G(G(G(f, "GetSpecificFeature2"), "Transform"), "ArrayData"))
            if np.allclose(T[6:9], n, atol=1e-6):
                return f
        f = G(f, "GetNextFeature")
    raise RuntimeError("no base plane with normal %s" % (n,))


class Sk:
    """Sketch helper taking MODEL mm coordinates."""

    def __init__(self, m, on, normal=(0, 0, 1)):
        """on = base plane feature, or a model-mm point ON a planar face whose outward normal is `normal`."""
        self.m, self.SM = m, G(m, "SketchManager")
        G(m, "ClearSelection2", True)
        if isinstance(on, tuple):
            X = G(m, "Extension")
            n = np.array(normal, float)
            q = np.array(on, float) / 1000 + n * 0.005          # 5 mm outside the face, shoot back along -n
            ok = X.SelectByRay(q[0], q[1], q[2], -n[0], -n[1], -n[2], 0.0005, 2, False, 0, 0)
            assert ok, "face not found at %s" % (on,)
            sel = G(G(m, "SelectionManager"), "GetSelectedObject6", 1, -1)
            pp = E(E(sel, "IFace2").GetSurface(), "ISurface").PlaneParams
            assert abs(np.dot(np.array(pp[3:6]) * 1000 - np.array(on), n)) < 1e-3, "selected face is not at %s" % (on,)
        else:
            on.Select2(False, 0)
        self.SM.InsertSketch(True)
        T = np.array(G(G(G(m, "GetActiveSketch2"), "ModelToSketchTransform"), "ArrayData"))
        self.R, self.t, self.s = T[:9].reshape(3, 3), T[9:12], T[12]
        self.SM.AddToDB = True

    def k(self, p):
        q = (np.array(p, float) / 1000) @ self.R * self.s + self.t
        return float(q[0]), float(q[1])

    def line(self, a, b):
        (x1, y1), (x2, y2) = self.k(a), self.k(b)
        return self.SM.CreateLine(x1, y1, 0, x2, y2, 0)

    def arc3(self, a, b, mid):
        (x1, y1), (x2, y2), (xm, ym) = self.k(a), self.k(b), self.k(mid)
        return self.SM.Create3PointArc(x1, y1, 0, x2, y2, 0, xm, ym, 0)

    def circle(self, c, r):
        x, y = self.k(c)
        return self.SM.CreateCircleByRadius(x, y, 0, r / 1000 * self.s)

    def rrect(self, x0, y0, x1, y1, z, r):
        """rounded rectangle in a plane z = const (normal Z); r = 0 gives sharp corners"""
        if r <= 0:
            P = [(x0, y0, z), (x1, y0, z), (x1, y1, z), (x0, y1, z)]
            for a, b in zip(P, P[1:] + P[:1]):
                self.line(a, b)
            return
        c = r * (1 - math.sqrt(0.5))
        self.arc3((x0 + r, y0, z), (x0, y0 + r, z), (x0 + c, y0 + c, z))
        self.arc3((x1 - r, y0, z), (x1, y0 + r, z), (x1 - c, y0 + c, z))
        self.arc3((x1, y1 - r, z), (x1 - r, y1, z), (x1 - c, y1 - c, z))
        self.arc3((x0, y1 - r, z), (x0 + r, y1, z), (x0 + c, y1 - c, z))
        self.line((x0 + r, y0, z), (x1 - r, y0, z))
        self.line((x1, y0 + r, z), (x1, y1 - r, z))
        self.line((x1 - r, y1, z), (x0 + r, y1, z))
        self.line((x0, y1 - r, z), (x0, y0 + r, z))

    def done(self):
        self.SM.AddToDB = False
        self.SM.InsertSketch(True)
        f = G(self.m, "FeatureByPositionReverse", 0)
        return f


def _select(m, sk):
    G(m, "ClearSelection2", True)
    sk.Select2(False, 0)


def boss(m, sk, depth, expect_zmax):
    for direction in (False, True):
        _select(m, sk)
        f = G(m, "FeatureManager").FeatureExtrusion3(True, False, direction, 0, 0, depth / 1000, 0.0, False, False, False, False,
                                                       0.0, 0.0, False, False, False, False, True, False, True, 0, 0.0, False)
        if f is not None and abs(bbox(m)[5] - expect_zmax) < 0.01:
            return f
        if f is not None:
            G(m, "EditUndo2", 1)
    raise RuntimeError("boss failed")


def cut(m, sk, depth, thru=False):
    v0 = volume(m)
    for direction in (True, False):
        _select(m, sk)
        f = G(m, "FeatureManager").FeatureCut4(True, False, direction, 1 if thru else 0, 0, (depth or 10) / 1000, 0.0,
                                                 False, False, False, False, 0.0, 0.0, False, False, False, False, False,
                                                 True, True, False, False, False, 0, 0, False, False)
        if f is not None and volume(m) < v0 - 1e-3:
            return f
        if f is not None:
            G(m, "EditUndo2", 1)
    raise RuntimeError("cut failed")


def fillet_vertical_edges(m, r, xy_list):
    G(m, "ClearSelection2", True)
    body = E(G(m, "GetBodies2", 0, True)[0], "IBody2")
    n = 0
    for e in body.GetEdges():
        cp = np.array(E(e, "IEdge").GetCurveParams2()[:6]) * 1000
        a, b = cp[:3], cp[3:6]
        for x, y in xy_list:
            if np.allclose(a[:2], (x, y), atol=0.01) and np.allclose(b[:2], (x, y), atol=0.01) and abs(a[2] - b[2]) > 1:
                n += bool(E(e, "IEntity").Select4(True, None))
    assert n == len(xy_list), "selected %d of %d edges" % (n, len(xy_list))
    f = G(m, "FeatureManager").FeatureFillet(195, r / 1000, 0, 0)
    assert f is not None, "fillet failed"


def new_part():
    tpl = G(sw, "GetUserPreferenceStringValue", 8)
    m = G(sw, "NewDocument", tpl, 0, 0, 0)
    assert m is not None, "new part failed (template %s)" % tpl
    return m


def set_material(m, name="6061-T6 (SS)"):
    try:
        E(m, "IPartDoc").SetMaterialPropertyName2("", "SOLIDWORKS Materials", name)
    except Exception as ex:
        print("material not set:", ex)


# ============================================================================ bracket
m = new_part()
s = Sk(m, plane_by_normal(m, (0, 0, 1)))
s.rrect(0, 0, 120, 80, 0, 0)
boss(m, s.done(), 30, 30)
s = Sk(m, (110, 40, 30)); s.rrect(95, -1, 121, 81, 30, 0); cut(m, s.done(), 12)            # shoulder
s = Sk(m, (40, 40, 30)); s.rrect(15, 20, 65, 60, 30, 6); cut(m, s.done(), 10)              # pocket R6
s = Sk(m, (79, 34, 30)); s.rrect(70, 25, 88, 43, 30, 0); cut(m, s.done(), 8)               # pocket sharp
s = Sk(m, (79, 56, 30)); s.rrect(72, 52, 86, 60, 30, 0.5); cut(m, s.done(), 6)             # slot R0.5
s = Sk(m, (10, 40, 30))
for c in ((8, 8, 30), (8, 72, 30)):
    s.circle(c, 3.3)
cut(m, s.done(), 0, thru=True)
s = Sk(m, (107.5, 40, 18))
for c in ((107.5, 8, 18), (107.5, 72, 18)):
    s.circle(c, 3.3)
cut(m, s.done(), 0, thru=True)
s = Sk(m, (10, 40, 30))
for c in ((40, 10, 30), (40, 70, 30)):
    s.circle(c, 4.75)
cut(m, s.done(), 5.4)
s = Sk(m, (40, 10 + 4.0, 24.6))
for c in ((40, 10, 24.6), (40, 70, 24.6)):
    s.circle(c, 2.75)
cut(m, s.done(), 0, thru=True)
s = Sk(m, (60, 0, 20), normal=(0, -1, 0)); s.circle((60, 0, 15), 2.5); cut(m, s.done(), 10)   # blind hole on front face
fillet_vertical_edges(m, 5, [(0, 0), (0, 80)])
a_h, a_cb, a_ch = math.pi * 3.3 ** 2, math.pi * 4.75 ** 2, math.pi * 2.75 ** 2
expect = (120 * 80 * 30 - 25 * 80 * 12 - (50 * 40 - 4 * 36 * (1 - math.pi / 4)) * 10 - 18 * 18 * 8 - (14 * 8 - 4 * 0.25 * (1 - math.pi / 4)) * 6
          - 2 * a_h * 30 - 2 * a_h * 18 - 2 * (a_cb * 5.4 + a_ch * 24.6) - math.pi * 2.5 ** 2 * 10 - 2 * 30 * 25 * (1 - math.pi / 4))
print("bracket volume %.1f expected %.1f" % (volume(m), expect))
assert abs(volume(m) - expect) < 1, "bracket body differs from the spec"
set_material(m)
p = save_as(m, os.path.join(OUT, "demo_bracket.SLDPRT"))
print("bracket", p, "bbox", bbox(m).tolist(), "volume mm3 %.1f" % volume(m))
close(sw, m)

# ============================================================================ flange
m = new_part()
s = Sk(m, plane_by_normal(m, (0, 0, 1))); s.circle((0, 0, 0), 50); boss(m, s.done(), 12, 12)
s = Sk(m, (40, 0, 12)); s.circle((0, 0, 12), 25); boss(m, s.done(), 20, 32)
s = Sk(m, (0, 20, 32)); s.circle((0, 0, 32), 12.5); cut(m, s.done(), 0, thru=True)
assert abs(volume(m) - (math.pi * 50 ** 2 * 12 + math.pi * 25 ** 2 * 20 - math.pi * 12.5 ** 2 * 32)) < 1, "flange body wrong"
s = Sk(m, (45, 0, 12))
for k in range(6):
    a = math.radians(60 * k)
    s.circle((40 * math.cos(a), 40 * math.sin(a), 12), 3.3)
cut(m, s.done(), 0, thru=True)
s = Sk(m, (0, 20, 32))
for k in range(4):
    a = math.radians(45 + 90 * k)
    s.circle((18 * math.cos(a), 18 * math.sin(a), 32), 4.0)
cut(m, s.done(), 4.4)
z = 32 - 4.4
a0 = math.radians(45)
s = Sk(m, (18 * math.cos(a0), 18 * math.sin(a0), z))
for k in range(4):
    a = math.radians(45 + 90 * k)
    s.circle((18 * math.cos(a), 18 * math.sin(a), z), 2.25)
cut(m, s.done(), 0, thru=True)
set_material(m)
p = save_as(m, os.path.join(OUT, "demo_flange.SLDPRT"))
print("flange", p, "bbox", bbox(m).tolist(), "volume mm3 %.1f" % volume(m))
close(sw, m)
print("demo parts in", OUT)
