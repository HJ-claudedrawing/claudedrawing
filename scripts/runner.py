"""Draw from the settings page: a dedicated work folder, a queue that runs one drawing at a time, and headless
Claude Code runs (`claude -p`) whose progress the page shows.

Decided with the user (2026-12-07):
  - the user makes a dedicated work folder first; inside it the agent may do anything (runguard.py), nothing outside
  - the agent never stops to ask: it draws to the end, collects its questions in questions.json, and the page shows
    them; answering resumes the same session and makes the next version
  - one run at a time, the rest wait in a queue
  - before a run the page says how long it may take and that it uses the signed-in Claude plan; after it, the time,
    tokens and plan usage are recorded; a run that hits the usage limit can be continued
  - Claude only for now (GPT/Codex is on hold)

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
EFFORTS = ["high", "xhigh", "max"]
DEFAULT = {"model": "claude-opus-5-5", "effort": "xhigh"}
ACTIVE = ("queued", "running")
# a step counts only when python actually runs that script (not `wc -l finalize.py` or `grep ... build.py`)
STEPS = [("survey", "조사"), ("probe", "빌드"), ("build", "빌드"), ("revise", "수정"), ("finalize", "검사"), ("swconn", "정리"), ("app", "정리")]
STEP_RE = re.compile(r"\bpython[\w.]*(?:\.exe)?[\"']?\s+(?:-\w+\s+)*[\"']?[^\s\"';|&]*?\b(survey|probe|build|revise|finalize|swconn|app)\.py[\"']?"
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


def claude_login():
    """open a console window running `claude auth login` (the browser sign-in); the page never sees a password"""
    cmd = agent_cmd()
    if not cmd:
        raise RuntimeError("Claude Code가 설치되어 있지 않습니다")
    _auth["v"] = None
    subprocess.Popen(["cmd", "/k"] + cmd + ["auth", "login"], creationflags=subprocess.CREATE_NEW_CONSOLE, env=child_env_base())


def child_env_base():
    """this process's environment without the markers of an enclosing Claude Code session"""
    drop = ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SSE_PORT", "CLAUDE_CODE_SESSION_ID", "CLAUDE_AGENT_SDK_VERSION",
            "CLAUDE_CODE_EXECPATH")
    return {k: v for k, v in os.environ.items() if k not in drop and not k.startswith("CLAUDE_CODE_REMOTE")}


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
            "default": default_folder(), "last_part_dir": cfg.get("last_part_dir")}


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


def prompt_draw(run, ws):
    s = ["claudedrawing 스킬로 이 파트의 가공 도면을 그려라.",
         "파트: %s" % run["part"],
         "파트 파일은 절대 수정하지 않는다."]
    if run.get("note"):
        s.append("사용자 추가 지시: %s" % run["note"])
    s += ["",
          "이 실행은 claudedrawing 설정 화면에서 시작한 백그라운드 실행이다. SKILL.md '6. 백그라운드 실행'을 따른다.",
          "- 사용자에게 묻지 않는다. 검사가 0 / 0 / 0이 될 때까지 끝까지 그린다.",
          "- 물어야 할 것(얇은 면, 모르는 값, 판단이 갈리는 것)은 질문 파일에 모은다: %s" % _rel(os.path.join(run["dir"], "questions.json")),
          "- 파일은 작업 폴더(%s) 안에만 쓴다. 명령은 python 스크립트와 읽기 명령만 쓴다." % _rel(ws),
          "- 끝나면 내 SolidWorks를 닫는다(swconn.py finish 또는 --keep-sw 없이 finalize).",
          "- 마지막 응답은 SKILL.md 3절 보고를 짧게 쓴다."]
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
           "interrupted": "설정 화면이 닫혀 중단됐다"}.get(parent.get("status"), "중간에 멈췄다")
    return "\n".join([
        "이전 실행이 끝나기 전에 멈췄다(%s). 이어서 끝까지 그려라." % why,
        "먼저 지금 상태를 확인한다: 마지막 job 폴더와 그 report.json, 이미 만든 SLDDRW/PDF. 내 SolidWorks는 닫혀 있다(get_sw가 새로 띄운다).",
        "질문 파일: %s (이전 실행의 질문 파일 %s 에 적은 것이 있으면 옮겨 적는다)." % (
            _rel(os.path.join(run["dir"], "questions.json")), _rel(os.path.join(parent["dir"], "questions.json"))),
        "작업 폴더: %s. SKILL.md 6절 규칙 그대로. 끝나면 내 SolidWorks를 닫고 짧게 보고한다." % _rel(ws)])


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
    def enqueue(self, kind, part, model=None, effort=None, note="", parent=None, answers=None):
        ws = jobmod.workspace()
        if not ws:
            raise ValueError("작업 폴더를 먼저 정하세요")
        model = model or DEFAULT["model"]
        effort = effort or DEFAULT["effort"]
        if model not in [m["id"] for m in MODELS]:
            raise ValueError("모델: %s" % model)
        if effort not in EFFORTS:
            raise ValueError("effort: %s" % effort)
        note = str(note or "").strip()[:2000]
        stem = re.sub(r"[^\w.-]+", "_", os.path.splitext(os.path.basename(part))[0])[:60]
        base = datetime.datetime.now().strftime("%Y%m%d-%H%M%S") + "_" + stem
        rid, k = base, 2
        while os.path.exists(os.path.join(self.runs_dir(ws), rid)):
            rid, k = "%s_%d" % (base, k), k + 1
        run = {"id": rid, "kind": kind, "part": part, "part_stem": os.path.splitext(os.path.basename(part))[0],
               "model": model, "effort": effort, "note": note, "parent": parent, "answers": answers or [],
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
        run = self.enqueue("answer", parent["part"], parent["model"], parent["effort"], note, parent=rid, answers=ans)
        parent["answered_by"] = run["id"]
        with self.lock:
            self.save(parent)
        return run

    def resume(self, rid):
        parent = self.load(rid)
        if parent.get("status") not in ("stopped", "limit", "failed", "interrupted") or parent.get("continued_by"):
            raise ValueError("이어서 할 실행이 아닙니다 (%s)" % parent.get("status"))
        run = self.enqueue("continue", parent["part"], parent["model"], parent["effort"], "", parent=rid)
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
        cmd = agent_cmd()
        parent = self.load(run["parent"]) if run.get("parent") else None
        run.update(status="running", started=now(), step="시작", error=None)
        if not cmd:
            return self._fail(run, "Claude Code를 찾지 못했습니다")
        st = claude_status(force=True)
        if not st.get("logged_in"):
            return self._fail(run, "Claude에 로그인되어 있지 않습니다")
        tmp = os.path.join(ws, "tmp")
        os.makedirs(tmp, exist_ok=True)
        os.makedirs(run["dir"], exist_ok=True)
        settings = {"hooks": {"PreToolUse": [{"matcher": "*", "hooks": [{"type": "command", "timeout": 30, "command": '"%s" "%s"' % (
            sys.executable.replace("\\", "/"), os.path.join(HERE, "runguard.py").replace("\\", "/"))}]}]}}
        sp = os.path.join(run["dir"], "settings.json")
        json.dump(settings, open(sp, "w", encoding="utf-8"), indent=1)
        if run["kind"] == "answer" and parent and parent.get("session_id"):
            prompt, resume = prompt_answer(run, parent, ws), parent["session_id"]
        elif run["kind"] == "continue" and parent and parent.get("session_id"):
            prompt, resume = prompt_continue(run, parent, ws), parent["session_id"]
        else:
            prompt, resume = prompt_draw(run, ws), None
            if run["kind"] == "answer" and parent:
                prompt += "\n\n" + prompt_answer(run, parent, ws)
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
                   CLAUDEDRAWING_RUN_DIR=run["dir"])
        open(os.path.join(run["dir"], "prompt.txt"), "w", encoding="utf-8").write(prompt)
        try:
            p = subprocess.Popen(argv, cwd=ws, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 creationflags=NOWIN)
        except OSError as ex:
            return self._fail(run, "Claude Code를 실행하지 못했습니다: %s" % ex)
        try:
            p.stdin.write(prompt.encode("utf-8"))
            p.stdin.close()
        except OSError:
            pass
        run["pid"] = p.pid
        self.proc, self.cur, self.stopping = p, run, False
        self._act("info", "시작: %s · %s" % (run["model"], run["effort"]))
        self.save(run)
        threading.Thread(target=self._stderr, args=(p, run["dir"]), daemon=True).start()
        threading.Thread(target=self._reader, args=(p, run), daemon=True).start()

    def _fail(self, run, msg):
        run.update(status="failed", ended=now(), error=msg)
        self.save(run)

    @staticmethod
    def _stderr(p, d):
        with open(os.path.join(d, "stderr.log"), "ab") as f:
            for line in p.stderr:
                f.write(line)
                f.flush()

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
                        self._event(e, names, last_cmd)
                    except Exception as ex:
                        self._act("info", "이벤트를 읽지 못함: %s" % ex)
                    if now() - self._saved > 2:
                        self._saved = now()
                        self.save(run)
        p.wait()
        self._done(p, run)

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
            if self.stopping:
                run["status"] = "stopped"
            elif res and not res.get("is_error") and res.get("subtype") == "success":
                run["status"] = "questions" if qs else "done"
            elif limited:
                run["status"] = "limit"
                run["error"] = text[:500] or "사용량 한도"
            else:
                run["status"] = "failed"
                err = text or _tail(os.path.join(run["dir"], "stderr.log"))
                run["error"] = (err or "Claude Code가 코드 %s로 끝났습니다" % p.returncode)[:800]
            run["ended"] = now()
            run["rc"] = p.returncode
            self._step({"done": "완료", "questions": "질문 있음"}.get(run["status"], "멈춤"))
            self.save(run)
        cleanup_sw(run)                                           # my SolidWorks must not outlive the run
        with self.lock:
            run["jobs"] = run_jobs(run)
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
        d.update(activity=run.get("activity", [])[-120:], steps=run.get("steps", []), checks=run.get("checks"),
                 questions_list=run.get("questions") or [], answers=run.get("answers") or [],
                 result_text=(run.get("result") or {}).get("result"), answer_pending=run.get("status") == "questions")
        return d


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
    t0 = datetime.datetime.fromtimestamp(run["started"] - 5).isoformat(timespec="seconds")
    t1 = datetime.datetime.fromtimestamp((run.get("ended") or now()) + 5).isoformat(timespec="seconds")
    want = os.path.normcase(os.path.abspath(run["part"]))
    rows = P.jobs(roots=[os.path.join(ws, "tmp", "claudedrawing")])
    return [r for r in rows if r.get("part_path") and os.path.normcase(os.path.abspath(r["part_path"])) == want
            and t0 <= str(r.get("created") or "") <= t1]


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
