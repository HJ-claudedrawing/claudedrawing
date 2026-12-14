"""Revision loop: the user marks the PDF, only the marked places change, everything else is kept.

    python revise.py start  <annotated.pdf> [--ref original.pdf]  -> markup + job for the next version (copy of the drawing)
    (Claude writes and runs an edit script:  D = Drawing(job, edit=True); D.move_ann(...); ...; D.save())
    python revise.py finish <job dir> [--keep-sw] -> everything finalize.py does (PDF, lint, coverage, CNC marks,
                                                     part hash) + the before/after comparison; no separate finalize

finish fails loudly when an annotation OUTSIDE every marked region changed or disappeared, or when
the part file changed since the previous version (the views would follow the new geometry).
"""
import json
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import job as jobmod
import markup as markmod


def _touch(a, b, grow=2.0):
    return a and b and a[0] <= b[2] + grow and b[0] <= a[2] + grow and a[1] <= b[3] + grow and b[1] <= a[3] + grow


def start(pdf, ref=None):
    res, mpath, before = markmod.run(pdf, ref=ref, with_inventory=True)
    if not res["regions"]:
        raise SystemExit("no marks in the PDF: nothing to revise (annotations and coloured pen strokes are read, not scans)")
    prev = res["drawing"]
    prev_stem = os.path.splitext(os.path.basename(prev))[0]
    prev_work = jobmod.find_work(jobmod.re.sub(r"[^\w.-]+", "_", prev_stem))
    prev_job = jobmod.load_job(prev_work) if os.path.exists(os.path.join(prev_work, "job.json")) else None
    job = jobmod.next_job_from_drawing(prev, prev_job["part"] if prev_job else None)
    notes = []
    if prev_job and prev_job["part_sha256"] != job["part_sha256"]:
        notes.append("!! the part changed since %s: views will show the NEW geometry (not only the marked places)" % prev_stem)
    if prev_job and os.path.exists(os.path.join(prev_work, "survey.json")) and not notes:
        for f in ("survey.json", "waivers.json"):    # waivers too: otherwise every revision reports them missing again
            if os.path.exists(os.path.join(prev_work, f)):
                shutil.copyfile(os.path.join(prev_work, f), os.path.join(job["work"], f))
    os.makedirs(job["out_dir"], exist_ok=True)
    shutil.copyfile(prev, job["drawing"])
    json.dump(res, open(os.path.join(job["work"], "markup.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    # 'before' = the inventory markup just read from the previous version: the copy has the same bytes. Only a
    # title-block note that shows the file name differs, so the old name is swapped for the new one
    new_stem = os.path.splitext(os.path.basename(job["drawing"]))[0]
    before = json.loads(json.dumps(before, ensure_ascii=False).replace(prev_stem, new_stem))
    json.dump(before, open(os.path.join(job["work"], "before_inventory.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    if prev_job and prev_job.get("template"):
        job["template"] = prev_job["template"]
    job["revision_of"] = prev
    job["markup_pdf"] = os.path.abspath(pdf)
    json.dump(job, open(os.path.join(job["work"], "job.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return job, res, notes


def _key(it):
    return (it["view"], it["type"], it.get("name"))


def _sig(it):
    t = it.get("text")
    t = json.dumps(t, ensure_ascii=False, sort_keys=True) if isinstance(t, dict) else str(t)
    return (t, it.get("value"), tuple(round(x, 1) for x in (it.get("box") or [])))


def _same(a, b, tol=0.5):
    """same text and value, box within tol mm: SolidWorks re-measures text extents on every open (title-block
    notes jitter by 0.1-0.3 mm without being touched); a real move is far larger"""
    sa, sb = _sig(a), _sig(b)
    if sa[:2] != sb[:2] or len(sa[2]) != len(sb[2]):
        return False
    return all(abs(x - y) <= tol for x, y in zip(sa[2], sb[2]))


def _marked(it, regions):
    """is the annotation's box inside a marked region of its own sheet?"""
    return any(r.get("page", 0) == it.get("page", 0) and _touch(it.get("box"), r["box"]) for r in regions)


def compare(before, after, regions):
    B = {_key(i): i for i in before["items"] if i["type"] != "error"}
    A = {_key(i): i for i in after["items"] if i["type"] != "error"}
    out = {"changed_inside": [], "changed_outside": [], "removed_inside": [], "removed_outside": [], "added": [], "added_outside": []}
    for k, b in B.items():
        inside = _marked(b, regions)
        a = A.get(k)
        if a is None:
            out["removed_inside" if inside else "removed_outside"].append(k)
        elif not _same(a, b):
            inside = inside or _marked(a, regions)
            out["changed_inside" if inside else "changed_outside"].append({"item": k, "before": _sig(b), "after": _sig(a)})
    for k, a in A.items():
        if k not in B:
            rec = {"item": k, "box": a.get("box"), "text": a.get("text"), "value": a.get("value")}
            out["added"].append(rec)
            if not _near_mark(a, regions):                 # a new annotation far from every mark is a change outside them
                out["added_outside"].append(rec)
    return out


def _near_mark(it, regions, reach=25.0):
    """inside a mark, or within `reach` mm of one on its sheet (a new dimension's text usually sits beside the mark)"""
    b = it.get("box")
    if not b:
        return True                                        # no box: cannot tell, do not accuse
    for r in regions:
        if r.get("page", 0) != it.get("page", 0):
            continue
        q = r["box"]
        dx = max(0.0, q[0] - b[2], b[0] - q[2])
        dy = max(0.0, q[1] - b[3], b[1] - q[3])
        if (dx * dx + dy * dy) ** 0.5 <= reach:
            return True
    return False


def finish(job, keep_sw=False):
    """finalize (PDF, lint, coverage, CNC, part hash; inventory with every box) + before/after comparison"""
    import finalize
    before = json.load(open(os.path.join(job["work"], "before_inventory.json"), encoding="utf-8"))
    regions = json.load(open(os.path.join(job["work"], "markup.json"), encoding="utf-8"))["regions"]
    rep, after = finalize.run(job, keep_sw=keep_sw, boxes=True)
    diff = compare(before, after, regions)
    json.dump(diff, open(os.path.join(job["work"], "revision_diff.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1, default=str)
    return diff, rep


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "start":
        a = sys.argv
        job, res, notes = start(a[2], a[a.index("--ref") + 1] if "--ref" in a else None)
        for n in notes:
            print(n)
        print("next version job:", job["work"])
        print("drawing copy    :", job["drawing"])
        for rg in res["regions"]:
            print("%s sheet %d %s comment: %s" % (rg["id"], rg.get("page", 0) + 1, rg["box"], rg["comment"].replace("\n", " / ")))
            for an in rg["annotations"]:
                print("     %s / %s  %s value=%s" % (an["view"], an["name"], an["type"], an["value"]))
        print("now write an edit script with Drawing(job, edit=True) that changes only these, then: revise.py finish <job dir>")
    elif cmd == "finish":
        import finalize
        job = jobmod.load_job(sys.argv[2])
        diff, rep = finish(job, keep_sw="--keep-sw" in sys.argv)
        bad = diff["changed_outside"] + diff["removed_outside"] + diff.get("added_outside", [])
        print(finalize.summary(rep))
        print("changed inside marks :", len(diff["changed_inside"]))
        print("removed inside marks :", len(diff["removed_inside"]))
        print("added                :", len(diff["added"]), "(of which far from every mark: %d)" % len(diff.get("added_outside", [])))
        print("CHANGED OUTSIDE MARKS:", len(bad))
        for b in bad:
            print("   !!", b)
        worse = rep["mismatch"] or rep["lookup_failures"] or rep["layout_issues"] or rep["coverage"]["missing_total"]
        sys.exit(1 if bad or worse else 0)
    else:
        print(__doc__)
