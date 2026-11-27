"""Everything after the build script, in one go.

    python finalize.py <job dir> [--keep-sw]

 1. part file unchanged (sha256 against the job)        -> stop if it changed
 2. build log: MISMATCH / lookup failures
 3. print the PDF (Microsoft Print to PDF, calibrated)
 4. layout lint on the PDF (+ <work>/issues.png)
 5. coverage check against the survey
 6. CNC check (+ thin faces from the survey, MDL-k), red circles added to the PDF as comments.
    The part geometry comes from the survey's cache while the part is unchanged (no 70 s re-read per pass)
 7. <work>/report.json and a summary; exit code 1 when anything needs fixing
Then (unless --keep-sw) my SolidWorks instance is closed and toggle 10 restored.
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import job as jobmod


def run(job, keep_sw=False):
    from swconn import get_sw, finish
    import pdfout
    import check
    import coverage
    import inventory
    import cnc_check
    rep = {"job": job["work"], "drawing": job["drawing"], "pdf": job["pdf"]}
    jobmod.verify_part(job)
    rep["part_untouched"] = True
    logf = os.path.join(job["work"], "build.log")
    log = open(logf, encoding="utf-8").read() if os.path.exists(logf) else ""
    rep["mismatch"] = log.count("MISMATCH (")
    rep["lookup_failures"] = sum(1 for s in log.splitlines() if ("not found" in s or " failed" in s or "missing" in s or " EXC " in s))
    sw, pid = get_sw()
    rep["calibration"] = pdfout.print_pdf(sw, job["drawing"], job["pdf"])
    issues, _ = check.lint(job["pdf"])
    rep["layout_issues"] = issues
    if issues:
        check.picture(job["pdf"], issues, os.path.join(job["work"], "issues.png"))
    S = json.load(open(os.path.join(job["work"], "survey.json"), encoding="utf-8"))
    inv = inventory.read(sw, job["drawing"])
    json.dump(inv, open(os.path.join(job["work"], "inventory.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    wf = os.path.join(job["work"], "waivers.json")
    W = json.load(open(wf, encoding="utf-8")) if os.path.exists(wf) else []
    cov = coverage.check(S, inv, W, jobmod.load_prefs())
    rep["coverage"] = cov
    cnc = cnc_check.run(job, pdf=True)
    rep["cnc"] = cnc
    pdfout.render(job["pdf"], os.path.join(job["work"], "sheet.png"), 90)
    jobmod.verify_part(job)
    json.dump(rep, open(os.path.join(job["work"], "report.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1, default=str)
    if not keep_sw:
        finish()
    return rep


def summary(rep):
    cov = rep["coverage"]
    L = ["drawing : %s" % rep["drawing"], "pdf     : %s" % rep["pdf"],
         "part untouched: %s" % rep["part_untouched"],
         "dimension MISMATCH: %d   lookup failures: %d" % (rep["mismatch"], rep["lookup_failures"]),
         "layout issues: %d%s" % (len(rep["layout_issues"]), "  (see issues.png in the job dir)" if rep["layout_issues"] else ""),
         "coverage missing: %d" % cov["missing_total"]]
    import coverage
    if cov["missing_total"]:
        L.append(coverage.text_report(cov))
    L.append("CNC / model (MDL) issues: %d (red circles on the PDF: %d)" % (len(rep["cnc"]["issues"]), len(rep["cnc"]["marks"])))
    groups = {}
    for m in rep["cnc"]["marks"]:
        groups.setdefault(m["group"], m["text"])
    for g, t in groups.items():
        L.append("   %s" % t)
    return "\n".join(L)


if __name__ == "__main__":
    jb = jobmod.load_job(sys.argv[1])
    rep = run(jb, keep_sw="--keep-sw" in sys.argv)
    print(summary(rep))
    bad = rep["mismatch"] or rep["lookup_failures"] or rep["layout_issues"] or rep["coverage"]["missing_total"]
    sys.exit(1 if bad else 0)
