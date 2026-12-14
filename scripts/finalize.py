"""Everything after the build script, in one go.

    python finalize.py <job dir> [--keep-sw]

 1. part file unchanged (sha256 against the job)        -> stop if it changed
 2. build log: MISMATCH / lookup failures
 3. print the PDF (Microsoft Print to PDF, one page per sheet, calibrated; the template the build used is recorded in it)
    and, from the same open drawing, the annotation inventory (<work>/inventory.json). Only notes get
    their sheet box here; revise.py finish asks for every box (its before/after comparison needs them)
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


def run(job, keep_sw=False, boxes=False):
    """boxes=True: the inventory gets every annotation's sheet box (revise.py finish); returns (report, inventory)"""
    from swconn import get_sw, finish, close, live
    import pdfout
    import check
    import coverage
    import inventory
    import cnc_check
    rep = {"job": job["work"], "drawing": job["drawing"], "pdf": job["pdf"]}
    jobmod.verify_part(job)
    rep["part_untouched"] = True
    why = jobmod.stale_build(job["work"])
    if why:                                           # never print / check an older drawing as if it were this build
        print("!! STALE DRAWING: %s.\n   Run the build again until it saves (cycle.py does build + finalize together)." % why)
        raise SystemExit(2)
    edits = [n for n in ("build.py", "views.py", "revise.py") if os.path.exists(os.path.join(job["work"], n))
             and "EditTemplate" in open(os.path.join(job["work"], n), encoding="utf-8", errors="replace").read()]
    sf = os.path.join(job["work"], "survey.json")
    if not os.path.exists(sf):
        raise SystemExit("no survey.json in %s: run survey.py on the part first" % job["work"])
    logf = os.path.join(job["work"], "build.log")
    log = open(logf, encoding="utf-8").read() if os.path.exists(logf) else ""
    rep["mismatch"] = log.count("MISMATCH (")
    rep["lookup_failures"] = sum(1 for s in log.splitlines() if ("not found" in s or " failed" in s or "missing" in s or " EXC " in s))
    rf = os.path.join(job["work"], "build_records.json")
    recs = json.load(open(rf, encoding="utf-8")) if os.path.exists(rf) else []
    rep["unchecked_dims"] = [r.get("label") for r in recs if r.get("type") == "dim" and r.get("expect") is None]
    rep["rule_violations"] = ["%s edits the sheet format (EditTemplate): the title block / frame is not changed by "
                              "build scripts (SKILL.md rule 8)" % n for n in edits]
    rep["lookup_failures"] += len(rep["unchecked_dims"]) + len(rep["rule_violations"])
    sw, pid = get_sw()
    meta = {"template": job["template"]} if job.get("template") else None
    rep["calibration"], d = pdfout.print_pdf(sw, job["drawing"], job["pdf"], extra_meta=meta, keep_open=True)
    try:
        if boxes:
            with live(sw):
                inv = inventory.read_open(d, True, sw)
        else:
            inv = inventory.read_open(d, False, sw)
    finally:
        close(sw, d)
    json.dump(inv, open(os.path.join(job["work"], "inventory.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    issues, _ = check.lint(job["pdf"])
    check.attach_sources(issues, recs)
    want = rep["calibration"].get("sheets") or 1
    if rep["calibration"].get("pages", want) != want:     # a missing sheet must not pass as a clean drawing
        issues.append({"kind": "pdf-pages", "texts": ["the PDF has %d pages for %d sheets: print again" % (rep["calibration"]["pages"], want)],
                       "box": [0.0, 0.0, 0.0, 0.0], "page": 0})
    rep["layout_issues"] = issues
    if issues:
        check.picture(job["pdf"], issues, os.path.join(job["work"], "issues.png"))
    S = json.load(open(sf, encoding="utf-8"))
    wf = os.path.join(job["work"], "waivers.json")
    W = json.load(open(wf, encoding="utf-8")) if os.path.exists(wf) else []
    cov = coverage.check(S, inv, W, jobmod.load_prefs(), *coverage.job_context(job, S))
    rep["coverage"] = cov
    cnc = cnc_check.run(job, pdf=True)
    rep["cnc"] = cnc
    for k in range(rep["calibration"].get("pages", 1)):             # sheet.png, sheet_2.png, ...
        pdfout.render(job["pdf"], os.path.join(job["work"], "sheet.png" if k == 0 else "sheet_%d.png" % (k + 1)), 90, page=k)
    jobmod.verify_part(job)
    rep["dims"] = sum(1 for r in recs if r.get("type") == "dim")
    json.dump(rep, open(os.path.join(job["work"], "report.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1, default=str)
    try:
        rep["archived"] = jobmod.archive_build(job, rep, summary(rep))
        if rep["archived"]:
            json.dump(rep, open(os.path.join(job["work"], "report.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1, default=str)
    except Exception as ex:                           # the archive is a convenience: never fail the check for it
        print("note: build not archived (%s)" % ex)
    if not keep_sw:
        finish()
    return (rep, inv) if boxes else rep


def summary(rep):
    cov = rep["coverage"]
    L = ["drawing : %s" % rep["drawing"], "pdf     : %s" % rep["pdf"]]
    if rep.get("archived"):
        L.append("build archived: %s" % rep["archived"])
    L += [
         "part untouched: %s" % rep["part_untouched"],
         "dimension MISMATCH: %d   lookup failures: %d" % (rep["mismatch"], rep["lookup_failures"])]
    if rep.get("unchecked_dims"):
        L.append("   of which dims without expect= (value not checked): %s" % ", ".join(map(str, rep["unchecked_dims"][:12])))
    for v in rep.get("rule_violations") or []:
        L.append("   of which RULE: %s" % v)
    L += [
         "layout issues: %d%s" % (len(rep["layout_issues"]), "  (see issues.png / issues_<sheet>.png in the job dir)"
                                  if rep["layout_issues"] else "")]
    import check
    for it in rep["layout_issues"][:20]:
        L.append("   " + check.describe(it))
    if len(rep["layout_issues"]) > 20:
        L.append("   ... %d more in report.json" % (len(rep["layout_issues"]) - 20))
    L += [
         "coverage missing: %d" % cov["missing_total"]]
    import coverage
    if cov["missing_total"]:
        L.append(coverage.text_report(cov))
    for w in cov.get("radii_warnings") or []:                 # shown even at 0 missing: warnings, not failures
        L.append("   warn: R%s has %d sketch places, callouts account for %d (%s)" % (coverage._num(w["r"]), w["places"], w["called"], w["hint"]))
    ws = cov.get("waivers") or {}
    if ws.get("listed"):
        L.append("   waivers.json: %d listed, %d applied%s%s" % (ws["listed"], ws["applied"],
                 ("; NOT USED (remove): " + ", ".join(ws["unused"][:8])) if ws.get("unused") else "",
                 ("; IGNORED (no reason): " + ", ".join(ws["no_reason"][:8])) if ws.get("no_reason") else ""))
    off = "  [CNC check OFF in settings (cnc_check): only model / MDL checked]" if rep["cnc"].get("cnc_off") else ""
    L.append("CNC / model (MDL) issues: %d (red circles on the PDF: %d)%s" % (len(rep["cnc"]["issues"]), len(rep["cnc"]["marks"]), off))
    groups = {}
    for m in rep["cnc"]["marks"]:
        for t in m["text"].split("\n"):                       # a shared circle carries one line per problem
            groups.setdefault(t.split(" ", 1)[0], t)
    num = lambda g: (g.split("-")[0], int(g.split("-")[1]) if g.split("-")[-1].isdigit() else 0)
    for g in sorted(groups, key=num):
        L.append("   %s" % groups[g])
    return "\n".join(L)


if __name__ == "__main__":
    jb = jobmod.load_job(sys.argv[1])
    rep = run(jb, keep_sw="--keep-sw" in sys.argv)
    print(summary(rep))
    bad = rep["mismatch"] or rep["lookup_failures"] or rep["layout_issues"] or rep["coverage"]["missing_total"]
    sys.exit(1 if bad else 0)
