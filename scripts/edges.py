"""Look up edges in <work>/edges.json (written by D.dump_edges) without reading the whole file.

    python edges.py <work> [<view>] [--kind arc|line|crv] [--r R] [--at x=V] [--at y=V ...] [--near x,y,z [--tol T]] [--max N]

<view> is the name used in D.dump_edges({...}) (e.g. F, T). Without it: the views, their axes and edge counts.
--r R        arcs of radius R (±0.01)
--at x=V     the edge lies on x = V at both ends (repeatable; for arcs: the centre)
--near P     an end point (or arc centre) within --tol (default 0.5 mm) of P
Rows: index, kind, then model mm: line/crv  a -> b  (length);  arc  centre  R  ends  axis.
"""
import json
import math
import os
import sys

AX = {"x": 0, "y": 1, "z": 2}


def fmt(p):
    return "(%s)" % ", ".join(("%.3f" % float(c)).rstrip("0").rstrip(".") for c in p)


def row(e):
    i, kind = e[0], e[1]
    if kind == "arc":
        c, r, a, b, ax = e[2], e[3], e[4], e[5], e[6]
        return "%4d arc  centre %s R%s  ends %s %s  axis %s" % (i, fmt(c), ("%.3f" % r).rstrip("0").rstrip("."), fmt(a), fmt(b),
                                                                fmt(ax) if ax else "-")
    a, b = e[2], e[3]
    return "%4d %-4s %s -> %s  len %.3f" % (i, kind, fmt(a), fmt(b), math.dist(a, b))


def select(edges, kind=None, r=None, at=(), near=None, tol=0.5):
    out = []
    for e in edges:
        if kind and e[1] != kind:
            continue
        if r is not None and (e[1] != "arc" or abs(e[3] - r) > 0.01):
            continue
        pts = [e[2]] if e[1] == "arc" else [e[2], e[3]]
        if any(not all(abs(p[AX[a]] - v) <= 0.1 for p in pts) for a, v in at):
            continue
        if near is not None:
            cand = [e[2], e[4], e[5]] if e[1] == "arc" else [e[2], e[3]]
            if not any(math.dist(p, near) <= tol for p in cand if p):
                continue
        out.append(e)
    return out


def main(argv):
    if not argv or argv[0].startswith("-"):
        print(__doc__)
        return 64
    work = argv[0]
    f = os.path.join(work, "edges.json") if os.path.isdir(work) else work
    if not os.path.exists(f):
        print("!! no %s: dump it first with D.dump_edges({...}) in the build script" % f)
        return 2
    data = json.load(open(f, encoding="utf-8"))
    rest = argv[1:]
    view = rest[0] if rest and not rest[0].startswith("--") else None
    if view is None:
        for k, o in data.items():
            print("%-6s %-10s axes %s  outline %s  edges %d" % (k, o["name"], tuple(o["axes"]), o["outline"], len(o["edges"])))
        return 0
    if view not in data:
        print("!! no view %r; views: %s" % (view, ", ".join(data)))
        return 2
    opt = lambda k: rest[rest.index(k) + 1] if k in rest else None
    at = [(rest[i + 1].split("=")[0], float(rest[i + 1].split("=")[1])) for i, a in enumerate(rest) if a == "--at"]
    near = [float(t) for t in opt("--near").split(",")] if opt("--near") else None
    hits = select(data[view]["edges"], opt("--kind"), float(opt("--r")) if opt("--r") else None, at, near,
                  float(opt("--tol") or 0.5))
    mx = int(opt("--max") or 60)
    o = data[view]
    print("%s (%s) axes %s: %d of %d edges" % (view, o["name"], tuple(o["axes"]), len(hits), len(o["edges"])))
    for e in hits[:mx]:
        print(row(e))
    if len(hits) > mx:
        print("... %d more (narrow it with --kind / --r / --at / --near, or --max)" % (len(hits) - mx))
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv[1:]))
