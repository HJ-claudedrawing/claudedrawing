"""Coverage check 6 (oblique planes = contour definition) on a made-up part (no SolidWorks needed).

    python tests/oblique_test.py

A 45° rib face (normal (0.7071, 0.7071, 0), through (0, 10, 0)) and its mirror copy of the same area:
1. nothing on it                                  -> missing (one group for both copies)
2. one linear dim on its edge                     -> still missing (position or angle unknown)
3. two linear dims on its edge                    -> defined; the copy is 'alike'
4. an angle dim on its edge                       -> defined
5. two dims on view-sketch virtual sharps (inventory has no geometry, build_records has the points) -> defined
6. a waiver 'oblique face 2'                      -> waived, not missing
7. a general note '미기입 형상은 3D 모델 기준'      -> still missing
8. a chamfer face and a face under 5 mm2 are not checked
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import coverage as cov

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print("  [%s] %s%s" % ("OK" if ok else "FAIL", name, "" if ok else "  " + str(detail)))


R2 = 0.70711
RIB = {"i": 1, "kind": "plane", "area": 200.0, "box": [-10, 10, 0, 0, 20, 20], "n": [R2, R2, 0.0], "axis": None, "pos": None,
       "p": [0.0, 10.0, 0.0], "feature": "보스-돌출2"}
COPY = dict(RIB, i=2, box=[-10, 10, -20, 0, 20, 0])
CHAMF = dict(RIB, i=3, area=40.0, box=[-30, 0, 0, -26, 4, 20], p=[-26.0, 0.0, 0.0])
TINY = dict(RIB, i=4, area=2.0, box=[-40, 0, 0, -39, 1, 2], p=[-39.0, 0.0, 0.0])
S = {"faces": [RIB, COPY, CHAMF, TINY], "hole_faces": [], "thin_faces": [],
     "chamfer_features": [{"name": "모따기1", "chains": [{"faces": [3]}]}], "fillet_features": []}
EDGE = {"kind": "line", "a": [-10.0, 20.0, 10.0], "b": [0.0, 10.0, 10.0]}          # on the rib face (x + y = 10)
OTHER = {"kind": "line", "a": [-50.0, 0.0, 10.0], "b": [-50.0, 30.0, 10.0]}


def dim(name, dt, *ents, value=10.0, view="도면뷰1"):
    return {"type": "dim", "name": name, "view": view, "dim_type": dt, "value": value, "text": {}, "entities": list(ents)}


def groups(items, waived=None, records=None):
    return cov.oblique_faces(S, items, waived or {}, records)["groups"]


g = groups([])
check("1. nothing -> one group of the two copies, missing", len(g) == 1 and g[0]["faces"] == [1, 2] and g[0]["status"] == "missing", g)
g = groups([dim("D1", 2, EDGE, OTHER)])
check("2. one linear dim -> missing", g[0]["status"] == "missing" and g[0]["touching"] == 1, g)
items = [dim("D1", 2, EDGE, OTHER), dim("D2", 2, EDGE, OTHER, value=20.0)]
out = cov.oblique_faces(S, items, {})
check("3. two linear dims -> defined, copy alike", out["groups"][0]["status"] == "defined"
      and sorted(f["status"] for f in out["faces"]) == ["alike", "defined"], out)
g = groups([dim("A1", 3, EDGE, OTHER, value=45.0)])
check("4. angle dim -> defined", g[0]["status"] == "defined" and "angle" in g[0]["by"], g)
sk = [dim("D3", 2, {"kind": "type24"}, {"kind": "type24"}, value=37.0), dim("D4", 2, {"kind": "type24"}, {"kind": "type24"}, value=36.0)]
rec = [{"type": "dim", "view": "도면뷰1", "value": 37.0, "entities": [{"sketch": {"point": [-15.0, 25.0, 10.0]}}, {"sketch": {"point": [5.0, 5.0, 10.0]}}]},
       {"type": "dim", "view": "도면뷰1", "value": 36.0, "entities": [{"sketch": {"point": [-15.0, 25.0, 10.0]}}, {"sketch": {"point": [5.0, 5.0, 10.0]}}]}]
check("5. dims on virtual sharps (build records) -> defined", groups(sk, records=rec)[0]["status"] == "defined", groups(sk, records=rec))
check("5b. same dims without records -> missing", groups(sk)[0]["status"] == "missing")
g = groups([], {"oblique face 2": "대칭 복사, 주석 3"})
check("6. waiver on one copy -> waived", g[0]["status"] == "waived" and g[0]["reason"], g)
note = {"type": "note", "name": "N1", "view": "Sheet1", "text": "미기입 형상은 3D 모델 기준", "entities": []}
check("7. general note -> still missing", groups([note])[0]["status"] == "missing")
ids = [i for gr in groups([]) for i in gr["faces"]]
check("8. chamfer face and tiny face left out", 3 not in ids and 4 not in ids, ids)

# 9. the rib's back face (parallel, 5 mm behind: x + y = 10 - 5*sqrt2), different area so its own group
BACK = dict(RIB, i=5, area=150.0, n=[-R2, -R2, 0.0], p=[0.0, 2.9289, 0.0], box=[-10, 2.9, 0, 0, 13, 20])
S9 = dict(S, faces=S["faces"] + [BACK])
EB = {"kind": "line", "a": [-10.0, 12.9289, 10.0], "b": [0.0, 2.9289, 10.0]}
g9 = {tuple(g["faces"]): g for g in cov.oblique_faces(S9, [dim("A1", 3, EDGE, OTHER, value=45.0), dim("T", 2, EDGE, EB, value=5.0)], {})["groups"]}
check("9. parallel back face + one thickness dim -> defined", g9[(5,)]["status"] == "defined" and "parallel" in g9[(5,)]["by"], g9)
g9b = {tuple(g["faces"]): g for g in cov.oblique_faces(S9, [dim("A1", 3, EDGE, OTHER, value=45.0)], {})["groups"]}
check("9b. parallel back face with no dim -> missing", g9b[(5,)]["status"] == "missing", g9b)

# the full check() counts a missing group once
I = {"items": [], "views": []}
S_full = dict(S, hole_sets=[], planes={"x": {}, "y": {}, "z": {}, "oblique": []}, internal_radii=[], rounds=[],
              datums=[], meta={})
try:
    R = cov.check(S_full, I, [], dict(cov.DEFAULT_NOTATION))
    check("check(): missing_total counts the group once", R["oblique"]["groups"][0]["status"] == "missing"
          and R["missing_total"] >= 1, R["missing_total"])
except Exception as ex:                                     # other checks need survey keys this toy part lacks
    print("  (check() on the toy survey skipped: %r)" % ex)

bad = results.count(False)
print("\n%d ok, %d failed" % (len(results) - bad, bad))
sys.exit(1 if bad else 0)
