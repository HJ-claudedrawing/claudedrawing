"""Coverage check: is every element of the part defined by the drawing?

    python coverage.py <job dir> [--drawing X.SLDDRW]

Inputs: <work>/survey.json (from survey.py), the drawing (read through inventory.py),
optional <work>/waivers.json: [{"what": "plane z 24.6", "reason": "주석 5"}, {"what": "R2.5", ...}].

Checks
 1. hole sets: callout quantity per diameter = holes found; text has 관통 / DP n / ⌴ / P.C.D as needed.
    All callout words are read in the user's notation (preferences qty_format, word_thru, word_tap,
    depth_prefix, pcd_format, pattern_format; see Notation), so changing the notation never changes the result
    A tapped hole (the survey sees its tap drill, e.g. Ø10.5 for M12x1.5) is called out by a leader note
    'Nx M12x1.5 탭 ...' attached to its edge instead of a diameter dimension
 2. positions: on each axis, every plane position (outer faces, steps, pocket walls and floors) and
    every hole centre must be connected to the datum through linear dimensions
    (a dimension symmetric about a connected position connects both ends; P.C.D callouts locate their holes)
 1b. values are compared as numbers (DP 51.35 is not 51.3, ⌴ Ø8 is not Ø18); counterbore on the far side ('(양면)' or
    its own line), countersink (dia X angle), P.C.D pitch angle = the part's equal pitch (an uneven pattern has none)
 2b. linear rows: '16x' + pitch 16 connects a whole row when every position of it exists on the part; '17x' + 10.8 on
    one groove of that row adds the same offset at every row position
 3. radii: every internal radius / outer round value appears in a radius dimension or a note; per place, a warning
    when the callouts' 'Nx' add up to fewer than the sketch radius places (not counted as missing yet)
 4. FeatureManager fillet and chamfer features, PER PLACE: each place (chain of faces, incl. pattern and
    mirror copies) needs an R / C callout attached to it, an 'Nx' callout of the same shape, a general
    note ('R0.5 이하', '지시하지 않은 모깎기 R3') or a waiver
 4b. a callout claiming more places than the part has ('99x R1' for 64) is one missing
 5. outer diameters (round parts) appear as a dimension value
 6. oblique planes (contour definition): a face that is not normal to x / y / z (a slanted rib, the side of
    a radial pocket, a draft) needs its orientation AND position on the drawing: an angle dimension on one
    of its edges, or two linear dimensions to points on it (its edges, or virtual sharps drawn with
    D.spoint), or a leader note with an angle. A face parallel to a defined one needs only one linear dim
    (its offset, e.g. a wall thickness). Faces of the same area (pattern / mirror copies) count as one group. A general note ('3D 모델 기준') does NOT cover it: either dimension it or waive it in
    waivers.json ({"what": "oblique face 157", "reason": ...}). Chamfer / fillet faces, thin faces (MDL)
    and faces under 5 mm2 are left out. (Checks 2 and 5 only see faces normal to an axis, so without this a
    drawing passes with a slanted wall nobody located.)
Anything not covered is listed with where it is in the model. Exit code 1 if something is missing.
"""
import json
import math
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import numpy as np
import geom
import job as jobmod

AXN = "xyz"
TOL = 0.011


def _num(x):
    return ("%.3f" % float(x)).rstrip("0").rstrip(".")


def _cands(ent, i, view):
    """possible model coordinates along axis i that this attached entity can stand for"""
    k = ent.get("kind")
    if k == "line" or k == "curve":
        a, b = ent["a"][i], ent["b"][i]
        return [a] if abs(a - b) < TOL else [a, b]
    if k == "arc":
        c, r, ax = ent.get("c"), ent["r"], ent.get("ax", [0, 0, 1])
        if c is None:
            return []
        if abs(abs(ax[i]) - 1) < 1e-3:
            return [c[i]]
        return [c[i], c[i] - r, c[i] + r]
    if k == "vertex":
        return [ent["p"][i]]
    if k == "sketch" and view and view.get("R"):
        R = np.array(view["R"])
        t = np.array(view["t"])
        s = view["s"]
        out = []
        for q in ent.get("sheet_pts", []):
            for col in (0, 1):
                if abs(abs(R[i, col]) - 1) < 1e-4:
                    out.append((q[col] - t[col]) / (s * R[i, col]))
        return out
    return []


DEFAULT_NOTATION = {"qty_format": "{n}x ", "depth_prefix": "DP ", "word_thru": "관통", "word_tap": "탭",
                    "pcd_format": "P.C.D: Ø{d}, {a}°", "pattern_format": "{n}x 등간격 ({a}°)"}


def _lit(s):
    """literal text as a pattern; any run of spaces (or none) may stand between its words"""
    return r"\s*".join(re.escape(w) for w in str(s).split())


def _qty_re(fmt):
    """'{n}x ' -> (\\d+)\\s*[xX×];  '{n}-' -> (\\d+)\\s*-;  '({n})' -> \\(\\s*(\\d+)\\s*\\)"""
    pre, _, post = str(fmt).partition("{n}")
    pre, post = pre.strip(), post.strip()
    if not pre and not post:                                # bare number: only right before Ø or a thread size
        return r"(\d+)\s*(?=Ø|<MOD-DIAM>|M\d)"
    tail = "[xX×]" if post.lower() in ("x", "×") else _lit(post)
    return (_lit(pre) + r"\s*" if pre else "") + r"(\d+)" + (r"\s*" + tail if post else "")


def _pcd_re(fmt):
    """pcd_format with {d} / {a} as number groups, e.g. 'P.C.D: Ø{d}, {a}°' or 'PCD Ø{d} / {a}°'"""
    parts = []
    for tok in re.split(r"(\{d\}|\{a\})", str(fmt)):
        if tok in ("{d}", "{a}"):
            parts.append(r"(?P<%s>\d+(?:\.\d+)?)" % tok[1])
        elif tok.strip():
            parts.append(_lit(tok))
    return r"\s*".join(parts)


def _pattern_re(fmt):
    """pattern_format with {n} / {a} as number groups, e.g. '{n}x 등간격 ({a}°)' -> '톱니 16x 등간격 (22.5°)'"""
    parts = []
    for tok in re.split(r"(\{n\}|\{a\})", str(fmt)):
        if tok == "{n}":
            parts.append(r"(?<![\d.])(?P<n>\d+)")
        elif tok == "{a}":
            parts.append(r"(?P<a>\d+(?:\.\d+)?)")
        elif tok.strip():
            parts.append(_lit(tok))
    return r"\s*".join(parts)


class Notation:
    """How this user's callouts are written (preferences: qty_format, depth_prefix, word_thru, word_tap, pcd_format),
    turned back into patterns so the check reads exactly what drawlib wrote. Changing the notation changes only
    words and symbols, never numbers or the edges a callout points at, so the coverage result must not change.
    The shipped default notation is always accepted as well (an old-style callout still counts)."""

    def __init__(self, prefs=None):
        p = dict(DEFAULT_NOTATION)
        p.update({k: v for k, v in (prefs or {}).items() if k in DEFAULT_NOTATION and v is not None})
        both = lambda k, f: list(dict.fromkeys([f(p[k]), f(DEFAULT_NOTATION[k])]))
        self.qty = both("qty_format", _qty_re)
        self.pcd = both("pcd_format", _pcd_re)
        self.pattern = both("pattern_format", _pattern_re)
        # loose form, as before: the format's leading word ('P.C.D', 'PCD') followed somewhere by the diameter
        self.pcd_words = [w for w in dict.fromkeys(str(f).split("{d}")[0].strip().rstrip(" :Ø,").strip()
                                                   for f in (p["pcd_format"], DEFAULT_NOTATION["pcd_format"])) if w]
        dp = str(p["depth_prefix"]).strip()
        self.depth_words = list(dict.fromkeys([w for w in (dp, "DP") if w]))
        self.depth_re = r"(?:%s)\s*(\d+(?:\.\d+)?)" % "|".join(_lit(w) for w in self.depth_words)
        self.thru = str(p["word_thru"]).strip() or DEFAULT_NOTATION["word_thru"]
        self.tap = str(p["word_tap"]).strip() or DEFAULT_NOTATION["word_tap"]
        self.depth_word = dp

    def count(self, text1):
        """quantity at the start of a callout ('8x Ø4.5' / '8-Ø4.5' -> 8), 1 when it has none"""
        for q in self.qty:
            m = re.match(r"\s*" + q, text1 or "")
            if m:
                return int(m.group(1))
        return 1

    def counts(self, text):
        """every quantity anywhere in the text ('R5 / 6x 포켓' -> [6])"""
        out = []
        for q in self.qty:
            out += [int(x) for x in re.findall(q, text or "")]
        return out

    def pattern_n(self, text):
        """instance count of an equal-spacing pattern note ('톱니 16x 등간격 (22.5°)' -> 16), None when it states none"""
        t = str(text or "").replace("<MOD-DEG>", "°").replace("<MOD-DIAM>", "Ø")
        for q in self.pattern:
            m = re.search(q, t)
            if m:
                return int(m.group("n"))
        return None

    def pcd_values(self, text):
        """P.C.D diameter candidates in a callout (text with Ø / °), or None when the callout states no P.C.D"""
        for r in self.pcd:
            m = re.search(r, text or "")
            if m:
                return [float(m.group("d"))]
        for w in self.pcd_words:
            if w in (text or ""):
                return [float(x) for x in re.findall(r"\d+(?:\.\d+)?", text.split(w, 1)[1])]
        return None

    def has_depth(self, text, depth):
        """the depth word (DP / the user's depth_prefix) followed by exactly this depth (51.35 is not 51.3)"""
        if not self.depth_word:                             # depth_prefix "" : the number alone states the depth
            return any(abs(x - float(depth)) < TOL for x in _numbers(text))
        return any(abs(float(x) - float(depth)) < TOL for x in re.findall(self.depth_re, text or ""))

    def pcd_angle(self, text):
        """the pitch angle a P.C.D callout states ('P.C.D: Ø70, 120°' -> 120.0), or None"""
        for r in self.pcd:
            m = re.search(r, text or "")
            if m and "a" in m.groupdict() and m.group("a"):
                return float(m.group("a"))
        return None


def _numbers(text):
    """every number in a text, as floats ('⌴ Ø8 ↧ 4.4' -> [8.0, 4.4])"""
    return [float(x) for x in re.findall(r"(?<![\d.])\d+(?:\.\d+)?", str(text or ""))]


def _has_values(text, *vals):
    """all these values appear as whole numbers in the text (8 is not found in 18 or 8.5)"""
    got = _numbers(text)
    return all(any(abs(g - float(v)) < TOL for g in got) for v in vals)


def _lines_with(full, symbol):
    return [ln for ln in str(full or "").splitlines() if symbol in ln] or ([full] if symbol in str(full or "") else [])


def _hole_n(text1, notation=None):
    return (notation or Notation()).count(text1)


def _part(t, k):
    """dim text part k (1 prefix, 2 suffix, 3 above, 4 below); keys are strings after a JSON round trip"""
    return t.get(k) or t.get(str(k)) or ""


def _text(it):
    t = it.get("text")
    s = " ".join(str(_part(t, k)) for k in (1, 2, 3, 4)) if isinstance(t, dict) else str(t or "")
    return s.replace("<MOD-DIAM>", "Ø").replace("<MOD-DEG>", "°")


def _points(ent):
    k = ent.get("kind")
    if k in ("arc", "line", "curve") and ent.get("a") is not None:
        return [ent["a"], ent["b"]]
    if k == "vertex":
        return [ent["p"]]
    return []


def _touches(ent, place):
    """the annotation's attached model edge / vertex lies on one of the place's faces"""
    pts = _points(ent)
    return bool(pts) and any(all(geom.on_surface(p, s) for p in pts) for s in place["surfaces"])


def _general_rules(items):
    """free notes (no leader): 'R0.15 이하' covers r <= 0.15; '지시하지 않은 모깎기 R3' / '일반 R3' / '전체 R3' covers r = 3"""
    le = {"R": [], "C": []}
    eq = {"R": [], "C": []}
    for it in items:
        if it["type"] != "note" or it.get("entities"):
            continue
        for line in _text(it).splitlines():
            for k in ("R", "C"):
                le[k] += [float(x) for x in re.findall(r"%s\s*(\d+(?:\.\d+)?)\s*이하" % k, line)]
                if re.search(r"지시\s*(하지\s*)?(않은|없는)|일반|전체|모든", line):
                    eq[k] += [float(x) for x in re.findall(r"%s\s*(\d+(?:\.\d+)?)(?![\d.]|\s*이하)" % k, line)]
    return le, eq


def _quantities(it, notation=None):
    """'Nx' numbers in an annotation (in the user's qty_format): (prefix / first-line number or 1, every one in the text)"""
    N = notation or Notation()
    t = it.get("text")
    first = (_part(t, 1) if isinstance(t, dict) else _text(it).split("\n")[0]) or ""
    return N.count(first), N.counts(_text(it))


def _gap(a, b):
    """distance between two sheet boxes [x0, y0, x1, y1] (0 when they overlap)"""
    dx = max(0.0, a[0] - b[2], b[0] - a[2])
    dy = max(0.0, a[1] - b[3], b[1] - a[3])
    return float(np.hypot(dx, dy))


def pattern_views(I, notation=None, reach=40.0):
    """{view name: N} for views that show ONE instance of an equal-spacing pattern, stated by a note in the user's
    pattern_format ('톱니 16x 등간격 (22.5°)'). The note belongs to that view, or is a sheet note whose box is nearest
    to that view's outline (within `reach` mm; ties: the smaller view, i.e. the detail). Callouts inside such a view
    may give the count of one instance ('4x R1' for 4 places on each of 16 teeth = 64)."""
    N = notation or Notation()
    vws = [v for v in I["views"] if not v.get("sheet") and v.get("outline")]
    out = {}
    for it in I["items"]:
        if it["type"] != "note":
            continue
        n = N.pattern_n(_text(it))
        if not n or n < 2:
            continue
        vw = next((v for v in vws if v["name"] == it.get("view")), None)
        box = it.get("box") or ((it["pos"] * 2) if it.get("pos") else None)
        if vw is None and box:
            near = sorted((_gap(box, v["outline"]), (v["outline"][2] - v["outline"][0]) * (v["outline"][3] - v["outline"][1]), i)
                          for i, v in enumerate(vws) if v.get("page", 1) == it.get("page", 1))
            if near and near[0][0] <= reach:
                vw = vws[near[0][2]]
        if vw is not None:
            out[vw["name"]] = n
    return out


def feature_places(feats, items, kind, waived, views=None, notation=None, per_view=None):
    """Every place (chain of faces) of every FeatureManager fillet / chamfer feature must be called out:
      direct  - an R (fillet) / C or size (chamfer) annotation is attached to an edge of that place
      count   - an 'Nx' annotation on a place covers N places of the same size, side and direction:
                first the same feature, then places hidden behind it in that view, then the nearest
      pattern - the annotation's 'Nx' equals the feature's pattern instances (places / seed places), e.g.
                'R5 / 6x 포켓' on one pocket corner of a fillet patterned 6 times: all its places;
                or the annotation sits in a view that shows one instance of an 'N x 등간격' pattern (per_view,
                see pattern_views) and its count x N is all the feature's places ('4x R1' x 16 teeth = 64)
      general - a free note states the size generally ('R0.5 이하', '지시하지 않은 모깎기 R3')
      waived  - waivers.json names the feature or the place id ('필렛3' / '필렛3#2')
      missing - none of the above: the drawing does not show this fillet / chamfer there."""
    views = views or {}
    anns = [it for it in items if it["type"] in ("dim", "note") and it.get("entities")]
    le, eq = _general_rules(items)
    letter = "R" if kind == "fillet" else "C"

    def sizes(f):
        if kind == "fillet":
            return [f["r"]] if f.get("r") else sorted({r for c in f["chains"] for r in c["r"]})
        return [d["value"] for d in f["dims"] if not d.get("angle")]

    def says(it, vals):
        txt = _text(it)
        if not vals:                                       # variable fillet: any R / C text
            return bool(re.search(r"%s\s*\d" % letter, txt)) or (kind == "fillet" and it.get("dim_type") == 5)
        for v in vals:
            if it["type"] == "dim" and abs(it.get("value", -1) - v) < TOL and (kind == "chamfer" or it.get("dim_type") == 5):
                return True
            if re.search(r"%s\s*%s(?![\d.])" % (letter, re.escape(_num(v))), txt):
                return True
        return False

    def desc(it):
        return "%s '%s'" % (it["view"], (_text(it) or _num(it.get("value", 0))).strip().replace("\n", " / ")[:40])

    out, direct, excess = [], [], []
    allp = []
    for f in feats:
        rec = {"feature": f["name"], "size": sizes(f), "suppressed": f.get("suppressed"), "places": []}
        out.append(rec)
        if f.get("suppressed"):
            continue
        vals = sizes(f)
        for c in f["chains"]:
            p = {"id": c["id"], "center": c["center"], "side": c["side"], "axes": c["axes"], "via": c["via"],
                 "status": "missing", "by": None}
            rec["places"].append(p)
            allp.append((p, c, vals, f))
            for it in anns:
                if says(it, vals) and any(_touches(e, c) for e in it["entities"]):
                    p["status"], p["by"] = "direct", desc(it)
                    direct.append((p, c, vals, f, it))
                    break
    for p0, c0, vals0, f0, it in direct:
        n, ns = _quantities(it, notation)
        seeds = sum(1 for c in f0["chains"] if c["via"] == [f0["name"]])
        total = len(f0["chains"])
        m = (per_view or {}).get(it["view"])
        if m and total > n and n * m == total:                                  # '4x R1' in a '16x 등간격' detail
            for p, c, vals, f in allp:
                if f is f0 and p["status"] == "missing":
                    p["status"], p["by"] = "pattern", "%s (%dx per instance x %d instances)" % (desc(it), n, m)
            continue
        if seeds and total > seeds and any(k * seeds == total for k in ns):     # 'Nx' = pattern instances
            for p, c, vals, f in allp:
                if f is f0 and p["status"] == "missing":
                    p["status"], p["by"] = "pattern", "%s (%d instances x %d)" % (desc(it), total // seeds, seeds)
            continue
        if n <= 1:
            continue
        alike = [1 for p, c, vals, f in allp if c["side"] == c0["side"] and c["axes"] == c0["axes"]
                 and any(abs(a - b) < TOL for a in vals for b in vals0)]
        if n > len(alike):                                  # '99x R1' where the part has 64 such places
            excess.append({"callout": desc(it), "says": n, "places": len(alike), "feature": f0["name"]})
        look = np.array(views.get(it["view"], {}).get("R") or np.eye(3))[:, 2]
        same = [(p, c, f) for p, c, vals, f in allp if p["status"] == "missing" and c["side"] == c0["side"] and c["axes"] == c0["axes"]
                and any(abs(a - b) < TOL for a in vals for b in vals0)]

        def order(pcf):
            d = np.array(pcf[1]["center"]) - np.array(c0["center"])
            return (pcf[2] is not f0, round(float(np.linalg.norm(d - np.dot(d, look) * look)), 1), float(np.linalg.norm(d)))
        same.sort(key=order)
        for p, c, f in same[:n - 1]:
            p["status"], p["by"] = "count", "%s (%dx)" % (desc(it), n)
    for p, c, vals, f in allp:
        if p["status"] != "missing":
            continue
        if vals and all(any(v <= x + 1e-9 for x in le[letter]) or any(abs(v - x) < TOL for x in eq[letter]) for v in vals):
            p["status"], p["by"] = "general", "주석 (%s%s)" % (letter, "/".join(_num(v) for v in vals))
        elif p["id"] in waived or p["id"].split("#")[0] in waived:
            p["status"], p["by"] = "waived", waived.get(p["id"]) or waived.get(p["id"].split("#")[0])
    if out:
        out[0]["excess"] = excess                          # callouts that claim more places than the part has
    return out


OBLIQUE_MIN_AREA = 5.0          # mm2; smaller slanted faces are blends / residue, not contours to define
SKETCH_REACH = 25.0             # mm; a sketch point (virtual sharp) may sit this far outside the face's box


def _sketch_points(rec_ent):
    """model points of a sketch entity in build_records.json: {'sketch': {'point': p} | {'cline': [p0, p1]} ...}"""
    g = (rec_ent or {}).get("sketch") or {}
    if "point" in g:
        return [g["point"]]
    if "cline" in g:
        return list(g["cline"])
    return []


def _record_sketch_points(it, records):
    """an inventory dimension attached to view-sketch entities has no model geometry in the inventory; take the
    sketch points from the build record of the same view and value (records = build_records.json items)"""
    if not records or it["type"] != "dim":
        return []
    if not any(str(e.get("kind", "")).startswith("type") for e in it.get("entities") or []):
        return []
    out = []
    for r in records:
        if r.get("type") != "dim" or r.get("value") is None or abs(r["value"] - (it.get("value") or 0)) > 0.011:
            continue
        if r.get("view") not in (it.get("view"), None) and it.get("view") not in ("Model", None):
            continue
        out.append([p for e in r.get("entities") or [] for p in _sketch_points(e)])
    return out


def _angle_fits(a, n, tol=0.5):
    """a stated angle (°) that this face makes: with x / y / z or with the plane normal to one of them
    (a draft '구배 10°', a rib '45°', a slope from the horizontal ...), as an acute or obtuse reading"""
    n = np.asarray(n, float)
    n = n / (np.linalg.norm(n) or 1)
    for k in range(3):
        t = math.degrees(math.acos(min(1.0, abs(float(n[k])))))       # normal vs axis k = face vs plane normal to k
        for c in (t, 90 - t, 180 - t, 90 + t):
            if abs(a - c) <= tol:
                return True
    return False


def _same_shape(r, q):
    """pattern / mirror copies keep the area and, about a principal axis, one normal component's size"""
    if abs(q["area"] - r["area"]) > max(0.05, 0.005 * r["area"]):
        return False
    return any(abs(abs(a) - abs(b)) < 0.01 for a, b in zip(r["n"], q["n"]))


def oblique_faces(S, items, waived, records=None, planes=None):
    """check 6. planes = {face index: (n, p)} for surveys made before survey.json kept a point per plane."""
    skip = set(S.get("hole_faces") or []) | {t["face"] for t in S.get("thin_faces") or []}
    for kind in ("chamfer_features", "fillet_features"):
        for f in S.get(kind) or []:
            for c in f.get("chains") or []:
                skip |= set(c.get("faces") or [])
    cand = [f for f in S["faces"] if f["kind"] == "plane" and f.get("axis") is None
            and f["area"] >= OBLIQUE_MIN_AREA and f["i"] not in skip]
    out = {"faces": [], "groups": [], "unchecked": []}
    if not cand:
        return out
    anns = [it for it in items if it["type"] in ("dim", "note")]
    res = {}
    for f in cand:
        if f.get("p") is not None:
            n, p = f["n"], f["p"]
        elif planes and f["i"] in planes:
            n, p = planes[f["i"]]
        else:
            out["unchecked"].append(f["i"])
            continue
        s = {"kind": "plane", "n": np.asarray(n, float), "p": np.asarray(p, float), "box": f["box"]}
        wide = dict(s, box=[b - SKETCH_REACH for b in f["box"][:3]] + [b + SKETCH_REACH for b in f["box"][3:]])
        angle, linear, angle_note, wrong_angle = [], [], [], []
        for it in anns:
            on = False
            for e in it.get("entities") or []:
                pts = _points(e)
                if pts and all(geom.on_surface(q, s) for q in pts):
                    on = True
                    break
            if not on:
                on = any(pts and all(geom.on_surface(q, wide) for q in pts) for pts in _record_sketch_points(it, records))
            if not on:
                continue
            if it["type"] == "note":
                stated = [float(x) for x in re.findall(r"(\d+(?:\.\d+)?)\s*°", _text(it))]
                if any(_angle_fits(a, n) for a in stated):          # the angle must be this face's, not any '°'
                    angle_note.append(it.get("name"))
                elif stated:
                    wrong_angle.append("%s %s°" % (it.get("name"), "/".join(_num(a) for a in stated)))
            elif it.get("dim_type") == 3:
                angle.append(it.get("name"))
            elif it.get("dim_type") not in (5, 6):
                linear.append(it.get("name"))
        how = ("angle %s" % angle[0]) if angle else ("angle note") if angle_note else \
            ("dims %s" % ", ".join(sorted(set(linear))[:3])) if len(set(linear)) >= 2 else None
        res[f["i"]] = {"face": f["i"], "area": f["area"], "n": np.round(np.asarray(n, float), 3).tolist(),
                       "center": [round((f["box"][k] + f["box"][k + 3]) / 2, 2) for k in range(3)],
                       "feature": f.get("feature"), "by": how, "touching": len(set(linear)) + len(angle) + len(angle_note),
                       "wrong_angle": wrong_angle,
                       "_n": np.asarray(n, float), "_lin": sorted(set(linear))}
    # a face parallel to a defined one takes its angle from it: one linear dim to it (an offset / thickness) is enough
    for r in res.values():
        if r["by"] or not r["_lin"]:
            continue
        par = next((q for q in res.values() if q["by"] and q is not r and abs(abs(float(np.dot(q["_n"], r["_n"]))) - 1) < 1e-3), None)
        if par:
            r["by"] = "dim %s, parallel to face %d" % (r["_lin"][0], par["face"])
    for r in res.values():
        r.pop("_n")
        r.pop("_lin")
    # pattern / mirror copies: same area -> one group
    groups = []
    for r in sorted(res.values(), key=lambda r: -r["area"]):
        for g in groups:
            if _same_shape(g[0], r):
                g.append(r)
                break
        else:
            groups.append([r])
    for g in groups:
        ids = [r["face"] for r in g]
        feats = sorted({r["feature"] for r in g if r["feature"]})
        by = next((r for r in g if r["by"]), None)
        status = "defined" if by else "missing"
        reason = None
        if status == "missing":
            for key in ["oblique face %d" % i for i in ids] + feats:
                if key in waived:
                    status, reason = "waived", waived[key]
                    break
        for r in g:
            r["status"] = "defined" if r["by"] else ("alike" if by else status)
        out["groups"].append({"faces": ids, "area": g[0]["area"], "n": g[0]["n"], "center": g[0]["center"], "features": feats,
                              "wrong_angle": sorted({w for r in g for w in r.get("wrong_angle") or []}),
                              "status": status, "by": ("face %d: %s" % (by["face"], by["by"])) if by else None,
                              "reason": reason, "touching": max(r["touching"] for r in g)})
        out["faces"] += g
    return out


def job_context(job, S):
    """(records, planes) for check(): the build records of this job, and plane points from the survey's geometry
    cache when survey.json is older than the 'p' field (None when not needed or not available)"""
    rf = os.path.join(job["work"], "build_records.json")
    records = None
    if os.path.exists(rf):
        r = json.load(open(rf, encoding="utf-8"))
        records = r if isinstance(r, list) else r.get("records")
    planes = None
    if any(f["kind"] == "plane" and f.get("axis") is None and "p" not in f for f in S.get("faces", [])):
        sha = job.get("part_sha256")
        got = geom.load_geometry(jobmod.geometry_cache(sha), sha) if sha else None
        if got:
            planes = {f["i"]: (f["n"], f["p"]) for f in got[0] if f.get("kind") == "plane" and "p" in f}
    return records, planes


def pattern_rows(rows, positions, notes, axis):
    """linear patterns stated by a quantity on a linear dimension (check 2):
      pitch  '16x 16' between two neighbouring walls -> the walls at c, c+16, ... c+16*16 are connected, but only
             when all n+1 of them exist on the part (a stray '2x 10' does not connect planes that merely line up)
      repeat '17x 10.8' on one groove, whose wall is in a pitch row of 17 -> the same offset at every row position,
             again only when every one exists
    returns the extra (c1, c2) links"""
    have = sorted({round(p, 2) for p in positions})
    exists = lambda q: any(abs(q - h) < 0.02 for h in have)
    links, chains = [], []
    for c1, c2, n, d in rows:
        step = c2 - c1
        if abs(step) < TOL:
            continue
        for start, sgn in ((c1, 1), (c2, -1), (c1, -1), (c2, 1)):
            pts = [start + sgn * k * abs(step) for k in range(n + 1)]
            if all(exists(q) for q in pts):
                links += list(zip(pts, pts[1:]))
                chains.append(pts)
                notes.append("pattern row on %s: %dx %s from %s (all %d positions exist)" % (axis, n, _num(abs(step)), _num(start), n + 1))
                break
    for c1, c2, n, d in rows:
        for pts in chains:
            for a, b in ((c1, c2), (c2, c1)):
                if any(abs(a - q) < 0.02 for q in pts) and len(pts) in (n, n + 1):
                    off = b - a
                    is_pitch = abs(abs(off) - abs(pts[1] - pts[0])) < TOL     # the pitch dimension itself
                    if not is_pitch and all(exists(q + off) for q in pts[:n]):
                        links += [(q, q + off) for q in pts[:n]]
                        notes.append("pattern repeat on %s: %dx %s at every position of the row" % (axis, n, _num(abs(off))))
                        break
    return links


def radius_places(S, items, N):
    """check 3 per place (a WARNING for now, not counted as missing; user decision pending 2026-12-14): an inner
    radius made by a sketch (not a FeatureManager fillet, those are check 4) needs a callout per place. Count the
    places of each R and the places the callouts account for ('4x R5' = 4, 'R5' = 1); a general note covers all."""
    fl = set()
    for key in ("fillet_features", "chamfer_features"):
        for f in S.get(key) or []:
            for c in f.get("chains") or []:
                fl |= set(c.get("faces") or [])
    places = {}
    for r in S.get("internal_radii") or []:
        if set(r.get("faces") or []) & fl:
            continue
        places[round(r["r"], 3)] = places.get(round(r["r"], 3), 0) + 1
    le, eq = _general_rules(items)
    out = []
    for r, n in sorted(places.items()):
        if any(r <= x + 1e-9 for x in le["R"]) or any(abs(r - x) < TOL for x in eq["R"]):
            continue
        called = 0
        for it in items:
            if it["type"] == "dim" and ((it.get("dim_type") == 5 and abs(it.get("value", -1) - r) < TOL) or
                                        (it.get("dim_type") == 6 and abs(it.get("value", -1) - 2 * r) < TOL)):
                called += _quantities(it, N)[0]
            elif it["type"] == "note" and it.get("entities") and re.search(
                    r"R\s*%s(?![\d.])|Ø\s*%s(?![\d.])" % (re.escape(_num(r)), re.escape(_num(2 * r))), _text(it)):
                first, every = _quantities(it, N)
                called += max([first] + every)
        if called < n:
            out.append({"r": r, "places": n, "called": called,
                        "hint": "one 'R%s' covers one place: give 'Nx R%s' or a general note, or check the places" % (_num(r), _num(r))})
    return out


class _Uses(dict):
    """the waiver dict, remembering which keys a check looked up and found (unused waivers are reported)"""
    def __init__(self, *a):
        super().__init__(*a)
        self.used = set()

    def __contains__(self, k):
        hit = dict.__contains__(self, k)
        if hit:
            self.used.add(k)
        return hit

    def get(self, k, default=None):
        if dict.__contains__(self, k):
            self.used.add(k)
        return dict.get(self, k, default)


def check(S, I, waivers=(), prefs=None, records=None, planes=None):
    """records: build_records.json items (to read dims on view-sketch points); planes: {face: (n, p)} for old surveys"""
    prefs = prefs or {}
    N = Notation(prefs)
    views = {v["name"]: v for v in I["views"]}
    dims = [it for it in I["items"] if it["type"] == "dim"]
    notes = [it for it in I["items"] if it["type"] == "note" and not (views.get(it["view"], {}).get("sheet") and it.get("linked"))]
    alltext = " ".join(str(it.get("text") if not isinstance(it.get("text"), dict) else " ".join(str(x or "") for x in it["text"].values()))
                       for it in I["items"])
    alltext = alltext.replace("<MOD-DIAM>", "Ø").replace("<MOD-DEG>", "°")
    no_reason = [w.get("what") for w in waivers if not str(w.get("reason") or "").strip()]
    waived = _Uses({w["what"]: w.get("reason", "") for w in waivers if str(w.get("reason") or "").strip()})
    report = {"holes": [], "positions": {}, "radii": [], "fillets": [], "chamfers": [], "diameters": [], "waived": [], "notes": []}
    missing = 0
    per_view = pattern_views(I, N)
    report["pattern_views"] = per_view

    # ---------------------------------------------------------------- 1. hole sets
    callouts = []
    for d in dims:
        if d.get("dim_type") != 6 and not _part(d["text"], 1).count("<MOD-DIAM>"):
            continue
        arc = next((e for e in d["entities"] if e.get("kind") == "arc"), None)
        callouts.append({"d": d, "arc": arc, "n": N.count(_part(d["text"], 1)), "dia": d["value"]})
    for nt in notes:                                         # tap notes: 'Nx M12x1.5 탭 관통' on the hole's edge
        first = str(nt.get("text") or "").splitlines()[0] if nt.get("text") else ""
        if not re.search(r"(^|[^A-Za-z])M\d", first) or N.tap not in first:
            continue
        arc = next((e for e in nt.get("entities", []) if e.get("kind") == "arc"), None)
        callouts.append({"d": nt, "arc": arc, "n": N.count(first), "dia": None, "tap": True})
    pcd_sets = set()
    for si, hs in enumerate(S["hole_sets"]):
        g = hs["sig"]
        ax = np.array(hs["axis"], float)
        mine = []
        for c in callouts:
            if (not c.get("tap") and abs(c["dia"] - g["dia"]) > TOL) or c["arc"] is None or "c" not in c["arc"]:
                continue
            cax = np.array(c["arc"].get("ax", [0, 0, 1]))
            if abs(abs(np.dot(cax, ax)) - 1) > 1e-3:
                continue
            cc = np.array(c["arc"]["c"])
            for h in hs["holes"]:
                q = cc - np.array(h["line"])
                if np.linalg.norm(q - np.dot(q, ax) * ax) < 0.05:
                    mine.append(c)
                    break
        n_called = sum(c["n"] for c in mine)
        n_inst = sum(c["n"] * per_view.get(c["d"].get("view"), 1) for c in mine)    # one instance of a pattern view
        problems = []
        if hs["count"] not in (n_called, n_inst):
            problems.append("callout quantity %d, part has %d" % (n_called, hs["count"]))
        for c in mine:
            plain = _text(c["d"])
            full = plain.replace("Ø", "<MOD-DIAM>")
            if g["thru"] and N.thru not in full:
                problems.append("'%s' missing (thru hole)" % N.thru)
            if not g["thru"] and g.get("depth") and not N.has_depth(full, g["depth"]):
                problems.append("depth %s%s missing" % (N.depth_word + " " if N.depth_word else "", _num(g["depth"])))
            pat = hs.get("pattern")
            pcd = N.pcd_values(plain) if pat else None
            if pcd is not None:
                pcd_sets.add(si)
                if not any(abs(x - pat["pcd"]) < 0.02 for x in pcd):
                    problems.append("P.C.D value Ø%s not in callout" % _num(round(pat["pcd"], 3)))
                a = N.pcd_angle(plain)
                if a is not None:
                    if not pat.get("equal_pitch"):
                        problems.append("holes are not equally spaced (angles %s): one P.C.D pitch %s° cannot locate them"
                                        % (pat.get("angles"), _num(a)))
                    elif pat.get("pitch") is not None and abs(a - pat["pitch"]) > 0.05:
                        problems.append("P.C.D pitch %s° in callout, part has %s°" % (_num(a), _num(pat["pitch"])))
        # counterbore / countersink lines may sit on any callout of the set (e.g. one per side)
        fulls = [_text(c["d"]).replace("Ø", "<MOD-DIAM>") for c in mine]
        spots = [ln for f in fulls for ln in _lines_with(f, "<HOLE-SPOT>")]
        sinks = [ln for f in fulls for ln in _lines_with(f, "<HOLE-SINK>")]
        if mine and g.get("cbore") and not any(_has_values(ln, *g["cbore"]) for ln in spots):
            problems.append("counterbore Ø%s ↧ %s missing" % (_num(g["cbore"][0]), _num(g["cbore"][1])))
        if mine and g.get("cbore_far"):
            same = bool(g.get("cbore")) and all(abs(a - b) < TOL for a, b in zip(g["cbore"], g["cbore_far"]))
            far = [ln for ln in spots if _has_values(ln, *g["cbore_far"])]
            stated = (any("양면" in ln for ln in far) or len(far) >= 2) if same else bool(far)
            if not stated:
                problems.append("far-side counterbore Ø%s ↧ %s not stated%s" % (
                    _num(g["cbore_far"][0]), _num(g["cbore_far"][1]), " ('(양면)' when both sides are the same)" if same else ""))
        csk = g.get("csk") or []
        if any(sum(1 for k in csk if k["side"] == sd) > 1 for sd in ("lo", "hi")):
            report["notes"].append("%dx Ø%s: %d countersink entries from an old survey (before 2026-12-14); not checked, "
                                   "run survey.py again" % (hs["count"], _num(g["dia"]), len(csk)))
            csk = []
        for k in csk if mine else []:
            if not any(_has_values(ln, k["dia"], k["angle"]) for ln in sinks):
                problems.append("countersink Ø%s X %s° (%s side) missing" % (_num(k["dia"]), _num(k["angle"]), k["side"]))
        tag = "%dx Ø%s %s" % (hs["count"], _num(g["dia"]), "관통" if g["thru"] else "DP %s" % _num(g["depth"]))
        if problems and tag in waived:
            report["waived"].append({"what": tag, "reason": waived[tag]})
            problems = []
        report["holes"].append({"set": tag, "axis": hs["axis_name"], "ok": not problems, "problems": problems,
                                "callouts": [c["d"]["view"] for c in mine]})
        missing += bool(problems)

    # ---------------------------------------------------------------- 2. positions
    edges = {0: [], 1: [], 2: []}
    rows = {0: [], 1: [], 2: []}
    for d in dims:
        if d.get("dim_type") in (5, 6, 3):                  # radial, diameter, angular: no linear link
            continue
        v = views.get(d["view"], {})
        axes = [AXN.index(a) for a in (v.get("sheet_x"), v.get("sheet_y")) if a]
        ents = d["entities"]
        val = d["value"]
        best = None                                          # (quality, axis, c1, c2); quality = entities that are
        for i in axes:                                       # exactly perpendicular to the axis (one candidate)
            if len(ents) == 1:
                cs = _cands(ents[0], i, v)
                if len(cs) == 2 and abs(abs(cs[0] - cs[1]) - val) < TOL:
                    q = (0, i, cs[0], cs[1])
                    best = q if best is None or q[0] > best[0] else best
            elif len(ents) >= 2:
                C1, C2 = _cands(ents[0], i, v), _cands(ents[1], i, v)
                for c1 in C1:
                    for c2 in C2:
                        if abs(abs(c1 - c2) - val) < TOL:
                            q = ((len(C1) == 1) + (len(C2) == 1), i, c1, c2)
                            if best is None or q[0] > best[0]:
                                best = q
        if best is None:
            report["notes"].append("dimension %s in %s not mapped to a model axis" % (_num(val), d["view"]))
        else:
            edges[best[1]].append((best[2], best[3]))
            nq = N.count(_part(d["text"], 1)) if isinstance(d.get("text"), dict) else 1
            if nq > 1:                                      # '16x 16' (pitch) / '17x 10.8' (each groove): a row
                rows[best[1]].append((best[2], best[3], nq, d))
    for it in I["items"]:                                   # 'DP n' on a pocket / hole note: floor = edge level - n
        txt = it.get("text")
        txt = " ".join(str(x or "") for x in txt.values()) if isinstance(txt, dict) else str(txt or "")
        m = re.search(N.depth_re, txt)
        v = views.get(it.get("view"), {})
        if not m or not v.get("R"):
            continue
        R = np.array(v["R"])
        look = [i for i in range(3) if abs(abs(R[i, 2]) - 1) < 1e-4]
        if not look:
            continue
        i = look[0]
        for e in it.get("entities", []):
            cs = _cands(e, i, v)
            if len(cs) == 1:
                edges[i].append((cs[0], cs[0] - float(m.group(1)) * R[i, 2]))
    for d in dims:                                          # diameters locate a circle's extents from its centre
        if d.get("dim_type") == 6:
            arc = next((e for e in d["entities"] if e.get("kind") == "arc" and "c" in e), None)
            if arc:
                for i in range(3):
                    if abs(abs(arc["ax"][i]) - 1) > 1e-3:
                        edges[i].append((arc["c"][i] - arc["r"], arc["c"][i] + arc["r"]))

    datums = {0: [], 1: [], 2: []}
    for dt in S["class"]["datums"]:
        if dt["type"] == "face":
            datums[AXN.index(dt["axis"])].append(dt["pos"])
        elif dt["type"] == "axis":
            ax = np.array(dt["axis"])
            for i in range(3):
                if abs(ax[i]) < 1e-3:
                    datums[i].append(dt["point"][i])
    req = {0: [], 1: [], 2: []}
    for a in AXN:
        for p in S["planes"][a]:
            req[AXN.index(a)].append((p["pos"], "plane %s %s (faces %s)" % (a, _num(p["pos"]), p["faces"][:4])))
    for si, hs in enumerate(S["hole_sets"]):
        ax = np.array(hs["axis"], float)
        if si in pcd_sets:
            c = hs["pattern"]["center"]
            for i in range(3):
                if abs(ax[i]) < 1e-3:
                    req[i].append((c[i], "P.C.D centre of %dx Ø%s" % (hs["count"], _num(hs["sig"]["dia"]))))
            continue
        for h in hs["holes"]:
            for i in range(3):
                if abs(ax[i]) < 1e-3:
                    req[i].append((h["line"][i] if abs(ax[i]) < 1e-3 else 0,
                                   "Ø%s hole at %s" % (_num(hs["sig"]["dia"]), [round(x, 2) for x in h["entry"]])))
    for i in range(3):
        edges[i] += pattern_rows(rows[i], [p for p, _ in req[i]], report["notes"], AXN[i])
    for i in range(3):
        a = AXN[i]
        if not datums[i]:
            if req[i]:
                datums[i] = [min(p for p, _ in req[i])]
                report["notes"].append("no datum on %s; using the lowest position %s" % (a, _num(datums[i][0])))
        conn = set(round(x, 2) for x in datums[i])
        mids = set()                    # centres of located features (both ends known): symmetry lines
        changed = True
        while changed:
            changed = False
            for c1, c2 in edges[i]:
                k1, k2 = round(c1, 2), round(c2, 2)
                if (k1 in conn) != (k2 in conn):
                    conn |= {k1, k2}
                    changed = True
                elif k1 not in conn and (round((c1 + c2) / 2, 2) in conn or round((c1 + c2) / 2, 2) in mids):
                    conn |= {k1, k2}    # symmetric about a located coordinate or a located feature's centre
                    changed = True
                if k1 in conn and k2 in conn and k1 != k2:
                    mids.add(round((c1 + c2) / 2, 2))
        miss = []
        for p, what in req[i]:
            if round(p, 2) in conn:
                continue
            key = "plane %s %s" % (a, _num(p))
            if key in waived or what in waived:
                report["waived"].append({"what": what, "reason": waived.get(key) or waived.get(what)})
                continue
            miss.append(what)
        report["positions"][a] = {"datum": [_num(x) for x in datums[i]], "connected": sorted(conn), "missing": sorted(set(miss))}
        missing += len(set(miss))

    # ---------------------------------------------------------------- 3. radii
    rvals = {}
    for r in S["internal_radii"] + S["rounds"]:
        if r.get("full"):
            continue
        rvals.setdefault(round(r["r"], 3), 0)
        rvals[round(r["r"], 3)] += 1
    rdims = [d["value"] for d in dims if d.get("dim_type") == 5]
    rdims += [d["value"] / 2 for d in dims if d.get("dim_type") == 6]          # a Ø callout defines R = Ø/2 too
    for r, cnt in sorted(rvals.items()):
        ok = any(abs(x - r) < TOL for x in rdims) or re.search(r"R\s*%s(?![\d.])" % re.escape(_num(r)), alltext) \
            or re.search(r"Ø\s*%s(?![\d.])" % re.escape(_num(2 * r)), alltext)
        what = "R%s" % _num(r)
        if not ok and what in waived:
            report["waived"].append({"what": what, "reason": waived[what]})
            ok = True
        report["radii"].append({"r": r, "faces": cnt, "ok": bool(ok)})
        missing += not ok
    report["radii_warnings"] = radius_places(S, I["items"], N)

    # ---------------------------------------------------------------- 4. FeatureManager fillets / chamfers, per place
    for kind in ("fillet", "chamfer"):
        res = feature_places(S.get(kind + "_features", []), I["items"], kind, waived, views, N, per_view)
        report[kind + "s"] = res
        missing += sum(c["status"] == "missing" for f in res for c in f["places"])
        exc = (res[0].get("excess") if res else None) or []
        report.setdefault("count_excess", []).extend(dict(e, kind=kind) for e in exc)
        missing += len(exc)

    # ---------------------------------------------------------------- 5. outer diameters
    for r in S["rounds"]:
        if not r.get("full"):
            continue
        dia = 2 * r["r"]
        ok = any(abs(d["value"] - dia) < TOL for d in dims) or ("Ø%s" % _num(dia)) in alltext
        what = "Ø%s" % _num(dia)
        if not ok and what in waived:
            ok = True
            report["waived"].append({"what": what, "reason": waived[what]})
        report["diameters"].append({"dia": dia, "ok": bool(ok)})
        missing += not ok

    # ---------------------------------------------------------------- 6. oblique planes (contour definition)
    ob = oblique_faces(S, I["items"], waived, records, planes)
    report["oblique"] = ob
    for g in ob["groups"]:
        if g["status"] == "waived":
            report["waived"].append({"what": "oblique face %d" % g["faces"][0], "reason": g["reason"]})
    missing += sum(g["status"] == "missing" for g in ob["groups"])
    if ob["unchecked"]:
        report["notes"].append("oblique faces %s not checked: survey.json has no plane point (run survey.py again)"
                               % ob["unchecked"][:8])
    report["waivers"] = {"listed": len(waivers), "applied": len(waived.used), "no_reason": no_reason,
                         "unused": sorted(set(waived) - waived.used)}
    report["missing_total"] = missing
    return report


def text_report(R):
    L = ["COVERAGE  (missing: %d)" % R["missing_total"]]
    for v, n in (R.get("pattern_views") or {}).items():
        L.append("  pattern view %s: one instance of %dx (callouts there may count one instance)" % (v, n))
    for h in R["holes"]:
        L.append("  [%s] hole %-28s %s %s" % ("OK" if h["ok"] else "!!", h["set"], h["callouts"], "; ".join(h["problems"])))
    for a, p in R["positions"].items():
        L.append("  [%s] positions %s from datum %s: %s" % ("OK" if not p["missing"] else "!!", a, p["datum"],
                                                           "all connected" if not p["missing"] else "NOT LOCATED: " + "; ".join(p["missing"])))
    for r in R["radii"]:
        L.append("  [%s] R%s (%d faces)" % ("OK" if r["ok"] else "!!", _num(r["r"]), r["faces"]))
    for kind in ("fillets", "chamfers"):
        for f in R.get(kind, []):
            if f.get("suppressed"):
                L.append("  [--] %s %s suppressed" % (kind[:-1], f["feature"]))
                continue
            miss = [p for p in f["places"] if p["status"] == "missing"]
            cnt = {}
            for p in f["places"]:
                cnt[p["status"]] = cnt.get(p["status"], 0) + 1
            L.append("  [%s] %s %s %s: %d places %s" % ("OK" if not miss else "!!", kind[:-1], f["feature"],
                                                       "/".join(_num(v) for v in f["size"]) or "?", len(f["places"]), cnt))
            for p in f["places"]:
                L.append("        %-12s %-8s %-8s at %s%s" % (p["id"], p["status"].upper() if p["status"] == "missing" else p["status"],
                                                          p["side"], p["center"], "  <- " + str(p["by"]) if p["by"] else
                                                          "  (no callout attached to this place)"))
    for e in R.get("count_excess") or []:
        L.append("  [!!] %s callout %s says %dx, the part has %d such places (%s)" % (e["kind"], e["callout"], e["says"], e["places"], e["feature"]))
    for w in R.get("radii_warnings") or []:
        L.append("  [warn] R%s: %d places, callouts account for %d (%s)" % (_num(w["r"]), w["places"], w["called"], w["hint"]))
    for d in R["diameters"]:
        L.append("  [%s] Ø%s" % ("OK" if d["ok"] else "!!", _num(d["dia"])))
    for g in (R.get("oblique") or {}).get("groups", []):
        tag = {"defined": "OK", "waived": "waived", "missing": "!!"}[g["status"]]
        ids = "/".join(str(i) for i in g["faces"])
        L.append("  [%s] oblique face %s  n %s  area %.1f  at %s%s  %s" % (
            tag, ids, g["n"], g["area"], g["center"], ("  (" + ", ".join(g["features"]) + ")") if g["features"] else "",
            g["by"] if g["status"] == "defined" else
            ("NOT DEFINED: needs an angle dim on its edge, or 2 dims to points on it (edges / D.spoint virtual sharps); "
             "%d dim(s) touch it now%s" % (g["touching"], ("; angle note(s) %s state an angle this face does not have"
                                                           % ", ".join(g["wrong_angle"])) if g.get("wrong_angle") else ""))
            if g["status"] == "missing" else ""))
    for w in R["waived"]:
        L.append("  [waived] %s: %s" % (w["what"], w["reason"]))
    ws = R.get("waivers") or {}
    if ws.get("listed"):
        L.append("  waivers.json: %d listed, %d applied%s%s" % (ws["listed"], ws["applied"],
                 ("; NOT USED (remove them): " + ", ".join(ws["unused"][:10])) if ws.get("unused") else "",
                 ("; IGNORED, no reason: " + ", ".join(ws["no_reason"][:10])) if ws.get("no_reason") else ""))
    for n in R["notes"]:
        L.append("  note: %s" % n)
    return "\n".join(L)


if __name__ == "__main__":
    job = jobmod.load_job(sys.argv[1])
    drw = sys.argv[sys.argv.index("--drawing") + 1] if "--drawing" in sys.argv else job["drawing"]
    S = json.load(open(os.path.join(job["work"], "survey.json"), encoding="utf-8"))
    from swconn import get_sw
    import inventory
    sw, pid = get_sw()
    I = inventory.read(sw, drw)
    json.dump(I, open(os.path.join(job["work"], "inventory.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    wf = os.path.join(job["work"], "waivers.json")
    W = json.load(open(wf, encoding="utf-8")) if os.path.exists(wf) else []
    R = check(S, I, W, jobmod.load_prefs(), *job_context(job, S))
    json.dump(R, open(os.path.join(job["work"], "coverage.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(text_report(R))
    sys.exit(1 if R["missing_total"] else 0)
