"""Coverage check: is every element of the part defined by the drawing?

    python coverage.py <job dir> [--drawing X.SLDDRW]

Inputs: <work>/survey.json (from survey.py), the drawing (read through inventory.py),
optional <work>/waivers.json: [{"what": "plane z 24.6", "reason": "주석 5"}, {"what": "R2.5", ...}].

Checks
 1. hole sets: callout quantity per diameter = holes found; text has 관통 / DP n / ⌴ / P.C.D as needed
 2. positions: on each axis, every plane position (outer faces, steps, pocket walls and floors) and
    every hole centre must be connected to the datum through linear dimensions
    (a dimension symmetric about a connected position connects both ends; P.C.D callouts locate their holes)
 3. radii: every internal radius / outer round value appears in a radius dimension or a note
 4. chamfers (features) appear as C-values in a note or dimension
 5. outer diameters (round parts) appear as a dimension value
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


def _hole_n(text1):
    m = re.match(r"\s*(\d+)\s*[xX×]", text1 or "")
    return int(m.group(1)) if m else 1


def check(S, I, waivers=(), prefs=None):
    prefs = prefs or {}
    views = {v["name"]: v for v in I["views"]}
    dims = [it for it in I["items"] if it["type"] == "dim"]
    notes = [it for it in I["items"] if it["type"] == "note" and not (views.get(it["view"], {}).get("sheet") and it.get("linked"))]
    alltext = " ".join(str(it.get("text") if not isinstance(it.get("text"), dict) else " ".join(str(x or "") for x in it["text"].values()))
                       for it in I["items"])
    alltext = alltext.replace("<MOD-DIAM>", "Ø").replace("<MOD-DEG>", "°")
    waived = {w["what"]: w.get("reason", "") for w in waivers}
    report = {"holes": [], "positions": {}, "radii": [], "chamfers": [], "diameters": [], "waived": [], "notes": []}
    missing = 0

    # ---------------------------------------------------------------- 1. hole sets
    callouts = []
    for d in dims:
        if d.get("dim_type") != 6 and not (d["text"].get(1) or "").count("<MOD-DIAM>"):
            continue
        arc = next((e for e in d["entities"] if e.get("kind") == "arc"), None)
        callouts.append({"d": d, "arc": arc, "n": _hole_n(d["text"].get(1)), "dia": d["value"]})
    pcd_sets = set()
    for si, hs in enumerate(S["hole_sets"]):
        g = hs["sig"]
        ax = np.array(hs["axis"], float)
        mine = []
        for c in callouts:
            if abs(c["dia"] - g["dia"]) > TOL or c["arc"] is None or "c" not in c["arc"]:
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
        problems = []
        if n_called != hs["count"]:
            problems.append("callout quantity %d, part has %d" % (n_called, hs["count"]))
        for c in mine:
            t = c["d"]["text"]
            full = " ".join(str(t.get(k) or "") for k in (1, 2, 3, 4))
            if g["thru"] and prefs.get("word_thru", "관통") not in full:
                problems.append("'%s' missing (thru hole)" % prefs.get("word_thru", "관통"))
            if not g["thru"] and g.get("depth") and ("DP" not in full or _num(g["depth"]) not in full):
                problems.append("depth DP %s missing" % _num(g["depth"]))
            if g.get("cbore") and ("<HOLE-SPOT>" not in full or _num(g["cbore"][0]) not in full or _num(g["cbore"][1]) not in full):
                problems.append("counterbore Ø%s ↧ %s missing" % (_num(g["cbore"][0]), _num(g["cbore"][1])))
            if g.get("cbore_far") and "양면" not in full and "<HOLE-SPOT>" not in full:
                problems.append("far-side counterbore not stated")
            pat = hs.get("pattern")
            if pat and "P.C.D" in full:
                pcd_sets.add(si)
                after = full.split("P.C.D", 1)[1]
                nums = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", after)]
                if not any(abs(x - pat["pcd"]) < 0.02 for x in nums):
                    problems.append("P.C.D value Ø%s not in callout" % _num(round(pat["pcd"], 3)))
        tag = "%dx Ø%s %s" % (hs["count"], _num(g["dia"]), "관통" if g["thru"] else "DP %s" % _num(g["depth"]))
        if problems and tag in waived:
            report["waived"].append({"what": tag, "reason": waived[tag]})
            problems = []
        report["holes"].append({"set": tag, "axis": hs["axis_name"], "ok": not problems, "problems": problems,
                                "callouts": [c["d"]["view"] for c in mine]})
        missing += bool(problems)

    # ---------------------------------------------------------------- 2. positions
    edges = {0: [], 1: [], 2: []}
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
    for it in I["items"]:                                   # 'DP n' on a pocket / hole note: floor = edge level - n
        txt = it.get("text")
        txt = " ".join(str(x or "") for x in txt.values()) if isinstance(txt, dict) else str(txt or "")
        m = re.search(r"DP\s*([\d.]+)", txt)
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

    # ---------------------------------------------------------------- 4. chamfers
    for f in S.get("chamfer_features", []):
        ds = [x["value"] for x in f["dims"] if not x.get("angle")]
        ok = any(re.search(r"C\s*%s(?![\d.])" % re.escape(_num(v)), alltext) for v in ds) or f["name"] in waived
        report["chamfers"].append({"feature": f["name"], "dims": ds, "ok": bool(ok)})
        missing += not ok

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
    report["missing_total"] = missing
    return report


def text_report(R):
    L = ["COVERAGE  (missing: %d)" % R["missing_total"]]
    for h in R["holes"]:
        L.append("  [%s] hole %-28s %s %s" % ("OK" if h["ok"] else "!!", h["set"], h["callouts"], "; ".join(h["problems"])))
    for a, p in R["positions"].items():
        L.append("  [%s] positions %s from datum %s: %s" % ("OK" if not p["missing"] else "!!", a, p["datum"],
                                                           "all connected" if not p["missing"] else "NOT LOCATED: " + "; ".join(p["missing"])))
    for r in R["radii"]:
        L.append("  [%s] R%s (%d faces)" % ("OK" if r["ok"] else "!!", _num(r["r"]), r["faces"]))
    for c in R["chamfers"]:
        L.append("  [%s] chamfer %s %s" % ("OK" if c["ok"] else "!!", c["feature"], c["dims"]))
    for d in R["diameters"]:
        L.append("  [%s] Ø%s" % ("OK" if d["ok"] else "!!", _num(d["dia"])))
    for w in R["waived"]:
        L.append("  [waived] %s: %s" % (w["what"], w["reason"]))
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
    R = check(S, I, W, jobmod.load_prefs())
    json.dump(R, open(os.path.join(job["work"], "coverage.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(text_report(R))
    sys.exit(1 if R["missing_total"] else 0)
