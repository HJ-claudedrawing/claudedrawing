"""Shared by fake_claude.py and fake_codex.py: leave a job folder the way survey.py would, so the runner sees that the
run made a drawing (a run that ends without one is shown as 'no drawing')."""
import datetime
import json
import os
import re


def make_job(prompt, sid):
    tmp = os.environ.get("TEMP") or os.environ.get("TMP") or "."
    root = os.path.join(tmp, "claudedrawing")
    os.makedirs(root, exist_ok=True)
    memo = os.path.join(root, "_fake_sessions.json")
    try:
        sessions = json.load(open(memo, encoding="utf-8"))
    except Exception:
        sessions = {}
    m = re.search(r"^파트: (.+)$", prompt, re.M)
    part = m.group(1).strip() if m else sessions.get(sid)
    if not part:
        return None
    sessions[sid] = part
    json.dump(sessions, open(memo, "w", encoding="utf-8"), ensure_ascii=False)
    stem = os.path.splitext(os.path.basename(part))[0]
    n = 1
    while os.path.exists(os.path.join(root, "%s_claudedrawing_v%d" % (stem, n))):
        n += 1
    w = os.path.join(root, "%s_claudedrawing_v%d" % (stem, n))
    os.makedirs(w)
    out = os.path.join(tmp, "fake_out")                     # not under the job root: prefs_io skips those as smoke outputs
    os.makedirs(out, exist_ok=True)
    drw, pdf = os.path.join(out, os.path.basename(w) + ".SLDDRW"), os.path.join(out, os.path.basename(w) + ".pdf")
    json.dump({"part": part, "part_stem": stem, "version": n, "created": datetime.datetime.now().isoformat(timespec="seconds"),
               "drawing": drw, "pdf": pdf, "work": w},
              open(os.path.join(w, "job.json"), "w", encoding="utf-8"), ensure_ascii=False)
    open(drw, "wb").write(b"fake drawing")
    open(pdf, "wb").write(b"%PDF fake")
    if "NOCHECK" not in prompt:                             # a run that stops before finalize leaves no report
        json.dump({"mismatch": 0, "lookup_failures": 0, "layout_issues": [], "coverage": {"missing_total": 0},
                   "cnc": {"issues": []}, "part_untouched": True}, open(os.path.join(w, "report.json"), "w", encoding="utf-8"))
    return w
