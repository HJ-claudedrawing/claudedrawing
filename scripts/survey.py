"""Read-only survey of a part: everything a machining drawing must show.

    python survey.py <job dir | job.json | part.SLDPRT> [--png]

Writes <work>/survey.json and prints a summary:
  meta (material, mass, bbox, properties), features + their dimensions (design intent),
  sketch segments in model mm, hole sets (thru/blind/counterbore/countersink, count, centres, P.C.D),
  internal radii (concave partial cylinders), outer rounds, plane positions per axis,
  part class (cylindrical / prismatic / mixed) and a datum suggestion.
The part is opened read-only in my own SolidWorks instance and never saved.
"""
import json
import math
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from swconn import G, E, EDV, bref, get_sw, quiet_dims, open_readonly, activate
import geom
import job as jobmod

SKIP = {"HistoryFolder", "SelectionSetFolder", "SensorFolder", "DocsFolder", "DetailCabinet", "SurfaceBodyFolder",
        "SolidBodyFolder", "EnvFolder", "InkMarkupFolder", "EqnFolder", "MaterialFolder", "CommentsFolder",
        "FavoriteFolder", "MateReferenceGroupFolder", "OriginProfileFeature", "RefPlane", "BlockFolder",
        "MarkupCommentFolder", "LiveSectionFolder", "CutListFolder", "SubAtomFolder", "SubWeldFolder"}
WZD_KEYS = ("Type", "Standard", "FastenerType2", "Fastener", "Diameter", "Depth", "EndCondition", "CounterBoreDiameter",
            "CounterBoreDepth", "CounterSinkDiameter", "CounterSinkAngle", "ThruHoleDiameter", "ThreadDiameter",
            "TapDrillDiameter", "ThreadDepth", "HoleDepth", "FarCounterBoreDiameter", "FarCounterBoreDepth")
TOL = 0.01


def _dims(feat):
    out = []
    dd = G(feat, "GetFirstDisplayDimension")
    while dd is not None:
        try:
            dm = G(dd, "GetDimension")
            ang = G(dm, "GetType") == 1
            v = G(dm, "SystemValue") * (180 / math.pi if ang else 1000)
            out.append({"name": G(dm, "Name"), "value": round(v, 4), "angle": ang})
        except Exception:
            pass
        dd = G(feat, "GetNextDisplayDimension", dd)
    return out


def features(md):
    out = []
    f = G(md, "FirstFeature")
    while f is not None:
        tn = G(f, "GetTypeName2")
        if tn not in SKIP:
            d = {"name": G(f, "Name"), "type": tn, "dims": _dims(f), "suppressed": bool(G(f, "IsSuppressed"))}
            if tn in ("HoleWzd", "AdvHoleWzd"):
                try:
                    w = G(f, "GetDefinition")
                    wz = {}
                    for k in WZD_KEYS:
                        try:
                            v = G(w, k)
                            wz[k] = round(v * 1000, 4) if isinstance(v, float) and k not in ("CounterSinkAngle",) else v
                        except Exception:
                            pass
                    d["wizard"] = wz
                except Exception as ex:
                    d["wizard_error"] = str(ex)
            subs = []
            sf = G(f, "GetFirstSubFeature")
            while sf is not None:
                subs.append({"name": G(sf, "Name"), "type": G(sf, "GetTypeName2"), "dims": _dims(sf)})
                sf = G(sf, "GetNextSubFeature")
            if subs:
                d["sub"] = subs
            out.append(d)
        f = G(f, "GetNextFeature")
    return out


def sketches(md):
    out, seen = [], set()

    def dump(sk_feat, owner):
        name = G(sk_feat, "Name")
        if name in seen:
            return
        seen.add(name)
        sk = G(sk_feat, "GetSpecificFeature2")
        T = np.array(G(G(sk, "ModelToSketchTransform"), "ArrayData"))
        R, t, s = T[:9].reshape(3, 3), T[9:12], T[12]
        to_m = lambda p: np.round(((np.array(p) - t) / s) @ R.T * 1000, 4).tolist()
        segs = []
        for sg in (G(sk, "GetSketchSegments") or []):
            ty = G(sg, "GetType")
            c = bool(G(sg, "ConstructionGeometry"))
            try:
                a, b = G(sg, "GetStartPoint2"), G(sg, "GetEndPoint2")
                pa, pb = to_m((a.X, a.Y, a.Z)), to_m((b.X, b.Y, b.Z))
            except Exception:
                pa = pb = None
            if ty == 0:
                segs.append({"t": "line", "a": pa, "b": pb, "c": c})
            elif ty == 1:
                cc = G(sg, "GetCenterPoint2")
                segs.append({"t": "arc", "r": round(G(sg, "GetRadius") * 1000, 4), "center": to_m((cc.X, cc.Y, cc.Z)), "a": pa, "b": pb, "c": c})
            else:
                segs.append({"t": "type%d" % ty, "c": c})
        out.append({"name": name, "owner": owner, "normal": np.round(R[:, 2], 4).tolist(), "segments": segs})

    f = G(md, "FirstFeature")
    while f is not None:
        if G(f, "GetTypeName2") == "ProfileFeature":
            dump(f, None)
        sf = G(f, "GetFirstSubFeature")
        while sf is not None:
            if G(sf, "GetTypeName2") == "ProfileFeature":
                dump(sf, G(f, "Name"))
            sf = G(sf, "GetNextSubFeature")
        f = G(f, "GetNextFeature")
    return out


# ----------------------------------------------------------------------------- holes
def _canon(ax):
    ax = np.asarray(ax, float)
    for c in ax:
        if abs(c) > 1e-6:
            return ax if c > 0 else -ax
    return ax


def _line_key(org, ax):
    ax = _canon(ax)
    p = org - np.dot(org, ax) * ax
    return tuple(np.round(ax, 4)), tuple(np.round(p, 2))


def merge_cylinders(faces):
    """Group concave cylinder faces that are pieces of one cylinder (SW often splits holes in halves)."""
    groups = {}
    for fd in faces:
        if fd["kind"] != "cyl" or not fd["concave"]:
            continue
        k = _line_key(fd["org"], fd["ax"]) + (round(fd["r"], 3),)
        groups.setdefault(k, []).append(fd)
    cyls = []
    for (ax, p, r), fl in groups.items():
        ax = np.array(ax)
        o = fl[0]["org"]
        org = o - np.dot(o, ax) * ax                     # exact point on the axis line (key is rounded)
        # pieces of the same cylinder overlap along the axis; separate pieces (e.g. two holes on one line) do not
        spans = sorted(((float(((f["tv"] - org) @ ax).min()), float(((f["tv"] - org) @ ax).max()), f) for f in fl if len(f["tv"])),
                       key=lambda x: x[0])
        segs = []
        for s0, s1, f in spans:
            if segs and s0 < segs[-1]["span"][1] - 1e-3:
                segs[-1]["span"] = (min(segs[-1]["span"][0], s0), max(segs[-1]["span"][1], s1))
                segs[-1]["faces"].append(f)
            else:
                segs.append({"span": (s0, s1), "faces": [f]})
        for sg in segs:
            vv = np.concatenate([f["tv"] for f in sg["faces"]])
            gap = geom._angle_coverage(vv, org, ax)
            cyls.append({"ax": ax, "line": org, "r": r, "span": sg["span"], "full": gap < 25, "gap": gap,
                         "faces": [f["i"] for f in sg["faces"]], "area": sum(f["area"] for f in sg["faces"])})
    return cyls


def hole_stacks(faces, cyls):
    """coaxial full concave cylinders -> holes with their radius profile along the axis"""
    lines = {}
    for c in cyls:
        if c["full"]:
            lines.setdefault((tuple(np.round(c["ax"], 4)), tuple(np.round(c["line"], 2))), []).append(c)
    planes = [f for f in faces if f["kind"] == "plane"]
    cones = [f for f in faces if f["kind"] == "cone"]
    stacks = []
    for (ax, p), segs in lines.items():
        ax = np.array(ax)
        p = np.array(segs[0]["line"], float)                 # exact axis point (the dict key is rounded)
        segs = sorted(segs, key=lambda c: c["span"][0])
        # split into separate holes where segments do not touch
        groups, cur = [], [segs[0]]
        for c in segs[1:]:
            if c["span"][0] <= cur[-1]["span"][1] + 0.05:
                cur.append(c)
            else:
                groups.append(cur)
                cur = [c]
        groups.append(cur)
        for g in groups:
            lo, hi = g[0]["span"][0], g[-1]["span"][1]

            def closed_at(s, r):
                for pf in planes:
                    if pf["axis"] is None:
                        continue
                    if abs(abs(np.dot(pf["n"], ax)) - 1) > 1e-4:
                        continue
                    if abs(np.dot(pf["p"] - p, ax) - s) > 0.02:
                        continue
                    pts = pf["tv"] - p
                    rad = np.linalg.norm(pts - np.outer(pts @ ax, ax), axis=1) if len(pts) else np.array([1e9])
                    if rad.max() <= r + 0.02:
                        return "flat"
                for cf in cones:
                    if abs(abs(np.dot(cf["ax"], ax)) - 1) > 1e-4 or not len(cf["tv"]):
                        continue
                    pts = cf["tv"] - p
                    rad = np.linalg.norm(pts - np.outer(pts @ ax, ax), axis=1)
                    hh = pts @ ax
                    if rad.max() <= r + 0.02 and rad.min() < 0.05 and (abs(hh.max() - s) < 0.05 or abs(hh.min() - s) < 0.05):
                        return "drill-point"
                return None
            prof = [{"r": round(c["r"], 4), "from": round(c["span"][0] - lo, 4), "to": round(c["span"][1] - lo, 4)} for c in g]
            rmin = min(c["r"] for c in g)
            end_lo = closed_at(lo, g[0]["r"]) if g[0]["r"] <= rmin + 1e-6 else None
            end_hi = closed_at(hi, g[-1]["r"]) if g[-1]["r"] <= rmin + 1e-6 else None
            # countersinks: coaxial cones touching an end
            csk = []
            for cf in cones:
                if abs(abs(np.dot(cf["ax"], ax)) - 1) > 1e-4 or not len(cf["tv"]):
                    continue
                pts = cf["tv"] - p
                rad = np.linalg.norm(pts - np.outer(pts @ ax, ax), axis=1)
                if rad.max() > 3 * max(c["r"] for c in g) or rad.min() > max(c["r"] for c in g) + 0.05:
                    continue
                if rad.max() - rad.min() < 0.05:
                    continue                                  # cosmetic 0.025 hole-wizard cones
                hh = pts @ ax
                side = "lo" if abs(hh.min() - lo) < abs(hh.max() - hi) else "hi"
                if rad.min() < 0.05:
                    continue                                  # drill point
                csk.append({"side": side, "dia": round(2 * rad.max(), 3), "angle": round(2 * cf["half_angle"], 2)})
            center = p + ax * 0  # on the axis line; pick the point at the entry plane later
            stacks.append({"ax": ax, "line": p, "lo": lo, "hi": hi, "length": round(hi - lo, 4), "profile": prof,
                           "closed": {"lo": end_lo, "hi": end_hi}, "csk": csk})
    return stacks


def _signature(st):
    prof = st["profile"]
    rads = [x["r"] for x in prof]
    rmin = min(rads)
    blind = st["closed"]["lo"] or st["closed"]["hi"]
    # orient: entry = open end; for a thru hole, the counterbored / countersunk end
    if blind:
        flip = bool(st["closed"]["lo"])
    else:
        big_hi = prof[-1]["r"] > rmin + 1e-6 and prof[0]["r"] <= rmin + 1e-6
        csk_hi = any(c["side"] == "hi" for c in st["csk"]) and not any(c["side"] == "lo" for c in st["csk"])
        flip = big_hi or csk_hi
    if flip:
        L = st["length"]
        prof = [{"r": x["r"], "from": round(L - x["to"], 4), "to": round(L - x["from"], 4)} for x in reversed(prof)]
    cb_entry = [x for x in prof if x["r"] > rmin + 1e-6 and x["from"] < 1e-3]
    cb_far = [x for x in prof if x["r"] > rmin + 1e-6 and abs(x["to"] - st["length"]) < 1e-3]
    sig = {
        "dia": round(2 * rmin, 3),
        "thru": not blind,
        "depth": None if not blind else round(st["length"], 3),
        "cbore": [round(2 * cb_entry[0]["r"], 3), round(cb_entry[0]["to"], 3)] if cb_entry else None,
        "cbore_far": [round(2 * cb_far[0]["r"], 3), round(cb_far[0]["to"] - cb_far[0]["from"], 3)] if cb_far and not blind else None,
        "csk": st["csk"] or None,
        "bottom": blind,
    }
    if blind and cb_entry:
        sig["depth"] = round(st["length"] - cb_entry[0]["to"], 3)   # DP of the drilled part below the cbore
    return sig, flip


def hole_sets(stacks, round_axes=()):
    sets = {}
    for st in stacks:
        sig, flip = _signature(st)
        ax = _canon(st["ax"])
        entry_dir = (-1 if flip else 1) * np.sign(np.dot(st["ax"], ax))   # +1: entry at the 'lo' end
        axr = np.round(ax, 4) + 0.0                                         # + 0.0: no '-0.0' in the key
        key = json.dumps([sig, axr.tolist()], sort_keys=True)
        s = sets.setdefault(key, {"sig": sig, "axis": axr.tolist(), "axis_name": geom.principal(ax)[0],
                                  "holes": []})
        entry_s = st["hi"] if flip else st["lo"]
        c_entry = st["line"] + st["ax"] * entry_s
        s["holes"].append({"entry": np.round(c_entry, 4).tolist(), "line": np.round(st["line"], 4).tolist(),
                           "entry_normal": np.round(-st["ax"] if not flip else st["ax"], 4).tolist(),
                           "length": st["length"]})
    out = []
    for s in sets.values():
        s["count"] = len(s["holes"])
        s["pattern"] = pcd(s, round_axes)
        out.append(s)
    out.sort(key=lambda s: (-s["sig"]["dia"], s["axis"]))
    return out


def _perp_basis(ax):
    name = geom.principal(ax)[0]
    ref = {"z": (1, 0, 0), "y": (1, 0, 0), "x": (0, 1, 0)}.get(name, (1, 0, 0))
    u = np.array(ref, float) - np.dot(ref, ax) * np.asarray(ax)
    if np.linalg.norm(u) < 1e-6:
        u = np.cross(ax, (0, 0, 1.0))
    u /= np.linalg.norm(u)
    return u, np.cross(ax, u)


def pcd(s, round_axes=()):
    """Holes on a pitch circle. Reported when the spacing is equal or the centre is a round feature's axis
    (a plain rectangle of 4 holes is equidistant from its centroid but is a grid, not a P.C.D)."""
    if s["count"] < 3:
        return None
    ax = np.array(s["axis"], float)
    pts = np.array([h["line"] for h in s["holes"]])
    pts = pts - np.outer(pts @ ax, ax)
    # candidate centres: axes of round features parallel to the holes (a partial arc of holes is not
    # centred on its centroid), then the centroid
    cands = []
    for a, q in round_axes:
        if abs(abs(np.dot(a, ax)) - 1) < 1e-4:
            q = np.asarray(q, float)
            cands.append((True, q - np.dot(q, ax) * ax))
    cands.append((False, pts.mean(axis=0)))
    u, w = _perp_basis(ax)
    for on_axis, c in cands:
        r = np.linalg.norm(pts - c, axis=1)
        if r.std() > TOL or r.mean() < 1:
            continue
        ang = np.sort(np.degrees(np.arctan2((pts - c) @ w, (pts - c) @ u)) % 360)
        gaps = np.diff(np.concatenate([ang, [ang[0] + 360]]))
        equal = bool(gaps.std() < 0.01)
        partial = False
        if not equal and len(ang) >= 3:                      # equal pitch over part of the circle
            k = int(np.argmax(gaps))
            inner = np.delete(gaps, k)
            if inner.std() < 0.01 and gaps[k] > inner.mean() + 0.01:
                partial = True
                ang = np.roll(ang, -(k + 1))
                gaps = inner
        if not (equal or partial or on_axis):
            continue
        return {"type": "pcd", "pcd": round(2 * r.mean(), 4), "center": np.round(c, 4).tolist(),
                "angles": np.round(ang, 3).tolist(), "equal_pitch": equal or partial, "partial_arc": partial,
                "centre_on_round_feature": on_axis,
                "pitch": round(float(gaps.mean()), 3), "ref_axis": np.round(u, 3).tolist(),
                "note": "" if on_axis else "equal spacing but the centre is not a round feature: could also be a square grid"}
    return None


# ----------------------------------------------------------------------------- other features
def radii(faces, cyls):
    internal, rounds = [], []
    for c in cyls:
        if not c["full"]:
            internal.append({"r": round(c["r"], 4), "axis": np.round(c["ax"], 4).tolist(), "axis_name": geom.principal(c["ax"])[0],
                             "line": np.round(c["line"], 3).tolist(), "span": [round(x, 3) for x in c["span"]],
                             "sweep_deg": round(360 - c["gap"], 1), "faces": c["faces"]})
    for f in faces:
        if f["kind"] == "cyl" and f["concave"] is False:
            rounds.append({"r": round(f["r"], 4), "axis": np.round(f["ax"], 4).tolist(), "full": f["full"],
                           "org": np.round(f["org"], 3).tolist(), "span": [round(x, 3) for x in f["span"]], "face": f["i"]})
        if f["kind"] == "torus":
            (internal if f["concave"] else rounds).append({"r": round(f["r"], 4), "torus_R": round(f["R"], 4), "face": f["i"],
                                                           "axis": np.round(f["ax"], 4).tolist()})
    return internal, rounds


def hole_faces(faces, stacks):
    """planar faces that are hole bottoms / counterbore floors (described by the hole callout, not by a position dim)"""
    out = set()
    for st in stacks:
        rmax = max(x["r"] for x in st["profile"]) + 0.02
        ax, p = st["ax"], st["line"]
        for f in faces:
            if f["kind"] != "plane" or not len(f["tv"]) or abs(abs(np.dot(f["n"], ax)) - 1) > 1e-4:
                continue
            h = float(np.dot(f["p"] - p, ax))
            if h < st["lo"] - 0.02 or h > st["hi"] + 0.02:
                continue
            q = f["tv"] - p
            rad = np.linalg.norm(q - np.outer(q @ ax, ax), axis=1)
            if rad.max() <= rmax:
                out.add(f["i"])
    return out


def plane_positions(faces, skip=()):
    out = {"x": {}, "y": {}, "z": {}, "oblique": []}
    for f in faces:
        if f["kind"] != "plane" or f["i"] in skip:
            continue
        if f["axis"] is None:
            out["oblique"].append({"face": f["i"], "n": np.round(f["n"], 4).tolist(), "area": round(f["area"], 2)})
            continue
        key = "%.3f" % f["pos"]
        e = out[f["axis"]].setdefault(key, {"pos": round(f["pos"], 4), "faces": [], "area": 0.0, "normals": []})
        e["faces"].append(f["i"])
        e["area"] = round(e["area"] + f["area"], 2)
        if f["sign"] not in e["normals"]:
            e["normals"].append(f["sign"])
    for k in ("x", "y", "z"):
        out[k] = sorted(out[k].values(), key=lambda e: e["pos"])
    return out


def classify(faces, cyls, bbox, planes):
    """cylindrical | prismatic | mixed, plus a datum suggestion."""
    total = sum(f["area"] for f in faces)
    outer = [f for f in faces if f["kind"] == "cyl" and f["concave"] is False]
    cand = {}
    for f in outer:
        k = _line_key(f["org"], f["ax"])
        cand.setdefault(k, []).append(f)
    best = None
    for (ax, p), fl in cand.items():
        ax = np.array(ax)
        rmax = max(f["r"] for f in fl)
        if best is None or rmax > best[2]:
            best = (ax, np.array(p), rmax, fl)
    ext = np.array(bbox[3:]) - np.array(bbox[:3])
    result = {"class": "prismatic", "reason": "", "datums": []}
    if best is not None:
        ax, p, rmax, fl = best
        name = geom.principal(ax)[0]
        perp = [i for i, a in enumerate("xyz") if a != name] if name else []
        round_env = name is not None and all(abs(ext[i] - 2 * rmax) <= 0.005 * ext[i] + 0.01 for i in perp)
        rev = 0.0
        for f in faces:
            if f["kind"] in ("cyl", "cone", "torus") and abs(abs(np.dot(_canon(f["ax"]), ax)) - 1) < 1e-4:
                q = f["org"] - np.dot(f["org"], ax) * ax
                if np.linalg.norm(q - p) < 0.05:
                    rev += f["area"]
            elif f["kind"] == "plane" and abs(abs(np.dot(f["n"], ax)) - 1) < 1e-4:
                rev += f["area"]
        share = rev / total if total else 0
        big = name is not None and all(2 * rmax >= 0.7 * ext[i] for i in perp)
        if round_env and share >= 0.75:
            result["class"] = "cylindrical"
        elif round_env or big:
            result["class"] = "mixed"
        result["reason"] = "largest outer cylinder Ø%.3f about %s, round envelope=%s, revolution-area share=%.2f" % (
            2 * rmax, name or np.round(ax, 3).tolist(), round_env, share)
        if result["class"] in ("cylindrical", "mixed"):
            result["datums"].append({"type": "axis", "of": "Ø%.3f outer cylinder" % (2 * rmax), "axis": np.round(ax, 4).tolist(),
                                     "point": np.round(p, 4).tolist()})
            if name:
                ends = [e for e in planes[name] if e["pos"] in (min(x["pos"] for x in planes[name]), max(x["pos"] for x in planes[name]))]
                if ends:
                    e = max(ends, key=lambda e: e["area"])
                    result["datums"].append({"type": "face", "axis": name, "pos": e["pos"], "faces": e["faces"], "area": e["area"],
                                             "why": "end face perpendicular to the main axis (axial lengths from here)"})
    if result["class"] in ("prismatic", "mixed"):
        faces_by_axis = []
        for a in "xyz":
            if not planes[a]:
                continue
            lo, hi = planes[a][0], planes[a][-1]
            cands = [e for e in (lo, hi) if abs(e["pos"] - bbox["xyz".index(a)]) < 0.01 or abs(e["pos"] - bbox[3 + "xyz".index(a)]) < 0.01]
            if not cands:
                continue
            big = max(e["area"] for e in cands)
            e = min([e for e in cands if e["area"] >= 0.95 * big], key=lambda e: e["pos"])   # near-tie -> the min side
            faces_by_axis.append({"type": "face", "axis": a, "pos": e["pos"], "faces": e["faces"], "area": e["area"],
                                  "why": "largest outer face normal to %s" % a})
        faces_by_axis.sort(key=lambda d: -d["area"])
        result["datums"] += faces_by_axis
    return result


# ----------------------------------------------------------------------------- main
def _clean(o):
    if isinstance(o, dict):
        return {k: _clean(v) for k, v in o.items() if not k.startswith("_") and k not in ("tv", "tn")}
    if isinstance(o, (list, tuple)):
        return [_clean(v) for v in o]
    if isinstance(o, np.ndarray):
        return np.round(o, 5).tolist()
    if isinstance(o, (np.floating,)):
        return float(o)
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.bool_,)):
        return bool(o)
    return o


def run(job, png=False):
    sw, pid = get_sw()
    quiet_dims(sw)
    md = open_readonly(sw, job["part"])
    activate(sw, md)
    meta = {"part": job["part"], "title": G(md, "GetTitle"), "readonly": bool(G(md, "IsOpenedReadOnly"))}
    meta["material"] = None
    try:
        r = E(md, "IPartDoc").GetMaterialPropertyName2("")
        meta["material"] = (r[0] if isinstance(r, (tuple, list)) else r) or None
    except Exception:
        try:
            meta["material"] = (G(md, "MaterialIdName") or "").split("|")[-1] or None
        except Exception:
            pass
    cpm = G(G(md, "Extension"), "CustomPropertyManager", "")
    props = {}
    for n in (G(cpm, "GetNames") or []):
        try:
            v = cpm.Get6(n, False, "", "", False, False)
            props[n] = {"value": v[1], "resolved": v[2]} if isinstance(v, (tuple, list)) else str(v)
        except Exception:
            try:
                props[n] = str(cpm.Get(n))
            except Exception:
                props[n] = None
    meta["properties"] = props
    mp = G(G(md, "Extension"), "CreateMassProperty2")
    mp.UseSystemUnits = True
    meta["mass_kg"] = round(float(G(mp, "Mass")), 4)
    meta["volume_mm3"] = round(float(G(mp, "Volume")) * 1e9, 2)
    body = geom.body_of(md)
    bbox = np.round(np.array(body.GetBodyBox()) * 1000, 4)
    meta["bbox"] = bbox.tolist()
    meta["n_bodies"] = len(G(md, "GetBodies2", 0, True) or [])

    faces = geom.read_faces(body)
    cyls = merge_cylinders(faces)
    stacks = hole_stacks(faces, cyls)
    # axes of round features (full cylinders, and arcs of R >= 5 such as a yoke's concentric profile)
    round_axes = [(f["ax"], f["org"]) for f in faces if f["kind"] == "cyl" and (f["full"] or f.get("r", 0) >= 5)]
    hsets = hole_sets(stacks, round_axes)
    internal, rounds = radii(faces, cyls)
    hf = hole_faces(faces, stacks)
    planes = plane_positions(faces, skip=hf)
    cls = classify(faces, cyls, list(bbox), planes)
    feats = features(md)
    skets = sketches(md)
    chamfers = [f for f in feats if f["type"] in ("Chamfer",)]
    fillets = [f for f in feats if f["type"] in ("Fillet", "VarFillet")]
    others = [{"face": f["i"], "kind": f["kind"], "area": round(f["area"], 2), "box": f["box"]}
              for f in faces if f["kind"] in ("cone", "other") or (f["kind"] == "plane" and f["axis"] is None)]
    S = {"meta": meta, "class": cls, "hole_sets": hsets, "internal_radii": internal, "rounds": rounds, "planes": planes,
         "hole_faces": sorted(hf),
         "chamfer_features": chamfers, "fillet_features": fillets, "non_principal_faces": others,
         "features": feats, "sketches": skets,
         "faces": [{"i": f["i"], "kind": f["kind"], "area": round(f["area"], 3), "box": f["box"],
                    **({"n": np.round(f["n"], 5).tolist(), "axis": f["axis"], "pos": f["pos"]} if f["kind"] == "plane" else {}),
                    **({"r": round(f["r"], 4), "ax": np.round(f["ax"], 5).tolist(), "org": np.round(f["org"], 4).tolist(),
                        "concave": f["concave"], "full": f["full"]} if f["kind"] == "cyl" else {})} for f in faces]}
    if png:
        for vid, nm in ((1, "front"), (5, "top"), (4, "right"), (7, "iso"), (6, "bottom"), (3, "left")):
            G(md, "ShowNamedView2", "", vid)
            G(md, "ViewZoomtofit2")
            out = os.path.join(job["work"], "model_%s.png" % nm)
            e, w = bref(), bref()
            G(md, "Extension").SaveAs(out, 0, 1, EDV(), e, w)
    S = _clean(S)
    path = os.path.join(job["work"], "survey.json")
    json.dump(S, open(path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return S, path


def summary(S):
    m = S["meta"]
    L = ["PART %s  (read-only=%s)" % (m["title"], m["readonly"]),
         "  material %s   mass %.4f kg   volume %.1f mm3   bodies %d" % (m.get("material"), m["mass_kg"], m["volume_mm3"], m["n_bodies"]),
         "  bbox mm %s  size %s" % (m["bbox"], np.round(np.array(m["bbox"][3:]) - np.array(m["bbox"][:3]), 3).tolist()),
         "  class %s: %s" % (S["class"]["class"], S["class"]["reason"])]
    for d in S["class"]["datums"]:
        L.append("  datum candidate: %s" % ({k: v for k, v in d.items() if k != "faces"}))
    L.append("HOLE SETS (%d sets, %d holes)" % (len(S["hole_sets"]), sum(s["count"] for s in S["hole_sets"])))
    for s in S["hole_sets"]:
        g = s["sig"]
        txt = "%dx Ø%g %s" % (s["count"], g["dia"], "thru" if g["thru"] else "DP %g" % g["depth"])
        if g["cbore"]:
            txt += "  cbore Ø%g dp %g" % tuple(g["cbore"])
        if g["cbore_far"]:
            txt += "  far-side cbore Ø%g dp %g" % tuple(g["cbore_far"])
        if g["csk"]:
            txt += "  csk %s" % g["csk"]
        pat = s["pattern"]
        if pat:
            txt += "  P.C.D Ø%g angles %s" % (pat["pcd"], pat["angles"])
        L.append("  %-60s axis %s" % (txt, s["axis_name"] or s["axis"]))
        for h in s["holes"]:
            L.append("      entry %s" % h["entry"])
    rs = {}
    for r in S["internal_radii"]:
        rs.setdefault(r["r"], []).append(r)
    L.append("INTERNAL RADII: " + ", ".join("R%g x%d" % (r, len(v)) for r, v in sorted(rs.items())))
    ro = {}
    for r in S["rounds"]:
        ro.setdefault((r["r"], r.get("full")), []).append(r)
    L.append("OUTER CYLINDERS/ROUNDS: " + ", ".join(("Ø%g" % (2 * r) if full else "R%g" % r) + " x%d" % len(v) for (r, full), v in sorted(ro.items())))
    for a in "xyz":
        L.append("PLANES ⊥%s at %s" % (a, [p["pos"] for p in S["planes"][a]]))
    if S["planes"]["oblique"]:
        L.append("OBLIQUE PLANES %d" % len(S["planes"]["oblique"]))
    if S["chamfer_features"]:
        L.append("CHAMFER FEATURES %s" % [(f["name"], f["dims"]) for f in S["chamfer_features"]])
    L.append("FEATURES " + ", ".join("%s(%s)" % (f["name"], f["type"]) for f in S["features"]))
    return "\n".join(L)


if __name__ == "__main__":
    arg = sys.argv[1]
    if arg.lower().endswith(".sldprt"):
        jb = jobmod.new_job(arg)
    else:
        jb = jobmod.load_job(arg)
    S, path = run(jb, png="--png" in sys.argv)
    print(summary(S))
    print("survey ->", path)
    print("job    ->", os.path.join(jb["work"], "job.json"))
