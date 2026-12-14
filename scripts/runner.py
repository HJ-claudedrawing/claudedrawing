"""Draw from the settings page: a dedicated work folder, a queue that runs one drawing at a time, and headless
agent runs whose progress the page shows: Claude Code (`claude -p`) or Codex for GPT (`codex exec`).

Decided with the user (2026-12-07):
  - the user makes a dedicated work folder first; inside it the agent may do anything (runguard.py), nothing outside
  - the agent never stops to ask: it draws to the end, collects its questions in questions.json, and the page shows
    them; answering resumes the same session and makes the next version
  - one run at a time, the rest wait in a queue
  - before a run the page says how long it may take and that it uses the signed-in Claude plan; after it, the time,
    tokens and plan usage are recorded; a run that hits the usage limit can be continued
  - Claude first; GPT (Codex CLI, ChatGPT sign-in) added 2026-12-09 with the same folder, queue, questions and guard

Work folder layout:
    <ws>/.claudedrawing-workspace.json   marker (the folder is ours)
    <ws>/tmp/                            TEMP of every run: job folders (tmp/claudedrawing/<drawing>), SolidWorks state
    <ws>/runs/<id>/run.json              one record per run (status, times, usage, activity)
    <ws>/runs/<id>/events.jsonl          the raw stream-json of the run
    <ws>/runs/<id>/questions.json        what the agent wants to ask (SKILL.md section 6)
    <ws>/runs/<id>/settings.json         the permission hook given to the run
"""
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import job as jobmod  # noqa: E402

SKILL = jobmod.SKILL
HOME = os.path.expanduser("~")
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
MODELS = [{"id": "claude-opus-5-5", "label": "Opus 5.5"}]
EFFORTS = ["high", "xhigh", "max"]             # Claude Code --effort
GPT_EFFORTS = ["medium", "high", "xhigh"]      # Codex model_reasoning_effort (the Codex app calls xhigh "Extra high")
EFFORT_LABELS = {"gpt": {"xhigh": "extra high"}}
AGENT_GUIDE = {"claude": "agent-claude.md", "gpt": "agent-codex.md"}   # references/: what differs per agent
DEFAULT = {"model": "claude-opus-5-5", "effort": "xhigh"}
GPT_FALLBACK = [{"id": "gpt-6.2-sol", "label": "GPT-6.2-Sol"}]
AGENT_NAMES = {"claude": "Claude", "gpt": "GPT"}
ACTIVE = ("queued", "running")
# a step counts only when python actually runs that script (not `wc -l finalize.py` or `grep ... build.py`)
STEPS = [("survey", "조사"), ("probe", "빌드"), ("cycle", "빌드"), ("build", "빌드"), ("revise", "수정"), ("finalize", "검사"), ("swconn", "정리"), ("app", "정리")]
# python [-B] [-X utf8] [-u] then the script, bare or quoted (a quoted path may contain spaces)
STEP_RE = re.compile(r"\bpython[\w.]*(?:\.exe)?[\"']?\s+(?:-[A-Za-z]+(?:\s+(?![-'\"])[\w.=]+(?=\s))?\s+)*"
                     r"(?:'[^']*?|\"[^\"]*?|[^\s\"';|&]*?)\b(survey|probe|cycle|build|revise|finalize|swconn|app)\.py[\"']?"
                     r"(?=(\s+finish)?)", re.I)


def step_of(cmd):
    """the step label for a command, or None"""
    for m in STEP_RE.finditer(cmd.replace("\\", "/")):
        name = m.group(1).lower()
        if name in ("swconn", "app") and not m.group(2):
            continue
        return dict(STEPS)[name]
    return None
KEEP_ACTIVITY = 400


def now():
    return time.time()


def _run(cmd, timeout=30, env=None, cwd=None):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
                           env=env, cwd=cwd, creationflags=NOWIN)
        return r.returncode, (r.stdout or "") + (r.stderr or "")
    except (OSError, subprocess.TimeoutExpired) as ex:
        return None, str(ex)


# ----------------------------------------------------------------------------- Claude Code
def agent_cmd():
    """argv prefix that starts Claude Code; tests point CLAUDEDRAWING_AGENT_CMD at a fake"""
    fake = os.environ.get("CLAUDEDRAWING_AGENT_CMD")
    if fake:
        return [sys.executable, fake]
    exe = shutil.which("claude") or os.path.join(HOME, ".local", "bin", "claude.exe")
    return [exe] if os.path.exists(exe) else None


_auth = {"t": 0, "v": None}


def claude_status(force=False):
    """{installed, logged_in, method, plan, email} from `claude auth status` (cached 20 s)"""
    if not force and _auth["v"] and now() - _auth["t"] < 20:
        return _auth["v"]
    cmd = agent_cmd()
    if not cmd:
        v = {"installed": False, "logged_in": False}
    else:
        rc, out = _run(cmd + ["auth", "status"], 30, env=child_env_base())
        try:
            j = json.loads(out[out.index("{"):out.rindex("}") + 1])
        except ValueError:
            j = {}
        v = {"installed": True, "logged_in": bool(j.get("loggedIn")), "method": j.get("authMethod"),
             "plan": j.get("subscriptionType") or j.get("planTier"), "email": j.get("email"),
             "error": None if j else (out or "").strip()[:300]}
    _auth.update(t=now(), v=v)
    return v


def claude_login(switch=False, email=None):
    """open a console window running `claude auth login` (the browser sign-in); the page never sees a password.
    switch: sign in with another account (the new sign-in replaces the current one; email pre-fills the page)"""
    cmd = agent_cmd()
    if not cmd:
        raise RuntimeError("Claude Code가 설치되어 있지 않습니다")
    email = str(email or "").strip()
    if email and not re.fullmatch(r"[^@\s\"]+@[^@\s\"]+\.[^@\s\"]+", email):
        raise ValueError("이메일 주소가 올바르지 않습니다: %s" % email)
    _auth["v"] = None
    login = cmd + ["auth", "login"] + (["--email", email] if email else [])
    if switch:
        _switch_console("Claude Code", login, cmd + ["auth", "status"])
    else:
        subprocess.Popen(["cmd", "/k"] + login, creationflags=subprocess.CREATE_NEW_CONSOLE, env=child_env_base())


SWITCH = r'''
import json, subprocess, sys
name, login, status = sys.argv[1], json.loads(sys.argv[2]), json.loads(sys.argv[3])
print("%s: 다른 계정으로 로그인합니다." % name)
print()
print("- 브라우저가 열리면 새 계정으로 로그인하고 승인하세요.")
print("- 브라우저에 지금 계정이 로그인되어 있으면, 아래에 나오는 로그인 주소를 복사해")
print("  시크릿 창(Ctrl+Shift+N)에 붙여 넣고 새 계정으로 로그인하세요.")
print("- 새 계정은 이 PC의 %s 전체(터미널에서 쓰는 것 포함)에 적용됩니다." % name)
print(flush=True)
subprocess.call(login)
print()
print("지금 로그인된 계정:", flush=True)
subprocess.call(status)
input("\n끝났습니다. Enter를 누르면 창이 닫힙니다.")
'''


def _switch_console(name, login, status):
    """a console window that explains the account switch, signs in, then shows the account now in use"""
    subprocess.Popen([sys.executable, "-c", SWITCH, name, json.dumps(login), json.dumps(status)],
                     creationflags=subprocess.CREATE_NEW_CONSOLE, env=child_env_base())


def child_env_base():
    """this process's environment without the markers of an enclosing Claude Code session"""
    drop = ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SSE_PORT", "CLAUDE_CODE_SESSION_ID", "CLAUDE_AGENT_SDK_VERSION",
            "CLAUDE_CODE_EXECPATH")
    return {k: v for k, v in os.environ.items() if k not in drop and not k.startswith("CLAUDE_CODE_REMOTE")}


# ----------------------------------------------------------------------------- Codex (GPT)
def codex_cmd():
    """argv prefix that starts the Codex CLI; tests point CLAUDEDRAWING_CODEX_CMD at a fake"""
    fake = os.environ.get("CLAUDEDRAWING_CODEX_CMD")
    if fake:
        return [sys.executable, fake]
    exe = shutil.which("codex")
    return [exe] if exe else None


_gauth = {"t": 0, "v": None}
_gmodels = {"t": 0, "v": None}


def gpt_status(force=False):
    """{installed, logged_in, method, plan} from `codex login status` (cached 20 s). The plan comes from the last run's
    rate-limit record (Codex does not print it here)."""
    if not force and _gauth["v"] and now() - _gauth["t"] < 20:
        return _gauth["v"]
    cmd = codex_cmd()
    if not cmd:
        v = {"installed": False, "logged_in": False}
    else:
        rc, out = _run(cmd + ["login", "status"], 30, env=child_env_base())
        txt = (out or "").strip()
        logged = rc == 0 and bool(re.search(r"logged in", txt, re.I)) and not re.search(r"not logged in", txt, re.I)
        method = "ChatGPT" if re.search(r"chatgpt", txt, re.I) else ("API key" if re.search(r"api key", txt, re.I) else None)
        v = {"installed": True, "logged_in": logged, "method": method, "plan": _cfg().get("gpt_plan"),
             "email": _codex_email() if logged else None,
             "error": None if logged or rc is not None else txt[:300]}
    _gauth.update(t=now(), v=v)
    return v


def gpt_login(switch=False):
    """open a console window running `codex login` (ChatGPT sign-in in the browser); switch: another account"""
    cmd = codex_cmd()
    if not cmd:
        raise RuntimeError("Codex CLI가 설치되어 있지 않습니다")
    _gauth["v"] = None
    if switch:
        _switch_console("Codex(GPT)", cmd + ["login"], cmd + ["login", "status"])
    else:
        subprocess.Popen(["cmd", "/k"] + cmd + ["login"], creationflags=subprocess.CREATE_NEW_CONSOLE, env=child_env_base())


def _codex_email():
    """the signed-in ChatGPT account's email, read from Codex's own auth.json (the id token's email claim)"""
    if os.environ.get("CLAUDEDRAWING_CODEX_CMD"):
        return None
    try:
        import base64
        home = os.environ.get("CODEX_HOME") or os.path.join(HOME, ".codex")
        tok = json.load(open(os.path.join(home, "auth.json"), encoding="utf-8"))["tokens"]["id_token"].split(".")[1]
        return json.loads(base64.urlsafe_b64decode(tok + "=" * (-len(tok) % 4))).get("email")
    except Exception:
        return None


def gpt_models():
    """the GPT models this Codex offers (`codex debug models`, shown ones that take our efforts), cached 10 min"""
    if _gmodels["v"] and now() - _gmodels["t"] < 600:
        return _gmodels["v"]
    out_list = []
    cmd = codex_cmd()
    if cmd:
        rc, out = _run(cmd + ["debug", "models"], 30, env=child_env_base())
        try:
            j = json.loads(out[out.index("{"):out.rindex("}") + 1])
            ms = j.get("models", []) if isinstance(j, dict) else j
            for m in ms:
                levels = [x.get("effort") if isinstance(x, dict) else x for x in (m.get("supported_reasoning_levels") or [])]
                if m.get("visibility", "list") == "list" and m.get("slug") and all(e in levels for e in GPT_EFFORTS):
                    out_list.append({"id": m["slug"], "label": m.get("display_name") or m["slug"]})
        except (ValueError, AttributeError, TypeError):
            pass
    _gmodels.update(t=now(), v=out_list or GPT_FALLBACK)
    return _gmodels["v"]


def agents_info():
    """what the page offers per AI: models, efforts, default"""
    g = gpt_models()
    return {"claude": {"label": "Claude", "models": MODELS, "efforts": EFFORTS, "default": DEFAULT},
            "gpt": {"label": "GPT", "models": g, "efforts": GPT_EFFORTS, "effort_labels": EFFORT_LABELS["gpt"],
                    "default": {"model": g[0]["id"], "effort": "xhigh"}}}


def effort_label(agent, effort):
    return EFFORT_LABELS.get(agent or "claude", {}).get(effort, effort)


def agent_status(agent, force=False):
    return gpt_status(force) if agent == "gpt" else claude_status(force)


def model_label(agent, model):
    for m in agents_info().get(agent or "claude", {}).get("models", []):
        if m["id"] == model:
            return m["label"]
    return model


def codex_home():
    return os.environ.get("CODEX_HOME") or os.path.join(HOME, ".codex")


def codex_rate(thread_id):
    """plan usage of a Codex run from its session file (the token_count events carry rate_limits)"""
    if not thread_id or not re.fullmatch(r"[\w-]+", thread_id):
        return None
    import glob
    files = glob.glob(os.path.join(codex_home(), "sessions", "*", "*", "*", "rollout-*%s.jsonl" % thread_id))
    if not files:
        return None
    try:
        with open(files[0], "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 600000))
            lines = f.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return None
    for line in reversed(lines):
        if '"rate_limits"' not in line:
            continue
        try:
            rl = (json.loads(line).get("payload") or {}).get("rate_limits")
        except ValueError:
            continue
        if not rl:
            continue
        wins = {}
        for key in ("primary", "secondary"):
            w = rl.get(key)
            if not w or w.get("used_percent") is None:
                continue
            m = w.get("window_minutes")
            name = {300: "five_hour", 10080: "seven_day"}.get(m, "%dm" % (m or 0))
            wins[name] = {"used": float(w["used_percent"]) / 100, "resets": w.get("resets_at"), "minutes": m}
        return {"status": "rejected" if rl.get("rate_limit_reached_type") else "allowed", "type": rl.get("rate_limit_reached_type"),
                "windows": wins, "plan": rl.get("plan_type")}
    return None


def _short(p):
    """8.3 path without spaces (Codex starts hook commands through a shell that mangles a quoted program name)"""
    if " " not in p:
        return p
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(1024)
        if ctypes.windll.kernel32.GetShortPathNameW(p, buf, 1024) and " " not in buf.value:
            return buf.value
    except Exception:
        pass
    return None


def guard_command(for_codex=False):
    exe, script = sys.executable, os.path.join(HERE, "runguard.py")
    if not for_codex:
        return '"%s" "%s"' % (exe.replace("\\", "/"), script.replace("\\", "/"))
    e, s = _short(exe), _short(script)
    if not e:
        raise RuntimeError("python 경로에 공백이 있어 Codex 안전장치를 걸 수 없습니다: %s" % exe)
    return "%s %s" % (e.replace("\\", "/"), (s or '"%s"' % script).replace("\\", "/"))


PS_WRAP = re.compile(r'^"?[^"]*?powershell(?:\.exe)?"?\s+(?:-\w+\s+)*-Command\s+(.*)$', re.I | re.S)


def unwrap_ps(cmd):
    """the command Codex ran, without its `powershell.exe -Command '...'` wrapper"""
    m = PS_WRAP.match(cmd or "")
    if not m:
        return cmd
    s = m.group(1).strip()
    if len(s) >= 2 and s[0] == s[-1] == "'":
        return s[1:-1].replace("''", "'")
    if len(s) >= 2 and s[0] == s[-1] == '"':
        return s[1:-1]
    return s


# ----------------------------------------------------------------------------- work folder
def _nc(p):
    return os.path.normcase(os.path.abspath(p)).rstrip("\\/")


def forbidden_dirs():
    out = {HOME, os.path.join(HOME, "Desktop"), os.path.join(HOME, "Documents"), os.path.join(HOME, "Downloads"),
           os.path.join(HOME, "OneDrive"), os.environ.get("SystemRoot", r"C:\Windows"),
           os.environ.get("ProgramFiles", r"C:\Program Files"), os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")}
    return {_nc(p) for p in out if p}


def check_folder(path):
    """can `path` be the work folder? {ok, path, state new|empty|ours, error, suggest}"""
    path = os.path.abspath(os.path.expandvars(os.path.expanduser(str(path or "").strip().strip('"'))))
    res = {"ok": False, "path": path, "state": None, "error": None, "suggest": None}
    n = _nc(path)
    if not str(path).strip() or len(n) <= 3:
        res["error"] = "드라이브 맨 위 폴더는 쓸 수 없습니다. 그 안에 새 폴더를 만드세요."
    elif n in forbidden_dirs():
        res["error"] = "이 폴더는 다른 파일이 많아 작업 폴더로 쓰지 않습니다. 그 안에 새 폴더를 만드세요."
        res["suggest"] = os.path.join(path, "claudedrawing")
    elif any(n == _nc(r) or n.startswith(_nc(r) + os.sep) or _nc(r).startswith(n + os.sep)
             for r in (SKILL, jobmod.PREFS_DIR, os.path.join(HOME, ".claude"))):
        res["error"] = "스킬·설정 폴더(또는 그 위 폴더)는 작업 폴더로 쓸 수 없습니다."
    elif os.path.isfile(path):
        res["error"] = "파일입니다. 폴더를 고르세요."
    elif os.path.isdir(path):
        if os.path.isfile(os.path.join(path, jobmod.WS_MARK)):
            res.update(ok=True, state="ours")
        elif not os.listdir(path):
            res.update(ok=True, state="empty")
        else:
            res["error"] = "비어 있지 않은 폴더입니다. 전용 폴더여야 하므로 안에 새 폴더를 만듭니다."
            res["suggest"] = os.path.join(path, "claudedrawing")
            k = 2
            while os.path.exists(res["suggest"]) and not os.path.isfile(os.path.join(res["suggest"], jobmod.WS_MARK)):
                res["suggest"] = os.path.join(path, "claudedrawing_%d" % k)
                k += 1
    elif not os.path.isdir(os.path.dirname(path)):
        res["error"] = "상위 폴더가 없습니다: %s" % os.path.dirname(path)
    else:
        res.update(ok=True, state="new")
    return res


def set_workspace(path):
    c = check_folder(path)
    if not c["ok"]:
        raise ValueError(c["error"])
    p = c["path"]
    os.makedirs(os.path.join(p, "tmp"), exist_ok=True)
    os.makedirs(os.path.join(p, "runs"), exist_ok=True)
    mark = os.path.join(p, jobmod.WS_MARK)
    if not os.path.exists(mark):
        json.dump({"what": "claudedrawing 작업 폴더. 설정 화면에서 시작한 도면 작업의 파일이 여기에 생깁니다.",
                   "created": datetime.datetime.now().isoformat(timespec="seconds")},
                  open(mark, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    cfg = _cfg()
    cfg["path"] = p
    _save_cfg(cfg)
    return p


def _cfg():
    try:
        return json.load(open(jobmod.WORKSPACE_FILE, encoding="utf-8"))
    except Exception:
        return {}


def _save_cfg(cfg):
    os.makedirs(jobmod.PREFS_DIR, exist_ok=True)
    json.dump(cfg, open(jobmod.WORKSPACE_FILE, "w", encoding="utf-8"), ensure_ascii=False, indent=1)


def remember(key, value):
    cfg = _cfg()
    cfg[key] = value
    _save_cfg(cfg)


def default_folder():
    base = os.path.join(HOME, "Documents")
    return os.path.join(base if os.path.isdir(base) else HOME, "claudedrawing")


def workspace_info():
    ws = jobmod.workspace()
    cfg = _cfg()
    return {"path": ws, "configured": cfg.get("path"), "missing": bool(cfg.get("path") and not ws),
            "default": default_folder(), "last_part_dir": cfg.get("last_part_dir"), "last_agent": cfg.get("last_agent")}


# ----------------------------------------------------------------------------- native pickers
PICK = r'''
import sys, tkinter as tk
from tkinter import filedialog
sys.stdout.reconfigure(encoding="utf-8")
r = tk.Tk(); r.withdraw(); r.attributes("-topmost", True); r.update()
kind, init = sys.argv[1], (sys.argv[2] if len(sys.argv) > 2 else "") or None
if kind == "part":
    ps = filedialog.askopenfilenames(parent=r, title="도면을 그릴 파트 (여러 개 고르면 차례로 그립니다)", initialdir=init,
                                     filetypes=[("SolidWorks 파트", "*.sldprt *.SLDPRT"), ("모든 파일", "*.*")])
    print("\n".join(ps))
else:
    print(filedialog.askdirectory(parent=r, title="claudedrawing 작업 폴더 (새 폴더를 만들어 고르세요)", initialdir=init, mustexist=False))
r.destroy()
'''


def pick(kind, initial=None):
    """Windows file/folder dialog on this PC (the browser cannot tell the server a real path)"""
    rc, out = _run([sys.executable, "-c", PICK, "part" if kind == "part" else "folder", initial or ""], 900)
    return [os.path.normpath(l.strip()) for l in (out or "").splitlines() if l.strip() and not l.startswith("Traceback")]


# ----------------------------------------------------------------------------- open a folder or file in front
def _explorer_windows():
    """[(hwnd, folder path)] of the open File Explorer windows"""
    import pythoncom
    import win32com.client
    pythoncom.CoInitialize()        # the page's request threads have no COM apartment of their own
    try:
        out = []
        for w in win32com.client.Dispatch("Shell.Application").Windows():
            try:
                if os.path.basename(str(w.FullName)).lower() == "explorer.exe":
                    out.append((int(w.HWND), str(w.Document.Folder.Self.Path)))
            except Exception:
                pass
        return out
    finally:
        pythoncom.CoUninitialize()


def _same(a, b):
    return os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(b))


def _to_front(hwnd):
    """bring a window in front of the browser. Windows refuses SetForegroundWindow from a background process
    (this server), so borrow the foreground thread's input queue for the call; returns True when it worked"""
    import ctypes
    u = ctypes.windll.user32
    if u.IsIconic(hwnd):
        u.ShowWindow(hwnd, 9)                               # SW_RESTORE
    fg = u.GetForegroundWindow()
    if fg == hwnd:
        return True
    me, other = ctypes.windll.kernel32.GetCurrentThreadId(), u.GetWindowThreadProcessId(fg, None)
    attached = bool(other and other != me and u.AttachThreadInput(me, other, True))
    try:
        u.BringWindowToTop(hwnd)
        u.SetForegroundWindow(hwnd)
    finally:
        if attached:
            u.AttachThreadInput(me, other, False)
    if u.GetForegroundWindow() != hwnd:                     # last resort: flash it in the taskbar at least
        u.SetWindowPos(hwnd, -1, 0, 0, 0, 0, 0x0003)        # HWND_TOPMOST, no move/size
        u.SetWindowPos(hwnd, -2, 0, 0, 0, 0, 0x0003)        # back to normal, now above the browser
    return u.GetForegroundWindow() == hwnd


def open_path(p):
    """show a folder (reusing its Explorer window if one is open) or open a file, in front of the browser"""
    p = os.path.normpath(p)
    if not os.path.isdir(p):
        os.startfile(p)                                     # a file opens in its own app, which takes the front
        return {"ok": True}
    try:
        for h, f in _explorer_windows():
            if _same(f, p):
                return {"ok": True, "front": _to_front(h), "reused": True}
        before = {h for h, _ in _explorer_windows()}
    except Exception:
        before = None
    os.startfile(p)
    if before is None:
        return {"ok": True}
    for _ in range(40):                                     # the new window takes ~0.3-2 s to appear
        time.sleep(0.1)
        try:
            new = [h for h, f in _explorer_windows() if h not in before and _same(f, p)]
        except Exception:
            break
        if new:
            return {"ok": True, "front": _to_front(new[0])}
    return {"ok": True}


def check_part(p):
    p = os.path.abspath(str(p or "").strip().strip('"'))
    if not p.lower().endswith(".sldprt"):
        raise ValueError("SolidWorks 파트(.SLDPRT)만 그릴 수 있습니다: %s" % p)
    if not os.path.isfile(p):
        raise ValueError("파일이 없습니다: %s" % p)
    return p


# ----------------------------------------------------------------------------- processes (Windows)
def proc_table():
    """[(pid, parent pid, exe name)] of every process (Toolhelp snapshot; no extra packages)"""
    import ctypes
    from ctypes import wintypes

    class PE(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                    ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                    ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD),
                    ("szExeFile", ctypes.c_wchar * 260)]
    k = ctypes.windll.kernel32
    k.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    k.Process32FirstW.argtypes = k.Process32NextW.argtypes = [ctypes.c_void_p, ctypes.POINTER(PE)]
    k.CloseHandle.argtypes = [ctypes.c_void_p]
    h = k.CreateToolhelp32Snapshot(2, 0)
    pe = PE()
    pe.dwSize = ctypes.sizeof(PE)
    out = []
    if k.Process32FirstW(h, ctypes.byref(pe)):
        while True:
            out.append((pe.th32ProcessID, pe.th32ParentProcessID, pe.szExeFile))
            if not k.Process32NextW(h, ctypes.byref(pe)):
                break
    k.CloseHandle(h)
    return out


def descendants(pid, table=None):
    table = table or proc_table()
    kids, todo = [], [pid]
    while todo:
        p = todo.pop()
        for c, par, name in table:
            if par == p and c != p and all(c != k[0] for k in kids):
                kids.append((c, name))
                todo.append(c)
    return kids


def alive(pid, name=None):
    for p, _, n in proc_table():
        if p == pid:
            return name is None or n.lower() == name.lower()
    return False


def kill(pid):
    _run(["taskkill", "/PID", str(pid), "/F"], 20)


# ----------------------------------------------------------------------------- prompts
def _rel(p):
    return p.replace("\\", "/")


def prompt_gpt(ws):
    return ["",
            "이 실행의 도구 규칙 (Codex):",
            "- 명령은 PowerShell에서 실행된다. 변수 대입($x = ...), 스크립트 블록({ }), 파일을 쓰는 cmdlet, 명령 치환은 막혀 있다. "
            "그런 일은 작업 폴더 안에 python 스크립트를 써서 python으로 실행한다.",
            "- 파일은 apply_patch로 작업 폴더 안에만 만든다. build.py 같은 빌드 스크립트도 작업 폴더의 job 폴더(survey.py가 만든 곳)에 쓴다.",
            "- 하위 에이전트, 웹, 사용자에게 묻는 도구는 쓰지 않는다."]


def prompt_draw(run, ws):
    s = ["claudedrawing 스킬로 이 파트의 가공 도면을 그려라.",
         "파트: %s" % run["part"],
         "파트 파일은 절대 수정하지 않는다.",
         "스킬 위치: %s (SKILL.md를 먼저 끝까지 읽고 그대로 따른다. 그다음 에이전트 안내 references/%s를 읽는다. "
         "다른 에이전트의 안내 파일은 읽지 않는다. 그 밖의 문서는 SKILL.md '읽을 문서' 목록대로, 필요할 때만 읽는다)" % (_rel(SKILL), AGENT_GUIDE[run.get("agent") or "claude"])]
    if run.get("note"):
        s.append("사용자 추가 지시: %s" % run["note"])
    s += ["",
          "이 실행은 claudedrawing 설정 화면에서 시작한 백그라운드 실행이다. SKILL.md '6. 백그라운드 실행'을 따른다.",
          "- 사용자에게 묻지 않는다. 검사가 0 / 0 / 0이 될 때까지 끝까지 그린다.",
          "- 물어야 할 것(얇은 면, 모르는 값, 판단이 갈리는 것)은 질문 파일에 모은다: %s" % _rel(os.path.join(run["dir"], "questions.json")),
          "- 파일은 작업 폴더(%s) 안에만 쓴다. 명령은 python 스크립트와 읽기 명령만 쓴다." % _rel(ws),
          "- 단, 완성 도면(SLDDRW·PDF)은 스킬 스크립트가 job.json의 out_dir(설정의 저장 폴더)에 저장한다. 이것은 허용된 동작이다. "
          "out_dir·drawing·pdf 경로나 템플릿 캐시 위치를 바꾸지 않는다.",
          "- 끝나면 내 SolidWorks를 닫는다(swconn.py finish 또는 --keep-sw 없이 finalize).",
          "- 마지막 응답은 SKILL.md 3절 보고를 짧게 쓴다."]
    if run.get("agent") == "gpt":
        s += prompt_gpt(ws)
    return "\n".join(s)


def prompt_answer(run, parent, ws):
    lines = ["설정 화면에서 사용자가 질문에 답했다."]
    qs = {q.get("id"): q for q in (parent.get("questions") or [])}
    for a in run.get("answers") or []:
        q = qs.get(a.get("id")) or {}
        lines.append("- %s %s: %s" % (a.get("id"), q.get("topic") or q.get("text", "")[:60], a.get("answer")))
    if run.get("note"):
        lines.append("추가 메모: %s" % run["note"])
    lines += ["",
              "이 답을 반영해 도면을 고쳐 새 버전으로 만든다 (survey.py로 새 job을 만들고 이전 job의 build.py·views.py·waivers.json을 가져와 고친다). "
              "이전 버전 파일은 덮어쓰지 않는다.",
              "'모델 수정 필요'라는 답은 도면 숫자를 바꾸지 말고 보고에 남긴다.",
              "아직 남은 질문이나 새 질문만 이 실행의 질문 파일에 적는다: %s" % _rel(os.path.join(run["dir"], "questions.json")),
              "작업 폴더: %s. SKILL.md 6절 규칙 그대로. 끝나면 내 SolidWorks를 닫고 짧게 보고한다." % _rel(ws)]
    return "\n".join(lines)


def prompt_continue(run, parent, ws):
    why = {"stopped": "사용자가 중지했다", "limit": "사용량 한도에 걸렸다", "failed": "오류로 끝났다",
           "interrupted": "설정 화면이 닫혀 중단됐다",
           "nodraw": "도면을 만들지 않고 끝났다",
           "issues": "검사가 0 / 0 / 0이 되기 전에 끝났다(%s)" % ", ".join((parent.get("check") or {}).get("why") or [])}.get(
        parent.get("status"), "중간에 멈췄다")
    return "\n".join([
        "이전 실행이 끝나기 전에 멈췄다(%s). 이어서 끝까지 그려라." % why,
        "먼저 지금 상태를 확인한다: 마지막 job 폴더와 그 report.json, 이미 만든 SLDDRW/PDF. 내 SolidWorks는 닫혀 있다(get_sw가 새로 띄운다).",
        "질문 파일: %s (이전 실행의 질문 파일 %s 에 적은 것이 있으면 옮겨 적는다)." % (
            _rel(os.path.join(run["dir"], "questions.json")), _rel(os.path.join(parent["dir"], "questions.json"))),
        "작업 폴더: %s. SKILL.md 6절 규칙 그대로. 끝나면 내 SolidWorks를 닫고 짧게 보고한다." % _rel(ws)])


# ----------------------------------------------------------------------------- the agent dies with this process
class KillJob:
    """A Windows job object that ends the agent's whole process tree when this settings-page process ends in any way.
    Closing the page's console window ran no clean-up: an agent once kept drawing headless for 8 more minutes and its
    SolidWorks stayed for two days (2026-12-09). My SolidWorks breaks away from the job (swconn) and is closed the
    normal way by shutdown() / recover(), so toggle 10 is restored."""

    def __init__(self):
        self.h = None
        if os.name != "nt":
            return
        import ctypes
        from ctypes import wintypes

        class BASIC(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                        ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                        ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD)]

        class IO(ctypes.Structure):
            _fields_ = [(n, ctypes.c_uint64) for n in ("r", "w", "o", "rb", "wb", "ob")]

        class EXT(ctypes.Structure):
            _fields_ = [("Basic", BASIC), ("Io", IO), ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                        ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateJobObjectW.restype = wintypes.HANDLE
        k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        h = k32.CreateJobObjectW(None, None)
        if not h:
            return
        info = EXT()
        info.Basic.LimitFlags = 0x2000 | 0x800                # KILL_ON_JOB_CLOSE | BREAKAWAY_OK
        if not k32.SetInformationJobObject(h, 9, ctypes.byref(info), ctypes.sizeof(info)):
            k32.CloseHandle(h)
            return
        self.h, self.k32 = h, k32

    def add(self, popen):
        """put a started process (and so everything it starts later) in the job; False when Windows refused"""
        if not self.h:
            return False
        try:
            return bool(self.k32.AssignProcessToJobObject(self.h, int(popen._handle)))
        except Exception:
            return False


# ----------------------------------------------------------------------------- the queue
class Runner:
    def __init__(self):
        self.lock = threading.RLock()
        self.proc = None
        self.cur = None                 # the running run (dict, saved to run.json every few seconds)
        self.stopping = False
        self.closed = threading.Event()
        self.thread = None
        self._saved = 0
        self.job = KillJob()

    # ----------------------------------------------------------------- records
    @staticmethod
    def runs_dir(ws=None):
        ws = ws or jobmod.workspace()
        return os.path.join(ws, "runs") if ws else None

    def _path(self, rid, ws=None):
        if not re.fullmatch(r"[\w.\-]+", rid or ""):
            raise ValueError("bad run id")
        return os.path.join(self.runs_dir(ws), rid, "run.json")

    def load(self, rid):
        with self.lock:
            if self.cur and self.cur["id"] == rid:
                return self.cur
        return json.load(open(self._path(rid), encoding="utf-8"))

    def save(self, run):
        os.makedirs(run["dir"], exist_ok=True)
        tmp = os.path.join(run["dir"], "run.json.tmp")
        json.dump(run, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        os.replace(tmp, os.path.join(run["dir"], "run.json"))

    def all(self):
        d = self.runs_dir()
        out = []
        if not d or not os.path.isdir(d):
            return out
        for name in os.listdir(d):
            try:
                out.append(self.load(name))
            except Exception:
                continue
        out.sort(key=lambda r: r.get("created") or 0, reverse=True)
        return out

    def busy(self):
        with self.lock:
            return bool(self.cur) or any(r.get("status") in ACTIVE for r in self.all())

    # ----------------------------------------------------------------- queueing
    def enqueue(self, kind, part, model=None, effort=None, note="", parent=None, answers=None, agent="claude"):
        ws = jobmod.workspace()
        if not ws:
            raise ValueError("작업 폴더를 먼저 정하세요")
        info = agents_info().get(agent)
        if not info:
            raise ValueError("AI: %s" % agent)
        model = model or info["default"]["model"]
        effort = effort or info["default"]["effort"]
        if model not in [m["id"] for m in info["models"]]:
            raise ValueError("모델: %s" % model)
        if effort not in info["efforts"] and parent and agent == "gpt" and effort == "max":
            effort = "xhigh"                # a run started before GPT had its own effort list
        if effort not in info["efforts"]:
            raise ValueError("effort: %s" % effort)
        note = str(note or "").strip()[:2000]
        stem = re.sub(r"[^\w.-]+", "_", os.path.splitext(os.path.basename(part))[0])[:60]
        base = datetime.datetime.now().strftime("%Y%m%d-%H%M%S") + "_" + stem
        rid, k = base, 2
        while os.path.exists(os.path.join(self.runs_dir(ws), rid)):
            rid, k = "%s_%d" % (base, k), k + 1
        run = {"id": rid, "kind": kind, "part": part, "part_stem": os.path.splitext(os.path.basename(part))[0],
               "agent": agent, "model": model, "effort": effort, "note": note, "parent": parent, "answers": answers or [],
               "status": "queued", "created": now(), "started": None, "ended": None, "session_id": None,
               "dir": os.path.join(self.runs_dir(ws), rid), "step": "대기", "steps": [], "activity": [],
               "tools": 0, "denied": 0, "rate": None, "result": None, "questions": [], "error": None, "jobs": []}
        with self.lock:
            self.save(run)
        self.kick()
        return run

    def answer(self, rid, answers, note=""):
        parent = self.load(rid)
        if parent.get("status") != "questions" or parent.get("answered_by"):
            raise ValueError("답할 질문이 없는 실행입니다")
        ans = [{"id": str(a.get("id")), "answer": str(a.get("answer") or "").strip()[:1000]} for a in answers or []]
        ans = [a for a in ans if a["answer"]]
        if not ans and not str(note or "").strip():
            raise ValueError("답을 하나 이상 적으세요")
        run = self.enqueue("answer", parent["part"], parent["model"], parent["effort"], note, parent=rid, answers=ans,
                           agent=parent.get("agent") or "claude")
        parent["answered_by"] = run["id"]
        with self.lock:
            self.save(parent)
        return run

    def resume(self, rid):
        parent = self.load(rid)
        if parent.get("status") not in ("stopped", "limit", "failed", "interrupted", "nodraw", "issues") or parent.get("continued_by"):
            raise ValueError("이어서 할 실행이 아닙니다 (%s)" % parent.get("status"))
        run = self.enqueue("continue", parent["part"], parent["model"], parent["effort"], "", parent=rid,
                           agent=parent.get("agent") or "claude")
        parent["continued_by"] = run["id"]
        with self.lock:
            self.save(parent)
        return run

    def cancel(self, rid):
        with self.lock:
            run = self.load(rid)
            if run.get("status") == "queued":
                run["status"], run["ended"] = "cancelled", now()
                self.save(run)
                return run
        if self.cur and self.cur["id"] == rid:
            return self.stop()
        raise ValueError("대기 중이거나 실행 중인 것만 멈출 수 있습니다")

    # ----------------------------------------------------------------- the loop
    def start(self):
        self.recover()
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()

    def kick(self):
        pass                                                      # the loop polls every second

    def _loop(self):
        while not self.closed.is_set():
            try:
                with self.lock:
                    if self.proc is None and jobmod.workspace():
                        q = [r for r in self.all() if r.get("status") == "queued"]
                        if q:
                            self._launch(min(q, key=lambda r: r["created"]))
            except Exception as ex:                               # a broken record must not stop the queue
                print("[runner] %s" % ex, flush=True)
            self.closed.wait(1.0)

    def _launch(self, run):
        ws = jobmod.workspace()
        agent = run.get("agent") or "claude"
        gpt = agent == "gpt"
        cmd = codex_cmd() if gpt else agent_cmd()
        parent = self.load(run["parent"]) if run.get("parent") else None
        run.update(status="running", started=now(), step="시작", error=None)
        if not cmd:
            return self._fail(run, "Codex CLI를 찾지 못했습니다" if gpt else "Claude Code를 찾지 못했습니다")
        st = agent_status(agent, force=True)
        if not st.get("logged_in"):
            return self._fail(run, "%s에 로그인되어 있지 않습니다" % AGENT_NAMES[agent])
        tmp = os.path.join(ws, "tmp")
        os.makedirs(tmp, exist_ok=True)
        os.makedirs(run["dir"], exist_ok=True)
        try:
            guard = guard_command(for_codex=gpt)
        except RuntimeError as ex:
            return self._fail(run, str(ex))
        sp = os.path.join(run["dir"], "settings.json")
        if gpt:
            json.dump({"codex_hook": guard}, open(sp, "w", encoding="utf-8"), indent=1)
        else:
            settings = {"hooks": {"PreToolUse": [{"matcher": "*", "hooks": [{"type": "command", "timeout": 30, "command": guard}]}]}}
            json.dump(settings, open(sp, "w", encoding="utf-8"), indent=1)
        if run["kind"] == "answer" and parent and parent.get("session_id"):
            prompt, resume = prompt_answer(run, parent, ws), parent["session_id"]
        elif run["kind"] == "continue" and parent and parent.get("session_id"):
            prompt, resume = prompt_continue(run, parent, ws), parent["session_id"]
        else:
            prompt, resume = prompt_draw(run, ws), None
            if run["kind"] == "answer" and parent:
                prompt += "\n\n" + prompt_answer(run, parent, ws)
        if gpt:
            # no Codex sandbox: SolidWorks (COM, its registry and AppData) does not run inside it. The guard hook is the
            # fence, as for Claude; runner checks that it really ran (Codex lets tools through when a hook fails).
            hook = "hooks.PreToolUse=[{hooks=[{type='command',command='%s',timeout=30}]}]" % guard.replace("'", "")
            argv = cmd + ["exec", "--json", "--skip-git-repo-check", "--dangerously-bypass-approvals-and-sandbox",
                          "--dangerously-bypass-hook-trust", "-m", run["model"], "-c", 'model_reasoning_effort="%s"' % run["effort"],
                          "-c", hook, "-c", 'web_search="disabled"']
            if resume:
                argv += ["resume", resume, "-"]
                run["session_id"] = resume
            else:
                argv += ["-"]
                run["session_id"] = None                              # Codex names the thread (thread.started)
        else:
            argv = cmd + ["-p", "--output-format", "stream-json", "--verbose", "--model", run["model"], "--effort", run["effort"],
                          "--permission-mode", "dontAsk", "--settings", sp, "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',
                          "--no-chrome", "--name", "claudedrawing " + run["part_stem"]]
            if resume:
                argv += ["--resume", resume]
                run["session_id"] = resume
            else:
                run["session_id"] = str(uuid.uuid4())
                argv += ["--session-id", run["session_id"]]
        env = child_env_base()
        env.update(TEMP=tmp, TMP=tmp, PYTHONUTF8="1", CLAUDEDRAWING_BACKGROUND="1", CLAUDEDRAWING_WORKSPACE=ws,
                   CLAUDEDRAWING_RUN_DIR=run["dir"], CLAUDEDRAWING_AGENT=agent)
        open(os.path.join(run["dir"], "prompt.txt"), "w", encoding="utf-8").write(prompt)
        try:
            p = subprocess.Popen(argv, cwd=ws, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 creationflags=NOWIN)
        except OSError as ex:
            return self._fail(run, "%s를 실행하지 못했습니다: %s" % ("Codex CLI" if gpt else "Claude Code", ex))
        try:
            p.stdin.write(prompt.encode("utf-8"))
            p.stdin.close()
        except OSError:
            pass
        run["pid"] = p.pid
        run["in_job"] = self.job.add(p)                           # it ends with this process, whatever ends it
        self.proc, self.cur, self.stopping = p, run, False
        self._act("info", "시작: %s · %s · %s" % (AGENT_NAMES[agent], model_label(agent, run["model"]), effort_label(agent, run["effort"])))
        self.save(run)
        threading.Thread(target=self._stderr, args=(p, run), daemon=True).start()
        threading.Thread(target=self._reader, args=(p, run), daemon=True).start()

    def _fail(self, run, msg):
        run.update(status="failed", ended=now(), error=msg)
        self.save(run)

    DENIED_RE = re.compile(r"blocked by PreToolUse hook:\s*(.*?)(?:\.\s*Command:|$)")

    def _stderr(self, p, run):
        """keep stderr; Codex reports a tool the guard refused only here"""
        with open(os.path.join(run["dir"], "stderr.log"), "ab") as f:
            for line in p.stderr:
                f.write(line)
                f.flush()
                if b"PreToolUse hook" in line and run.get("agent") == "gpt":
                    m = self.DENIED_RE.search(line.decode("utf-8", "replace"))
                    with self.lock:
                        if self.cur is run:
                            run["denied"] += 1
                            self._act("denied", (m.group(1) if m else line.decode("utf-8", "replace")).strip())

    # ----------------------------------------------------------------- reading the stream
    def _act(self, kind, text):
        run = self.cur
        run["activity"].append({"t": now(), "k": kind, "s": str(text)[:600]})
        del run["activity"][:-KEEP_ACTIVITY]

    def _step(self, label):
        run = self.cur
        if run["step"] != label:
            run["step"] = label
            run["steps"].append({"t": now(), "s": label})

    def _reader(self, p, run):
        names = {}
        last_cmd = {}
        gpt = run.get("agent") == "gpt"
        cx = {"tools": 0, "usage": {}, "last": "", "completed": False, "failed": None, "rate_t": 0, "cmds": {}}
        with open(os.path.join(run["dir"], "events.jsonl"), "ab") as raw:
            for line in p.stdout:
                raw.write(line)
                raw.flush()
                try:
                    e = json.loads(line.decode("utf-8", "replace"))
                except ValueError:
                    continue
                with self.lock:
                    try:
                        if gpt:
                            self._event_codex(e, cx)
                        else:
                            self._event(e, names, last_cmd)
                    except Exception as ex:
                        self._act("info", "이벤트를 읽지 못함: %s" % ex)
                    if now() - self._saved > 2:
                        self._saved = now()
                        self.save(run)
        p.wait()
        if gpt:
            with self.lock:
                self._codex_rate(run, cx, force=True)
        self._done(p, run)

    # ----------------------------------------------------------------- Codex events (codex exec --json)
    def _event_codex(self, e, cx):
        run = self.cur
        t = e.get("type")
        if t == "thread.started":
            run["session_id"] = e.get("thread_id") or run["session_id"]
        elif t in ("item.started", "item.completed"):
            it = e.get("item") or {}
            k = it.get("type")
            if k == "command_execution":
                cmd = unwrap_ps(str(it.get("command") or ""))
                if t == "item.started":
                    self._tool_started(cx)
                    if run["step"] == "시작" and "SKILL.md" in cmd:
                        self._step("스킬 읽기")
                    label = step_of(cmd)
                    if label:
                        self._step(label)
                    self._act("cmd", cmd)
                else:
                    out = str(it.get("aggregated_output") or "")
                    if step_of(cmd) in ("검사", "수정") and ("finalize" in cmd or "finish" in cmd) and out.strip():
                        tail = [l for l in out.splitlines() if l.strip()][-14:]
                        run["checks"] = "\n".join(tail)
                        self._act("check", "\n".join(tail))
            elif k == "file_change":
                if t == "item.started":
                    self._tool_started(cx)
                else:
                    for ch in it.get("changes") or []:
                        self._act("file", "%s %s" % ({"add": "쓰기", "update": "고치기", "delete": "지우기"}.get(ch.get("kind"), ch.get("kind")),
                                                     ch.get("path")))
            elif k == "mcp_tool_call" and t == "item.started":
                self._tool_started(cx, must_guard=False)
                self._guard_broken("MCP 도구가 안전장치를 거치지 않고 시작됐습니다")
            elif k == "web_search" and t == "item.started":
                run["tools"] += 1
                self._act("tool", "웹 검색")
            elif k == "agent_message" and t == "item.completed":
                txt = str(it.get("text") or "").strip()
                if txt:
                    cx["last"] = txt
                    self._act("text", txt)
            elif k == "error" and t == "item.completed":
                msg = str(it.get("message") or "")
                if msg and "hook-trust" not in msg:
                    self._act("info", msg)
        elif t == "turn.completed":
            u = e.get("usage") or {}
            for key in ("input_tokens", "cached_input_tokens", "output_tokens", "reasoning_output_tokens"):
                cx["usage"][key] = cx["usage"].get(key, 0) + int(u.get(key) or 0)
            cx["completed"] = True
        elif t == "turn.failed":
            cx["failed"] = str((e.get("error") or {}).get("message") or "Codex 오류")
        elif t == "error":
            cx["failed"] = str(e.get("message") or "Codex 오류")
        u = cx["usage"]
        run["result"] = {"subtype": "success" if cx["completed"] and not cx["failed"] else ("error" if cx["failed"] else None),
                         "is_error": bool(cx["failed"]), "result": cx["failed"] or cx["last"], "num_turns": None, "total_cost_usd": None,
                         "duration_ms": None,
                         "usage": {"input_tokens": u.get("input_tokens", 0) - u.get("cached_input_tokens", 0),
                                   "cache_read_input_tokens": u.get("cached_input_tokens", 0), "cache_creation_input_tokens": 0,
                                   "output_tokens": u.get("output_tokens", 0)} if u else None}
        self._codex_rate(run, cx)

    def _codex_rate(self, run, cx, force=False):
        if not force and now() - cx["rate_t"] < 15:
            return
        cx["rate_t"] = now()
        r = codex_rate(run.get("session_id"))
        if r:
            run["rate"] = r
            if r.get("plan") and _cfg().get("gpt_plan") != r["plan"]:
                remember("gpt_plan", r["plan"])

    def _tool_started(self, cx, must_guard=True):
        """a Codex tool started: the guard must have seen (and allowed) it, or the fence is down"""
        self.cur["tools"] += 1
        if not must_guard:
            return
        cx["tools"] += 1
        seen = guard_allowed(self.cur["dir"])
        if seen < cx["tools"]:
            time.sleep(0.3)
            seen = guard_allowed(self.cur["dir"])
        if seen < cx["tools"]:
            self._guard_broken("안전장치(runguard 훅)가 이 도구를 확인하지 않았습니다 (%d개 실행, 확인 %d개)" % (cx["tools"], seen))

    def _guard_broken(self, why):
        run = self.cur
        if run.get("guard_fail"):
            return
        run["guard_fail"] = why
        run["error"] = "안전을 위해 멈췄습니다: " + why
        self._act("denied", run["error"])
        threading.Thread(target=self.stop, args=("guard",), daemon=True).start()

    def _event(self, e, names, last_cmd):
        run = self.cur
        t = e.get("type")
        if t == "system" and e.get("subtype") == "init":
            run["session_id"] = e.get("session_id") or run["session_id"]
            run["model_seen"] = e.get("model")
        elif t == "assistant":
            for c in (e.get("message") or {}).get("content") or []:
                if c.get("type") == "text" and c.get("text", "").strip():
                    self._act("text", c["text"].strip())
                elif c.get("type") == "tool_use":
                    run["tools"] += 1
                    name, inp = c.get("name"), c.get("input") or {}
                    names[c.get("id")] = name
                    if name in ("Bash", "PowerShell"):
                        cmd = str(inp.get("command") or "")
                        last_cmd[c.get("id")] = cmd
                        label = step_of(cmd)
                        if label:
                            self._step(label)
                        self._act("cmd", (inp.get("description") + " — " if inp.get("description") else "") + cmd)
                    elif name == "Skill":
                        if run["step"] == "시작":
                            self._step("스킬 읽기")
                        self._act("tool", "스킬: %s" % inp.get("skill"))
                    elif name in ("Write", "Edit", "MultiEdit"):
                        self._act("file", "%s %s" % ({"Write": "쓰기", "Edit": "고치기", "MultiEdit": "고치기"}[name], inp.get("file_path")))
                    elif name == "Read":
                        self._act("read", "읽기 %s" % inp.get("file_path"))
                    elif name not in ("TodoWrite", "ToolSearch"):
                        self._act("tool", name)
        elif t == "user":
            for c in (e.get("message") or {}).get("content") or []:
                if not isinstance(c, dict) or c.get("type") != "tool_result":
                    continue
                body = c.get("content")
                if isinstance(body, list):
                    body = "\n".join(x.get("text", "") for x in body if isinstance(x, dict))
                body = str(body or "")
                if c.get("is_error") and "PreToolUse" in body:
                    run["denied"] += 1
                    self._act("denied", body.split(":", 1)[-1].strip())
                cmd = last_cmd.get(c.get("tool_use_id"), "")
                if step_of(cmd) in ("검사", "수정") and ("finalize" in cmd or "finish" in cmd) and body:
                    tail = [l for l in body.splitlines() if l.strip()][-14:]
                    run["checks"] = "\n".join(tail)
                    self._act("check", "\n".join(tail))
        elif t == "rate_limit_event":
            info = e.get("rate_limit_info") or {}
            run["rate"] = {"status": info.get("status"), "type": info.get("rateLimitType"), "resets": info.get("resetsAt"),
                           "windows": {k: {"used": v.get("utilization"), "resets": v.get("resetsAt"), "status": v.get("status")}
                                       for k, v in (info.get("unifiedWindows") or {}).items()}}
        elif t == "result":
            run["result"] = {k: e.get(k) for k in ("subtype", "is_error", "duration_ms", "num_turns", "total_cost_usd", "result")}
            u = e.get("usage") or {}
            run["result"]["usage"] = {k: u.get(k) for k in ("input_tokens", "output_tokens", "cache_read_input_tokens",
                                                            "cache_creation_input_tokens")}

    # ----------------------------------------------------------------- the end of a run
    def _done(self, p, run):
        with self.lock:
            res = run.get("result") or {}
            qs = read_questions(run["dir"])
            run["questions"] = qs
            text = str(res.get("result") or "")
            limited = (run.get("rate") or {}).get("status") == "rejected" or (
                res.get("is_error") and re.search(r"limit|한도|usage|quota", text, re.I))
            if run.get("guard_fail"):
                run["status"] = "failed"
            elif self.stopping:
                run["status"] = "stopped"
            elif res and not res.get("is_error") and res.get("subtype") == "success":
                run["status"] = "questions" if qs else "done"
            elif limited:
                run["status"] = "limit"
                run["error"] = text[:500] or "사용량 한도"
            else:
                run["status"] = "failed"
                err = text or _tail(os.path.join(run["dir"], "stderr.log"))
                run["error"] = (err or "%s가 코드 %s로 끝났습니다" % (
                    "Codex CLI" if run.get("agent") == "gpt" else "Claude Code", p.returncode))[:800]
            run["ended"] = now()
            run["rc"] = p.returncode
            final, run["status"] = run["status"], "running"      # the page sees the final status only once it is final
            self.save(run)
        cleanup_sw(run)                                           # my SolidWorks must not outlive the run
        with self.lock:
            run["status"] = final
            self._step({"done": "완료", "questions": "질문 있음"}.get(run["status"], "멈춤"))
            run["jobs"] = run_jobs(run)
            if run["status"] in ("done", "questions") and not run["jobs"] and not read_questions(run["dir"]):
                # ended "successfully" without a drawing: a refusal (GPT declines e.g. weapon parts) or it gave up
                run["status"] = "nodraw"
                run["error"] = "도면을 만들지 않고 끝났습니다. 아래 결과 보고에 이유가 있습니다."
                self._step("멈춤")
            elif run["status"] in ("done", "questions") and run["jobs"]:
                last = max(run["jobs"], key=lambda r: (str(r.get("created") or ""), r.get("mtime") or 0))
                why = job_verdict(last)
                run["check"] = {"job": last.get("id"), "ok": not why, "why": why}
                if why and run["status"] == "done":          # the agent said done, the files say otherwise
                    run["status"] = "issues"
                    run["error"] = "검사가 끝나지 않은 채 멈췄습니다: %s. '이어서 하기'로 마저 고칠 수 있습니다." % ", ".join(why)
                    self._step("멈춤")
            self.save(run)
            self.proc, self.cur = None, None

    def stop(self, reason="stopped"):
        """stop the running drawing: the agent first (so it starts nothing new), then its helpers except SolidWorks,
        then close my SolidWorks the normal way (that also restores toggle 10)"""
        with self.lock:
            p, run = self.proc, self.cur
            if not p:
                return None
            self.stopping = True
            self._act("info", "중지 요청")
        table = proc_table()
        kids = descendants(p.pid, table)
        kill(p.pid)
        for pid, name in kids:
            if name.lower() != "sldworks.exe":
                kill(pid)
        cleanup_sw(run)
        try:
            p.wait(30)
        except subprocess.TimeoutExpired:
            pass
        if reason != "stopped":
            with self.lock:
                run["stop_reason"] = reason
        return run

    def recover(self):
        """after the settings page was closed abruptly: nothing may stay 'running' and no queue starts by itself"""
        for run in self.all():
            if run.get("status") == "running":
                pid = run.get("pid")
                if pid and alive(pid):
                    for c, name in descendants(pid):
                        if name.lower() != "sldworks.exe":
                            kill(c)
                    kill(pid)
                run.update(status="interrupted", ended=run.get("ended") or now(), error="설정 화면이 닫혀 중단됨")
                self.save(run)
                cleanup_sw(run)
                run["jobs"] = run_jobs(run)
                self.save(run)
            elif run.get("status") == "queued":
                run.update(status="cancelled", ended=now(), error="설정 화면이 닫혀 대기열에서 뺌")
                self.save(run)

    def shutdown(self):
        """the settings page is closing: stop the running drawing, empty the queue"""
        self.closed.set()
        for run in self.all():
            if run.get("status") == "queued":
                run.update(status="cancelled", ended=now(), error="설정 화면을 닫아 대기열에서 뺌")
                self.save(run)
        if self.proc:
            run = self.stop("closed")
            if run:
                t0 = time.monotonic()
                while self.cur is not None and time.monotonic() - t0 < 30:
                    time.sleep(0.2)
                run = self.load(run["id"])
                run.update(status="interrupted", error="설정 화면을 닫아 중단됨")
                self.save(run)

    # ----------------------------------------------------------------- what the page shows
    def summary(self, run):
        r = {k: run.get(k) for k in ("id", "kind", "part", "part_stem", "model", "effort", "note", "parent", "status", "created",
                                     "started", "ended", "step", "tools", "denied", "error", "answered_by", "continued_by")}
        r["agent"] = run.get("agent") or "claude"
        r["model_label"] = model_label(r["agent"], run.get("model"))
        res = run.get("result") or {}
        r["usage"] = res.get("usage")
        r["cost"] = res.get("total_cost_usd")
        r["turns"] = res.get("num_turns")
        r["rate"] = run.get("rate")
        r["questions"] = len(run.get("questions") or [])
        r["jobs"] = run.get("jobs") if run.get("status") not in ACTIVE else run_jobs(run)
        return r

    def detail(self, rid):
        run = self.load(rid)
        d = self.summary(run)
        d.update(activity=run.get("activity", [])[-120:], steps=run.get("steps", []), checks=run.get("checks"), session_id=run.get("session_id"),
                 check=run.get("check"), timing=step_timing(run),
                 questions_list=run.get("questions") or [], answers=run.get("answers") or [],
                 result_text=(run.get("result") or {}).get("result"), answer_pending=run.get("status") == "questions")
        return d


def step_timing(run):
    """time spent per step label ([{s, sec, n}] in first-seen order): from each step change to the next one, the last
    one until the run ended (or now). n = how often the step was entered (e.g. build 3x = three build / check rounds)"""
    steps = run.get("steps") or []
    end = run.get("ended") or now()
    out, idx = [], {}
    for k, st in enumerate(steps):
        t1 = steps[k + 1]["t"] if k + 1 < len(steps) else end
        if st["s"] in ("완료", "질문 있음", "멈춤"):
            continue
        if st["s"] not in idx:
            idx[st["s"]] = len(out)
            out.append({"s": st["s"], "sec": 0.0, "n": 0})
        o = out[idx[st["s"]]]
        o["sec"] = round(o["sec"] + max(0.0, t1 - st["t"]), 1)
        o["n"] += 1
    return out


def guard_allowed(d):
    """how many shell / file-edit tools runguard allowed in this run (its guard.log)"""
    n = 0
    try:
        with open(os.path.join(d, "guard.log"), encoding="utf-8", errors="replace") as f:
            for line in f:
                if '"ok": true' in line and re.search(r'"tool": "(Bash|PowerShell|apply_patch)"', line):
                    n += 1
    except OSError:
        pass
    return n


def read_questions(d):
    """questions.json written by the agent: {"questions": [{id, topic, text, options[]}]} (or a bare list)"""
    try:
        j = json.load(open(os.path.join(d, "questions.json"), encoding="utf-8"))
    except Exception:
        return []
    qs = j.get("questions") if isinstance(j, dict) else j
    out = []
    for i, q in enumerate(qs or []):
        if not isinstance(q, dict) or not str(q.get("text") or q.get("topic") or "").strip():
            continue
        out.append({"id": str(q.get("id") or "Q%d" % (i + 1))[:20], "topic": str(q.get("topic") or "")[:120],
                    "text": str(q.get("text") or "")[:2000],
                    "options": [str(o)[:200] for o in (q.get("options") or []) if str(o).strip()][:6],
                    "where": str(q.get("where") or "")[:200]})
    return out[:30]


def _tail(path, n=2000):
    try:
        return open(path, encoding="utf-8", errors="replace").read()[-n:].strip()
    except OSError:
        return ""


def run_jobs(run):
    """drawings this run made: job folders in the work folder created after it started, for the same part"""
    import prefs_io as P
    ws = jobmod.workspace()
    if not ws or not run.get("started"):
        return []
    t0 = datetime.datetime.fromtimestamp(int(run["started"])).isoformat(timespec="seconds")   # job times are whole seconds
    t1 = datetime.datetime.fromtimestamp((run.get("ended") or now()) + 5).isoformat(timespec="seconds")
    want = os.path.normcase(os.path.abspath(run["part"]))
    rows = P.jobs(roots=[os.path.join(ws, "tmp", "claudedrawing")])
    lo, hi = int(run["started"]), (run.get("ended") or now()) + 5
    # made in this run, or (a continued / answered run finishing an earlier job) checked again during it
    return [r for r in rows if r.get("part_path") and os.path.normcase(os.path.abspath(r["part_path"])) == want
            and (t0 <= str(r.get("created") or "") <= t1 or (r.get("report_mtime") and lo <= r["report_mtime"] <= hi))]


def job_verdict(row):
    """why the newest drawing of a run is not finished, [] when it is: drawing + PDF on disk, checked after the last
    save (report newer than the drawing, build not stale) with 0 MISMATCH / lookup, 0 layout, 0 missing, part untouched"""
    why = []
    if not row.get("has_drawing"):
        why.append("도면 파일 없음")
    if not row.get("has_pdf"):
        why.append("PDF 없음")
    if not row.get("checked"):
        why.append("검사(finalize) 안 함")
    else:
        if row.get("drawing_mtime") and row.get("report_mtime") and row["report_mtime"] + 1 < row["drawing_mtime"]:
            why.append("마지막 저장 뒤에 검사하지 않음")
        if row.get("stale"):
            why.append("빌드 스크립트가 마지막 저장 뒤에 바뀜")
        for k, label in (("mismatch", "치수 MISMATCH·조회 실패"), ("layout", "배치 문제"), ("missing", "누락")):
            if row.get(k):
                why.append("%s %d" % (label, row[k]))
        if row.get("untouched") is False:
            why.append("파트 파일이 바뀜")
    return why


_sw_lock = threading.Lock()


def cleanup_sw(run):
    """close the SolidWorks this run started, if it is still there (swconn finish with the run's TEMP)"""
    with _sw_lock:
        _cleanup_sw(run)


def _cleanup_sw(run):
    ws = jobmod.workspace()
    if not ws:
        return
    tmp = os.path.join(ws, "tmp")
    state = os.path.join(tmp, "claudedrawing", "sw_session.json")
    if not os.path.exists(state):
        return
    env = child_env_base()
    env.update(TEMP=tmp, TMP=tmp, PYTHONUTF8="1")
    rc, out = _run([sys.executable, os.path.join(HERE, "swconn.py"), "finish"], 240, env=env)
    try:
        with open(os.path.join(run["dir"], "cleanup.log"), "a", encoding="utf-8") as f:
            f.write(out or "")
    except OSError:
        pass
