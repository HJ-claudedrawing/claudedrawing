"""CNC manufacturability check for internal corners, with red circles on the drawing PDF.

    python cnc_check.py <job dir> [--no-pdf] [--no-cache]

The part's faces and edges come from the file survey.py saved (%TEMP%/claudedrawing/_geometry/<sha256>.npz)
while the part file is unchanged; --no-cache reads them from SolidWorks again.

Flags (limits from preferences: min_tool_radius_mm, max_depth_per_tool_dia; cnc_check: false skips all of these
but the thin strips, and then the part geometry is not loaded at all):
  * sharp internal corner: a concave edge between two planar faces that no end mill can reach as a
    floor/wall corner (checked by casting rays from the corner along +-X/Y/Z: the tool has to come in
    along the normal of one of the two faces with nothing in the way), e.g. the vertical corners of a
    closed pocket. Needs a corner radius, EDM or a relief.
  * internal radius smaller than the smallest end mill radius (vertical pocket / slot corners)
  * internal radius whose depth exceeds max_depth_per_tool_dia x tool diameter (long, fragile tool)
    A fillet that a ball / bull-nose end mill reaches from the side (along a direction perpendicular to its
    axis, e.g. the fillet between a floor and a rib) is a floor fillet and is not checked this way.
  * undercut: a sharp corner or fillet under an overhang (e.g. under the head of a T rail) that no straight
    end mill reaches but a T-slot cutter does (disc on a neck that comes in beside the overhang). The note
    gives the side the neck comes from, the slot height and how far the disc has to reach in.
  * drilled hole deeper than 10 x diameter
  * (model check, label MDL-k) a thin strip from the survey (`thin_faces`): narrower than thin_face_mm and
    not next to a fillet / chamfer. It prints as a double line and is usually a sketch end that misses a face.
The issues are written to <work>/cnc.json and drawn as red circle comments (removable) on the PDF,
in the view that looks along the corner axis.
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import numpy as np
import geom
import job as jobmod
from swconn import get_sw, open_readonly, sha256

AXES = [np.array(v, float) for v in ((1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1))]
TOOL_DIA_CAP = 20.0     # mm: widest end mill assumed for a floor fillet
TSLOT_REACH = 20.0      # mm: deepest reach under an overhang a T-slot cutter is assumed to have
TSLOT_GAP = 30.0        # mm: a wider "slot" than this is not a T-slot cutter job


def _num(x):
    return ("%.3f" % float(x)).rstrip("0").rstrip(".")


def _dname(d):
    k, s = geom.principal(d)
    return "%s%s" % ("+" if s > 0 else "-", k.upper()) if k else "?"


def _perp(ax):
    return [d for d in AXES if abs(np.dot(d, ax)) < 1e-6]


def _slab(tris, p, ax):
    """triangles crossing the plane through p normal to ax: a ray lying in that plane can only hit these"""
    s = np.einsum("ijk,k->ij", tris - p, ax)
    return tris[(s.min(axis=1) <= 1e-6) & (s.max(axis=1) >= -1e-6)]


def _hit(T, p, d, skip=0.05):
    """distance to the first hit along d (hits closer than skip ignored), None if the ray is open"""
    h = geom.ray_hits(T, p, d) if len(T) else np.zeros(0)
    h = h[h > skip]
    return float(h[0]) if len(h) else None


def _tslot(T, p, pairs, off, step=0.25):
    """A T-slot cutter (a disc on a thinner neck) reaching a corner at p in the plane of the slab T.
    pairs: (nf, nw): the disc's flat side cuts the face with normal nf, its rim cuts the face with normal nw.
    The neck comes in along +-nf beside the overhang: step away from the rim face along nw until a straight
    path along +-nf is open. off = distance from p back to the faces (r for a fillet axis).
    Returns (neck direction, reach from the rim face, slot height) or None."""
    for nf, nw in pairs:
        gap = _hit(T, p, nf)
        if gap is None or gap + off > TSLOT_GAP:
            continue
        room = _hit(T, p, nw)
        lim = TSLOT_REACH if room is None else min(TSLOT_REACH, room - 0.1)
        d = step
        while d <= lim + 1e-9:
            for a in (nf, -nf):
                if _hit(T, p + nw * d, a) is None:
                    lo, hi = d - step, d
                    for _ in range(6):
                        m = (lo + hi) / 2
                        if _hit(T, p + nw * m, a) is None:
                            hi = m
                        else:
                            lo = m
                    return a, hi + off, gap + off
            d += step
    return None


def _floor_fillet(tris, faces, nbr, r, p0, ax, s0, s1, kdep):
    """True if a ball / bull-nose end mill coming along a direction n perpendicular to the fillet axis reaches the
    whole fillet (rays along n from the axis open at 1/4, 1/2, 3/4 of its length) and the wall beside it is not
    too tall for the widest tool that fits in front of it (wall height <= kdep x tool diameter)."""
    st = [p0 + ax * (s0 + (s1 - s0) * f) for f in (0.25, 0.5, 0.75)]
    sl = [_slab(tris, c, ax) for c in st]
    mid, T = st[1], sl[1]
    # the faces the fillet runs along: planes parallel to its axis, cylinders coaxial with it
    run = [faces[j] for j in nbr if (faces[j]["kind"] == "plane" and abs(np.dot(faces[j]["n"], ax)) < 1e-3)
           or (faces[j]["kind"] == "cyl" and abs(abs(np.dot(faces[j]["ax"], ax)) - 1) < 1e-3)]
    vs = np.concatenate([f["tv"].reshape(-1, 3) for f in run]) if run else np.zeros((0, 3))
    for n in _perp(ax):
        if any(_hit(t, c, n) is not None for t, c in zip(sl, st)):
            continue
        H = max(r, float(np.max((vs - mid) @ n)) + r) if len(vs) else r          # wall height beside the fillet
        side = [_hit(T, mid, m) for m in _perp(ax) if abs(np.dot(m, n)) < 1e-6]
        dia = min(TOOL_DIA_CAP, max(TOOL_DIA_CAP if w is None else w for w in side) + r)
        if H <= kdep * dia + 1e-6:
            return True
    return False


def _in_face_dir(face, mid, t, n):
    """unit vector in the face plane, perpendicular to the edge, pointing into the face"""
    u = np.cross(t, n)
    u /= np.linalg.norm(u)
    tv = face["tv"]
    if len(tv):
        tri = tv.reshape(-1, 3, 3).mean(axis=1)
        c = tri[np.argmin(np.linalg.norm(tri - mid, axis=1))]
        if np.dot(c - mid, u) < 0:
            u = -u
    return u


def cnc_on(prefs):
    """preferences cnc_check (default on); false turns off the machining checks and their CNC-k circles"""
    v = prefs.get("cnc_check", True)
    return v if isinstance(v, bool) else str(v).strip().lower() not in ("false", "no", "off", "0", "끄기")


def _machining(faces, edges, survey, prefs):
    tris = geom.mesh(faces)
    rmin = float(prefs.get("min_tool_radius_mm", 1.0))
    kdep = float(prefs.get("max_depth_per_tool_dia", 5))
    issues = []
    # ---- sharp concave edges between planes
    for e in edges:
        if e["kind"] != "line" or len(e["faces"]) != 2 or None in e["faces"]:
            continue
        f1, f2 = faces[e["faces"][0]], faces[e["faces"][1]]
        if f1["kind"] != "plane" or f2["kind"] != "plane":
            continue
        t = e["b"] - e["a"]
        L = np.linalg.norm(t)
        if L < 0.05:
            continue
        t /= L
        mid = (e["a"] + e["b"]) / 2
        u1 = _in_face_dir(f1, mid, t, f1["n"])
        if abs(np.dot(f2["n"], u1)) < 1e-6 or np.dot(f2["n"], u1) < 0:
            continue                                         # flat or convex
        u2 = _in_face_dir(f2, mid, t, f2["n"])
        ok = False
        for f, u in ((f1, u1), (f2, u2)):
            if geom.principal(f["n"])[0] is None:
                continue
            start = mid + 0.25 * u + 0.05 * f["n"]
            if geom.open_along(tris, start, f["n"]):
                ok = True                                    # end mill along -n: this face is the floor
                break
        if ok:
            continue
        ts = None
        if geom.principal(t)[0] and geom.principal(f1["n"])[0] and geom.principal(f2["n"])[0]:
            ts = []                                          # under an overhang? try a T-slot cutter at 1/4, 1/2, 3/4
            for fr in (0.25, 0.5, 0.75):
                p = e["a"] + (e["b"] - e["a"]) * fr + 0.1 * (f1["n"] + f2["n"])
                ts.append(_tslot(_slab(tris, p, t), p, ((f1["n"], f2["n"]), (f2["n"], f1["n"])), 0.1))
        if ts and ts[1]:
            got = [x for x in ts if x]
            issues.append({"kind": "undercut", "p": mid.round(3).tolist(), "axis": t.round(4).tolist(), "length": round(L, 3),
                           "text": "언더컷 모서리 (길이 %s): 일반 엔드밀이 닿지 않음 → %s 쪽에서 T슬롯 커터 (홈 높이 %s, 파고드는 깊이 %s). "
                                   "날카로운 모서리라 커터 날 끝 C/R 허용 여부 확인"
                                   % (_num(L), _dname(ts[1][0]), _num(round(min(x[2] for x in got), 1)), _num(round(max(x[1] for x in got), 1)))})
            continue
        issues.append({"kind": "sharp_corner", "p": mid.round(3).tolist(), "axis": t.round(4).tolist(), "length": round(L, 3),
                       "text": "날카로운 내부 모서리 (길이 %s): 엔드밀 가공 불가. 코너 R(≥R%s) 추가 또는 방전/와이어 가공 필요" % (_num(L), _num(rmin))})
    # ---- internal radii (concave partial cylinders)
    nbrs = {}
    for e in edges:
        fs = [f for f in e["faces"] if f is not None]
        for f in fs:
            nbrs.setdefault(f, set()).update(fs)
    for r in survey["internal_radii"]:
        if "line" not in r:
            continue
        ax = np.array(r["axis"], float)
        if geom.principal(ax)[0] is None:
            continue
        p0 = np.array(r["line"], float)
        s0, s1 = r["span"]
        mid = p0 + ax * (s0 + s1) / 2
        depth = s1 - s0
        own = set(r.get("faces") or [])
        nbr = set().union(*(nbrs.get(f, set()) for f in own)) - own if own else set()
        # 1. floor fillet: a ball / bull-nose end mill reaches it from the side (perpendicular to the axis)
        if _floor_fillet(tris, faces, nbr, r["r"], p0, ax, s0, s1, kdep):
            continue
        # 2. under an overhang: a T-slot cutter, the neck coming in beside the overhang. Only for a fillet
        #    between two planes at a right angle (floor + wall), both normals along X/Y/Z
        T = _slab(tris, mid, ax)
        pl = [faces[j]["n"] for j in nbr if faces[j]["kind"] == "plane" and abs(np.dot(faces[j]["n"], ax)) < 1e-3
              and geom.principal(faces[j]["n"])[0]]
        pairs = [(a, b) for a in pl for b in pl if abs(np.dot(a, b)) < 1e-6]
        ts = _tslot(T, mid, pairs, r["r"]) if pairs else None
        if ts:
            issues.append({"kind": "undercut", "p": mid.round(3).tolist(), "axis": ax.round(4).tolist(), "r": r["r"], "depth": round(depth, 3),
                           "text": "언더컷 R%s (길이 %s): 일반 엔드밀이 닿지 않음 → %s 쪽에서 T슬롯 커터 (날 끝 R%s, 홈 높이 %s, 파고드는 깊이 %s)"
                                   % (_num(r["r"]), _num(depth), _dname(ts[0]), _num(r["r"]), _num(round(ts[2], 1)), _num(round(ts[1], 1)))})
            continue
        # 3. a vertical corner (pocket / slot): the end mill comes in along the fillet axis
        open_dirs = [d for d in (ax, -ax) if geom.open_along(tris, mid, d)]
        if not open_dirs:
            continue
        msg = []
        if r["r"] < rmin - 1e-6:
            msg.append("R%s < 최소 공구 R%s" % (_num(r["r"]), _num(rmin)))
        if depth > kdep * 2 * r["r"] + 1e-6:
            msg.append("깊이 %s > %s x 공구지름 %s" % (_num(depth), _num(kdep), _num(2 * r["r"])))
        if msg:
            issues.append({"kind": "small_radius", "p": mid.round(3).tolist(), "axis": ax.round(4).tolist(), "r": r["r"],
                           "depth": round(depth, 3), "text": "내부 R%s (깊이 %s): %s" % (_num(r["r"]), _num(depth), ", ".join(msg))})
    # ---- deep drilled holes
    for hs in survey["hole_sets"]:
        d = hs["sig"]["dia"]
        for h in hs["holes"]:
            if h["length"] > 10 * d:
                issues.append({"kind": "deep_hole", "p": h["entry"], "axis": hs["axis"], "text": "Ø%s 구멍 깊이 %s > 10D" % (_num(d), _num(h["length"]))})
    return issues


def analyse(faces, edges, survey, prefs):
    """machining issues (CNC-k; skipped when cnc_check is off) + thin strips from the survey (MDL-k, always)"""
    issues = _machining(faces, edges, survey, prefs) if cnc_on(prefs) else []
    # ---- thin strips from the survey: usually a modelling leftover, printed as a double line (label MDL-k)
    for t in survey.get("thin_faces", []):
        issues.append({"kind": "thin_face", "p": t["center"], "axis": t["look"], "width": t["width"], "face": t["face"],
                       "text": "폭 %s mm 얇은 면 (%s, 길이 %s): 도면에 이중선으로 보임. 스케치 끝이 옆 면(%s)에서 어긋난 모델 잔여물인지 확인"
                               % (_num(t["width"]), t["feature"] or "?", _num(t["length"]), ", ".join(n for n in t["neighbours"] if n != t["feature"]) or "-")})
    return issues


def place(issues, inv):
    """sheet position of each issue in the best view: looking along its axis, point inside the outline"""
    marks = []
    for it in issues:
        p = np.array(it["p"]) / 1000
        ax = np.array(it["axis"], float)
        best = None
        for v in inv["views"]:
            if v.get("sheet") or not v.get("R") or v.get("type") in (2,):     # skip sheet; iso handled by score
                continue
            R = np.array(v["R"])
            q = (p @ R * v["s"]) * 1000 + np.array(v["t"])
            o = v["outline"]
            if not (o[0] <= q[0] <= o[2] and o[1] <= q[1] <= o[3]):
                continue
            look = R[:, 2]
            # an axis-aligned view (plan, side, section, detail) always beats an isometric one: marks on a small
            # iso view crowd it and say little about where to look
            score = abs(np.dot(look, ax)) + (2.0 if v.get("sheet_x") and v.get("sheet_y") else 0)
            if best is None or score > best[0]:
                best = (score, q[:2], v["name"], v.get("page", 0))
        if best is None:
            continue
        marks.append({"x": float(best[1][0]), "y": float(best[1][1]), "view": best[2], "page": best[3], "text": it["text"],
                      "kind": it["kind"]})
    # one small circle per spot; spots with the same problem share one label (CNC-k, or MDL-k for a model check)
    # and one comment
    groups = []
    for m in marks:
        pre = "MDL" if m["kind"] == "thin_face" else "CNC"
        g = next((g for g in groups if g["text"] == m["text"] and g["view"] == m["view"]), None)
        if g is None:
            g = {"text": m["text"], "view": m["view"], "page": m["page"], "spots": [], "pre": pre, "n": 0}
            groups.append(g)
        g["n"] += 1                                           # a face hidden behind another one still counts
        if not any(np.hypot(s[0] - m["x"], s[1] - m["y"]) < 0.5 for s in g["spots"]):
            g["spots"].append((m["x"], m["y"]))
    out = []
    count = {}
    for g in groups:
        count[g["pre"]] = count.get(g["pre"], 0) + 1
        lab = "%s-%d" % (g["pre"], count[g["pre"]])
        top = max(g["spots"], key=lambda s: (s[1], s[0]))
        text = "%s (%d곳): %s" % (lab, g["n"] if g["pre"] == "MDL" else len(g["spots"]), g["text"])
        for s in g["spots"]:
            # another problem already circled at (almost) the same spot, e.g. two edges seen end-on behind each
            # other: one circle with both comments and a joint tag "CNC-5/6" instead of two overlapping ones
            o = next((o for o in out if o["view"] == g["view"] and o["page"] == g["page"]
                      and np.hypot(o["x"] - s[0], o["y"] - s[1]) < 2.0), None)
            if o is not None:
                if text not in o["text"]:
                    o["text"] += "\n" + text
                if s == top:
                    o["label"] = lab if not o["label"] else "%s/%s" % (o["label"], lab.split("-", 1)[1])
                continue
            out.append({"x": s[0], "y": s[1], "r": 3.5, "label": lab if s == top else None, "view": g["view"], "page": g["page"],
                        "text": text, "group": lab})
    return out


def part_geometry(job, use_cache=True):
    """faces + edges of the part. Taken from the file survey.py saved when the part file is byte for byte
    the same (sha256); otherwise read over COM (about 70 s for 265 faces / 669 edges) and saved."""
    sha = sha256(job["part"])
    path = jobmod.geometry_cache(sha)
    got = geom.load_geometry(path, sha) if use_cache else None
    if got:
        print("[cnc] part geometry from the survey cache (part sha256 %s..., not read from SolidWorks again)" % sha[:16])
        return got
    sw, pid = get_sw()
    md = open_readonly(sw, job["part"])
    body = geom.body_of(md)
    faces = geom.read_faces(body)
    edges = geom.read_edges(body, faces)
    geom.save_geometry(path, sha, faces, edges)
    print("[cnc] part geometry read from SolidWorks (%d faces, %d edges) and cached" % (len(faces), len(edges)))
    return faces, edges


def run(job, pdf=True, use_cache=True):
    prefs = jobmod.load_prefs()
    S = json.load(open(os.path.join(job["work"], "survey.json"), encoding="utf-8"))
    on = cnc_on(prefs)
    faces, edges = part_geometry(job, use_cache) if on else ([], [])
    issues = analyse(faces, edges, S, prefs)
    res = {"issues": issues, "marks": [], "cnc_off": not on}
    if pdf and os.path.exists(job["drawing"]):
        ip = os.path.join(job["work"], "inventory.json")
        if os.path.exists(ip) and os.path.getmtime(ip) >= os.path.getmtime(job["drawing"]):
            inv = json.load(open(ip, encoding="utf-8"))
        else:
            import inventory
            sw, pid = get_sw()
            inv = inventory.read(sw, job["drawing"])
            json.dump(inv, open(ip, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        res["marks"] = place(issues, inv)
        if res["marks"] and os.path.exists(job["pdf"]):
            import pdfout
            pdfout.add_marks(job["pdf"], job["pdf"], res["marks"])
    json.dump(res, open(os.path.join(job["work"], "cnc.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return res


if __name__ == "__main__":
    jb = jobmod.load_job(sys.argv[1])
    R = run(jb, pdf="--no-pdf" not in sys.argv, use_cache="--no-cache" not in sys.argv)
    print("CNC issues: %d%s" % (len(R["issues"]), "  (CNC check off in settings: model / MDL only)" if R["cnc_off"] else ""))
    for i in R["issues"]:
        print("  %-13s at %s  %s" % (i["kind"], i["p"], i["text"]))
    for m in R["marks"]:
        print("  mark %s in %s at sheet %d (%.1f, %.1f) r %.1f" % (m["label"], m["view"], m.get("page", 0) + 1, m["x"], m["y"], m["r"]))
