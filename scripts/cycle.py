"""Build and check in one command: the edit-check loop of SKILL.md section 2.

    python cycle.py <job dir> [--keep-sw] [--script build.py] [--full]

 1. runs <job dir>/<script> <job dir> (default build.py; revise.py for the PDF-feedback loop)
    and keeps its whole output in <job dir>/cycle.log
 2. if the build fails (exit code not 0) it prints the end of the output (the traceback) and stops:
    finalize is NOT run, so an older drawing is never checked as if it were this build
 3. otherwise it prints the build's MISMATCH / failure / warning lines and the final 'saved ...' line,
    then runs finalize.py (or, for --script revise.py, revise.py finish) and passes its summary and exit code on

--full prints the whole build output instead of the filtered lines.
Exit codes: 0 all clear, 1 something to fix (finalize), 2 stale drawing, 3 build failed.
"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
KEEP = ("MISMATCH", "UNCHECKED", "not found", "failed", "missing", " EXC ", "!!", "Traceback", "Error", "warning",
        "WARN", "ambiguous", "saved ")


def build_lines(out, full=False, limit=60):
    """the lines of a build's output worth reading (all of them with full=True)"""
    lines = out.splitlines()
    if full:
        return lines
    keep = [ln for ln in lines if any(k in ln for k in KEEP)]
    if len(keep) > limit:
        keep = keep[:limit // 2] + ["   ... %d more (see cycle.log)" % (len(keep) - limit)] + keep[-(limit // 2):]
    return keep


def tail(out, n=30):
    return out.splitlines()[-n:]


def main(argv):
    if not argv or argv[0].startswith("-"):
        print(__doc__)
        return 64
    work = os.path.abspath(argv[0])
    script = argv[argv.index("--script") + 1] if "--script" in argv else "build.py"
    keep_sw = "--keep-sw" in argv
    sp = os.path.join(work, script)
    if not os.path.isfile(sp):
        print("!! no %s in %s" % (script, work))
        return 3
    env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    r = subprocess.run([sys.executable, sp, work], cwd=work, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", env=env)
    out = (r.stdout or "") + (r.stderr or "")
    open(os.path.join(work, "cycle.log"), "w", encoding="utf-8").write(out)
    if r.returncode != 0:
        print("!! BUILD FAILED (%s exit %d): finalize was not run. End of the output:" % (script, r.returncode))
        print("\n".join(tail(out)))
        return 3
    print("== build (%s): %s" % (script, "whole output" if "--full" in argv else "MISMATCH / failures / warnings only; all in cycle.log"))
    print("\n".join(build_lines(out, "--full" in argv)))
    print("== check")
    sys.stdout.flush()
    if script == "revise.py":
        cmd = [sys.executable, os.path.join(HERE, "revise.py"), "finish", work]
    else:
        cmd = [sys.executable, os.path.join(HERE, "finalize.py"), work]
    if keep_sw:
        cmd.append("--keep-sw")
    return subprocess.call(cmd, env=env)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv[1:]))
