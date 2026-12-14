"""Phase-2 tools without SolidWorks: edge lookup, layout hints, build archive, survey / template summaries.

    python tests/tools_test.py
"""
import contextlib
import io
import json
import os
import py_compile
import shutil
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(SKILL, "scripts"))
import numpy as np  # noqa: E402
import job as jobmod  # noqa: E402

out = []


def ok(name, cond, info=""):
    out.append(("ok   " if cond else "FAIL ") + name + ("" if cond else "  %s" % (info,)))


def main():
    d = tempfile.mkdtemp(prefix="cd_tools_")
    try:
        # ---------------------------------------------------------------- edges.py
        import edges
        E = [[0, "line", [0, 0, 0], [120, 0, 0], None, None, None],
             [1, "line", [0, 0, 30], [120, 0, 30], None, None, None],
             [2, "arc", [20, 0, 15], 5.0, [25, 0, 15], [25, 0, 15], [0, 1, 0]],
             [3, "arc", [100, 0, 15], 5.0, [105, 0, 15], [105, 0, 15], [0, 1, 0]],
             [4, "arc", [60, 0, 15], 2.5, [62.5, 0, 15], [62.5, 0, 15], [0, 1, 0]],
             [5, "crv", [10, 0, 30], [12, 0, 28], None, None, None]]
        ok("edges: --r picks arcs of that radius", [e[0] for e in edges.select(E, r=5)] == [2, 3])
        ok("edges: --at z=30 keeps edges lying there", [e[0] for e in edges.select(E, at=[("z", 30)])] == [1])
        ok("edges: --near finds an arc by its centre", [e[0] for e in edges.select(E, near=[100, 0, 15])] == [3])
        ok("edges: --kind", [e[0] for e in edges.select(E, kind="crv")] == [5])
        w = os.path.join(d, "w")
        os.makedirs(w)
        json.dump({"F": {"name": "도면뷰1", "axes": ["+x", "+z"], "outline": [0, 0, 1, 1], "edges": E}},
                  open(os.path.join(w, "edges.json"), "w", encoding="utf-8"), ensure_ascii=False)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = edges.main([w, "F", "--r", "5"])
        txt = buf.getvalue()
        ok("edges: prints only the matches, one line each", rc == 0 and "2 of 6 edges" in txt and txt.count(" arc ") == 2, txt)

        # ---------------------------------------------------------------- layout hints
        import check
        segs = np.array([[50.0, 0.0, 50.0, 100.0]])                       # a vertical line through x = 50
        spans = [{"text": "35", "box": [48.0, 40.0, 54.0, 43.0]}, {"text": "R5", "box": [55.0, 40.0, 60.0, 43.0]}]
        sh = check._free_shift(spans[0]["box"], segs, spans, [0, 0, 200, 150], [], skip=(0,))
        ok("layout: free spot off the vertical line and off the text on its right (-6, 0)", sh == [-6, 0], sh)
        ok("layout: nothing free inside a crowded box -> None",
           check._free_shift([10, 10, 14, 13], np.array([[x, 0.0, x, 100.0] for x in np.arange(0, 30, 0.8)]), [], [0, 0, 200, 150], []) is None)
        issues = [{"kind": "line-through-text", "texts": ["35"], "box": [48.0, 40.0, 54.0, 43.0], "page": 0, "suggest": [0, 3]},
                  {"kind": "text-text", "texts": ["7"], "box": [150, 100, 152, 103], "page": 0, "suggest": None}]
        recs = [{"type": "dim", "label": "pocket 35", "view": "도면뷰1", "value": 35.0, "at": [52, 44]},
                {"type": "dim", "label": "slot 35", "view": "도면뷰2", "value": 35.0, "at": [140, 120]},
                {"type": "note", "label": "note", "view": None, "text": "주석", "at": [10, 10]}]
        check.attach_sources(issues, recs)
        ok("layout: issue named after the nearest call with its number", issues[0].get("source", {}).get("label") == "pocket 35", issues[0])
        ok("layout: suggested at = at + move", issues[0]["source"].get("at_suggest") == [52, 47], issues[0])
        ok("layout: no source when no call holds the text", "source" not in issues[1])
        line = check.describe(issues[0])
        ok("layout: summary line has source and move", "<- pocket 35" in line and "free if moved +0,+3" in line, line)
        ok("layout: says when nothing is free nearby", "no free spot" in check.describe(issues[1]))

        # ---------------------------------------------------------------- build archive
        old = (jobmod.BUILDS, jobmod.PREFS_DIR)
        jobmod.BUILDS = os.path.join(d, "builds")
        try:
            work = os.path.join(d, "job")
            os.makedirs(work)
            open(os.path.join(work, "build.py"), "w", encoding="utf-8").write("import views\n")
            open(os.path.join(work, "views.py"), "w", encoding="utf-8").write("X = 1\n")
            open(os.path.join(work, "waivers.json"), "w", encoding="utf-8").write("[]")
            open(os.path.join(work, "q.py"), "w", encoding="utf-8").write("print(1)\n")
            jobmod.stamp_saved(work, "x.SLDDRW", {"build.py": "h", "views.py": "h"})
            job = {"work": work, "part": "C:/p/demo.SLDPRT", "part_stem": "demo part", "part_sha256": "a" * 64, "version": 1,
                   "drawing": "C:/p/demo_claudedrawing_v1.SLDDRW", "pdf": "C:/p/demo_claudedrawing_v1.pdf"}
            dirty = {"mismatch": 0, "lookup_failures": 0, "layout_issues": [{"kind": "x"}], "coverage": {"missing_total": 0}}
            ok("archive: not kept while something needs fixing", jobmod.archive_build(job, dirty) is None)
            clean = {"mismatch": 0, "lookup_failures": 0, "layout_issues": [], "coverage": {"missing_total": 0, "waived": []}, "dims": 12}
            dest = jobmod.archive_build(job, clean, "summary text")
            got = sorted(os.listdir(dest)) if dest else []
            ok("archive: build scripts, waivers, meta, summary (not helpers)",
               got == ["build.py", "build_meta.json", "summary.txt", "views.py", "waivers.json"], got)
            prev = jobmod.previous_builds(job)
            ok("archive: found again for the same part file", len(prev) == 1 and prev[0][1], prev)
            other = dict(job, part_sha256="b" * 64)
            ok("archive: a changed part file is flagged", jobmod.previous_builds(other)[0][1] is False)
            ok("archive: survey line tells to start from it", "same part file" in jobmod.previous_builds_text(job))
            for k in range(2, 6):
                time.sleep(0.02)
                jobmod.archive_build(dict(job, version=k), clean)
            ok("archive: only the last 3 kept per part", len(jobmod.previous_builds(job)) == 3)
            ok("archive: none for another part", "none" in jobmod.previous_builds_text(dict(job, part_stem="other")))

            # ------------------------------------------------------------ template info for planning
            jobmod.PREFS_DIR = d
            json.dump({"k": {"path": "C:/t/한_A1.DRWDOT", "sheet": [821, 574], "frame": [25, 5, 816, 569],
                             "title_block": [551, 4.6, 816, 69.7], "blocked": [[676, 549, 816, 569]]}},
                      open(os.path.join(d, "templates.json"), "w", encoding="utf-8"), ensure_ascii=False)
            t = jobmod.templates_text({"template": "auto", "template_keyword": "한_"})
            ok("prefs: template sheet, frame, title block, blocked printed", "한_A1" in t and "title block" in t and "blocked [676" in t, t)
        finally:
            jobmod.BUILDS, jobmod.PREFS_DIR = old

        # ---------------------------------------------------------------- survey summary
        import survey
        S = {"meta": {"title": "p", "readonly": True, "material": None, "mass_kg": 0.1, "volume_mm3": 1.0, "n_bodies": 1,
                      "bbox": [0, 0, 0, 10, 10, 10]},
             "class": {"class": "prismatic", "reason": "-", "datums": []}, "hole_sets": [], "internal_radii": [], "rounds": [],
             "planes": {"x": [], "y": [], "z": [], "oblique": [{"face": 7, "n": [0.7071, 0, 0.7071], "area": 12.0},
                                                               {"face": 8, "n": [-0.7071, 0, 0.7071], "area": 12.0},
                                                               {"face": 9, "n": [0, 0.5, 0.866], "area": 3.0}]},
             "faces": [{"i": 7, "box": [0, 0, 0, 2, 2, 2], "feature": "컷1"}, {"i": 8, "box": [8, 0, 0, 10, 2, 2], "feature": "대칭1"},
                       {"i": 9, "box": [4, 4, 4, 6, 6, 6], "feature": "컷2"}],
             "features": [{"name": "스케치1", "type": "ProfileFeature", "dims": [{"value": 32.6, "angle": False}]},
                          {"name": "컷1", "type": "ICE", "dims": [{"value": 32.6, "angle": False}], "sub": [{"name": "스케치1"}]},
                          {"name": "원형 패턴1", "type": "CirPattern", "dims": [{"value": 360, "angle": True}, {"value": 6000, "angle": False}]}]}
        txt = survey.summary(S)
        ok("survey: oblique planes grouped with place and feature", "2x face 7" in txt and "'대칭1'" in txt and "1x face 9" in txt, txt)
        ok("survey: feature driving dims listed, sketch not twice", "컷1 (ICE): 32.6" in txt and "스케치1 (ProfileFeature)" not in txt, txt)
        ok("survey: a pattern count shows as a count", "원형 패턴1 (CirPattern): 360°, 6x" in txt, txt)
    finally:
        shutil.rmtree(d, ignore_errors=True)

    try:
        py_compile.compile(os.path.join(SKILL, "examples", "build_template.py"), doraise=True,
                           cfile=os.path.join(tempfile.gettempdir(), "cd_build_template.pyc"))
        ok("examples/build_template.py compiles", True)
    except py_compile.PyCompileError as ex:
        ok("examples/build_template.py compiles", False, ex)
    sk = open(os.path.join(SKILL, "SKILL.md"), encoding="utf-8").read()
    ok("SKILL.md: previous builds, views stage, edges.py documented",
       "PREVIOUS BUILDS" in sk and "<work> views" in sk and "edges.py" in sk and "build_template.py" in sk)

    print("\n".join(out))
    bad = sum(1 for l in out if l.startswith("FAIL"))
    print("\n%d ok, %d failed" % (len(out) - bad, bad))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
