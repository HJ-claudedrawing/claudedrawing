"""Read and write the user's preferences.md without losing its comments, plus the profile, backups and
settings export/import used by app.py (CLI + local settings page). No SolidWorks, no third-party packages.

The value lines between the two '---' keep their layout: only the value part of a 'key: value  # comment'
line is replaced, the comment stays where it was. Keys the user's file lacks are added at the end of the block
with the shipped default's comment. Every write first copies the current file to backups/.
"""
import datetime
import difflib
import glob
import json
import os
import re
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import job as jobmod

PROFILE = os.path.join(jobmod.PREFS_DIR, "profile.json")
BACKUPS = os.path.join(jobmod.PREFS_DIR, "backups")
KEEP_BACKUPS = 30
EXPORT_TAG = "claudedrawing-settings"

# ----------------------------------------------------------------------------- schema (labels for the page)
# kind: enum | bool | int | float | text | path | sizes | scales | letters
SCHEMA = [
    # group, key, label, kind, extra
    ("파일·시트", "output_dir", "저장 폴더", "path", {"hint": "{part_dir} = 파트가 있는 폴더, {part} = 파트 이름"}),
    ("파일·시트", "drawing_name", "파일 이름 규칙", "text", {"hint": "{part}, {n}(버전)을 꼭 넣는다", "must": ["{part}", "{n}"]}),
    ("파일·시트", "template", "도면 템플릿", "template", {"hint": "SolidWorks 템플릿 폴더의 도면 템플릿. 고른 파일의 시트 크기와 표제란을 그대로 씀"}),
    # only used when template is auto; the page folds them into the template picker (hidden rows), CLI get/set still work
    ("파일·시트", "template_keyword", "템플릿 우선 글자", "text", {"hidden": True, "hint": "template: auto일 때만 씀"}),
    ("파일·시트", "sheet_order", "시트 크기", "sizes", {"hidden": True, "hint": "template: auto일 때만 씀"}),
    ("파일·시트", "scales", "척도 후보", "scales", {"hint": "앞쪽부터 시도 (1:2 = 축소, 2:1 = 확대)"}),
    ("치수", "dim_style", "치수 방식", "enum", {"choices": ["mixed", "baseline", "chain"]}),
    ("치수", "max_stack", "한쪽 최대 단수", "int", {"min": 1, "max": 8, "hint": "혼합 방식에서 한쪽에 쌓는 병렬 치수 수"}),
    ("치수", "datum_symbols", "데이텀 기호", "bool", {"hint": "켜도 쓰임이 있는 데이텀(위치 치수 2개 이상 또는 기하공차)에만 단다"}),
    ("치수", "datum_letters", "데이텀 글자", "letters", {"hint": "순서대로 붙임"}),
    ("치수", "text_height_mm", "글자 높이 (mm)", "float", {"min": 1.8, "max": 7}),
    ("주기 표기", "qty_format", "수량 표기", "text", {"hint": "{n} = 개수. 끝의 공백까지 그대로 씀", "must": ["{n}"]}),
    ("주기 표기", "word_thru", "관통", "text", {"nonempty": True}),
    ("주기 표기", "word_tap", "탭", "text", {"nonempty": True}),
    ("주기 표기", "depth_prefix", "깊이 앞말", "text", {"nonempty": True, "hint": "끝의 공백까지 그대로 씀. 비우면 깊이 숫자를 알아볼 수 없어 비울 수 없음"}),
    ("주기 표기", "pcd_format", "P.C.D 표기", "text", {"hint": "{d} = 지름, {a} = 피치각", "must": ["{d}", "{a}"]}),
    ("주기 표기", "pattern_format", "등간격 패턴 표기", "text", {"hint": "{n} = 개수, {a} = 피치각. 앞에 이름이 붙음 (톱니 16x 등간격 (22.5°))", "must": ["{n}"]}),
    ("주기 표기", "count_per_instance", "패턴 안 수량은 한 개 기준", "bool",
     {"hint": "켜면 패턴 하나만 보여 주는 상세도 안의 주기는 한 개 안의 수량만 씀: 4x R1. 끄면 전체 수량: 64x R1"}),
    ("주석 블록", "notes_under_revision", "수정 내용 표 아래에 두기", "bool",
     {"hint": "켜면 오른쪽 위 수정 내용 표 아래, 표 왼쪽 선에 맞춰 둠. 끄면 왼쪽 아래"}),
    ("주석 블록", "notes_gap_mm", "표와의 간격 (mm)", "float", {"min": 0, "max": 300, "hint": "수정 내용 표 아래 선부터 주석 블록 윗줄까지"}),
    ("CNC 검사", "cnc_check", "CNC 검사 켜기", "bool",
     {"hint": "끄면 가공 불가 내부 R·언더컷·깊은 구멍 검사와 빨간 원(CNC-n)을 건너뜀. 얇은 면 표시(MDL-n)는 그대로"}),
    ("CNC 검사", "min_tool_radius_mm", "최소 공구 R (mm)", "float", {"min": 0.1, "max": 20}),
    ("CNC 검사", "max_depth_per_tool_dia", "깊이 / 공구 지름", "float", {"min": 1, "max": 20}),
    ("CNC 검사", "thin_face_mm", "얇은 면 기준 (mm)", "float", {"min": 0.1, "max": 10}),
    ("출력", "pdf_printer", "PDF 프린터", "text", {}),
]
DIM_STYLES = {
    "mixed": ("혼합", "피처마다 위치 하나만 데이텀에서 재고, 크기·피치는 피처 옆에 둔다. 한쪽에 최대 단수까지만 쌓는다."),
    "baseline": ("병렬", "모든 위치를 데이텀에서 각각 잰다. 치수선이 탑처럼 쌓일 수 있다."),
    "chain": ("직렬", "첫 치수만 데이텀에서 재고, 나머지는 앞 피처에서 이어 잰다. 오차가 누적된다."),
}
PROFILE_FIELDS = [("name", "이름", "표제란 '제도' 칸이 비어 있으면 채움"), ("dept", "부서", "표제란 '작성부서' 칸이 비어 있으면 채움")]
TITLE_FROM_PROFILE = {"제도": "name", "작성부서": "dept"}


# ----------------------------------------------------------------------------- read
def _split(text):
    m = re.match(r"^(---\s*\n)(.*?)(\n---\s*\n?)(.*)$", text, re.S)
    if not m:
        return None
    return m.group(1), m.group(2), m.group(3), m.group(4)


def _comments(block):
    """key -> comment text after '#' on its line (continuation comment lines are kept with the key above)"""
    out, last = {}, None
    for line in block.splitlines():
        code = jobmod._strip_comment(line)
        cm = line[len(code):].lstrip("#").strip() if len(line) > len(code) else ""
        if code.strip() and ":" in code:
            last = code.split(":", 1)[0].strip()
            out[last] = cm
        elif last and not code.strip() and cm and line.startswith(" "):
            out[last] = (out[last] + " " + cm).strip()
    return out


def read_text(path=None):
    path = path or jobmod.ensure_prefs()
    return open(path, encoding="utf-8").read()


def state():
    """everything the settings page shows"""
    dtext = open(jobmod.DEFAULT_PREFS, encoding="utf-8").read()
    utext = read_text()
    dvals, _ = jobmod.parse_front_matter(dtext)
    uvals, body = jobmod.parse_front_matter(utext)
    dcom, ucom = _comments(_split(dtext)[1]), _comments(_split(utext)[1]) if _split(utext) else {}
    rows, known = [], set()
    for group, key, label, kind, extra in SCHEMA:
        known.add(key)
        rows.append({"group": group, "key": key, "label": label, "kind": kind, "extra": extra,
                     "value": uvals.get(key, dvals.get(key)), "default": dvals.get(key),
                     "in_file": key in uvals, "comment": ucom.get(key) or dcom.get(key, "")})
    for key in list(uvals) + [k for k in dvals if k not in uvals]:      # keys the page has no label for
        if key in known:
            continue
        known.add(key)
        v = uvals.get(key, dvals.get(key))
        rows.append({"group": "기타", "key": key, "label": key, "kind": "raw", "extra": {},
                     "value": v, "default": dvals.get(key), "in_file": key in uvals,
                     "comment": ucom.get(key) or dcom.get(key, "")})
    return {"file": os.path.realpath(jobmod.PREFS), "rows": rows, "body": body, "default_body": jobmod.parse_front_matter(dtext)[1],
            "dim_styles": DIM_STYLES, "profile": load_profile(), "profile_fields": PROFILE_FIELDS}


# ----------------------------------------------------------------------------- validate + format
def _kind(key):
    for _, k, _, kind, extra in SCHEMA:
        if k == key:
            return kind, extra
    return "raw", {}


def validate(key, value):
    """-> (python value, None) or (None, error text in Korean)"""
    kind, extra = _kind(key)
    try:
        if kind == "bool":
            if isinstance(value, str):
                value = value.strip().lower() in ("true", "yes", "on", "1", "켜기")
            return bool(value), None
        if kind in ("int", "float"):
            v = int(value) if kind == "int" else float(value)
            if "min" in extra and v < extra["min"] or "max" in extra and v > extra["max"]:
                return None, "%s~%s 사이 값이어야 합니다" % (extra.get("min"), extra.get("max"))
            return v, None
        if kind == "enum":
            if value not in extra["choices"]:
                return None, "다음 중 하나: %s" % ", ".join(extra["choices"])
            return value, None
        if kind == "sizes":
            v = value if isinstance(value, list) else [s.strip() for s in str(value).strip("[]").split(",") if s.strip()]
            v = [s.upper() for s in v]
            if not v or any(not re.fullmatch(r"A[0-4]", s) for s in v):
                return None, "A0~A4 중에서 하나 이상"
            return v, None
        if kind == "scales":
            v = value if isinstance(value, list) else parse_scales(str(value))
            v = [float(x) for x in v]
            if not v or any(x <= 0 for x in v):
                return None, "1:2, 2:1 처럼 하나 이상"
            return [int(x) if x == int(x) else x for x in v], None
        if kind == "letters":
            v = value if isinstance(value, list) else [s.strip() for s in str(value).strip("[]").split(",") if s.strip()]
            if not v or any(not re.fullmatch(r"[A-Z]", s) for s in v):
                return None, "대문자 한 글자씩 (예: A, B, C)"
            return v, None
        if kind == "raw":
            return (jobmod._value(value) if isinstance(value, str) else value), None
        # text / path / template
        v = str(value)
        if '"' in v or "\n" in v:
            return None, '큰따옴표(")와 줄바꿈은 쓸 수 없습니다'
        for m in extra.get("must", []):
            if m not in v:
                return None, "%s 가 들어가야 합니다" % m
        if extra.get("nonempty") and not v.strip():
            return None, "비워 둘 수 없습니다"
        if kind == "template" and v.lower() != "auto" and not os.path.isfile(v):
            return None, "파일이 없습니다: %s" % v
        return v, None
    except (TypeError, ValueError):
        return None, "값 형식이 맞지 않습니다"


def parse_scales(s):
    out = []
    for tok in re.split(r"[,\s]+", s.strip().strip("[]")):
        if not tok:
            continue
        if ":" in tok:
            a, b = tok.split(":")
            out.append(float(a) / float(b))
        else:
            out.append(float(tok))
    return out


def fmt(value, key=None):
    """python value -> text the parser in job.py reads back to the same value"""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return repr(value)
    if isinstance(value, list):
        return "[" + ", ".join(x if isinstance(x, str) else fmt(x) for x in value) + "]"
    s = str(value)
    kind = _kind(key)[0] if key else "raw"
    if kind == "enum" or s.lower() == "auto" or kind == "raw" and re.fullmatch(r"[A-Za-z_][\w.-]*", s) and jobmod._value(s) == s:
        return s
    return '"%s"' % s


# ----------------------------------------------------------------------------- write
def backup(reason=""):
    if not os.path.exists(jobmod.PREFS):
        return None
    os.makedirs(BACKUPS, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")[:-3]
    dst = os.path.join(BACKUPS, "preferences_%s%s.md" % (stamp, ("_" + re.sub(r"[^\w-]+", "", reason))[:24] if reason else ""))
    shutil.copyfile(jobmod.PREFS, dst)
    old = sorted(glob.glob(os.path.join(BACKUPS, "preferences_*.md")))
    for f in old[:-KEEP_BACKUPS]:
        os.remove(f)
    return dst


def backups():
    out = []
    for f in sorted(glob.glob(os.path.join(BACKUPS, "preferences_*.md")), reverse=True):
        m = re.match(r"preferences_(\d{8})-(\d{6})-\d+_?(.*)\.md$", os.path.basename(f))
        when = "%s-%s-%s %s:%s:%s" % (m.group(1)[:4], m.group(1)[4:6], m.group(1)[6:], m.group(2)[:2], m.group(2)[2:4],
                                      m.group(2)[4:]) if m else ""
        out.append({"file": os.path.basename(f), "when": when, "reason": m.group(3) if m else ""})
    return out


def _set_in_block(block, dcom, key, text):
    lines = block.split("\n")
    for i, line in enumerate(lines):
        code = jobmod._strip_comment(line)
        if code.strip() and ":" in code and code.split(":", 1)[0].strip() == key:
            head = code.split(":", 1)[0]
            tail = line[len(code):]                       # '# comment' (or empty)
            new = "%s: %s" % (head, text)
            if tail:
                new = (new.ljust(len(code)) if len(new) < len(code) else new + "   ") + tail
            lines[i] = new
            return "\n".join(lines)
    new = "%s: %s" % (key, text)
    if dcom.get(key):
        new = new.ljust(36) + "# " + dcom[key]
    while lines and not lines[-1].strip():
        lines.pop()
    lines.append(new)
    return "\n".join(lines)


def save(values=None, body=None, reason="page"):
    """values: {key: value} (validated); body: new rules text or None. Returns (backup path, errors)"""
    values = values or {}
    errors, clean = {}, {}
    for k, v in values.items():
        pv, err = validate(k, v)
        if err:
            errors[k] = err
        else:
            clean[k] = pv
    if errors:
        return None, errors
    text = read_text()
    parts = _split(text)
    if not parts:
        raise SystemExit("preferences.md has no '---' value block; fix the file by hand first: %s" % jobmod.PREFS)
    a, block, c, old_body = parts
    dcom = _comments(_split(open(jobmod.DEFAULT_PREFS, encoding="utf-8").read())[1])
    for k, v in clean.items():
        block = _set_in_block(block, dcom, k, fmt(v, k))
    new = a + block + c + (old_body if body is None else body.replace("\r\n", "\n"))
    if new == text:
        return None, {}
    check, _ = jobmod.parse_front_matter(new)                     # round trip: what the scripts will read
    for k, v in clean.items():
        if check.get(k) != v and not (isinstance(v, float) and abs(float(check.get(k, 1e9)) - v) < 1e-12):
            return None, {k: "저장 후 다시 읽은 값이 다릅니다 (%r → %r)" % (v, check.get(k))}
    b = backup(reason)
    tmp = jobmod.PREFS + ".tmp"
    open(tmp, "w", encoding="utf-8", newline="\n").write(new)
    os.replace(tmp, jobmod.PREFS)
    return b, {}


def reset(keys):
    """drop keys from the user's file so the shipped default applies"""
    text = read_text()
    a, block, c, body = _split(text)
    keep, skip = [], False
    for line in block.split("\n"):
        code = jobmod._strip_comment(line)
        if code.strip() and ":" in code:
            skip = code.split(":", 1)[0].strip() in keys
            if skip:
                continue
        elif skip and not code.strip() and line.startswith(" ") and line.strip().startswith("#"):
            continue                                              # continuation comment of a dropped key
        else:
            skip = False
        keep.append(line)
    new = a + "\n".join(keep) + c + body
    if new == text:
        return None
    b = backup("reset")
    open(jobmod.PREFS, "w", encoding="utf-8", newline="\n").write(new)
    return b


def restore(name):
    src = os.path.join(BACKUPS, os.path.basename(name))
    if not os.path.isfile(src):
        raise FileNotFoundError(name)
    jobmod.parse_front_matter(open(src, encoding="utf-8").read())
    b = backup("before-restore")
    shutil.copyfile(src, jobmod.PREFS)
    return b


# ----------------------------------------------------------------------------- export / import
def export_text():
    who = load_profile().get("name") or ""
    head = "<!-- %s v1 | exported %s%s -->\n" % (EXPORT_TAG, datetime.date.today().isoformat(), (" | " + who) if who else "")
    return head + read_text()


def import_preview(text):
    """parse a shared settings file (data only) -> per-key changes and the rules diff; nothing is written"""
    text = text.replace("\r\n", "\n").lstrip("﻿")
    text = re.sub(r"^<!--.*?-->\n", "", text, count=1, flags=re.S)
    if not _split(text):
        raise ValueError("설정 파일이 아닙니다: 맨 위에 '---'로 둘러싼 값 블록이 없습니다")
    new_vals, new_body = jobmod.parse_front_matter(text)
    cur = state()
    cur_vals = {r["key"]: r["value"] for r in cur["rows"]}
    changes = []
    for k, v in new_vals.items():
        pv, err = validate(k, v)
        if k not in cur_vals:
            changes.append({"key": k, "label": k, "old": None, "new": v, "error": err, "unknown": True})
        elif (pv if not err else v) != cur_vals[k]:
            label = next((r["label"] for r in cur["rows"] if r["key"] == k), k)
            changes.append({"key": k, "label": label, "old": cur_vals[k], "new": v, "error": err, "unknown": False})
    diff = list(difflib.unified_diff(cur["body"].splitlines(), new_body.splitlines(), "현재", "가져올 파일", lineterm="", n=1))
    return {"changes": changes, "body": new_body, "body_diff": diff,
            "body_added": sum(1 for d in diff if d.startswith("+") and not d.startswith("+++")),
            "body_removed": sum(1 for d in diff if d.startswith("-") and not d.startswith("---"))}


def import_apply(text, keys, with_body):
    prev = import_preview(text)
    vals = {c["key"]: c["new"] for c in prev["changes"] if c["key"] in keys and not c["error"]}
    return save(vals, prev["body"] if with_body else None, reason="import")


# ----------------------------------------------------------------------------- profile
def load_profile():
    try:
        return json.load(open(PROFILE, encoding="utf-8"))
    except Exception:
        return {}


def save_profile(**kw):
    p = load_profile()
    for k, v in kw.items():
        if v is None:
            continue
        v = str(v).strip()
        if '"' in v or "\n" in v or len(v) > 40:
            raise ValueError("%s: 40자 이내, 큰따옴표·줄바꿈 없이" % k)
        p[k] = v
    p["updated"] = datetime.datetime.now().isoformat(timespec="seconds")
    os.makedirs(jobmod.PREFS_DIR, exist_ok=True)
    json.dump(p, open(PROFILE, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return p


# ----------------------------------------------------------------------------- recent drawings
def jobs(limit=200, roots=None):
    out = []
    for root in (roots or jobmod.work_roots()):
        for jf in glob.glob(os.path.join(root, "*", "job.json")):
            try:
                j = json.load(open(jf, encoding="utf-8"))
            except Exception:
                continue
            w = os.path.dirname(jf)
            if os.path.normcase(str(j.get("drawing") or "")).startswith(os.path.normcase(root)):
                continue                                              # smoke-test outputs live in the temp folder
            rep = None
            try:
                rep = json.load(open(os.path.join(w, "report.json"), encoding="utf-8"))
            except Exception:
                pass
            row = {"id": os.path.basename(w), "part": j.get("part_stem") or os.path.basename(j.get("part", "")),
                   "version": j.get("version"), "created": j.get("created"), "drawing": j.get("drawing"),
                   "pdf": j.get("pdf"), "has_drawing": bool(j.get("drawing") and os.path.exists(j["drawing"])),
                   "has_pdf": bool(j.get("pdf") and os.path.exists(j["pdf"])), "checked": rep is not None,
                   "revision": bool(j.get("revision_of")), "part_path": j.get("part"),
                   # when the drawing was printed: the PDF keeps its time when outputs are moved, the records do not
                   "mtime": os.path.getmtime(j["pdf"]) if (j.get("pdf") and os.path.exists(j["pdf"])) else
                   os.path.getmtime(os.path.join(w, "report.json")) if rep else os.path.getmtime(jf)}
            row["report_mtime"] = os.path.getmtime(os.path.join(w, "report.json")) if rep else None
            row["drawing_mtime"] = os.path.getmtime(j["drawing"]) if row["has_drawing"] else None
            try:
                row["stale"] = jobmod.stale_build(w)              # build scripts changed / last build failed after the save
            except Exception:
                row["stale"] = None
            if rep:
                cov, cnc = rep.get("coverage") or {}, rep.get("cnc") or {}
                row.update({"mismatch": (rep.get("mismatch") or 0) + (rep.get("lookup_failures") or 0),
                            "layout": len(rep.get("layout_issues") or []), "missing": cov.get("missing_total", 0),
                            "waived": len(cov.get("waived") or []), "cnc": len(cnc.get("issues") or []),
                            "cnc_off": bool(cnc.get("cnc_off")),
                            "untouched": rep.get("part_untouched")})
            out.append(row)
    out.sort(key=lambda r: r["mtime"], reverse=True)
    return out[:limit]


def job_path(job_id, what):
    """resolve a path from a job record (never from the caller): what = pdf | folder | drawing"""
    if not re.fullmatch(r"[^\\/:*?\"<>|]+", job_id or "") or job_id in (".", ".."):
        raise ValueError("bad job id")
    jf = os.path.join(jobmod.find_work(job_id), "job.json")
    j = json.load(open(jf, encoding="utf-8"))
    p = {"pdf": j.get("pdf"), "drawing": j.get("drawing"), "folder": j.get("out_dir")}[what]
    if not p or not os.path.exists(p):
        raise FileNotFoundError(p or what)
    return p
