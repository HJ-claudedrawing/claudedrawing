"""Coverage-check mutations that used to pass with 0 missing (2026-12-14 review), on made-up parts (no SolidWorks).

    python tests/checker_test.py

Each case is a pair: the right drawing passes, the mutated one is caught.
 holes     depth 51.3 vs 51.35; P.C.D pitch 90 vs 45 and an uneven pattern; far-side counterbore; countersink
 fillets   '99x R1' on a feature with 4 places
 oblique   an angle note with the wrong angle; same area but unrelated directions are two groups
 radii     a single 'R5' for 4 sketch corners (warning); 'Nx' / a general note / a Ø callout clear it
 rows      '16x 16' + '17x 10.8' locate 17 grooves; one groove missing on the part breaks the row; a stray '2x 10'
 waivers   one without a reason is ignored and listed; an unused one is listed
 survey    a countersink is a cone at the hole's mouth opening outward; other coaxial cones are not
"""
import copy
import os
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import coverage as cov  # noqa: E402

out = []


def ok(name, cond, info=""):
    out.append(("ok   " if cond else "FAIL ") + name + ("" if cond else "  %s" % (str(info)[:400],)))


EYE = [[1, 0, 0], [0, 0, 1], [0, -1, 0]]                 # front view F: sheet x = model x, sheet y = model z
VIEWS = [{"name": "F", "sheet_x": "x", "sheet_y": "z", "R": EYE, "t": [0, 0, 0], "s": 1, "outline": [0, 0, 200, 100]},
         {"name": "T", "sheet_x": "x", "sheet_y": "y", "R": [[1, 0, 0], [0, 1, 0], [0, 0, 1]], "t": [0, 0, 0], "s": 1,
          "outline": [0, 120, 200, 220]}]


def base_survey():
    return {"class": {"class": "prismatic", "reason": "-", "datums": [{"type": "face", "axis": a, "pos": 0.0} for a in "xyz"]},
            "hole_sets": [], "planes": {"x": [], "y": [], "z": [], "oblique": []}, "internal_radii": [], "rounds": [],
            "faces": [], "fillet_features": [], "chamfer_features": [], "thin_faces": [], "hole_faces": []}


def inv(items):
    return {"views": VIEWS, "items": items}


def hole_set(dia, n, thru=True, depth=None, cbore=None, cbore_far=None, csk=None, pattern=None, axis=(0, 0, 1)):
    holes = [{"line": [10.0 + 20 * k, 30.0, 0.0], "entry": [10.0 + 20 * k, 30.0, 10.0]} for k in range(n)]
    return {"sig": {"dia": dia, "thru": thru, "depth": depth, "cbore": cbore, "cbore_far": cbore_far, "csk": csk},
            "axis": list(axis), "axis_name": "z", "count": n, "holes": holes, "pattern": pattern}


def callout(dia, n, suffix, below="", view="T", c=(10.0, 30.0, 10.0)):
    return {"type": "dim", "name": "D%s" % dia, "view": view, "dim_type": 6, "value": dia,
            "text": {"1": ("%dx " % n if n > 1 else "") + "<MOD-DIAM>", "2": suffix, "3": "", "4": below},
            "entities": [{"kind": "arc", "c": list(c), "r": dia / 2, "ax": [0, 0, 1], "a": list(c), "b": list(c)}]}


def holes(S, items):
    return cov.check(S, inv(items))["holes"][0]


def main():
    # ------------------------------------------------------------------ holes
    S = base_survey()
    S["hole_sets"] = [hole_set(5.0, 1, thru=False, depth=51.3)]
    ok("hole: DP 51.3 -> ok", holes(S, [callout(5.0, 1, " DP 51.3")])["ok"])
    h = holes(S, [callout(5.0, 1, " DP 51.35")])
    ok("hole: DP 51.35 on a 51.3 hole -> caught", not h["ok"] and "depth" in h["problems"][0], h)

    pat = {"pcd": 70.0, "pitch": 90.0, "equal_pitch": True, "angles": [0, 90, 180, 270], "center": [40, 30, 0]}
    S["hole_sets"] = [hole_set(4.5, 4, pattern=pat)]
    good = callout(4.5, 4, " 관통", "P.C.D: <MOD-DIAM>70, 90<MOD-DEG>")
    ok("hole: P.C.D Ø70, 90° -> ok", holes(S, [good])["ok"], holes(S, [good]))
    h = holes(S, [callout(4.5, 4, " 관통", "P.C.D: <MOD-DIAM>70, 45<MOD-DEG>")])
    ok("hole: P.C.D pitch 45° on a 90° pattern -> caught", not h["ok"] and any("pitch" in p for p in h["problems"]), h)
    S["hole_sets"][0]["pattern"] = dict(pat, equal_pitch=False, angles=[0, 80, 180, 270])
    h = holes(S, [good])
    ok("hole: uneven pattern with one P.C.D pitch -> caught", not h["ok"] and any("not equally spaced" in p for p in h["problems"]), h)

    S["hole_sets"] = [hole_set(4.5, 1, cbore=[8, 4.4], cbore_far=[9, 5])]
    h = holes(S, [callout(4.5, 1, " 관통", "<HOLE-SPOT> <MOD-DIAM>8 <HOLE-DEPTH> 4.4")])
    ok("hole: far-side Ø9 ↧ 5 counterbore not stated -> caught", not h["ok"] and any("far-side" in p for p in h["problems"]), h)
    h = holes(S, [callout(4.5, 1, " 관통", "<HOLE-SPOT> <MOD-DIAM>8 <HOLE-DEPTH> 4.4\n<HOLE-SPOT> <MOD-DIAM>9 <HOLE-DEPTH> 5")])
    ok("hole: both counterbores stated -> ok", h["ok"], h)
    S["hole_sets"] = [hole_set(4.5, 1, cbore=[8, 4.4], cbore_far=[8, 4.4])]
    h = holes(S, [callout(4.5, 1, " 관통", "<HOLE-SPOT> <MOD-DIAM>8 <HOLE-DEPTH> 4.4")])
    ok("hole: same counterbore both sides without '(양면)' -> caught", not h["ok"], h)
    h = holes(S, [callout(4.5, 1, " 관통", "<HOLE-SPOT> <MOD-DIAM>8 <HOLE-DEPTH> 4.4 (양면)")])
    ok("hole: '(양면)' -> ok", h["ok"], h)
    S["hole_sets"] = [hole_set(4.5, 1, cbore=[18, 4.4])]
    h = holes(S, [callout(4.5, 1, " 관통", "<HOLE-SPOT> <MOD-DIAM>8 <HOLE-DEPTH> 4.4")])
    ok("hole: counterbore Ø8 written for a Ø18 one -> caught (no substring match)", not h["ok"], h)

    S["hole_sets"] = [hole_set(4.5, 1, csk=[{"side": "hi", "dia": 8.0, "angle": 90.0}])]
    h = holes(S, [callout(4.5, 1, " 관통")])
    ok("hole: countersink not stated -> caught", not h["ok"] and any("countersink" in p for p in h["problems"]), h)
    h = holes(S, [callout(4.5, 1, " 관통", "<HOLE-SINK> <MOD-DIAM>8 X 90<MOD-DEG>")])
    ok("hole: countersink stated -> ok", h["ok"], h)
    S["hole_sets"] = [hole_set(4.5, 1, csk=[{"side": "hi", "dia": 8.0 + k, "angle": 20.0} for k in range(5)])]
    R = cov.check(S, inv([callout(4.5, 1, " 관통")]))
    ok("hole: a noisy countersink list from an old survey is skipped with a note", R["holes"][0]["ok"]
       and any("old survey" in n for n in R["notes"]), R["notes"])

    # ------------------------------------------------------------------ fillet count excess
    S = base_survey()
    chains = [{"id": "필렛1#%d" % (k + 1), "center": [10.0 * k, 0, 0], "side": "in", "axes": "z", "via": ["필렛1"], "r": [1.0],
               "surfaces": [{"kind": "cyl", "c": [10.0 * k, 0, 0], "ax": [0, 0, 1], "r": 1.0}], "faces": [100 + k]} for k in range(4)]
    S["fillet_features"] = [{"name": "필렛1", "r": 1.0, "chains": chains, "suppressed": False}]

    def rcall(n):
        return {"type": "dim", "name": "RD1", "view": "T", "dim_type": 5, "value": 1.0,
                "text": {"1": ("%dx " % n if n > 1 else "") + "R", "2": "", "3": "", "4": ""},
                "entities": [{"kind": "arc", "c": [0, 0, 5.0], "r": 1.0, "ax": [0, 0, 1], "a": [1.0, 0, 5.0], "b": [0, 1.0, 5.0]}]}
    import geom
    real = geom.on_surface
    geom.on_surface = lambda p, s: abs(np.hypot(p[0] - s["c"][0], p[1] - s["c"][1]) - s["r"]) < 0.01
    try:
        R = cov.check(S, inv([rcall(4)]))
        ok("fillet: '4x R1' on 4 places -> all covered", R["missing_total"] == 0 and not R["count_excess"], R["fillets"])
        R = cov.check(S, inv([rcall(99)]))
        ok("fillet: '99x R1' on 4 places -> caught as excess", R["count_excess"] and R["count_excess"][0]["says"] == 99
           and R["missing_total"] == 1, R.get("count_excess"))
    finally:
        geom.on_surface = real

    # ------------------------------------------------------------------ oblique faces
    R2 = 0.70711
    rib = {"i": 1, "kind": "plane", "area": 200.0, "box": [-10, 10, 0, 0, 20, 20], "n": [R2, R2, 0.0], "axis": None,
           "p": [0.0, 10.0, 0.0], "feature": "보스-돌출2"}
    other = {"i": 2, "kind": "plane", "area": 200.0, "box": [60, 0, 0, 70, 10, 10], "n": [0.0, 0.6, 0.8], "axis": None,
             "p": [65.0, 5.0, 5.0], "feature": "컷-돌출9"}
    So = {"faces": [rib, other], "hole_faces": [], "thin_faces": [], "chamfer_features": [], "fillet_features": []}
    edge = {"kind": "line", "a": [-10.0, 20.0, 10.0], "b": [0.0, 10.0, 10.0]}

    def note(t):
        return {"type": "note", "name": "N1", "view": "F", "text": t, "entities": [edge]}
    g = cov.oblique_faces(So, [note("구배 10°")], {})["groups"]
    gr = next(x for x in g if 1 in x["faces"])
    ok("oblique: '10°' on a 45° face -> still missing, wrong angle named", gr["status"] == "missing" and gr["wrong_angle"], gr)
    g = cov.oblique_faces(So, [note("45°")], {})["groups"]
    ok("oblique: '45°' on a 45° face -> defined", next(x for x in g if 1 in x["faces"])["status"] == "defined", g)
    ok("oblique: same area, unrelated directions -> two groups", len(g) == 2, [x["faces"] for x in g])
    ok("oblique: angle reading of a face", cov._angle_fits(45, [R2, R2, 0]) and cov._angle_fits(36.87, [0, 0.6, 0.8])
       and not cov._angle_fits(10, [R2, R2, 0]))

    # ------------------------------------------------------------------ sketch radii per place (warning)
    S = base_survey()
    S["internal_radii"] = [{"r": 5.0, "faces": [10 + k], "features": ["컷-돌출1"]} for k in range(4)]

    def r5(n=1, kind="dim", text=None):
        if kind == "dim":
            return {"type": "dim", "name": "RD5", "view": "T", "dim_type": 5, "value": 5.0,
                    "text": {"1": ("%dx " % n if n > 1 else "") + "R", "2": "", "3": "", "4": ""}, "entities": []}
        return {"type": "note", "name": "N9", "view": "T", "text": text, "entities": []}
    w = cov.check(S, inv([r5(1)]))["radii_warnings"]
    ok("radii: one 'R5' for 4 corners -> warning", w and w[0]["places"] == 4 and w[0]["called"] == 1, w)
    ok("radii: the warning is not counted as missing", cov.check(S, inv([r5(1)]))["missing_total"] == 0)
    ok("radii: '4x R5' -> no warning", not cov.check(S, inv([r5(4)]))["radii_warnings"])
    ok("radii: general note '지시하지 않은 모깎기 R5' -> no warning",
       not cov.check(S, inv([r5(1), r5(kind="note", text="지시하지 않은 모깎기 R5")]))["radii_warnings"])

    # ------------------------------------------------------------------ linear pattern rows
    S = base_survey()
    walls = [10 + 16 * k for k in range(17)] + [20.8 + 16 * k for k in range(17)]
    S["planes"]["x"] = [{"pos": float(x), "faces": [200 + i]} for i, x in enumerate(walls)]

    def lin(x1, x2, prefix="", name="D"):
        return {"type": "dim", "name": name, "view": "F", "dim_type": 2, "value": abs(x2 - x1),
                "text": {"1": prefix, "2": "", "3": "", "4": ""},
                "entities": [{"kind": "line", "a": [x1, 0, 0], "b": [x1, 0, 10]}, {"kind": "line", "a": [x2, 0, 0], "b": [x2, 0, 10]}]}
    row = [lin(0, 10, name="first"), lin(10, 26, "16x ", "pitch"), lin(10, 20.8, "17x ", "groove")]
    R = cov.check(S, inv(row))
    ok("rows: '16x 16' + '17x 10.8' locate all 34 groove walls", not R["positions"]["x"]["missing"], R["positions"]["x"]["missing"][:4])
    S2 = copy.deepcopy(S)
    S2["planes"]["x"] = [p for p in S2["planes"]["x"] if abs(p["pos"] - (10 + 16 * 8)) > 0.01]
    R = cov.check(S2, inv(row))
    ok("rows: a groove wall missing on the part -> the row is not taken, walls stay unlocated", R["positions"]["x"]["missing"],
       R["notes"])
    S3 = base_survey()
    S3["planes"]["x"] = [{"pos": 0.0, "faces": [1]}, {"pos": 10.0, "faces": [2]}, {"pos": 30.0, "faces": [3]}]
    R = cov.check(S3, inv([lin(0, 10, "2x ")]))
    ok("rows: a stray '2x 10' does not locate a plane at 30", any("30" in m for m in R["positions"]["x"]["missing"]), R["positions"]["x"])

    # ------------------------------------------------------------------ waivers
    R = cov.check(S3, inv([lin(0, 10)]), [{"what": "plane x 30", "reason": ""}, {"what": "plane x 99", "reason": "old"}])
    ws = R["waivers"]
    ok("waivers: no reason -> ignored and listed; unused listed", ws["no_reason"] == ["plane x 30"] and ws["unused"] == ["plane x 99"]
       and R["missing_total"] >= 1, ws)
    R = cov.check(S3, inv([lin(0, 10)]), [{"what": "plane x 30", "reason": "가공 기준 아님"}])
    ok("waivers: with a reason -> applied and counted", R["waivers"]["applied"] == 1 and not R["positions"]["x"]["missing"], R["waivers"])
    txt = cov.text_report(cov.check(S3, inv([lin(0, 10)]), [{"what": "plane x 99", "reason": "old"}]))
    ok("waivers: the report says which waivers were not used", "NOT USED" in txt, txt[-300:])

    # ------------------------------------------------------------------ survey: countersink detection
    import survey

    def ring(r, z, n=48):
        a = np.linspace(0, 2 * np.pi, n, endpoint=False)
        return np.c_[r * np.cos(a), r * np.sin(a), np.full(n, z)]
    cyl = {"i": 0, "kind": "cyl", "concave": True, "r": 2.25, "ax": np.array([0.0, 0, 1]), "org": np.array([0.0, 0, 0]),
           "tv": np.r_[ring(2.25, 0.0), ring(2.25, 10.0)], "area": 141.0}
    sink = {"i": 1, "kind": "cone", "ax": np.array([0.0, 0, 1]), "org": np.array([0.0, 0, 0]), "half_angle": 45.0,
            "tv": np.r_[ring(2.25, 10.0), ring(4.0, 11.75)], "area": 30.0}
    inner = {"i": 2, "kind": "cone", "ax": np.array([0.0, 0, 1]), "org": np.array([0.0, 0, 0]), "half_angle": 10.0,
             "tv": np.r_[ring(2.25, 4.0), ring(3.0, 5.0)], "area": 5.0}
    draft = {"i": 3, "kind": "cone", "ax": np.array([0.0, 0, 1]), "org": np.array([0.0, 0, 0]), "half_angle": 10.0,
             "tv": np.r_[ring(4.5, 10.0), ring(5.5, 11.0)], "area": 20.0}
    faces = [cyl, sink, inner, draft]
    st = survey.hole_stacks(faces, survey.merge_cylinders(faces))
    ok("survey: only the cone at the hole's mouth is a countersink", len(st) == 1 and st[0]["csk"] == [{"side": "hi", "dia": 8.0, "angle": 90.0}],
       st and st[0]["csk"])

    # ------------------------------------------------------------------ layout: text inside the title block
    import check
    tinfo = {"blocked": [[0, 0, 40, 20]], "frame": [0, 0, 200, 150], "fields": [{"x": 30, "y": 5}]}
    found = check._lint_page([{"text": "R5", "box": [5, 5, 10, 9]}], np.zeros((0, 4)), tinfo, None)
    ok("layout: a callout wholly inside the title block -> caught", any(f["kind"] == "text-on-template-box" for f in found), found)
    found = check._lint_page([{"text": "1:1", "box": [5, 5, 10, 9]}, {"text": "홍길동", "box": [28, 3, 34, 7]}], np.zeros((0, 4)), tinfo, None)
    ok("layout: the scale and a field value in the title block -> fine", not found, found)

    # ------------------------------------------------------------------ revise: additions far from the marks
    import revise
    before = {"items": [{"view": "V", "type": "dim", "name": "D1", "text": "10", "value": 10, "box": [10, 10, 15, 13], "page": 0}]}
    after = {"items": before["items"] + [
        {"view": "V", "type": "dim", "name": "D2", "text": "20", "value": 20, "box": [22, 10, 27, 13], "page": 0},
        {"view": "V", "type": "dim", "name": "D3", "text": "30", "value": 30, "box": [150, 100, 155, 103], "page": 0}]}
    d = revise.compare(before, after, [{"box": [5, 5, 20, 20], "page": 0}])
    ok("revise: a new dim beside the mark is fine, one far away counts as outside",
       [x["item"][2] for x in d["added_outside"]] == ["D3"] and len(d["added"]) == 2, d)

    print("\n".join(out))
    bad = sum(1 for l in out if l.startswith("FAIL"))
    print("\n%d ok, %d failed" % (len(out) - bad, bad))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
