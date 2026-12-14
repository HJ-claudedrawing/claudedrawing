"""Preferences, file naming, versioning and the 'part untouched' check.

    python job.py prefs                 -> print the merged preference values and where the file lives
    python job.py new <part.SLDPRT>     -> create a job (next version, paths, part hash) and print it as JSON
    python job.py next <drawing.SLDDRW> -> job for the next version of an existing claudedrawing drawing
    python job.py verify <job.json>     -> re-hash the part and fail loudly if it changed
"""
import datetime
import glob
import json
import os
import re
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL = os.path.dirname(HERE)
PREFS_DIR = os.path.join(os.path.expanduser("~"), ".claude", "claudedrawing")
PREFS = os.path.join(PREFS_DIR, "preferences.md")
DEFAULT_PREFS = os.path.join(SKILL, "preferences.default.md")
WORK_ROOT = os.path.join(tempfile.gettempdir(), "claudedrawing")
# drawings started from the settings page run with TEMP = <work folder>/tmp (runner.py), so their job folders live there
WORKSPACE_FILE = os.path.join(PREFS_DIR, "workspace.json")
WS_MARK = ".claudedrawing-workspace.json"


def workspace():
    """the dedicated work folder chosen on the settings page, or None (not set, or its marker file is gone)"""
    try:
        p = json.load(open(WORKSPACE_FILE, encoding="utf-8")).get("path")
    except Exception:
        return None
    return p if p and os.path.isfile(os.path.join(p, WS_MARK)) else None


def work_roots():
    """every folder that holds job folders: this process's temp folder first, then the work folder's"""
    roots = [WORK_ROOT]
    ws = workspace()
    if ws:
        r = os.path.join(ws, "tmp", "claudedrawing")
        if os.path.normcase(os.path.abspath(r)) != os.path.normcase(os.path.abspath(WORK_ROOT)):
            roots.append(r)
    return roots


def find_work(name):
    """the job folder called name in any work root (the temp one when there is none yet)"""
    for r in work_roots():
        if os.path.exists(os.path.join(r, name, "job.json")):
            return os.path.join(r, name)
    return os.path.join(WORK_ROOT, name)


def geometry_cache(sha):
    """where survey.py leaves the part's faces + edges for cnc_check.py (one file per part content)"""
    return os.path.join(WORK_ROOT, "_geometry", sha + ".npz")


# ----------------------------------------------------------------------------- preferences
def _value(s):
    s = s.strip()
    if s.startswith("[") and s.endswith("]"):
        return [_value(x) for x in s[1:-1].split(",") if x.strip()]
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'":
        return s[1:-1]
    low = s.lower()
    if low in ("true", "yes", "on"):
        return True
    if low in ("false", "no", "off"):
        return False
    try:
        return int(s)
    except ValueError:
        pass
    try:
        return float(s)
    except ValueError:
        return s


def _strip_comment(line):
    out, q = [], None
    for ch in line:
        if q:
            if ch == q:
                q = None
        elif ch in "\"'":
            q = ch
        elif ch == "#":
            break
        out.append(ch)
    return "".join(out)


def parse_front_matter(text):
    vals, body = {}, text
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", text, re.S)
    if m:
        body = m.group(2)
        for line in m.group(1).splitlines():
            line = _strip_comment(line).strip()
            if not line or ":" not in line:
                continue
            k, v = line.split(":", 1)
            vals[k.strip()] = _value(v)
    return vals, body


def ensure_prefs():
    """First run: copy the shipped defaults to the user's folder. The user's copy is never overwritten."""
    if not os.path.exists(PREFS):
        os.makedirs(PREFS_DIR, exist_ok=True)
        shutil.copyfile(DEFAULT_PREFS, PREFS)
    return PREFS


def load_prefs():
    defaults, _ = parse_front_matter(open(DEFAULT_PREFS, encoding="utf-8").read())
    ensure_prefs()
    user, body = parse_front_matter(open(PREFS, encoding="utf-8").read())
    merged = dict(defaults)
    merged.update(user)
    merged["_file"] = PREFS
    merged["_body"] = body
    return merged


# ----------------------------------------------------------------------------- jobs
NAME_RE = re.compile(r"^(?P<part>.+)_claudedrawing_v(?P<n>\d+)$", re.I)


def _fmt(pattern, **kw):
    out = pattern
    for k, v in kw.items():
        out = out.replace("{%s}" % k, str(v))
    return out


def next_version(out_dir, part_stem, pattern):
    n = 1
    if os.path.isdir(out_dir):
        for f in os.listdir(out_dir):
            stem, ext = os.path.splitext(f)
            if ext.lower() not in (".slddrw", ".pdf"):
                continue
            for k in range(1, 1000):
                if _fmt(pattern, part=part_stem, n=k) == stem:
                    n = max(n, k + 1)
    return n


def new_job(part, version=None, prefs=None, out_dir=None):
    from swconn import sha256
    prefs = prefs or load_prefs()
    part = os.path.abspath(part)
    if not os.path.exists(part):
        raise FileNotFoundError(part)
    stem = os.path.splitext(os.path.basename(part))[0]
    od = out_dir or os.environ.get("CLAUDEDRAWING_OUTPUT_DIR") or prefs["output_dir"]
    out_dir = os.path.abspath(_fmt(od, part_dir=os.path.dirname(part), part=stem))
    n = version or next_version(out_dir, stem, prefs["drawing_name"])
    name = _fmt(prefs["drawing_name"], part=stem, n=n)
    work = os.path.join(WORK_ROOT, re.sub(r"[^\w.-]+", "_", name))
    os.makedirs(work, exist_ok=True)
    lock = os.path.join(os.path.dirname(part), "~$" + os.path.basename(part))
    job = {
        "part": part,
        "part_stem": stem,
        "part_sha256": sha256(part),
        "part_mtime": os.path.getmtime(part),
        "part_open_in_user_sw": os.path.exists(lock),
        "version": n,
        "name": name,
        "out_dir": out_dir,
        "drawing": os.path.join(out_dir, name + ".SLDDRW"),
        "pdf": os.path.join(out_dir, name + ".pdf"),
        "work": work,
        "created": datetime.datetime.now().isoformat(timespec="seconds"),
    }
    job["paths_key"] = paths_key(job)
    json.dump(job, open(os.path.join(work, "job.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return job


# ----------------------------------------------------------------------------- output paths and build stamps
def paths_key(job):
    """fingerprint of where the job saves (out_dir, drawing, pdf). Written once by new_job; D.save() refuses to save
    when job.json's paths no longer match it (an agent once pointed them at its work folder, 2026-12-09)"""
    import hashlib
    s = json.dumps([os.path.normcase(os.path.abspath(job.get(k) or "")) for k in ("out_dir", "drawing", "pdf")])
    return hashlib.sha1(s.encode("utf-8")).hexdigest()[:16]


def paths_changed(job):
    """None when the output paths are the ones the job was made with (or the job predates the key)"""
    k = job.get("paths_key")
    if k and k != paths_key(job):
        return ("job.json's out_dir / drawing / pdf were changed after the job was made. Do not change them: "
                "drawings are saved where the settings say (output_dir). Make a new job with survey.py instead.")
    return None


STAMP = "build_stamp.json"


def _sha(p):
    import hashlib
    return hashlib.sha256(open(p, "rb").read()).hexdigest()


def build_scripts(work, modules=None):
    """the running script and every module it imported from the job folder -> {file name: sha256}"""
    files = []
    if sys.argv and sys.argv[0] not in ("", "-", "-c"):
        files.append(os.path.abspath(sys.argv[0]))
    for m in list((modules if modules is not None else sys.modules).values()):
        f = getattr(m, "__file__", None)
        if f:
            files.append(os.path.abspath(f))
    w = os.path.normcase(os.path.abspath(work))
    out = {}
    for f in files:
        if f.lower().endswith(".py") and os.path.normcase(os.path.dirname(f)) == w and os.path.isfile(f):
            out[os.path.basename(f)] = _sha(f)
    return out


def stamp_saved(work, drawing, scripts):
    import time
    json.dump({"saved": time.time(), "drawing": drawing, "scripts": scripts, "failed": None},
              open(os.path.join(work, STAMP), "w", encoding="utf-8"), ensure_ascii=False, indent=1)


def stamp_failed(work, error):
    """a build that opened a Drawing ended with an exception: the drawing on disk (if any) is from an earlier build"""
    import time
    p = os.path.join(work, STAMP)
    try:
        st = json.load(open(p, encoding="utf-8"))
    except Exception:
        st = {}
    st["failed"] = {"at": time.time(), "error": str(error)[:300]}
    json.dump(st, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)


def stale_build(work):
    """why the saved drawing is not the result of the build scripts as they are now, or None.
    Jobs from before build stamps (no build_stamp.json) are not checked."""
    p = os.path.join(work, STAMP)
    if not os.path.exists(p):
        return None
    try:
        st = json.load(open(p, encoding="utf-8"))
    except Exception:
        return None
    f = st.get("failed")
    if f and f.get("at", 0) >= (st.get("saved") or 0):
        return "the last build ended with an error (%s); the drawing on disk is from an earlier build" % f.get("error")
    for name, h in sorted((st.get("scripts") or {}).items()):
        q = os.path.join(work, name)
        if os.path.exists(q) and _sha(q) != h:
            return ("%s changed after the drawing was last saved: the build was not run again, or it failed "
                    "before saving (e.g. a SyntaxError)" % name)
    return None


def templates_text(p):
    """the analysed templates the preferences point at (from the cache; no SolidWorks): sheet, frame, title block
    and other blocked boxes, so the view layout can be planned without opening templates.json"""
    try:
        cache = json.load(open(os.path.join(PREFS_DIR, "templates.json"), encoding="utf-8"))
    except Exception:
        return "TEMPLATES: none analysed yet (survey / the first build analyses the template)"
    want = str(p.get("template") or "auto")
    kw = str(p.get("template_keyword") or "")
    rows = [t for t in cache.values() if (os.path.normcase(os.path.abspath(t["path"])) == os.path.normcase(os.path.abspath(want))
                                          if want.lower() != "auto" else (not kw or kw in os.path.basename(t["path"])))]
    L = ["TEMPLATES (sheet mm, x right / y up; keep views out of the title block and blocked boxes; "
         "the notes block hangs below the revision table, see D.notes_anchor()):"]
    for t in rows or cache.values():
        L.append("  %s  sheet %s  frame %s  title block %s" % (t["path"], t["sheet"], t["frame"], t.get("title_block")))
        for b in t.get("blocked") or []:
            L.append("      blocked %s" % b)
    return "\n".join(L)


# ----------------------------------------------------------------------------- build archive (user decision 2026-12-14)
BUILDS = os.environ.get("CLAUDEDRAWING_BUILDS") or os.path.join(PREFS_DIR, "builds")   # env: tests keep their own
KEEP_BUILDS = 3


def _stem_dir(stem):
    return os.path.join(BUILDS, re.sub(r"[^\w.-]+", "_", stem))


def archive_build(job, rep, summary_text=""):
    """after a clean finalize (0 MISMATCH / lookup / layout / missing): keep the build scripts, waivers and the
    summary in <settings>/builds/<part>/<sha8>_v<n>/ so a later drawing of the same part starts from them.
    Drawings now go next to the part and job folders live in TEMP, so nothing else keeps them. Last 3 per part."""
    clean = not (rep.get("mismatch") or rep.get("lookup_failures") or rep.get("layout_issues")
                 or (rep.get("coverage") or {}).get("missing_total"))
    if not clean:
        return None
    work = job["work"]
    try:
        st = json.load(open(os.path.join(work, STAMP), encoding="utf-8"))
    except Exception:
        st = {}
    names = sorted(set(st.get("scripts") or {}) | {n for n in ("build.py", "views.py", "revise.py") if os.path.exists(os.path.join(work, n))})
    if not names:
        return None
    dest = os.path.join(_stem_dir(job["part_stem"]), "%s_v%s" % (job["part_sha256"][:8], job.get("version")))
    os.makedirs(dest, exist_ok=True)
    for n in names + ["waivers.json", "plan.md"]:
        if os.path.exists(os.path.join(work, n)):
            shutil.copy2(os.path.join(work, n), os.path.join(dest, n))
    meta = {"part": job["part"], "part_sha256": job["part_sha256"], "drawing": job["drawing"], "pdf": job["pdf"],
            "version": job.get("version"), "saved": datetime.datetime.now().isoformat(timespec="seconds"),
            "scripts": names, "dims": rep.get("dims"), "waivers": len((rep.get("coverage") or {}).get("waived") or [])}
    json.dump(meta, open(os.path.join(dest, "build_meta.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    if summary_text:
        open(os.path.join(dest, "summary.txt"), "w", encoding="utf-8").write(summary_text)
    olds = sorted((d for d in glob.glob(os.path.join(_stem_dir(job["part_stem"]), "*")) if os.path.isdir(d)),
                  key=os.path.getmtime, reverse=True)
    for d in olds[KEEP_BUILDS:]:
        shutil.rmtree(d, ignore_errors=True)
    return dest


def previous_builds(job):
    """archived builds of this part, newest first: [(folder, same_part_file, meta)]"""
    out = []
    for d in sorted((d for d in glob.glob(os.path.join(_stem_dir(job["part_stem"]), "*")) if os.path.isdir(d)),
                    key=os.path.getmtime, reverse=True):
        try:
            m = json.load(open(os.path.join(d, "build_meta.json"), encoding="utf-8"))
        except Exception:
            continue
        out.append((d, m.get("part_sha256") == job["part_sha256"], m))
    return out


def previous_builds_text(job):
    rows = previous_builds(job)
    if not rows:
        return "PREVIOUS BUILDS: none for %s" % job["part_stem"]
    L = ["PREVIOUS BUILDS of %s (newest first): start from the newest one of the SAME part file - copy its build.py "
         "(and what it imports, waivers.json) into this job and adjust; a changed part file is a reference only" % job["part_stem"]]
    for d, same, m in rows:
        L.append("  %s  %s  v%s %s  scripts %s" % (d, "same part file" if same else "PART CHANGED since (reference only)",
                                                 m.get("version"), m.get("saved"), ", ".join(m.get("scripts") or [])))
    return "\n".join(L)


def load_job(path):
    if os.path.isdir(path):
        path = os.path.join(path, "job.json")
    return json.load(open(path, encoding="utf-8"))


def verify_part(job):
    from swconn import sha256
    now = sha256(job["part"])
    if now != job["part_sha256"]:
        raise SystemExit("!! PART FILE CHANGED: %s\n   before %s\n   after  %s" % (job["part"], job["part_sha256"], now))
    print("part untouched (sha256 %s...)" % now[:16])
    return True


def locate(path):
    """A drawing or PDF that was moved after it was made: the recorded path is gone, so look for the same file
    name in the job records (their paths are updated when outputs move) and in the current output folder."""
    if not path or os.path.exists(path):
        return path
    name = os.path.basename(path).lower()
    for jf in [f for r in work_roots() for f in glob.glob(os.path.join(r, "*", "job.json"))]:
        try:
            j = json.load(open(jf, encoding="utf-8"))
        except Exception:
            continue
        for k in ("drawing", "pdf"):
            p = j.get(k)
            if p and os.path.basename(p).lower() == name and os.path.exists(p):
                return p
    m = NAME_RE.match(os.path.splitext(os.path.basename(path))[0])
    if m:
        od = load_prefs().get("output_dir") or ""
        if "{part_dir}" not in od:
            cand = os.path.join(_fmt(od, part=m.group("part")), os.path.basename(path))
            if os.path.exists(cand):
                return cand
    return path


def next_job_from_drawing(drawing, part=None):
    """For a revision: same part, version+1. The part path is read from the previous job or given."""
    stem = os.path.splitext(os.path.basename(drawing))[0]
    m = NAME_RE.match(stem)
    if not m:
        raise SystemExit("not a claudedrawing drawing name: %s" % stem)
    if part is None:
        prev = os.path.join(find_work(re.sub(r"[^\w.-]+", "_", stem)), "job.json")
        if os.path.exists(prev):
            part = load_job(prev)["part"]
    if part is None:
        raise SystemExit("part path unknown; pass it explicitly")
    return new_job(part, version=int(m.group("n")) + 1, out_dir=os.path.dirname(os.path.abspath(drawing)))


if __name__ == "__main__":
    sys.path.insert(0, HERE)
    cmd = sys.argv[1] if len(sys.argv) > 1 else "prefs"
    if cmd == "prefs":
        p = load_prefs()
        print("preferences file:", p["_file"])
        for k, v in p.items():
            if not k.startswith("_"):
                print("  %-24s %r" % (k, v))
        print(templates_text(p))
    elif cmd == "new":
        print(json.dumps(new_job(sys.argv[2]), ensure_ascii=False, indent=1))
    elif cmd == "next":
        print(json.dumps(next_job_from_drawing(sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else None), ensure_ascii=False, indent=1))
    elif cmd == "verify":
        verify_part(load_job(sys.argv[2]))
    else:
        print(__doc__)
