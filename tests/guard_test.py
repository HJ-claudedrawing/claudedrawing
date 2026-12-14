"""Checks that a stale or redirected build is never taken for a good one, and that the docs cover the API.
No SolidWorks: everything runs on temporary folders and fake files.

    python tests/guard_test.py
"""
import ast
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import contextlib

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(SKILL, "scripts"))
import job as jobmod  # noqa: E402

out = []


def ok(name, cond, info=""):
    out.append(("ok   " if cond else "FAIL ") + name + ("" if cond else "  %s" % (info,)))


class Mod:
    def __init__(self, f):
        self.__file__ = f


def main():
    d = tempfile.mkdtemp(prefix="cd_guard_")
    try:
        work = os.path.join(d, "work")
        os.makedirs(work)
        build = os.path.join(work, "build.py")
        views = os.path.join(work, "views.py")
        helper = os.path.join(work, "q.py")
        for f, t in ((build, "import views\nprint(1)\n"), (views, "X = 1\n"), (helper, "print('lookup')\n")):
            open(f, "w", encoding="utf-8").write(t)

        # ---------------------------------------------------------------- output paths are locked
        job = {"out_dir": os.path.join(d, "out"), "drawing": os.path.join(d, "out", "p_claudedrawing_v1.SLDDRW"),
               "pdf": os.path.join(d, "out", "p_claudedrawing_v1.pdf"), "work": work}
        job["paths_key"] = jobmod.paths_key(job)
        ok("paths: unchanged job passes", jobmod.paths_changed(job) is None)
        moved = dict(job, out_dir=work, drawing=os.path.join(work, "x.SLDDRW"))
        ok("paths: redirected out_dir is refused", jobmod.paths_changed(moved) is not None)
        ok("paths: old job without a key is not checked", jobmod.paths_changed({k: v for k, v in moved.items() if k != "paths_key"}) is None)

        # ---------------------------------------------------------------- build stamps
        ok("stamp: none yet -> not checked", jobmod.stale_build(work) is None)
        argv = sys.argv[:]
        try:
            sys.argv = [build, work]
            sc = jobmod.build_scripts(work, {"views": Mod(views), "os": Mod(os.__file__)})
        finally:
            sys.argv = argv
        ok("stamp: running script + imported job modules only", set(sc) == {"build.py", "views.py"}, sc)
        jobmod.stamp_saved(work, job["drawing"], sc)
        ok("stamp: fresh build passes", jobmod.stale_build(work) is None, jobmod.stale_build(work))
        open(helper, "a", encoding="utf-8").write("print(2)\n")
        ok("stamp: editing an unrelated helper is fine", jobmod.stale_build(work) is None)
        open(views, "a", encoding="utf-8").write("Y = 2\n")
        why = jobmod.stale_build(work)
        ok("stamp: an imported module edited after the save -> stale", why and "views.py" in why, why)
        open(views, "w", encoding="utf-8").write("X = 1\n")
        ok("stamp: edit undone -> fresh again", jobmod.stale_build(work) is None)
        jobmod.stamp_failed(work, "SyntaxError: bad")
        why = jobmod.stale_build(work)
        ok("stamp: last build died -> stale", why and "error" in why, why)
        jobmod.stamp_saved(work, job["drawing"], sc)
        ok("stamp: a later good save clears it", jobmod.stale_build(work) is None)

        # ---------------------------------------------------------------- finalize stops before SolidWorks
        part = os.path.join(d, "p.SLDPRT")
        open(part, "wb").write(b"fake part")
        from swconn import sha256
        fj = dict(job, part=part, part_sha256=sha256(part))
        open(build, "a", encoding="utf-8").write("# edited, not rebuilt\n")
        import finalize
        buf = io.StringIO()
        code = None
        with contextlib.redirect_stdout(buf):
            try:
                finalize.run(fj, keep_sw=True)
            except SystemExit as ex:
                code = ex.code
        ok("finalize: stale drawing -> exit 2 before opening SolidWorks", code == 2 and "STALE DRAWING" in buf.getvalue(), (code, buf.getvalue()[:200]))
        rep = {"drawing": "x", "pdf": "y", "part_untouched": True, "mismatch": 0, "lookup_failures": 2,
               "unchecked_dims": ["P1 50"], "rule_violations": ["build.py edits the sheet format (EditTemplate)"],
               "layout_issues": [], "coverage": {"missing_total": 0}, "cnc": {"issues": [], "marks": []}}
        s = finalize.summary(rep)
        ok("finalize: summary names unchecked dims and rule breaks", "P1 50" in s and "EditTemplate" in s, s)

        # ---------------------------------------------------------------- cycle.py
        bad = os.path.join(d, "badwork")
        os.makedirs(bad)
        open(os.path.join(bad, "build.py"), "w", encoding="utf-8").write("x = (\n")      # SyntaxError
        r = subprocess.run([sys.executable, os.path.join(SKILL, "scripts", "cycle.py"), bad], capture_output=True,
                           text=True, encoding="utf-8", errors="replace")
        ok("cycle: failed build -> exit 3, finalize not run", r.returncode == 3 and "BUILD FAILED" in r.stdout
           and "SyntaxError" in r.stdout and "== check" not in r.stdout, (r.returncode, r.stdout[-300:]))
        ok("cycle: whole output kept in cycle.log", "SyntaxError" in open(os.path.join(bad, "cycle.log"), encoding="utf-8").read())
        import cycle
        lines = cycle.build_lines("template x\n  DIM a = 1\n  DIM b = 2   <<< MISMATCH (expected 3)\n  !! line not found F x 0\n"
                                  "saved C:/a.SLDDRW   dims 2\n")
        ok("cycle: build output filtered to what needs reading", lines == ["  DIM b = 2   <<< MISMATCH (expected 3)",
           "  !! line not found F x 0", "saved C:/a.SLDDRW   dims 2"], lines)

        # ---------------------------------------------------------------- template blank print
        import template
        import check
        ok("template: blanks live with the settings", os.path.normcase(template.BLANK_DIR).startswith(os.path.normcase(jobmod.PREFS_DIR)))
        ok("template: a missing blank print is not trusted", not template.blank_ok({"blank_pdf": os.path.join(d, "gone.pdf")}))
        real = template._cache
        try:
            template._cache = lambda: {"a1": {"path": "C:/t/영_A1.DRWDOT", "sheet": [841, 594], "blank_pdf": part, "labels": []}}
            with contextlib.redirect_stdout(io.StringIO()):
                t = check.template_for({"sheet": [841, 594], "template": "C:/t/한_A1.DRWDOT"})
            ok("check: drawing's template has no blank -> no other template subtracted", t is None, t)
        finally:
            template._cache = real

        # ---------------------------------------------------------------- runner sees cycle.py as a build
        import runner
        ok("runner: cycle.py is a build step", runner.step_of('python -X utf8 "C:/s k/scripts/cycle.py" "C:/w" --keep-sw') == "빌드")
    finally:
        shutil.rmtree(d, ignore_errors=True)

    # -------------------------------------------------------------------- docs cover the API
    tree = ast.parse(open(os.path.join(SKILL, "scripts", "drawlib.py"), encoding="utf-8").read())
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "Drawing")
    public = [f.name for f in cls.body if isinstance(f, ast.FunctionDef) and not f.name.startswith("_")]
    api = open(os.path.join(SKILL, "references", "drawlib-api.md"), encoding="utf-8").read()
    gone = [m for m in public if not re.search(r"D\.%s\b" % re.escape(m), api)]
    ok("drawlib-api.md names every public Drawing method", not gone, gone)
    sk = open(os.path.join(SKILL, "SKILL.md"), encoding="utf-8").read()
    ok("SKILL.md: scripts are called by absolute path", "python scripts/" not in sk)
    ok("SKILL.md: no hard-coded max_stack value", "max_stack`(3)" not in sk)
    ok("SKILL.md: the six coverage checks are listed", all("| %d |" % k in sk for k in range(1, 7)))
    for f in ("agent-claude.md", "agent-codex.md"):
        t = open(os.path.join(SKILL, "references", f), encoding="utf-8").read()
        ok("%s points at cycle.py" % f, "cycle.py" in t)
    prefs = open(os.path.join(SKILL, "preferences.default.md"), encoding="utf-8").read()
    ok("default preferences: no 'small shapes may be a note' rule", "작은 형상(경사" not in prefs)

    print("\n".join(out))
    bad = sum(1 for l in out if l.startswith("FAIL"))
    print("\n%d ok, %d failed" % (len(out) - bad, bad))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
