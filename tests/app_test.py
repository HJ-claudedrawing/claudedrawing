"""Tests for the settings app (no SolidWorks): preferences round trip, backups, export/import, the local server's
token/Host checks and API. Runs in a throw-away home folder, so the real preferences are never touched.

    python tests/app_test.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL = os.path.dirname(HERE)

if os.environ.get("CD_APP_TEST_CHILD") != "1":
    home = tempfile.mkdtemp(prefix="cd_app_test_")
    env = dict(os.environ, USERPROFILE=home, HOME=home, CD_APP_TEST_CHILD="1", PYTHONUTF8="1")
    rc = subprocess.call([sys.executable, os.path.abspath(__file__)], env=env)
    shutil.rmtree(home, ignore_errors=True)
    sys.exit(rc)

sys.path.insert(0, os.path.join(SKILL, "scripts"))
import threading
import urllib.error
import urllib.request

import job as J
import prefs_io as P
import app as A

assert os.path.normcase(J.PREFS).startswith(os.path.normcase(os.environ["USERPROFILE"])), J.PREFS
ok = fail = 0


def check(name, cond, info=""):
    global ok, fail
    if cond:
        ok += 1
        print("  ok  ", name)
    else:
        fail += 1
        print("  FAIL", name, info)


# ----------------------------------------------------------------------------- preferences file
print("preferences")
st = P.state()
check("first run copies the defaults", os.path.exists(J.PREFS))
keys = {r["key"] for r in st["rows"]}
dflt, _ = J.parse_front_matter(open(J.DEFAULT_PREFS, encoding="utf-8").read())
check("every default key has a row", set(dflt) <= keys, set(dflt) - keys)
check("every schema key exists in the defaults", {k for _, k, *_ in P.SCHEMA} <= set(dflt), {k for _, k, *_ in P.SCHEMA} - set(dflt))
before = open(J.PREFS, encoding="utf-8").read()
b, err = P.save({"dim_style": "chain", "max_stack": 4, "scales": "1:1, 1:2, 2:1", "sheet_order": ["A2", "A1"],
                 "qty_format": "{n}- ", "datum_symbols": False, "min_tool_radius_mm": "0.8"})
check("save ok + backup", b and not err and os.path.exists(b), err)
v = J.load_prefs()
check("values read back by job.py", (v["dim_style"], v["max_stack"], v["scales"], v["sheet_order"], v["qty_format"], v["datum_symbols"],
                                     v["min_tool_radius_mm"]) == ("chain", 4, [1, 0.5, 2], ["A2", "A1"], "{n}- ", False, 0.8), v)
after = open(J.PREFS, encoding="utf-8").read()
check("comments kept", "# 수량 표기" in after and "# mixed에서 한쪽에 쌓는" in after)
check("rules body untouched", after.split("\n---", 2)[-1] == before.split("\n---", 2)[-1])
check("backup holds the previous file", open(b, encoding="utf-8").read() == before)
for k, bad in (("max_stack", 50), ("dim_style", "ordinate"), ("pcd_format", "PCD {d}"), ("sheet_order", ["B5"]),
               ("output_dir", 'a"b'), ("scales", "0:1"), ("template", r"C:\nope\x.drwdot"), ("text_height_mm", "abc"),
               ("depth_prefix", "  "), ("word_thru", "")):
    _, e = P.save({k: bad})
    check("rejects %s=%r" % (k, bad), k in e, e)
check("rejected values leave the file alone", open(J.PREFS, encoding="utf-8").read() == after)
_, err = P.save({"dim_style": "chain"})
check("same value -> no write", not err and len(P.backups()) == 1)
P.save(body=P.state()["body"] + "\n- 테스트 규칙 한 줄\n")
check("rules body saved", "- 테스트 규칙 한 줄" in J.load_prefs()["_body"])
P.reset(["dim_style"])
check("reset drops the key -> default", J.load_prefs()["dim_style"] == dflt["dim_style"] and "dim_style:" not in P.read_text().split("\n---")[0])
P.save({"thin_face_mm": 1.2})
check("missing key appended with the default comment", "thin_face_mm: 1.2" in P.read_text() and J.load_prefs()["thin_face_mm"] == 1.2)

# ----------------------------------------------------------------------------- export / import / restore
print("export / import / restore")
exp = P.export_text()
check("export carries the tag and the file", exp.startswith("<!-- %s" % P.EXPORT_TAG) and "dim_style" not in exp.split("---")[0])
other = exp.replace("max_stack: 4", "max_stack: 2").replace("word_thru: \"관통\"", "word_thru: \"THRU\"") + "\n- 동료 규칙\n"
other = other.replace("pdf_printer:", "unknown_key: 7\npdf_printer:")
snap0 = P.read_text()
pv = P.import_preview(other)
ch = {c["key"]: c for c in pv["changes"]}
check("preview lists changed keys only", set(ch) == {"max_stack", "word_thru", "unknown_key"}, set(ch))
check("preview marks unknown keys", ch["unknown_key"]["unknown"])
check("preview rules diff", "+- 동료 규칙" in pv["body_diff"] and pv["body_removed"] == 0, pv["body_diff"])
check("preview writes nothing", P.read_text() == snap0)
b, err = P.import_apply(other, {"max_stack"}, with_body=False)
v = J.load_prefs()
check("apply only the chosen keys", v["max_stack"] == 2 and v["word_thru"] == "관통" and "unknown_key" not in v and "동료 규칙" not in v["_body"])
P.import_apply(other, set(), with_body=True)
check("apply rules body", "동료 규칙" in J.load_prefs()["_body"])
try:
    P.import_preview("그냥 글")
    check("rejects a non-settings file", False)
except ValueError:
    check("rejects a non-settings file", True)
last = P.backups()[0]["file"]
snap = open(os.path.join(P.BACKUPS, last), encoding="utf-8").read()
P.restore(last)
check("restore brings the backup back", P.read_text() == snap)

# ----------------------------------------------------------------------------- profile
print("profile")
P.save_profile(name="홍길동", dept="기구설계")
check("profile saved", P.load_profile()["name"] == "홍길동" and P.load_profile()["dept"] == "기구설계")
try:
    P.save_profile(name='a"b')
    check("profile rejects quotes", False)
except ValueError:
    check("profile rejects quotes", True)
check("export has no profile values", "기구설계" not in P.export_text().split("-->")[1])

# ----------------------------------------------------------------------------- server
print("server")
srv = A.Server(0)
th = threading.Thread(target=srv.serve_forever, daemon=True)
th.start()
base = "http://127.0.0.1:%d" % srv.server_address[1]


def req(path, body=None, token=True, host=None):
    h = {}
    if token:
        h["X-CD-Token"] = srv.token
    if host:
        h["Host"] = host
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        h["Content-Type"] = "application/json"
    r = urllib.request.Request(base + path, data=data, headers=h, method="POST" if body is not None else "GET")
    try:
        with urllib.request.urlopen(r, timeout=60) as f:
            return f.status, f.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8")


check("page needs the token", req("/", token=False)[0] == 403)
code, page = req("/?t=" + srv.token, token=False)
check("page with token", code == 200 and srv.token in page and "claudedrawing" in page)
check("API needs the token header", req("/api/state", token=False)[0] == 403)
check("API checks the Host header", req("/api/state", host="evil.example:%d" % srv.server_address[1])[0] == 403)
check("POST needs the token", req("/api/save", {"values": {"max_stack": 5}}, token=False)[0] == 403 and J.load_prefs()["max_stack"] != 5)
code, body = req("/api/state")
s = json.loads(body)
check("state", code == 200 and s["rows"] and "body" in s and "templates" in s, code)
code, body = req("/api/save", {"values": {"max_stack": 5, "dim_style": "baseline"}, "body": None})
check("save via API", code == 200 and json.loads(body)["ok"] and J.load_prefs()["max_stack"] == 5 and J.load_prefs()["dim_style"] == "baseline", body)
code, body = req("/api/save", {"values": {"max_stack": 0}})
check("API returns field errors", code == 200 and "max_stack" in json.loads(body)["errors"])
code, body = req("/api/profile", {"name": "김철수", "dept": ""})
check("profile via API", code == 200 and P.load_profile()["name"] == "김철수")
code, body = req("/api/export")
check("export via API", code == 200 and json.loads(body)["text"].startswith("<!--"))
code, body = req("/api/import/preview", {"text": other})
check("import preview via API", code == 200 and "changes" in json.loads(body))
code, body = req("/api/jobs")
check("jobs via API", code == 200 and isinstance(json.loads(body)["jobs"], list))
code, body = req("/api/open", {"id": "..\\..\\Windows", "what": "folder"})
check("open refuses paths outside job records", code == 400)
code, body = req("/api/open", {"id": "no_such_job", "what": "pdf"})
check("open refuses unknown jobs", code == 400)
code, body = req("/api/backups")
check("backups via API", code == 200 and json.loads(body)["backups"])
code, body = req("/api/nope")
check("unknown API -> 400", code == 400)
req("/api/quit", {})
th.join(10)
check("quit stops the server", not th.is_alive())

print("\n%d ok, %d failed" % (ok, fail))
sys.exit(1 if fail else 0)
