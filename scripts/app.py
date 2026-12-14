"""claudedrawing app: profile login, local settings page, environment check, recent drawings, update.

    claudedrawing login   [--name N] [--dept D] [--yes] [--path | --no-path] [--no-settings]
    claudedrawing link                                    make the skill visible to Claude Code and Codex (GPT)
    claudedrawing settings [--port P] [--no-browser]     local page on 127.0.0.1 (Ctrl+C or the page's 종료 to stop)
    claudedrawing doctor  [--json]
    claudedrawing jobs    [-n 20]
    claudedrawing get     [key]
    claudedrawing set     <key> <value>
    claudedrawing export  [file.md]
    claudedrawing import  <file.md> [--yes] [--with-rules]
    claudedrawing update                                  git pull --ff-only in the skill folder
    claudedrawing finish                                  close MY SolidWorks instance (never the user's)

`claudedrawing` is bin/claudedrawing.cmd (or bin/claudedrawing for Git Bash); `python scripts/app.py ...` works too.
The settings page binds to 127.0.0.1 only, needs the random token in its URL for every API call, checks the Host
header, writes only ~/.claude/claudedrawing/{preferences.md, profile.json, workspace.json, backups/} and the work folder
the user made for drawing from the page, and opens only paths it reads from job records. `doctor` asks `gh` about the
GitHub login (that call goes to GitHub). The 도면 그리기 tab starts Claude Code (`claude -p`, runner.py): that run talks
to Anthropic with the user's own Claude login, like Claude Code in a terminal.
"""
import argparse
import datetime
import glob
import http.server
import importlib.util
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import webbrowser

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import job as jobmod
import prefs_io as P
import runner as runmod

SKILL = jobmod.SKILL
BIN = os.path.join(SKILL, "bin")
PAGE = os.path.join(HERE, "webui.html")
SIZE_RE = re.compile(r"(?<![A-Z0-9])A([0-4])(?![0-9])", re.I)
try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass


def _run(cmd, timeout=20, cwd=None):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
                           cwd=cwd, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return r.returncode, (r.stdout or "") + (r.stderr or "")
    except (OSError, subprocess.TimeoutExpired) as ex:
        return None, str(ex)


# ----------------------------------------------------------------------------- environment facts (no SolidWorks)
def _hk(root, path, name=None):
    import winreg
    try:
        k = winreg.OpenKey(root, path)
        if name is None:
            subs, i = [], 0
            while True:
                try:
                    subs.append(winreg.EnumKey(k, i))
                except OSError:
                    return subs
                i += 1
        return winreg.QueryValueEx(k, name)[0]
    except OSError:
        return None


def solidworks_installs():
    import winreg
    out = []
    for sub in _hk(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\SolidWorks") or []:
        if not sub.upper().startswith("SOLIDWORKS 20"):
            continue
        folder = _hk(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\SolidWorks\%s\Setup" % sub, "SolidWorks Folder")
        if folder and os.path.exists(os.path.join(folder, "SLDWORKS.exe")):
            out.append({"version": sub, "exe": os.path.join(folder, "SLDWORKS.exe")})
    return sorted(out, key=lambda x: x["version"])


def templates(prefs=None):
    """drawing templates from SolidWorks' template folders (user registry), ranked like template.candidates"""
    import winreg
    prefs = prefs or jobmod.load_prefs()
    folders = []
    for sub in sorted(_hk(winreg.HKEY_CURRENT_USER, r"Software\SolidWorks") or [], reverse=True):
        if not sub.upper().startswith("SOLIDWORKS 20"):
            continue
        v = _hk(winreg.HKEY_CURRENT_USER, r"Software\SolidWorks\%s\ExtReferences" % sub, "Document Template Folders")
        for f in str(v or "").split(";"):
            f = f.strip()
            if f and os.path.isdir(f) and f not in folders:
                folders.append(f)
        if folders:
            break
    files = []
    for f in folders:
        files += glob.glob(os.path.join(f, "*.drwdot")) + glob.glob(os.path.join(f, "*", "*.drwdot"))
    kw = str(prefs.get("template_keyword") or "")
    try:
        cache = json.load(open(os.path.join(jobmod.PREFS_DIR, "templates.json"), encoding="utf-8"))
    except Exception:
        cache = {}
    out, seen = [], set()
    for f in files:
        k = os.path.normcase(os.path.abspath(f))
        if k in seen:
            continue
        seen.add(k)
        name = os.path.basename(f)
        m = SIZE_RE.search(name)
        c = cache.get(k) or cache.get(k.lower()) or {}
        out.append({"path": f, "name": name, "size": ("A" + m.group(1)) if m else None, "keyword": bool(kw and kw in name),
                    "fields": len(c.get("fields") or []), "analysed": bool(c)})
    out.sort(key=lambda t: (not t["keyword"], t["size"] is None, t["name"]))
    return {"folders": folders, "files": out}


def printers():
    try:
        import win32print
        return [p[2] for p in win32print.EnumPrinters(win32print.PRINTER_ENUM_LOCAL | win32print.PRINTER_ENUM_CONNECTIONS)]
    except Exception:
        rc, out = _run(["powershell", "-NoProfile", "-Command", "Get-Printer | Select-Object -ExpandProperty Name"], 30)
        return [l.strip() for l in out.splitlines() if l.strip()] if rc == 0 else None


def sw_processes():
    """(running SolidWorks PIDs, the session state of an instance claudedrawing started that is still running, or None).
    Looks in every work root: the terminal's temp folder and the settings page's work folder."""
    rc, out = _run(["tasklist", "/FO", "CSV", "/NH", "/FI", "IMAGENAME eq SLDWORKS.exe"])
    pids = [int(x) for x in re.findall(r'"SLDWORKS\.exe","(\d+)"', out or "", re.I)]
    found = None
    for root in jobmod.work_roots():
        try:
            st = json.load(open(os.path.join(root, "sw_session.json"), encoding="utf-8"))
        except Exception:
            continue
        st["root"] = root
        if found is None or (st.get("pid") in pids and found.get("pid") not in pids):
            found = st
    return pids, found


def git_info():
    rc, sha = _run(["git", "-C", SKILL, "rev-parse", "--short", "HEAD"])
    if rc != 0:
        return None
    _, br = _run(["git", "-C", SKILL, "rev-parse", "--abbrev-ref", "HEAD"])
    _, dirty = _run(["git", "-C", SKILL, "status", "--porcelain"])
    rc2, ab = _run(["git", "-C", SKILL, "rev-list", "--left-right", "--count", "HEAD...@{u}"])
    _, url = _run(["git", "-C", SKILL, "remote", "get-url", "origin"])
    _, when = _run(["git", "-C", SKILL, "log", "-1", "--format=%cs"])
    ahead = behind = None
    if rc2 == 0 and len(ab.split()) == 2:
        ahead, behind = map(int, ab.split())
    m = re.search(r"github\.com[:/]([^/]+/[^/.\s]+)", url or "")
    return {"sha": sha.strip(), "branch": br.strip(), "dirty": [l for l in dirty.splitlines() if l.strip()],
            "ahead": ahead, "behind": behind, "repo": m.group(1) if m else None, "date": when.strip()}


def gh_status(check_repo=None):
    if not shutil.which("gh"):
        return {"installed": False}
    rc, out = _run(["gh", "auth", "status", "--hostname", "github.com"], 20)
    m = re.search(r"account (\S+)", out) or re.search(r"as (\S+)", out)
    res = {"installed": True, "logged_in": rc == 0, "account": m.group(1) if (m and rc == 0) else None}
    if rc == 0 and check_repo:
        rc3, _ = _run(["gh", "repo", "view", check_repo, "--json", "name"], 20)
        res["repo_access"] = rc3 == 0
    return res


def on_path():
    return any(os.path.normcase(os.path.abspath(p)) == os.path.normcase(BIN) for p in os.environ.get("PATH", "").split(os.pathsep) if p) \
        or any(os.path.normcase(os.path.abspath(os.path.expandvars(p))) == os.path.normcase(BIN)
               for p in str(_user_path()[0] or "").split(";") if p)


def _user_path():
    import winreg
    try:
        k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment")
        return winreg.QueryValueEx(k, "Path")
    except OSError:
        return None, winreg.REG_EXPAND_SZ


def add_to_user_path():
    """append bin/ to the USER Path (HKCU\\Environment), keep its type, tell Windows; returns True if changed"""
    import ctypes
    import winreg
    cur, typ = _user_path()
    parts = [p for p in str(cur or "").split(";") if p]
    if any(os.path.normcase(os.path.expandvars(p).rstrip("\\")) == os.path.normcase(BIN) for p in parts):
        return False
    k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_SET_VALUE)
    winreg.SetValueEx(k, "Path", 0, typ or winreg.REG_EXPAND_SZ, ";".join(parts + [BIN]))
    ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x001A, 0, "Environment", 0x0002, 3000, ctypes.byref(ctypes.c_ulong()))
    return True


# ----------------------------------------------------------------------------- AI tools that load the skill
HOME = os.path.expanduser("~")
# (id, title, the folder where that tool looks for user skills, is the tool on this PC?)
AGENTS = (
    ("claude", "Claude Code", os.path.join(HOME, ".claude", "skills"),
     lambda: bool(shutil.which("claude")) or os.path.isdir(os.path.join(HOME, ".claude", "projects"))),
    ("codex", "Codex (GPT)", os.path.join(HOME, ".agents", "skills"),
     lambda: bool(shutil.which("codex")) or os.path.isdir(os.path.join(HOME, ".codex"))),
)


def _same(a, b):
    return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))


def agent_links():
    """per tool: installed?, where the skill must be, and whether it is there
    (state: ok = the skill folder itself or a link to it, missing, other = something else already has that name)"""
    out = []
    for aid, title, folder, present in AGENTS:
        path = os.path.join(folder, "claudedrawing")
        if os.path.isdir(path) and _same(path, SKILL):
            state = "ok"
        elif os.path.lexists(path):
            state = "other"
        else:
            state = "missing"
        out.append({"id": aid, "title": title, "installed": present(), "path": path, "state": state})
    return out


def link_agents():
    """put a junction to this skill folder where each installed tool looks; never replaces anything. Returns agent_links() rows
    with a `done` note."""
    rows = agent_links()
    target = os.path.realpath(SKILL)
    for r in rows:
        r["done"] = ""
        if not r["installed"] or r["state"] != "missing":
            continue
        os.makedirs(os.path.dirname(r["path"]), exist_ok=True)
        rc, out = _run(["cmd", "/c", "mklink", "/J", r["path"], target])
        if rc == 0 and os.path.isdir(r["path"]) and _same(r["path"], SKILL):
            r["state"], r["done"] = "ok", "연결함"
        else:
            r["done"] = "실패: " + (out or "").strip()[:200]
    return rows


def print_links(rows):
    for r in rows:
        if not r["installed"]:
            print("  %s 없음 (설치하면 '%s link'로 연결)" % (_pad(r["title"], 12), cmd_name()))
        elif r["state"] == "ok":
            print("  %s %s" % (_pad(r["title"], 12), r["done"] or "연결됨"))
        elif r["state"] == "other":
            print("  %s 연결 안 함: %s 에 다른 폴더가 있습니다" % (_pad(r["title"], 12), r["path"]))
        else:
            print("  %s %s" % (_pad(r["title"], 12), r["done"] or "연결 안 됨"))


# ----------------------------------------------------------------------------- doctor
def cmd_name():
    """how to call the app on this PC right now (the bare name only works once bin/ is on PATH)"""
    return "claudedrawing" if shutil.which("claudedrawing") or on_path() else 'python "%s"' % os.path.join(HERE, "app.py")


def doctor(network=True):
    """list of {id, title, status ok|warn|fail, detail, fix}"""
    R = []
    C = cmd_name()

    def add(i, title, status, detail="", fix=""):
        R.append({"id": i, "title": title, "status": status, "detail": detail, "fix": fix})

    v = sys.version_info
    add("python", "Python", "ok" if v >= (3, 9) else "fail", "%d.%d.%d  (%s)" % (v[0], v[1], v[2], sys.executable),
        "" if v >= (3, 9) else "Python 3.9 이상을 설치")
    missing = [n for mod, n in (("win32com", "pywin32"), ("numpy", "numpy"), ("fitz", "PyMuPDF"))
               if importlib.util.find_spec(mod) is None]
    add("packages", "Python 패키지", "fail" if missing else "ok",
        ("없음: " + ", ".join(missing)) if missing else "pywin32, numpy, PyMuPDF",
        ('python -m pip install -r "%s"' % os.path.join(SKILL, "requirements.txt")) if missing else "")
    sw = solidworks_installs()
    add("solidworks", "SolidWorks", "ok" if sw else "fail",
        ", ".join("%s" % s["version"] for s in sw) if sw else "설치를 찾지 못함 (HKLM\\SOFTWARE\\SolidWorks)",
        "" if sw else "SolidWorks를 설치해야 도면을 만들 수 있습니다")
    pids, st = sw_processes()
    mine = st and st.get("pid") in pids and st["pid"] not in st.get("foreign", [])
    if mine:
        add("session", "SolidWorks 세션", "warn", "claudedrawing이 띄운 SolidWorks(PID %d)가 아직 실행 중%s" % (
            st["pid"], "" if os.path.normcase(st["root"]) == os.path.normcase(jobmod.WORK_ROOT) else " (설정 화면에서 그리는 중일 수 있음)"),
            C + " finish")
    elif st:
        add("session", "SolidWorks 세션", "warn",
            "지난 작업이 SolidWorks를 정리하지 못하고 끝났습니다. '치수 값 입력' 옵션(도구 > 옵션 > 일반)이 꺼진 채일 수 있습니다",
            "SolidWorks 옵션 > 일반 > '치수 값 입력'을 다시 켜기")
    else:
        add("session", "SolidWorks 세션", "ok",
            ("실행 중인 SolidWorks %s는 사용자 세션이라 건드리지 않습니다" % pids) if pids else "남은 claudedrawing 인스턴스 없음",
            "")
    prefs = None
    try:
        prefs = jobmod.load_prefs()
        bad = []
        for r in P.state()["rows"]:
            if r["in_file"] and r["kind"] != "raw":
                _, err = P.validate(r["key"], r["value"])
                if err:
                    bad.append("%s: %s" % (r["label"], err))
        add("prefs", "선호 설정 파일", "warn" if bad else "ok", "; ".join(bad) if bad else os.path.realpath(jobmod.PREFS),
            (C + " settings") if bad else "")
    except SystemExit as ex:
        add("prefs", "선호 설정 파일", "fail", str(ex), "")
    except Exception as ex:
        add("prefs", "선호 설정 파일", "fail", "읽지 못함: %s" % ex, "")
    try:
        t = templates(prefs)
        tp = str((prefs or {}).get("template") or "auto")
        if tp.lower() != "auto":
            add("template", "도면 템플릿", "ok" if os.path.isfile(tp) else "fail", tp, "" if os.path.isfile(tp) else "설정에서 템플릿을 auto로 두거나 경로를 고치기")
        elif t["files"]:
            kw = [f for f in t["files"] if f["keyword"]]
            sizes = sorted({f["size"] for f in (kw or t["files"]) if f["size"]})
            want = [s for s in (prefs or {}).get("sheet_order", []) if s not in sizes]
            add("template", "도면 템플릿", "warn" if want else "ok",
                "%d개 (%s)%s%s" % (len(t["files"]), ", ".join(t["folders"]),
                                  ("; 우선 글자 '%s' %d개" % (prefs.get("template_keyword"), len(kw))) if prefs.get("template_keyword") else "",
                                  ("; 시트 %s 템플릿 없음" % ", ".join(want)) if want else ""),
                "설정의 시트 크기에서 빼거나 템플릿을 추가" if want else "")
        else:
            add("template", "도면 템플릿", "fail", "SolidWorks 템플릿 폴더에 .drwdot이 없음",
                "SolidWorks 옵션 > 파일 위치 > 문서 템플릿에 회사 템플릿 폴더를 추가")
    except Exception as ex:
        add("template", "도면 템플릿", "warn", "확인 못 함: %s" % ex, "")
    pr = printers()
    want = str((prefs or {}).get("pdf_printer") or "Microsoft Print to PDF")
    if pr is None:
        add("printer", "PDF 프린터", "warn", "프린터 목록을 읽지 못함", "")
    else:
        add("printer", "PDF 프린터", "ok" if want in pr else "fail", want if want in pr else "'%s' 없음 (있는 것: %s)" % (want, ", ".join(pr[:6])),
            "" if want in pr else "Windows 기능에서 'Microsoft Print to PDF'를 켜거나 설정의 PDF 프린터를 바꾸기")
    try:
        od = str((prefs or {}).get("output_dir") or "{part_dir}")
        base = od.split("{")[0].rstrip("\\/")
        if "{part_dir}" in od or not base:
            add("output", "저장 폴더", "ok", "파트가 있는 폴더 기준 (%s)" % od, "")
        else:
            ok = os.path.isdir(base) or os.path.isdir(os.path.dirname(base))
            add("output", "저장 폴더", "ok" if ok else "warn", od, "" if ok else "폴더가 없습니다. 설정에서 저장 폴더를 고치기")
    except Exception as ex:
        add("output", "저장 폴더", "warn", str(ex), "")
    prof = P.load_profile()
    add("profile", "프로필", "ok" if prof.get("name") else "warn",
        ("%s%s" % (prof.get("name"), (" · " + prof["dept"]) if prof.get("dept") else "")) if prof.get("name") else "이름이 없어 표제란 '제도' 칸을 채우지 않습니다",
        "" if prof.get("name") else C + " login")
    g = git_info()
    if g:
        st_ = "warn" if g["behind"] else "ok"
        add("skill", "스킬 버전", st_, "%s (%s, %s)%s%s" % (g["sha"], g["branch"], g["date"],
                                                          ("; 원격보다 %d개 뒤" % g["behind"]) if g["behind"] else "",
                                                          ("; 로컬 변경 %d개" % len(g["dirty"])) if g["dirty"] else ""),
            (C + " update") if g["behind"] else "")
    else:
        add("skill", "스킬 버전", "warn", "git 저장소가 아님 (업데이트는 수동)", "")
    if network:
        gh = gh_status(g and g["repo"])
        if not gh["installed"]:
            add("github", "GitHub", "ok", "gh(GitHub CLI) 없음. 공개 저장소라 업데이트는 git으로 됩니다", "")
        elif not gh["logged_in"]:
            add("github", "GitHub", "ok", "로그인 안 됨. 공개 저장소라 없어도 됩니다 (기여할 때만 gh auth login)", "")
        else:
            acc = gh.get("repo_access")
            add("github", "GitHub", "ok" if acc in (True, None) else "warn",
                "%s 로그인%s" % (gh["account"] or "", "" if acc is None else ("; %s 접근 %s" % (g["repo"], "가능" if acc else "불가"))),
                "" if acc in (True, None) else "저장소 주인에게 접근 권한(collaborator)을 요청")
    links = agent_links()
    have = [r for r in links if r["installed"]]
    if not have:
        add("agents", "AI 도구", "fail", "Claude Code도 Codex(GPT)도 찾지 못함",
            "irm https://claude.ai/install.ps1 | iex   또는   winget install -e --id OpenAI.Codex")
    else:
        bad = [r for r in have if r["state"] != "ok"]
        add("agents", "AI 도구", "warn" if bad else "ok",
            " · ".join("%s %s" % (r["title"], {"ok": "연결됨", "missing": "스킬 연결 안 됨", "other": "다른 폴더가 있음: " + r["path"]}[r["state"]])
                       for r in have),
            (C + " link") if any(r["state"] == "missing" for r in bad) else "")
    ws = runmod.workspace_info()
    add("workspace", "작업 폴더", "ok" if ws["path"] else "warn",
        ws["path"] or ("정한 폴더가 없어졌습니다: %s" % ws["configured"] if ws["missing"] else "설정 화면에서 그리려면 전용 폴더가 필요합니다"),
        "" if ws["path"] else "설정 화면 > 도면 그리기")
    add("command", "claudedrawing 명령", "ok" if on_path() else "warn",
        BIN if on_path() else "PATH에 없어 지금은 python으로 실행합니다. 등록하면 어디서나 'claudedrawing'으로 실행됩니다",
        "" if on_path() else C + " login --path")
    return R


def _pad(s, width):
    """left-justify by display width (Hangul counts 2)"""
    import unicodedata
    w = sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in s)
    return s + " " * max(0, width - w)


def print_doctor(rows):
    mark = {"ok": "✓", "warn": "!", "fail": "✗"}
    for r in rows:
        print(" %s %s %s" % (mark[r["status"]], _pad(r["title"], 18), r["detail"]))
        if r["fix"]:
            print("   %s → %s" % (_pad("", 18), r["fix"]))
    n = {s: sum(1 for r in rows if r["status"] == s) for s in ("ok", "warn", "fail")}
    print("\n 통과 %d · 확인 %d · 실패 %d" % (n["ok"], n["warn"], n["fail"]))
    return n


# ----------------------------------------------------------------------------- settings page (local server)
class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, port):
        super().__init__(("127.0.0.1", port), Handler)
        self.runner = runmod.Runner()
        self.token = secrets.token_urlsafe(18)
        self.last = time.monotonic()
        self.loaded = False
        self.started = time.monotonic()

    @property
    def url(self):
        return "http://127.0.0.1:%d/?t=%s" % (self.server_address[1], self.token)


class Handler(http.server.BaseHTTPRequestHandler):
    server_version = "claudedrawing"

    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8", extra=None):
        data = body if isinstance(body, bytes) else (json.dumps(body, ensure_ascii=False, default=str).encode("utf-8")
                                                     if not isinstance(body, str) else body.encode("utf-8"))
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _host_ok(self):
        port = self.server.server_address[1]
        return self.headers.get("Host", "") in ("127.0.0.1:%d" % port, "localhost:%d" % port)

    def _auth(self):
        return secrets.compare_digest(self.headers.get("X-CD-Token", ""), self.server.token)

    def do_GET(self):
        if not self._host_ok():
            return self._send(403, {"error": "host"})
        u = urllib.parse.urlparse(self.path)
        self.server.last = time.monotonic()
        if u.path == "/":
            q = urllib.parse.parse_qs(u.query)
            if not secrets.compare_digest((q.get("t") or [""])[0], self.server.token):
                return self._send(403, "<!doctype html><meta charset=utf-8><p>링크가 만료되었습니다. 터미널에서 "
                                       "<code>claudedrawing settings</code>를 다시 실행하세요.", "text/html; charset=utf-8")
            self.server.loaded = True
            page = open(PAGE, encoding="utf-8").read().replace("__CD_TOKEN__", self.server.token)
            if os.environ.get("CD_SELFTEST") == "1":            # tests/webui_test.py only: click through the page
                js = open(os.path.join(SKILL, "tests", "webui_selftest.js"), encoding="utf-8").read()
                page = page.replace("</body>", "<script>\n%s\n</script>\n</body>" % js)
            csp = ("default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; "
                   "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
            return self._send(200, page, "text/html; charset=utf-8", {"Content-Security-Policy": csp})
        if not u.path.startswith("/api/") or not self._auth():
            return self._send(403, {"error": "token"})
        try:
            return self._send(200, self.api_get(u.path[5:], urllib.parse.parse_qs(u.query)))
        except Exception as ex:
            return self._send(400, {"error": str(ex)})

    def do_POST(self):
        if not self._host_ok() or not self._auth():
            return self._send(403, {"error": "token"})
        self.server.last = time.monotonic()
        n = int(self.headers.get("Content-Length") or 0)
        if n > 2_000_000:
            return self._send(413, {"error": "too large"})
        try:
            body = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
            return self._send(200, self.api_post(urllib.parse.urlparse(self.path).path[5:], body))
        except Exception as ex:
            return self._send(400, {"error": str(ex)})

    # --------------------------------------------------------------- API
    def api_get(self, path, q):
        if path == "state":
            st = P.state()
            st["backups"] = P.backups()
            st["git"] = git_info()
            try:
                st["templates"] = templates()
            except Exception:
                st["templates"] = {"folders": [], "files": []}
            return st
        if path == "jobs":
            return {"jobs": P.jobs()}
        if path == "doctor":
            return {"rows": doctor(network=True)}
        if path == "export":
            return {"name": "claudedrawing-설정_%s.md" % datetime.date.today().strftime("%Y%m%d"), "text": P.export_text()}
        if path == "backups":
            return {"backups": P.backups()}
        if path == "ping":
            return {"ok": True}
        if path == "agent":
            return {"claude": runmod.claude_status(force="force" in q), "gpt": runmod.gpt_status(force="force" in q)}
        if path == "workspace":
            return runmod.workspace_info()
        if path == "runs":
            rn = self.server.runner
            return {"runs": [rn.summary(r) for r in rn.all()[:60]], "agents": runmod.agents_info(), "workspace": jobmod.workspace()}
        if path == "run":
            return self.server.runner.detail((q.get("id") or [""])[0])
        raise ValueError("unknown: " + path)

    def api_post(self, path, b):
        if path == "save":
            bk, errors = P.save(b.get("values") or {}, b.get("body"), reason="page")
            return {"ok": not errors, "errors": errors, "backup": os.path.basename(bk) if bk else None}
        if path == "reset":
            bk = P.reset(list(b.get("keys") or []))
            return {"ok": True, "backup": os.path.basename(bk) if bk else None}
        if path == "profile":
            return {"ok": True, "profile": P.save_profile(name=b.get("name"), dept=b.get("dept"))}
        if path == "import/preview":
            return P.import_preview(str(b.get("text") or ""))
        if path == "import/apply":
            bk, errors = P.import_apply(str(b.get("text") or ""), set(b.get("keys") or []), bool(b.get("with_body")))
            return {"ok": not errors, "errors": errors, "backup": os.path.basename(bk) if bk else None}
        if path == "restore":
            bk = P.restore(str(b.get("file") or ""))
            return {"ok": True, "backup": os.path.basename(bk)}
        if path == "open":
            if b.get("what") == "workspace":
                p = jobmod.workspace()
            elif b.get("what") == "run":
                p = os.path.dirname(self.server.runner._path(str(b.get("id") or "")))
            else:
                p = P.job_path(str(b.get("id") or ""), str(b.get("what") or ""))
            if not p or not os.path.exists(p):
                raise FileNotFoundError(p or "없음")
            return runmod.open_path(p)
        if path == "agent/login":
            switch = bool(b.get("switch"))
            if switch and self.server.runner.busy():
                raise ValueError("도면 작업이 진행 중이거나 대기 중입니다. 작업이 끝난 뒤에 계정을 바꾸세요.")
            if b.get("agent") == "gpt":
                runmod.gpt_login(switch)
            else:
                runmod.claude_login(switch, b.get("email"))
            return {"ok": True}
        if path == "pick":
            kind = "part" if b.get("kind") == "part" else "folder"
            ws = runmod.workspace_info()
            got = runmod.pick(kind, ws.get("last_part_dir") if kind == "part" else None)
            if kind == "part" and got:
                runmod.remember("last_part_dir", os.path.dirname(got[0]))
            return {"paths": got}
        if path == "workspace/check":
            return runmod.check_folder(b.get("path"))
        if path == "workspace/set":
            return {"ok": True, "path": runmod.set_workspace(b.get("path")), "info": runmod.workspace_info()}
        if path == "runs/new":
            parts = [runmod.check_part(x) for x in (b.get("parts") or [])]
            if not parts:
                raise ValueError("파트를 고르세요")
            agent = "gpt" if b.get("agent") == "gpt" else "claude"
            if not runmod.agent_status(agent).get("logged_in"):
                raise ValueError("%s에 먼저 로그인하세요" % runmod.AGENT_NAMES[agent])
            runs = [self.server.runner.enqueue("draw", x, b.get("model"), b.get("effort"), b.get("note"), agent=agent) for x in parts]
            runmod.remember("last_agent", agent)
            runmod.remember("last_part_dir", os.path.dirname(parts[-1]))
            return {"ok": True, "ids": [r["id"] for r in runs]}
        if path == "runs/stop":
            r = self.server.runner.cancel(str(b.get("id") or ""))
            return {"ok": True, "status": r and r.get("status")}
        if path == "runs/answer":
            r = self.server.runner.answer(str(b.get("id") or ""), b.get("answers") or [], b.get("note") or "")
            return {"ok": True, "id": r["id"]}
        if path == "runs/continue":
            r = self.server.runner.resume(str(b.get("id") or ""))
            return {"ok": True, "id": r["id"]}
        if path == "quit":
            if self.server.runner.busy() and not b.get("force"):
                return {"ok": False, "busy": True}
            threading.Thread(target=self.server.shutdown, daemon=True).start()
            return {"ok": True}
        raise ValueError("unknown: " + path)


def _on_console_close(srv):
    """closing this console window (or logging off) used to end the process with no clean-up. Windows gives a
    handler ~5 s: stop the drawing and close my SolidWorks the normal way. The job object (runner.KillJob) ends
    the agent even if this does not finish; recover() at the next start closes what is left."""
    if os.name != "nt":
        return
    import ctypes
    HANDLER = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_uint)

    def handler(kind):
        if kind in (2, 5, 6):                                 # CTRL_CLOSE / CTRL_LOGOFF / CTRL_SHUTDOWN
            try:
                srv.runner.shutdown()
            except Exception:
                pass
            return 1
        return 0                                              # Ctrl+C: KeyboardInterrupt as before
    srv._console_handler = HANDLER(handler)                   # keep a reference: ctypes callbacks must stay alive
    ctypes.windll.kernel32.SetConsoleCtrlHandler(srv._console_handler, True)


def serve(port=0, browser=True, idle=300):
    srv = Server(port)
    print("설정 화면: %s" % srv.url)
    print("(이 PC에서만 열립니다. 닫으려면 페이지의 '종료' 또는 Ctrl+C)", flush=True)

    srv.runner.start()

    def watchdog():
        while True:
            time.sleep(5)
            if srv.runner.busy():                            # a drawing is running or waiting: keep serving
                srv.last = time.monotonic()
                continue
            quiet = time.monotonic() - srv.last
            if (srv.loaded and quiet > idle) or (not srv.loaded and quiet > 900):
                print("페이지가 닫혀 설정 화면을 끝냅니다.", flush=True)
                srv.shutdown()
                return
    threading.Thread(target=watchdog, daemon=True).start()
    _on_console_close(srv)
    if browser:
        webbrowser.open(srv.url)
    try:
        srv.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        srv.runner.shutdown()
        srv.server_close()
    print("설정 화면을 닫았습니다.")


# ----------------------------------------------------------------------------- login
def _ask(prompt, default="", interactive=True):
    if not interactive:
        return default
    try:
        a = input("%s%s: " % (prompt, (" [%s]" % default) if default else "")).strip()
    except EOFError:
        return default
    return a or default


def _yes(prompt, default=True, interactive=True):
    if not interactive:
        return default
    a = _ask(prompt + (" (Y/n)" if default else " (y/N)"), "", interactive).lower()
    return default if not a else a in ("y", "yes", "예", "ㅇ", "응")


def login(a):
    inter = sys.stdin.isatty() and not a.yes
    prof = P.load_profile()
    print("claudedrawing 시작 설정\n")
    print("1/5 프로필 (이 PC에만 저장: %s)" % P.PROFILE)
    name = a.name if a.name is not None else _ask("  이름 (표제란 '제도')", prof.get("name", ""), inter)
    dept = a.dept if a.dept is not None else _ask("  부서 (표제란 '작성부서')", prof.get("dept", ""), inter)
    P.save_profile(name=name, dept=dept)
    print("  저장: %s%s\n" % (name or "(이름 없음)", (" · " + dept) if dept else ""))

    print("2/5 GitHub (선택: 공개 저장소라 로그인 없이 받고 업데이트할 수 있습니다)")
    g = git_info()
    gh = gh_status(g and g["repo"])
    if not gh["installed"]:
        print("  gh(GitHub CLI)가 없습니다. 필요 없습니다. 업데이트는 git으로 합니다.")
    elif not gh["logged_in"]:
        print("  GitHub에 로그인되어 있지 않습니다. 쓰는 데는 필요 없습니다(이슈·PR을 보낼 때만).")
        if inter and _yes("  지금 'gh auth login'을 실행할까요?", False, inter):
            subprocess.call(["gh", "auth", "login", "--hostname", "github.com", "--git-protocol", "https", "--web"])
            gh = gh_status(g and g["repo"])
        else:
            print("  건너뜀")
    if gh.get("logged_in"):
        acc = gh.get("repo_access")
        print("  %s 로그인%s" % (gh["account"], "" if acc is None else ("; %s 접근 %s" % (g["repo"], "가능" if acc else "불가 → 저장소 주인에게 권한 요청"))))
    print()

    print("3/5 환경 점검")
    rows = doctor(network=False)
    print_doctor([r for r in rows if r["id"] not in ("profile", "command", "agents")])
    print()

    print("4/5 AI 도구에 스킬 연결 (Claude Code: ~\\.claude\\skills, Codex: ~\\.agents\\skills)")
    print_links(link_agents())
    print()

    print("5/5 'claudedrawing' 명령 등록")
    if on_path():
        print("  이미 PATH에 있습니다: %s" % BIN)
    else:
        do = a.path if a.path is not None else _yes("  사용자 PATH에 %s 를 추가할까요?" % BIN, True, inter)
        if do and add_to_user_path():
            print("  추가했습니다. 새 터미널부터 'claudedrawing'으로 실행됩니다.")
        else:
            print("  추가하지 않았습니다. 대신: python \"%s\" <명령>" % os.path.join(HERE, "app.py"))
    print()
    if not a.no_settings and _yes("설정 화면을 열까요?", True, inter):
        serve()
    else:
        print("설정 화면: %s settings" % cmd_name())


# ----------------------------------------------------------------------------- other commands
def cmd_jobs(n):
    rows = P.jobs(n)
    if not rows:
        print("아직 만든 도면이 없습니다 (%s)" % jobmod.WORK_ROOT)
        return
    print("%s %3s  %-16s %s" % (_pad("파트", 44), "v", "날짜", "검사 (불일치/배치/누락 · CNC)"))
    for r in rows:
        when = datetime.datetime.fromtimestamp(r["mtime"]).strftime("%Y-%m-%d %H:%M")
        chk = ("%d/%d/%d · CNC %s%s" % (r["mismatch"], r["layout"], r["missing"], "끔" if r.get("cnc_off") else r["cnc"],
                                         "" if r["untouched"] else " · 파트 변경!")
               if r["checked"] else "검사 전")
        print("%s %3s  %-16s %s%s" % (_pad(r["part"][:30], 44), r["version"], when, chk, "" if r["has_pdf"] else "  (PDF 없음)"))


def main(argv=None):
    ap = argparse.ArgumentParser(prog="claudedrawing", description="claudedrawing 설정·점검 도구")
    sp = ap.add_subparsers(dest="cmd")
    p = sp.add_parser("login", help="프로필, GitHub, 환경 점검, 명령 등록")
    p.add_argument("--name")
    p.add_argument("--dept")
    p.add_argument("--yes", action="store_true", help="묻지 않고 기본값으로")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--path", dest="path", action="store_true", default=None)
    g.add_argument("--no-path", dest="path", action="store_false")
    p.add_argument("--no-settings", action="store_true")
    sp.add_parser("link", help="Claude Code·Codex(GPT)가 이 스킬을 찾도록 연결")
    p = sp.add_parser("settings", help="설정 화면 (로컬 웹 페이지)")
    p.add_argument("--port", type=int, default=0)
    p.add_argument("--no-browser", action="store_true")
    p = sp.add_parser("doctor", help="환경 점검")
    p.add_argument("--json", action="store_true")
    p = sp.add_parser("jobs", help="최근 도면")
    p.add_argument("-n", type=int, default=20)
    p = sp.add_parser("get", help="설정 값 보기")
    p.add_argument("key", nargs="?")
    p = sp.add_parser("set", help="설정 값 바꾸기")
    p.add_argument("key")
    p.add_argument("value")
    p = sp.add_parser("export", help="설정 파일 내보내기")
    p.add_argument("file", nargs="?")
    p = sp.add_parser("import", help="설정 파일 가져오기")
    p.add_argument("file")
    p.add_argument("--yes", action="store_true")
    p.add_argument("--with-rules", action="store_true", help="문장 규칙도 바꾸기")
    sp.add_parser("update", help="스킬 업데이트 (git pull)")
    sp.add_parser("finish", help="claudedrawing이 띄운 SolidWorks만 닫기")
    a = ap.parse_args(argv)

    if a.cmd == "login":
        return login(a)
    if a.cmd == "link":
        rows = link_agents()
        print_links(rows)
        return 1 if any(r["installed"] and r["state"] != "ok" for r in rows) or not any(r["installed"] for r in rows) else 0
    if a.cmd == "settings":
        return serve(a.port, not a.no_browser)
    if a.cmd == "doctor":
        rows = doctor()
        if a.json:
            print(json.dumps(rows, ensure_ascii=False, indent=1))
            return
        n = print_doctor(rows)
        return 1 if n["fail"] else 0
    if a.cmd == "jobs":
        return cmd_jobs(a.n)
    if a.cmd == "get":
        st = P.state()
        for r in st["rows"]:
            if a.key in (None, r["key"]):
                print("%-24s %-28s %s" % (r["key"], P.fmt(r["value"], r["key"]),
                                          "" if r["value"] == r["default"] else "(기본값 %s)" % P.fmt(r["default"], r["key"])))
        return
    if a.cmd == "set":
        bk, err = P.save({a.key: a.value}, reason="cli")
        if err:
            print("저장하지 않음:", err[a.key])
            return 1
        print("저장했습니다: %s = %s%s" % (a.key, P.fmt(jobmod.load_prefs().get(a.key), a.key), ("  (백업 %s)" % os.path.basename(bk)) if bk else "  (변경 없음)"))
        return
    if a.cmd == "export":
        f = a.file or "claudedrawing-설정_%s.md" % datetime.date.today().strftime("%Y%m%d")
        if os.path.exists(f):
            print("이미 있는 파일이라 덮어쓰지 않습니다:", f)
            return 1
        open(f, "w", encoding="utf-8", newline="\n").write(P.export_text())
        print("내보냈습니다:", os.path.abspath(f), "(프로필 이름·부서는 들어가지 않음)")
        return
    if a.cmd == "import":
        text = open(a.file, encoding="utf-8").read()
        pv = P.import_preview(text)
        ok = [c for c in pv["changes"] if not c["error"]]
        for c in pv["changes"]:
            print(" %s %-24s %s → %s%s" % ("✗" if c["error"] else "•", c["label"], P.fmt(c["old"], c["key"]) if c["old"] is not None else "-",
                                         c["new"], ("   (%s)" % c["error"]) if c["error"] else ""))
        if pv["body_diff"]:
            print(" 문장 규칙: +%d줄 −%d줄%s" % (pv["body_added"], pv["body_removed"], "" if a.with_rules else " (바꾸려면 --with-rules)"))
        if not ok and not (a.with_rules and pv["body_diff"]):
            print("바꿀 것이 없습니다.")
            return
        if not (a.yes or _yes("적용할까요?", False, sys.stdin.isatty())):
            print("적용하지 않았습니다.")
            return
        bk, err = P.import_apply(text, {c["key"] for c in ok}, a.with_rules)
        print("적용했습니다." if not err else ("오류: %s" % err), ("백업: %s" % os.path.basename(bk)) if bk else "")
        return
    if a.cmd == "update":
        g = git_info()
        if not g:
            print("스킬 폴더가 git 저장소가 아닙니다:", SKILL)
            return 1
        if g["dirty"]:
            print("스킬 폴더에 커밋하지 않은 변경이 있어 업데이트하지 않습니다:\n  " + "\n  ".join(g["dirty"]))
            return 1
        rc, out = _run(["git", "-C", SKILL, "pull", "--ff-only"], 120)
        print(out.strip())
        if rc == 0:
            _, log = _run(["git", "-C", SKILL, "log", "--oneline", "%s..HEAD" % g["sha"]])
            print(("새 변경:\n" + log.strip()) if log.strip() else "이미 최신입니다.")
            print("(선호 설정 %s 은 건드리지 않습니다)" % jobmod.PREFS)
        return rc
    if a.cmd == "finish":
        import swconn
        swconn.finish()
        return
    ap.print_help()


if __name__ == "__main__":
    sys.exit(main() or 0)
