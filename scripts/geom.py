"""B-rep reading helpers shared by survey / cnc_check / coverage. All lengths in model mm.

face dict keys:
  i, kind ('plane'|'cyl'|'cone'|'torus'|'other'), area (mm2), box (6), key (geometric id),
  plane: n (outward unit normal), p (point), axis ('x'|'y'|'z'|None), sign (+1/-1), pos (coordinate on that axis)
  cyl:   r, ax (unit), org, concave (normal points at the axis), full (covers 360 deg), span (min,max along ax)
  cone:  apex/axis params, half_angle
  torus: r_major, r_minor, ax, org, concave
  tv (tess vertices, n x 3), tn (tess normals)

save_geometry / load_geometry keep what read_faces + read_edges returned in a file keyed by the part's
sha256, so a check that runs on every build pass (cnc_check) does not read the part over COM again.
"""
import json
import math
import os

import numpy as np

from swconn import E, G

AXES = {"x": np.array([1.0, 0, 0]), "y": np.array([0, 1.0, 0]), "z": np.array([0, 0, 1.0])}


def principal(v, tol=1e-4):
    """'x'/'y'/'z' and sign if v is parallel to a principal axis, else (None, 0)."""
    v = np.asarray(v, float)
    for k, a in AXES.items():
        d = float(np.dot(v, a))
        if abs(abs(d) - 1) < tol:
            return k, (1 if d > 0 else -1)
    return None, 0


def body_of(model):
    bodies = G(model, "GetBodies2", 0, True) or []
    if not bodies:
        raise RuntimeError("no solid body")
    if len(bodies) > 1:
        print("warning: %d solid bodies; using the largest" % len(bodies))
        bodies = sorted(bodies, key=lambda b: -float(E(b, "IBody2").GetMassProperties(1.0)[3]))
    return E(bodies[0], "IBody2")


def _tess(F):
    try:
        t = F.GetTessTriangles(True)
        n = F.GetTessNorms()
        if t is None:
            return np.zeros((0, 3)), np.zeros((0, 3))
        v = np.array(t, float).reshape(-1, 3) * 1000
        nn = np.array(n, float).reshape(-1, 3) if n is not None else np.zeros_like(v)
        return v, nn
    except Exception:
        return np.zeros((0, 3)), np.zeros((0, 3))


def face_key(F):
    b = np.array(F.GetBox()) * 1000
    return "%.3f|%s" % (F.GetArea() * 1e6, ",".join("%.3f" % x for x in b))


def _angle_coverage(pts, org, ax):
    """largest angular gap (deg) of the points around an axis, corrected for coarse tessellation:
    a full cylinder has gaps that are all about the same size, a partial one has one big gap."""
    u = np.cross(ax, [1, 0, 0])
    if np.linalg.norm(u) < 1e-6:
        u = np.cross(ax, [0, 1, 0])
    u /= np.linalg.norm(u)
    w = np.cross(ax, u)
    d = pts - org
    a = np.unique(np.round(np.degrees(np.arctan2(d @ w, d @ u)) % 360, 3))
    if len(a) < 2:
        return 360.0
    gaps = np.diff(np.concatenate([a, [a[0] + 360]]))
    big = float(gaps.max())
    if big < 90 and big <= 2.5 * float(np.median(gaps[gaps > 1e-3])) + 1e-6:
        return 0.0                                    # evenly spread all the way round -> full
    return big


def read_faces(body):
    out = []
    f = body.GetFirstFace()
    i = 0
    while f is not None:
        F = E(f, "IFace2")
        S = E(F.GetSurface(), "ISurface")
        v, n = _tess(F)
        d = {"i": i, "area": F.GetArea() * 1e6, "box": list(np.round(np.array(F.GetBox()) * 1000, 4)), "key": face_key(F),
             "tv": v, "tn": n, "_F": F}
        if S.IsPlane():
            p = list(S.PlaneParams)
            nrm = np.array(p[:3])
            if not F.FaceInSurfaceSense():
                nrm = -nrm
            if len(n):                                   # trust tessellation normal for the sign
                if np.dot(n.mean(axis=0), nrm) < 0:
                    nrm = -nrm
            pt = np.array(p[3:6]) * 1000
            ax, sg = principal(nrm)
            d.update(kind="plane", n=nrm, p=pt, axis=ax, sign=sg, pos=float(pt[{"x": 0, "y": 1, "z": 2}[ax]]) if ax else None)
        elif S.IsCylinder():
            p = list(S.CylinderParams)
            org, ax, r = np.array(p[:3]) * 1000, np.array(p[3:6]), p[6] * 1000
            concave = None
            if len(v):
                radial = (v - org) - np.outer((v - org) @ ax, ax)
                concave = bool(np.mean(np.einsum("ij,ij->i", radial, n)) < 0)
            span = ((v - org) @ ax).min(), ((v - org) @ ax).max() if len(v) else (0, 0)
            span = (float(((v - org) @ ax).min()), float(((v - org) @ ax).max())) if len(v) else (0.0, 0.0)
            gap = _angle_coverage(v, org, ax) if len(v) else 360
            d.update(kind="cyl", r=r, ax=ax, org=org, concave=concave, full=gap < 25, gap=gap, span=span,
                     axis=principal(ax)[0])
        elif S.IsCone():
            p = list(S.ConeParams)
            d.update(kind="cone", org=np.array(p[:3]) * 1000, ax=np.array(p[3:6]), r=p[6] * 1000, half_angle=math.degrees(p[7]),
                     axis=principal(p[3:6])[0])
        elif S.IsTorus():
            p = list(S.TorusParams)
            org, ax = np.array(p[:3]) * 1000, np.array(p[3:6])
            concave = None
            if len(v):
                # minor-circle centre ring: project to plane, scale to R major
                rel = v - org
                h = rel @ ax
                pl = rel - np.outer(h, ax)
                ring = pl / np.maximum(np.linalg.norm(pl, axis=1, keepdims=True), 1e-9) * p[6] * 1000
                concave = bool(np.mean(np.einsum("ij,ij->i", rel - ring, n)) < 0)
            d.update(kind="torus", org=org, ax=ax, R=p[6] * 1000, r=p[7] * 1000, concave=concave, axis=principal(ax)[0])
        else:
            d.update(kind="other", ident=S.Identity())
        out.append(d)
        f = F.GetNextFace()
        i += 1
    return out


def on_surface(p, s, tol=0.03, box_tol=0.1):
    """Is model point p (mm) on the face record s and inside its box?  s: a face dict, or the plain
    'surfaces' entries survey.json keeps for fillet / chamfer faces (kind, box, r, ax, org, R, n, p, half_angle)."""
    p = np.asarray(p, float)
    b = s["box"]
    if any(p[i] < b[i] - box_tol or p[i] > b[3 + i] + box_tol for i in range(3)):
        return False
    k = s["kind"]
    if k == "cyl":
        ax, d = np.asarray(s["ax"], float), p - np.asarray(s["org"], float)
        return abs(np.linalg.norm(d - np.dot(d, ax) * ax) - s["r"]) < tol
    if k == "torus":
        ax, d = np.asarray(s["ax"], float), p - np.asarray(s["org"], float)
        h = float(np.dot(d, ax))
        rho = float(np.linalg.norm(d - h * ax))
        return abs(math.hypot(rho - s["R"], h) - s["r"]) < tol
    if k == "plane":
        return abs(float(np.dot(p - np.asarray(s["p"], float), np.asarray(s["n"], float)))) < tol
    if k == "cone":
        ax, d = np.asarray(s["ax"], float), p - np.asarray(s["org"], float)
        h = float(np.dot(d, ax))
        rho = float(np.linalg.norm(d - h * ax))
        a = math.radians(s["half_angle"])
        return min(abs(rho - (s["r"] + h * math.tan(a))), abs(rho - (s["r"] - h * math.tan(a)))) * math.cos(a) < tol
    return True                                          # other surfaces (variable fillets): the box decides


def read_edges(body, faces):
    """edges with adjacency (face indices) and convexity for line edges between two planes."""
    keymap = {fd["key"]: fd["i"] for fd in faces}
    out = []
    for j, e in enumerate(body.GetEdges() or []):
        Ed = E(e, "IEdge")
        C = E(Ed.GetCurve(), "ICurve")
        cp = np.array(Ed.GetCurveParams2()[:6]) * 1000
        adj = []
        try:
            for fc in Ed.GetTwoAdjacentFaces2() or []:
                if fc is not None:
                    adj.append(keymap.get(face_key(E(fc, "IFace2"))))
        except Exception:
            pass
        d = {"j": j, "a": cp[:3], "b": cp[3:6], "faces": adj, "_E": Ed}
        if C.IsLine():
            d["kind"] = "line"
        elif C.IsCircle():
            p = list(C.CircleParams)
            d.update(kind="arc", c=np.array(p[:3]) * 1000, ax=np.array(p[3:6]), r=p[6] * 1000)
        else:
            d["kind"] = "curve"
        out.append(d)
    return out


# ----------------------------------------------------------------------------- geometry cache
# Every COM call is a round trip to SolidWorks. Reading a part's faces and edges is thousands of calls
# (a part with 265 faces / 669 edges: 70 s per finalize pass before swconn's fast-call settings, a few
# seconds with them). The part never changes during a job (its sha256 is checked), so survey.py saves
# what it read and cnc_check.py loads it.
GEOMETRY_CACHE_VERSION = 1


def _plain(o):
    if isinstance(o, np.generic):
        return o.item()
    raise TypeError("not JSON serialisable: %r" % type(o))


def save_geometry(path, sha, faces, edges):
    """Write faces + edges (without the live COM objects) for the part with this sha256."""
    big = {}

    def enc(rows, tag):
        out = []
        for n, d in enumerate(rows):
            r = {}
            for k, v in d.items():
                if k.startswith("_"):
                    continue                                 # _F / _E: COM objects, only valid in this session
                if isinstance(v, np.ndarray) and v.size > 16:
                    name = "%s%d_%s" % (tag, n, k)
                    big[name] = v
                    r[k] = {"@npz": name}
                elif isinstance(v, np.ndarray):
                    r[k] = {"@a": v.tolist(), "dt": v.dtype.str, "sh": list(v.shape)}
                else:
                    r[k] = v
            out.append(r)
        return out

    meta = json.dumps({"version": GEOMETRY_CACHE_VERSION, "sha256": sha, "faces": enc(faces, "f"), "edges": enc(edges, "e")},
                      default=_plain)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path[:-4] + ".tmp.npz"
    np.savez_compressed(tmp, meta=np.frombuffer(meta.encode("utf-8"), np.uint8), **big)
    os.replace(tmp, path)


def load_geometry(path, sha):
    """(faces, edges) saved for exactly this sha256, or None. The records have no _F / _E (COM objects)."""
    if not os.path.exists(path):
        return None
    try:
        with np.load(path, allow_pickle=False) as z:
            meta = json.loads(z["meta"].tobytes().decode("utf-8"))
            if meta.get("version") != GEOMETRY_CACHE_VERSION or meta.get("sha256") != sha:
                return None

            def dec(rows):
                out = []
                for r in rows:
                    d = {}
                    for k, v in r.items():
                        if isinstance(v, dict) and "@npz" in v:
                            d[k] = z[v["@npz"]]
                        elif isinstance(v, dict) and "@a" in v:
                            d[k] = np.array(v["@a"], dtype=v["dt"]).reshape(v["sh"])
                        else:
                            d[k] = v
                    out.append(d)
                return out
            return dec(meta["faces"]), dec(meta["edges"])
    except Exception as ex:
        print("geometry cache %s unreadable (%s); reading the part again" % (path, ex))
        return None


def edge_convexity(edge, faces):
    """For a line edge between two planar faces: 'concave' | 'convex' | 'flat' | None."""
    if edge["kind"] != "line" or len(edge["faces"]) != 2 or None in edge["faces"]:
        return None
    f1, f2 = faces[edge["faces"][0]], faces[edge["faces"][1]]
    if f1["kind"] != "plane" or f2["kind"] != "plane":
        return None
    t = edge["b"] - edge["a"]
    L = np.linalg.norm(t)
    if L < 1e-6:
        return None
    t /= L
    mid = (edge["a"] + edge["b"]) / 2
    u = np.cross(t, f1["n"])
    u /= np.linalg.norm(u)
    # pick the in-face direction of f1: the side where f1's tessellation lies
    if len(f1["tv"]):
        c = f1["tv"].mean(axis=0)
        if np.dot(c - mid, u) < 0:
            u = -u
    dot = float(np.dot(f2["n"], u))
    if abs(dot) < 1e-6:
        return "flat"
    return "concave" if dot > 0 else "convex"


# ----------------------------------------------------------------------------- ray casting
def mesh(faces):
    tri = [fd["tv"].reshape(-1, 3, 3) for fd in faces if len(fd["tv"])]
    return np.concatenate(tri) if tri else np.zeros((0, 3, 3))


def ray_hits(tris, origin, direction, eps=1e-7):
    """distances (>0) at which a ray hits the triangle soup (Moller-Trumbore, vectorised)."""
    o = np.asarray(origin, float)
    dvec = np.asarray(direction, float)
    v0, v1, v2 = tris[:, 0], tris[:, 1], tris[:, 2]
    e1, e2 = v1 - v0, v2 - v0
    p = np.cross(dvec, e2)
    det = np.einsum("ij,ij->i", e1, p)
    ok = np.abs(det) > eps
    inv = np.where(ok, 1.0 / np.where(ok, det, 1), 0)
    s = o - v0
    u = np.einsum("ij,ij->i", s, p) * inv
    q = np.cross(s, e1)
    v = (q @ dvec) * inv
    t = np.einsum("ij,ij->i", e2, q) * inv
    hit = ok & (u >= -1e-9) & (v >= -1e-9) & (u + v <= 1 + 1e-9) & (t > 1e-6)
    return np.sort(t[hit])


def open_along(tris, point, direction, skip=0.05):
    """True if nothing blocks a ray from point along direction (hits closer than `skip` mm ignored)."""
    h = ray_hits(tris, point, direction)
    return not np.any(h > skip)
