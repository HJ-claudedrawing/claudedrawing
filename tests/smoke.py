"""End-to-end smoke test (needs SolidWorks). About 5 minutes.

    python tests/smoke.py [--fresh-home [--notation]]

--fresh-home runs with an empty user profile folder for the skill (no preferences.md, no template
cache), like a first install. Outputs go to %TEMP%/claudedrawing/smoke_out; the user's preferences,
parts and SolidWorks session are not touched. With --fresh-home a login profile is written there and the
title block's empty 제도 field must show its name.
--notation (with --fresh-home) first sets another callout notation in that profile (6-Ø6.6 THRU, DEPTH 10,
PCD Ø80 / 60°): every check below must still pass, because the notation changes no number and no edge.
Checks: demo parts match their spec volume; bracket and flange drawings build with 0 MISMATCH,
0 layout issues, 0 missing in coverage; CNC check finds the 4 sharp corners + 4 R0.5 corners, using the
geometry the survey cached, with the same result as a fresh read;
the bracket's fillet feature is found at both places, and removing its callout makes coverage
report both places missing; the demo parts have no thin faces (no false MDL marks); finalize's quick
inventory equals a full read except for the dimension boxes it skips; a simulated PDF markup changes
only the marked callout in v2, and `revise finish` also does finalize's checks with the template recorded; a pen ring flattened by a browser save (no annotation,
no metadata, our CNC circles baked in) is still found as the one mark.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
S = os.path.join(ROOT, "scripts")
TMP = os.path.join(tempfile.gettempdir(), "claudedrawing", "smoke_run")   # own folder: never touches other demo parts
PARTS = os.path.join(TMP, "parts")
OUT = os.path.join(TMP, "out")
os.makedirs(TMP, exist_ok=True)
BUILDS = os.path.join(TMP, "builds")                  # the build archive of these runs (never the user's settings/builds)
shutil.rmtree(BUILDS, ignore_errors=True)
env = dict(os.environ, PYTHONUTF8="1", CLAUDEDRAWING_OUTPUT_DIR=os.path.join(OUT, "{part}"), CLAUDEDRAWING_BUILDS=BUILDS)
if "--fresh-home" in sys.argv:
    home = os.path.join(TMP, "smoke_home")
    shutil.rmtree(home, ignore_errors=True)
    os.makedirs(home)
    env["USERPROFILE"] = home
    env["HOME"] = home
    # a login profile: the title block's empty '제도' field takes this name (drawlib.title)
    os.makedirs(os.path.join(home, ".claude", "claudedrawing"))
    json.dump({"name": "SmokeTester", "dept": "QA"}, open(os.path.join(home, ".claude", "claudedrawing", "profile.json"), "w"))
NOTATION = {}
if "--notation" in sys.argv:
    if "--fresh-home" not in sys.argv:
        raise SystemExit("--notation needs --fresh-home (it changes the preferences)")
    NOTATION = {"qty_format": "{n}-", "word_thru": "THRU", "word_tap": "TAP", "depth_prefix": "DEPTH ", "pcd_format": "PCD Ø{d} / {a}°"}
results = []


def run(*args, ok_codes=(0,)):
    p = subprocess.run([sys.executable, *args], env=env, capture_output=True, text=True, encoding="utf-8", errors="replace")
    out = (p.stdout or "") + (p.stderr or "")
    if p.returncode not in ok_codes:
        print(out[-3000:])
        subprocess.run([sys.executable, os.path.join(S, "swconn.py"), "finish"], env=env)   # never leave my SolidWorks behind
        raise SystemExit("FAILED: %s (exit %d)" % (" ".join(os.path.basename(a) for a in args), p.returncode))
    return out


def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))
    print("[%s] %s %s" % ("PASS" if cond else "FAIL", name, detail), flush=True)


shutil.rmtree(OUT, ignore_errors=True)
for k, v in NOTATION.items():                                # through the same path as the settings page / CLI
    run(os.path.join(S, "app.py"), "set", k, v)
print(run(os.path.join(ROOT, "examples", "make_demo_parts.py"), PARTS)[-400:])
sys.path.insert(0, S)
import pdfout
import cnc_check as cncmod
import job as jobmod
# the preferences the scripts below run with: a fresh home starts from the defaults (+ the test notation),
# otherwise they are the user's own (read only)
if "--fresh-home" in sys.argv:
    PREFS = dict(jobmod.parse_front_matter(open(jobmod.DEFAULT_PREFS, encoding="utf-8").read())[0], **NOTATION)
else:
    PREFS = jobmod.load_prefs()
CNC_ON = cncmod.cnc_on(PREFS)
if not CNC_ON:
    print("[SKIP] CNC checks: cnc_check is off in your settings (run with --fresh-home to test them)")


def check_cnc(name, cond, detail=""):
    if CNC_ON:
        check(name, cond, detail)
    else:
        print("[SKIP] %s (cnc_check off)" % name)
pdfout_meta = lambda p: pdfout.read_meta(p) or {}

for part, build in (("demo_bracket", "build_demo_bracket.py"), ("demo_flange", "build_demo_flange.py")):
    out = run(os.path.join(S, "survey.py"), os.path.join(PARTS, part + ".SLDPRT"))
    work = [l.split("->", 1)[1].strip() for l in out.splitlines() if l.startswith("job")][0]
    work = os.path.dirname(work)
    open(os.path.join(work, "build.py"), "w", encoding="utf-8").write(           # build + check through cycle.py
        "import runpy\nrunpy.run_path(%r, run_name='__main__')\n" % os.path.join(ROOT, "examples", build))
    fo = run(os.path.join(S, "cycle.py"), work, "--keep-sw", ok_codes=(0, 1))
    check(part + ": cycle.py ran the build, then finalize", "== check" in fo and "part untouched" in fo, fo[-300:])
    check_cnc("%s: CNC check uses the survey's geometry (no re-read)" % part, "geometry from the survey cache" in fo,
          next((l for l in fo.splitlines() if "[cnc]" in l), "no [cnc] line"))
    rep = json.load(open(os.path.join(work, "report.json"), encoding="utf-8"))
    sv = json.load(open(os.path.join(work, "survey.json"), encoding="utf-8"))
    check("%s: no thin faces (no false MDL marks)" % part, sv.get("thin_faces") == [], str(sv.get("thin_faces"))[:200])
    check(part + " part untouched", rep["part_untouched"])
    check(part + " 0 MISMATCH", rep["mismatch"] == 0 and rep["lookup_failures"] == 0, "%s/%s" % (rep["mismatch"], rep["lookup_failures"]))
    check(part + " 0 layout issues", not rep["layout_issues"], str([i["texts"] for i in rep["layout_issues"]])[:200])
    check(part + " coverage complete", rep["coverage"]["missing_total"] == 0, str(rep["coverage"]["positions"])[:200])
    clean = not (rep["mismatch"] or rep["lookup_failures"] or rep["layout_issues"] or rep["coverage"]["missing_total"])
    arch = rep.get("archived") or ""
    check(part + ": a clean build is archived (and only then)", (bool(arch) and os.path.normcase(arch).startswith(os.path.normcase(BUILDS))
          and os.path.exists(os.path.join(arch, "build.py"))) == clean, "archived %r, clean %s" % (arch, clean))
    # notes are placed by measuring them (GetExtent); a stale extent once put the notes block off the sheet
    sw_, sh_ = rep["calibration"]["sheet"]
    inv_ = json.load(open(os.path.join(work, "inventory.json"), encoding="utf-8"))
    off = [(i_["name"], i_["box"]) for i_ in inv_["items"] if i_.get("box") and i_["type"] == "note"
           and not (0 <= i_["box"][0] and i_["box"][2] <= sw_ and 0 <= i_["box"][1] and i_["box"][3] <= sh_)]
    check(part + " every note on the sheet", not off, str(off)[:200])
    if NOTATION:
        calls = [" ".join(str(x or "") for x in i_["text"].values()) for i_ in inv_["items"] if i_["type"] == "dim" and i_.get("dim_type") == 6]
        old_words = [c for c in calls if re.search(r"관통|\bDP |P\.C\.D|\d+x ", c)]
        check(part + " callouts written in the test notation", calls and not old_words and any("THRU" in c for c in calls),
              str(old_words or calls)[:200])
    nb = [i_["box"] for i_ in inv_["items"] if i_["type"] == "note" and str(i_.get("text") or "").startswith("주석")]
    ml = re.findall(r"NOTES block (\d+) x (\d+) mm", open(os.path.join(work, "build.log"), encoding="utf-8").read())
    check(part + " notes block measured after its text height was set",
          bool(nb) and bool(ml) and abs(float(ml[-1][0]) - (nb[0][2] - nb[0][0])) < 2 and abs(float(ml[-1][1]) - (nb[0][3] - nb[0][1])) < 2,
          "build measured %s, drawing has %s" % (ml[-1:] , nb[:1]))
    # the notes block goes under the top-right revision table, on its left line (user rule 2026-12-03)
    tl = re.findall(r"NOTES block .* under the revision table, top-left \(([-\d.]+), ([-\d.]+)\)",
                    open(os.path.join(work, "build.log"), encoding="utf-8").read())
    if str(PREFS.get("notes_under_revision", True)).lower() in ("false", "no", "off", "0"):
        print("[SKIP] %s notes block under the revision table (notes_under_revision off)" % part)
    else:
        check(part + " notes block under the revision table, on its left line",
              bool(nb) and bool(tl) and abs(nb[0][0] - float(tl[-1][0])) < 1 and abs(nb[0][3] - float(tl[-1][1])) < 1,
              "anchor %s, drawing has %s" % (tl[-1:], nb[:1]))
    if "--fresh-home" in sys.argv:
        m = re.findall(r"title: relinked .* set (\[.*\])", open(os.path.join(work, "build.log"), encoding="utf-8").read())
        if m and "'제도'" in m[-1]:
            import fitz
            txt = "".join(pg.get_text() for pg in fitz.open(rep["pdf"]))
            check(part + " title: profile name fills the empty 제도 field", "SmokeTester" in txt)
        else:
            print("[SKIP] %s title: the template has no 제도 field, profile not used" % part)
    if part == "demo_bracket":
        kinds = [i["kind"] for i in rep["cnc"]["issues"]]
        check_cnc("bracket CNC finds 4 sharp + 4 small R", kinds.count("sharp_corner") == 4 and kinds.count("small_radius") == 4, str(kinds))
        # the cached geometry must give exactly what a fresh read from SolidWorks gives
        cj = os.path.join(work, "cnc.json")
        keep = open(cj, encoding="utf-8").read()
        run(os.path.join(S, "cnc_check.py"), work, "--no-pdf", "--no-cache")
        fresh = json.load(open(cj, encoding="utf-8"))["issues"]
        open(cj, "w", encoding="utf-8").write(keep)
        sig = lambda L: sorted((i["kind"], i["text"], tuple(round(x, 2) for x in i["p"])) for i in L)
        check("bracket CNC: cached geometry = fresh read", sig(fresh) == sig(rep["cnc"]["issues"]), "%d vs %d issues" % (len(fresh), len(rep["cnc"]["issues"])))
        places = [p for f in rep["coverage"].get("fillets", []) for p in f["places"]]
        check("bracket fillet feature: 2 places, all called out", len(places) == 2 and all(p["status"] != "missing" for p in places),
              str([(p["id"], p["status"]) for p in places]))
        # mutation: without the 2x R5 callout both fillet places must be reported missing
        import coverage as covmod
        S_ = json.load(open(os.path.join(work, "survey.json"), encoding="utf-8"))
        I_ = json.load(open(os.path.join(work, "inventory.json"), encoding="utf-8"))
        I_["items"] = [i for i in I_["items"] if not (i["type"] == "dim" and i.get("dim_type") == 5 and abs(i["value"] - 5) < 0.01)]
        miss = [p["id"] for f in covmod.check(S_, I_, [], NOTATION)["fillets"] for p in f["places"] if p["status"] == "missing"]
        check("coverage catches a removed fillet callout", len(miss) == 2, str(miss))
        bracket_work, bracket_pdf, bracket_drw, bracket_rep = work, rep["pdf"], rep["drawing"], rep
    else:
        check("flange CNC clean", not rep["cnc"]["issues"])

# ---- finalize reads the inventory quickly (sheet boxes for notes only): everything else must equal a full read
full = os.path.join(TMP, "bracket_inventory_full.json")
run(os.path.join(S, "inventory.py"), bracket_drw, full)
inv = json.load(open(full, encoding="utf-8"))
quick = json.load(open(os.path.join(bracket_work, "inventory.json"), encoding="utf-8"))
strip = lambda L: [{k: v for k, v in i.items() if k not in ("box", "full_box")} for i in L]
nb = lambda L: [i["box"] for i in L if i["type"] == "note"]
same_notes = len(nb(inv["items"])) == len(nb(quick["items"])) and all(
    a and b and max(abs(x - y) for x, y in zip(a, b)) < 0.5 for a, b in zip(nb(inv["items"]), nb(quick["items"])))
check("finalize's quick inventory = full read (note boxes within 0.5 mm)",
      inv["views"] == quick["views"] and strip(inv["items"]) == strip(quick["items"]) and same_notes,
      "%d / %d items" % (len(quick["items"]), len(inv["items"])))

# ---- the views stage of a build: dump the edges, WHERE for every fillet place, look them up with edges.py
probe = os.path.join(TMP, "views_probe.py")
open(probe, "w", encoding="utf-8").write(
    "import sys\nsys.path.insert(0, %r)\nimport job as jobmod\nfrom drawlib import Drawing\n"
    "D = Drawing(jobmod.load_job(sys.argv[1]), need=(330, 230))\n"
    "F = D.base_view(sheet_x='+x', sheet_y='+z', at=(150, 120), scale=1)\nT = D.projected(F, at=(150, 210))\n"
    "D.dump_edges({'F': F, 'T': T}, path=sys.argv[2])\n" % S)
ej = os.path.join(TMP, "edges_probe.json")
po = run(probe, bracket_work, ej)
eo = run(os.path.join(S, "edges.py"), ej)
ea = run(os.path.join(S, "edges.py"), ej, "T", "--kind", "arc")
check("views stage: edges dumped and WHERE logged for the fillet places", os.path.exists(ej) and "WHERE 필렛1#1" in po and "WHERE 필렛1#2" in po,
      po[-300:])
check("edges.py lists the views and finds arcs in T", "F " in eo and "T " in eo and " arc " in ea and "of" in ea.splitlines()[0], (eo + ea)[:300])
st = json.load(open(os.path.join(bracket_work, jobmod.STAMP), encoding="utf-8"))
check("views stage saved nothing (the build stamp still matches the drawing)", jobmod.stale_build(bracket_work) is None and st.get("saved"),
      str(st)[:200])

# ---- markup loop on the bracket: circle the 2x Ø5.5 callout and ask to move it
target = next(i for i in inv["items"] if i["type"] == "dim" and i.get("dim_type") == 6 and abs(i["value"] - 5.5) < 0.01)
b = target["box"]
marked = os.path.join(TMP, "smoke_marked.pdf")
run(os.path.join(ROOT, "tests", "fake_markup.py"), bracket_pdf, marked, "%f,%f,%f,%f|이 콜아웃을 아래로 옮겨 주세요" % (b[0] - 3, b[1] - 3, b[2] + 3, b[3] + 3))
out = run(os.path.join(S, "revise.py"), "start", marked)
w2 = [l.split(":", 1)[1].strip() for l in out.splitlines() if l.startswith("next version job")][0]
mk = json.load(open(os.path.join(w2, "markup.json"), encoding="utf-8"))
names = [(a["view"], a["name"]) for a in mk["regions"][0]["annotations"]]
check("markup finds the circled callout", (target["view"], target["name"]) in names, str(names))
edit = os.path.join(w2, "revise_edit.py")
open(edit, "w", encoding="utf-8").write(
    "import sys\nsys.path.insert(0, %r)\nimport job as jobmod\nfrom drawlib import Drawing\n"
    "D = Drawing(jobmod.load_job(sys.argv[1]), edit=True)\nD.move_ann(%r, %r, (140, 151))\nD.save()\n" % (S, target["view"], target["name"]))
run(edit, w2)
out = run(os.path.join(S, "revise.py"), "finish", w2, "--keep-sw", ok_codes=(0, 1))
diff = json.load(open(os.path.join(w2, "revision_diff.json"), encoding="utf-8"))
rep2 = json.load(open(os.path.join(w2, "report.json"), encoding="utf-8"))
check("revise finish also ran finalize (report, CNC marks, coverage)",
      rep2["part_untouched"] and len(rep2["cnc"]["marks"]) == len(bracket_rep["cnc"]["marks"]) and rep2["coverage"]["missing_total"] == 0
      and pdfout_meta(bracket_pdf).get("template") and pdfout_meta(rep2["pdf"]).get("template") == pdfout_meta(bracket_pdf).get("template"),
      "marks %d, missing %d, template %s" % (len(rep2["cnc"]["marks"]), rep2["coverage"]["missing_total"], pdfout_meta(rep2["pdf"]).get("template")))
check("v2: marked callout changed", len(diff["changed_inside"]) >= 1)
check("v2: nothing outside the mark changed", not diff["changed_outside"] and not diff["removed_outside"] and not diff.get("added_outside"),
      str(diff["changed_outside"] + diff.get("added_outside", []))[:200])

# ---- the same kind of mark, flattened by Edge / Chrome 'save'
flat = os.path.join(TMP, "smoke_flat.pdf")
fb = (60, 60, 80, 75)
run(os.path.join(ROOT, "tests", "fake_markup.py"), bracket_pdf, flat, "flat", "%f,%f,%f,%f|" % fb)
import markup
regs, cal = markup.read_marks(flat)
ok = len(regs) == 1 and regs[0]["type"] == "Ink(flattened)" and all(abs(a - b) < 2 for a, b in zip(regs[0]["box"], fb))
check("flattened pen ring found, baked CNC circles ignored", ok, str([(r["type"], r["box"]) for r in regs])[:300])

run(os.path.join(S, "swconn.py"), "finish")
bad = [r for r in results if not r[1]]
print("\n%d checks, %d failed" % (len(results), len(bad)))
sys.exit(1 if bad else 0)
