"""The coverage check must give the same result whatever callout notation the user picks (no SolidWorks needed).

    python tests/notation_test.py [<job dir> ...]

Changing qty_format / word_thru / word_tap / depth_prefix / pcd_format changes only words and symbols in the
callouts, never the numbers or the edges they point at, so the coverage report must not change.

1. strings drawlib writes for several notations are read back by coverage.Notation (quantity, thru word, depth,
   P.C.D diameter)
2. every finished job (survey.json + inventory.json) under %TEMP%/claudedrawing, or the job dirs given, is
   re-checked with its callouts rewritten into each other notation: the result must equal the original's
"""
import glob
import json
import os
import re
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import coverage as cov

HOLE, DEG = "<MOD-DIAM>", "<MOD-DEG>"
DEFAULT = dict(cov.DEFAULT_NOTATION)
OTHERS = [
    {"qty_format": "{n}-", "word_thru": "THRU", "word_tap": "TAP", "depth_prefix": "DEPTH ", "pcd_format": "PCD Ø{d} / {a}°",
     "pattern_format": "{n}-EQ SP ({a}°)"},
    {"qty_format": "{n} EA ", "word_thru": "관통", "word_tap": "탭", "depth_prefix": "깊이 ", "pcd_format": "Ø{d} 원주 {a}° 간격",
     "pattern_format": "등간격 {n}개"},
    {"qty_format": "({n}) ", "word_thru": "THRU ALL", "word_tap": "TAP", "depth_prefix": "↧ ", "pcd_format": "(PCD {d}, {a}°)",
     "pattern_format": "{n}x 등간격 ({a}°)"},
    {"qty_format": "{n}×", "word_thru": "通", "word_tap": "탭", "depth_prefix": "D=", "pcd_format": "P.C.D: Ø{d}, {a}°",
     "pattern_format": "{n}x 등간격"},
]
results = []


def check(name, cond, detail=""):
    results.append(bool(cond))
    print("  %s %s%s" % ("ok  " if cond else "FAIL", name, "" if cond or not detail else "  " + str(detail)[:300]))


# ----------------------------------------------------------------------------- 1. drawlib text -> Notation
def write(p, n, dia, thru=True, depth=None, cbore=None, pcd=None):
    """the callout drawlib.hole_text writes, as SolidWorks keeps it (<MOD-DIAM> / <MOD-DEG>)"""
    q = p["qty_format"].replace("{n}", str(n)) if n > 1 else ""
    pre = q + HOLE
    suf = " " + p["word_thru"] if thru else (" %s%s" % (p["depth_prefix"], cov._num(depth)) if depth else "")
    lines = []
    if cbore:
        lines.append("<HOLE-SPOT> %s%s <HOLE-DEPTH> %s" % (HOLE, cov._num(cbore[0]), cov._num(cbore[1])))
    if pcd:
        lines.append(p["pcd_format"].replace("Ø", HOLE).replace("°", DEG).replace("{d}", cov._num(pcd[0])).replace("{a}", cov._num(pcd[1])))
    return {"1": pre, "2": suf, "3": "", "4": "\n".join(lines)}


def text(t):
    return cov._text({"text": t})


def drawlib_matches():
    """drawlib's own hole_text gives the same strings as write() (so part 1 tests what the build really writes)"""
    try:
        import drawlib
    except Exception as ex:                                  # no win32com: skip, write() mirrors hole_text
        print("  (drawlib not importable: %s)" % ex)
        return
    for p in [DEFAULT] + OTHERS:
        stub = type("Stub", (), {"prefs": p, "_q": drawlib.Drawing._q})()
        for args in ((8, 4.5, True, None, None, None), (4, 5, False, 10, None, None), (3, 4.5, True, None, (8, 4.4), (70, 120))):
            pre, suf, below = drawlib.Drawing.hole_text(stub, args[0], args[1], args[2], args[3], args[4], None, args[5])
            w = write(p, *args)
            check("drawlib writes %r the same" % (pre + suf), (pre, suf, below or "") == (w["1"], w["2"], w["4"]),
                  ((pre, suf, below), (w["1"], w["2"], w["4"])))


print("1. callouts in each notation are read back")
drawlib_matches()
for p in [DEFAULT] + OTHERS:
    N = cov.Notation(p)
    a = write(p, 8, 4.5)
    b = write(p, 4, 5, thru=False, depth=10)
    c = write(p, 3, 4.5, cbore=(8, 4.4), pcd=(65.2, 120))
    d = write(p, 1, 25)
    tap = "%sM4 %s %s8" % (p["qty_format"].replace("{n}", "4"), p["word_tap"], p["depth_prefix"])
    check("%-16r quantity 8 / 4 / 3 / 1" % p["qty_format"], [N.count(x["1"]) for x in (a, b, c, d)] == [8, 4, 3, 1],
          [N.count(x["1"]) for x in (a, b, c, d)])
    check("%-16r thru word" % p["word_thru"], N.thru in text(a).replace("Ø", HOLE))
    check("%-16r depth 10" % p["depth_prefix"], N.has_depth(text(b).replace("Ø", HOLE), 10) and not N.has_depth(text(a).replace("Ø", HOLE), 10))
    check("%-16r P.C.D Ø65.2" % p["pcd_format"], N.pcd_values(text(c)) and any(abs(x - 65.2) < 0.02 for x in N.pcd_values(text(c))),
          N.pcd_values(text(c)))
    check("%-16r no P.C.D in a plain callout" % p["pcd_format"], N.pcd_values(text(a)) is None and N.pcd_values(text(b)) is None)
    check("%-16r tap note quantity 4" % p["qty_format"], N.count(tap) == 4 and N.tap in tap, tap)
    check("%-16r 'R5 / 6x 포켓' style count" % p["qty_format"], 6 in N.counts("R5 / %s포켓" % p["qty_format"].replace("{n}", "6")))
    check("%-16r thread size is not a quantity" % p["qty_format"], N.count("M12x1.5 %s %s" % (p["word_tap"], p["word_thru"])) == 1)


# ----------------------------------------------------------------------------- 1b. pattern notes ('톱니 16x 등간격')
print("\npattern notes: a detail of one instance may count one instance ('4x R1' x 16 = 64)")
N = cov.Notation()
check("default '톱니 16x 등간격 (22.5°)' -> 16", N.pattern_n("톱니 16x 등간격 (22.5%s)" % DEG) == 16)
check("a 주석 line is not a pattern note", N.pattern_n("5. 귀 8개와 톱니 16개는 A-A 절단선(X축)에서 시작해 등간격") is None)
check("a thread size is not a pattern note", N.pattern_n("4x M16x1.5 탭 관통") is None)
for fmt, txt in (("{n}-EQ SP", "SLOT 16-EQ SP"), ("등간격 {n}개 ({a}°)", "톱니 등간격 16개 (22.5°)"), ("{n}x 등간격", "슬롯 16x 등간격")):
    check("%-22r -> 16" % fmt, cov.Notation({"pattern_format": fmt}).pattern_n(txt) == 16)

I = {"views": [{"name": "Sheet1", "sheet": True, "page": 1},
               {"name": "T", "sheet": False, "outline": [20, 20, 220, 220], "page": 1},
               {"name": "D", "sheet": False, "outline": [300, 100, 360, 160], "page": 1}],
     "items": [{"view": "Sheet1", "page": 1, "type": "note", "text": "톱니 16x 등간격 (22.5°)", "box": [305, 84, 355, 92]},
               {"view": "D", "page": 1, "type": "note", "text": "4x R1", "entities": [{"kind": "arc", "a": [0, 0, 0], "b": [0, 0, 0]}]}]}
pv = cov.pattern_views(I)
check("sheet note under detail D belongs to D", pv == {"D": 16}, pv)
feats = [{"name": "F4", "r": 1.0, "chains": [{"id": "F4#%d" % i, "center": [i, 0, 0], "side": "in", "axes": ["z"], "r": [1.0],
                                              "via": ["F4"] if i < 4 else ["CP6"], "surfaces": []} for i in range(64)]}]
_touches = cov._touches
cov._touches = lambda e, c: c["id"] == "F4#0"
try:
    for per, want, what in (({"D": 16}, 0, "with the pattern note: 64 covered"), ({}, 60, "without it: only 4 covered")):
        res = cov.feature_places(feats, I["items"], "fillet", {}, {}, None, per)
        miss = sum(p["status"] == "missing" for p in res[0]["places"])
        check("'4x R1' %s" % what, miss == want, miss)
finally:
    cov._touches = _touches


# ----------------------------------------------------------------------------- 2. real jobs, rewritten
QTY_DEF = re.compile(r"(?<![\w.])(\d+)x ")
PCD_DEF = re.compile(r"P\.C\.D: (<MOD-DIAM>|Ø)(\d+(?:\.\d+)?), (\d+(?:\.\d+)?)(<MOD-DEG>|°)")
PAT_DEF = re.compile(r"(?<![\d.])(\d+)x 등간격 \((\d+(?:\.\d+)?)(?:<MOD-DEG>|°)\)")


def renotate(s, p):
    """a callout written in the default notation, written again in notation p (what drawlib would have written)"""
    if not isinstance(s, str) or not s:
        return s
    s = PAT_DEF.sub(lambda m: "\x00" + p["pattern_format"].replace("{n}", m.group(1)).replace("{a}", m.group(2)) + "\x00", s)
    s = PCD_DEF.sub(lambda m: p["pcd_format"].replace("Ø", m.group(1)).replace("°", m.group(4))
                    .replace("{d}", m.group(2)).replace("{a}", m.group(3)), s)
    parts = s.split("\x00")                                   # a pattern note keeps its own format
    s = "".join(x if i % 2 else QTY_DEF.sub(lambda m: p["qty_format"].replace("{n}", m.group(1)), x) for i, x in enumerate(parts))
    s = s.replace(" " + DEFAULT["word_thru"], " " + p["word_thru"]).replace(" " + DEFAULT["word_tap"] + " ", " " + p["word_tap"] + " ")
    return re.sub(r"(?<![A-Za-z])DP (?=\d)", p["depth_prefix"], s)


def renotate_inv(I, p):
    J = json.loads(json.dumps(I))
    for it in J["items"]:
        t = it.get("text")
        if isinstance(t, dict):
            it["text"] = {k: renotate(v, p) for k, v in t.items()}
        else:
            it["text"] = renotate(t, p)
    return J


def summary(R):
    """everything the report decides, without the wording of its messages"""
    return {
        "missing": R["missing_total"],
        "holes": [(h["set"], h["ok"], len(h["problems"]), h["callouts"]) for h in R["holes"]],
        "positions": {a: (p["connected"], p["missing"]) for a, p in R["positions"].items()},
        "radii": [(r["r"], r["ok"]) for r in R["radii"]],
        "places": [(f["feature"], [(c["id"], c["status"]) for c in f["places"]]) for k in ("fillets", "chamfers") for f in R[k]],
        "diameters": [(d["dia"], d["ok"]) for d in R["diameters"]],
        "waived": sorted(w["what"] for w in R["waived"]),
    }


print("\n2. finished jobs give the same coverage in every notation")
jobs = sys.argv[1:] or sorted(os.path.dirname(f) for f in glob.glob(os.path.join(tempfile.gettempdir(), "claudedrawing", "*", "inventory.json")))
used = 0
for w in jobs:
    try:
        S = json.load(open(os.path.join(w, "survey.json"), encoding="utf-8"))
        I = json.load(open(os.path.join(w, "inventory.json"), encoding="utf-8"))
    except (OSError, ValueError):
        continue
    flat = json.dumps(I, ensure_ascii=False)
    if not (QTY_DEF.search(flat) or "P.C.D" in flat or DEFAULT["word_thru"] in flat):
        continue                                             # not written in the default notation: nothing to rewrite
    wf = os.path.join(w, "waivers.json")
    W = json.load(open(wf, encoding="utf-8")) if os.path.exists(wf) else []
    try:
        base = summary(cov.check(S, I, W, DEFAULT))
    except (KeyError, TypeError):                            # a survey from an older skill version
        continue
    used += 1
    name = os.path.basename(w)
    for i, p in enumerate(OTHERS):
        got = summary(cov.check(S, renotate_inv(I, p), W, p))
        diff = [k for k in base if base[k] != got[k]]
        check("job %d (%d missing) = notation %d" % (used, base["missing"], i + 1), not diff,
              "%s: %s" % (name, {k: (base[k], got[k]) for k in diff}))
if not used:
    print("  (no finished jobs found: run a drawing or tests/smoke.py first)")

bad = results.count(False)
print("\n%d ok, %d failed" % (len(results) - bad, bad))
sys.exit(1 if bad else 0)
