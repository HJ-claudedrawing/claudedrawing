"""CNC manufacturability check for internal corners, with red circles on the drawing PDF.

    python cnc_check.py <job dir> [--no-pdf] [--no-cache]

The part's faces and edges come from the file survey.py saved (%TEMP%/claudedrawing/_geometry/<sha256>.npz)
while the part file is unchanged; --no-cache reads them from SolidWorks again.

Flags (limits from preferences: min_tool_radius_mm, max_depth_per_tool_dia):
  * sharp internal corner: a concave edge between two planar faces that no end mill can reach as a
    floor/wall corner (checked by casting rays from the corner along +-X/Y/Z: the tool has to come in
    along the normal of one of the two faces with nothing in the way), e.g. the vertical corners of a
    closed pocket. Needs a corner radius, EDM or a relief.
  * internal radius smaller than the smallest end mill radius (vertical pocket / slot corners)
  * internal radius whose depth exceeds max_depth_per_tool_dia x tool diameter (long, fragile tool)
  * internal radius that no tool can reach along its axis (undercut)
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


def _num(x):
    return ("%.3f" % float(x)).rstrip("0").rstrip(".")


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


def analyse(faces, edges, survey, prefs):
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
        if not ok:
            issues.append({"kind": "sharp_corner", "p": mid.round(3).tolist(), "axis": t.round(4).tolist(), "length": round(L, 3),
                           "text": "날카로운 내부 모서리 (길이 %s): 엔드밀 가공 불가. 코너 R(≥R%s) 추가 또는 방전/와이어 가공 필요" % (_num(L), _num(rmin))})
    # ---- internal radii (concave partial cylinders)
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
        open_dirs = [d for d in (ax, -ax) if geom.open_along(tris, mid, d)]
        if not open_dirs:
            # not a vertical corner reachable along its axis: a floor fillet (ball/bull-nose) or an undercut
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
        for s in g["spots"]:
            out.append({"x": s[0], "y": s[1], "r": 3.5, "label": lab if s == top else None, "view": g["view"], "page": g["page"],
                        "text": "%s (%d곳): %s" % (lab, g["n"] if g["pre"] == "MDL" else len(g["spots"]), g["text"]), "group": lab})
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
    faces, edges = part_geometry(job, use_cache)
    issues = analyse(faces, edges, S, prefs)
    res = {"issues": issues, "marks": []}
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
    print("CNC issues: %d" % len(R["issues"]))
    for i in R["issues"]:
        print("  %-13s at %s  %s" % (i["kind"], i["p"], i["text"]))
    for m in R["marks"]:
        print("  mark %s in %s at sheet %d (%.1f, %.1f) r %.1f" % (m["label"], m["view"], m.get("page", 0) + 1, m["x"], m["y"], m["r"]))
