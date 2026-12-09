"""PreToolUse hook for drawings started from the settings page (runner.py). Claude Code calls it before every tool use
of the background run and it answers allow or deny; with --permission-mode dontAsk anything it does not allow is refused,
because nobody is there to answer a permission prompt.

Rule (user, 2026-12-07): everything inside the dedicated work folder is allowed.
  - write / edit files: only inside the work folder
  - read / search files: the work folder, this skill, the preferences folder, the drawing output folder, Claude Code's
    own files for the work folder and its parent folders (tool results, memory)
  - commands (Bash / PowerShell): python (the skill's scripts and the build scripts in the work folder) plus read-only
    helpers (ls, cat, head, Get-Content ...); output redirection only into the work folder
  - the claudedrawing skill, todo list and tool search; no sub-agents, web, MCP or questions to the user
    (questions go into questions.json, see SKILL.md section 6)

This is a guard against accidents, not a sandbox: a python script may still do anything the user's account can.

The same hook serves Codex (GPT) runs (`codex exec`, hooks passed with -c). Codex names its shell tool "Bash" but on
Windows runs the command in PowerShell, and edits files with "apply_patch" (the patch text names every file).
Codex lets a tool through when the hook itself fails, so runner.py checks guard.log and stops a run whose tools were
not seen here.

    stdin : the hook JSON (tool_name, tool_input, cwd ...)
    env   : CLAUDEDRAWING_WORKSPACE (required), CLAUDEDRAWING_RUN_DIR (decision log), CLAUDEDRAWING_OUTPUT_ROOT,
            CLAUDEDRAWING_AGENT (gpt: commands are PowerShell)
    python runguard.py --check <tool> <json>     test one decision from the command line
"""
import json
import os
import re
import shlex
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL = os.path.dirname(HERE)
HOME = os.path.expanduser("~")

PYTHON = {"python", "python3", "py", "pythonw", "python3.12", "python3.11", "python3.13"}
BASH_READ = {"cd", "pushd", "popd", "pwd", "ls", "dir", "cat", "head", "tail", "echo", "printf", "wc", "grep", "egrep", "sort",
             "uniq", "cut", "tr", "true", "false", "test", "[", "date", "which", "file", "stat", "du", "diff", "jq", "xxd", "od",
             "basename", "dirname", "realpath", "cygpath", "sleep", "export", "type", "find", "sed", "awk", "tee", "column",
             "nl", "less", "more", "md5sum", "sha256sum", "set", "unset", "rg"}
PS_READ = {"get-content", "gc", "cat", "type", "get-childitem", "gci", "ls", "dir", "select-object", "select", "select-string",
           "sls", "measure-object", "measure", "test-path", "get-item", "gi", "out-string", "format-list", "fl", "format-table",
           "ft", "sort-object", "sort", "write-output", "echo", "write-host", "get-date", "set-location", "cd", "sl", "pwd",
           "get-location", "resolve-path", "convertfrom-json", "convertto-json", "get-filehash", "start-sleep", "join-path",
           "split-path", "get-itemproperty", "out-null", "rg", "findstr", "get-command", "gcm", "where", "where.exe",
           "write-verbose", "get-culture", "get-process", "gps", "get-date", "get-psdrive"}
ALWAYS = {"TodoWrite", "ToolSearch", "TaskCreate", "TaskUpdate", "TaskList", "TaskGet", "update_plan"}
ASK = {"AskUserQuestion", "request_user_input"}
PATCH_FILE = re.compile(r"^\*\*\* (?:Add File|Update File|Delete File|Move to):\s*(.+?)\s*$", re.M)
FILE_READ = {"Read": "file_path", "Glob": "path", "Grep": "path", "LS": "path"}
FILE_WRITE = {"Write": "file_path", "Edit": "file_path", "MultiEdit": "file_path", "NotebookEdit": "notebook_path"}
NULLS = {"/dev/null", "nul", "$null", "null"}
HERE_STR = "__here_string__"


def _norm(p, cwd):
    """absolute, normalised path for p (Git Bash /c/... and ~ forms too); junctions resolved"""
    p = str(p or "").strip().strip('"').strip("'")
    if not p:
        p = cwd
    m = re.match(r"^/([a-zA-Z])(/|$)(.*)", p)
    if m:
        p = m.group(1) + ":/" + m.group(3)
    if p.startswith("~"):
        p = HOME + p[1:]
    p = os.path.expandvars(p)
    if not os.path.isabs(p):
        p = os.path.join(cwd, p)
    try:
        p = os.path.realpath(p)
    except OSError:
        p = os.path.abspath(p)
    return os.path.normcase(p)


def _under(p, roots):
    return any(p == r or p.startswith(r.rstrip("\\/") + os.sep) for r in roots)


def _slug(path):
    return re.sub(r"[^A-Za-z0-9]", "-", path)


class Policy:
    def __init__(self, ws, cwd=None, output_root=None, agent=None):
        self.ws_raw = os.path.abspath(ws)
        self.cwd = cwd or self.ws_raw
        self.agent = agent or os.environ.get("CLAUDEDRAWING_AGENT") or "claude"
        n = lambda p: _norm(p, self.cwd)
        self.write_roots = [n(self.ws_raw)]
        prefs = os.path.join(HOME, ".claude", "claudedrawing")
        reads = [self.ws_raw, SKILL, os.path.join(HOME, ".claude", "skills", "claudedrawing"), prefs,
                 os.path.join(HOME, ".agents", "skills", "claudedrawing")]
        a = self.ws_raw                      # Claude Code's own files for this folder (tool results, memory). Inside a git
        while True:                          # repo the project is the repo root, so every parent folder's entry counts
            reads.append(os.path.join(HOME, ".claude", "projects", _slug(a)))
            up = os.path.dirname(a)
            if up == a:
                break
            a = up
        if output_root:
            reads.append(output_root)
        self.read_roots = sorted({n(r) for r in reads})

    # ----------------------------------------------------------------- files
    def can_read(self, p):
        return _under(_norm(p, self.cwd), self.read_roots)

    def can_write(self, p):
        return _under(_norm(p, self.cwd), self.write_roots)

    # ----------------------------------------------------------------- commands
    @staticmethod
    def split(cmd, ps=False):
        """top-level segments split on ; && || | & and newlines, outside quotes. None if it uses command substitution.
        ps: PowerShell, whose here-strings (@' ... '@ on their own lines) are data, not commands"""
        segs, cur, q, i, docs = [], [], None, 0, []
        while i < len(cmd):
            c = cmd[i]
            if ps and not q and (cmd.startswith("@'", i) or cmd.startswith('@"', i)) and re.match(r"@['\"][ \t]*\r?\n", cmd[i:]):
                quote = cmd[i + 1]
                m = re.compile(r"\n" + re.escape(quote) + "@").search(cmd, i)
                if not m:
                    return None
                body = cmd[i:m.start()]
                if quote == '"' and ("$(" in body or "`" in body):    # an expandable here-string runs what is in $( )
                    return None
                cur.append(" " + HERE_STR + " ")
                i = m.end()
                continue
            if q:
                if c == q:
                    q = None
                elif q == '"' and (c == "`" or cmd.startswith("$(", i)):
                    return None
                cur.append(c)
            elif c in "\"'":
                q = c
                cur.append(c)
            elif cmd.startswith("<<", i) and not cmd.startswith("<<<", i):
                m = re.match(r"<<-?\s*(['\"]?)([A-Za-z_][\w.-]*)\1", cmd[i:])   # heredoc: its body is input, not commands
                if not m:
                    return None
                docs.append(m.group(2))
                cur.append(m.group(0))
                i += len(m.group(0))
                continue
            elif c == "\n" and docs:
                segs.append("".join(cur))
                cur = []
                while docs:                                # skip the bodies up to each terminator line
                    end = cmd.find("\n", i + 1)
                    line = cmd[i + 1:] if end < 0 else cmd[i + 1:end]
                    i = len(cmd) if end < 0 else end
                    if line.strip() == docs[0]:
                        docs.pop(0)
                    if end < 0:
                        break
                i += 1
                continue
            elif c == "`" or cmd.startswith("$(", i) or cmd.startswith("<(", i) or cmd.startswith(">(", i):
                return None
            elif cmd.startswith("&&", i) or cmd.startswith("||", i):
                segs.append("".join(cur))
                cur = []
                i += 1
            elif c == "&":
                prev = "".join(cur).rstrip()
                if prev.endswith((">", "<")) or cmd.startswith("&>", i) or not prev:
                    cur.append(c)                      # 2>&1, &>file, PowerShell call operator "& python ..."
                else:
                    segs.append("".join(cur))          # background job
                    cur = []
            elif c in ";|\n":
                segs.append("".join(cur))
                cur = []
            else:
                cur.append(c)
            i += 1
        segs.append("".join(cur))
        return [s.strip() for s in segs if s.strip()]

    @staticmethod
    def redirects(seg):
        """(segment without its output redirections, [targets]); quote-aware"""
        out, targets, q, i = [], [], None, 0
        while i < len(seg):
            c = seg[i]
            if q:
                if c == q:
                    q = None
                out.append(c)
                i += 1
                continue
            if c in "\"'":
                q = c
                out.append(c)
                i += 1
                continue
            if c == ">":
                while out and (out[-1].isdigit() or out[-1] == "&") and (len(out) == 1 or out[-2] in " \t"):
                    out.pop()                          # the 2 of 2>, the & of &>
                i += 1
                if i < len(seg) and seg[i] == ">":
                    i += 1
                while i < len(seg) and seg[i] in " \t":
                    i += 1
                if i < len(seg) and seg[i] == "&":     # >&1, >&2
                    i += 1
                    while i < len(seg) and seg[i].isdigit():
                        i += 1
                    continue
                t = []
                if i < len(seg) and seg[i] in "\"'":
                    qq = seg[i]
                    j = seg.find(qq, i + 1)
                    j = len(seg) if j < 0 else j
                    t, i = list(seg[i + 1:j]), j + 1
                else:
                    while i < len(seg) and seg[i] not in " \t":
                        t.append(seg[i])
                        i += 1
                targets.append("".join(t))
                out.append(" ")
                continue
            out.append(c)
            i += 1
        return "".join(out), targets

    @staticmethod
    def words(seg):
        lx = shlex.shlex(seg, posix=True)
        lx.whitespace_split = True
        lx.escape = ""                                             # Windows paths: a backslash is a backslash
        lx.commenters = ""
        return list(lx)

    def command(self, cmd, shell):
        segs = self.split(cmd, ps=shell == "powershell")
        if segs is None:
            return False, "명령 치환($( ), 백틱)은 쓸 수 없습니다. python 스크립트로 하세요."
        for seg in segs:
            body, targets = self.redirects(seg)
            for t in targets:
                if t.lower() not in NULLS and not self.can_write(t):
                    return False, "출력 파일은 작업 폴더(%s) 안에만 쓸 수 있습니다: %s" % (self.ws_raw, t)
            try:
                w = self.words(body)
            except ValueError as ex:
                return False, "명령을 읽지 못했습니다 (%s): %s" % (ex, seg[:80])
            while w and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", w[0]):      # VAR=value python ...
                w = w[1:]
            if shell == "powershell":
                while w and w[0] == "&":
                    w = w[1:]
                if w and re.match(r"^\$env:[A-Za-z_][A-Za-z0-9_]*$", w[0], re.I) and len(w) >= 2 and w[1].startswith("="):
                    continue
                if w and re.match(r"^\$env:[A-Za-z_][A-Za-z0-9_]*=", w[0], re.I):
                    continue
                if "{" in seg:
                    return False, "PowerShell 스크립트 블록({ })은 쓸 수 없습니다. python으로 하세요: %s" % seg[:120]
            if not w or w[0] == HERE_STR:                               # a here-string piped into python is data
                continue
            exe = os.path.basename(w[0].replace("\\", "/")).lower()
            if exe.endswith(".exe"):
                exe = exe[:-4]
            if exe in PYTHON or re.fullmatch(r"python\d+(\.\d+)?", exe):
                continue
            if exe == "rg" and any(a.startswith("--pre") for a in w[1:]):
                return False, "rg --pre는 명령을 실행하므로 쓸 수 없습니다."
            if shell == "bash" and exe in BASH_READ:
                bad = self._bash_side_effects(exe, w)
                if bad:
                    return False, bad
                continue
            if shell == "powershell" and exe in PS_READ:
                continue
            return False, ("백그라운드 실행에서는 python 스크립트와 읽기 명령만 실행합니다. '%s'는 막혔습니다. "
                           "필요하면 작업 폴더 안에 python 스크립트를 써서 실행하세요." % w[0])
        return True, ""

    def _bash_side_effects(self, exe, w):
        if exe == "find" and any(a in ("-delete", "-exec", "-execdir", "-ok", "-okdir", "-fprint", "-fprintf", "-fls") for a in w):
            return "find의 -delete/-exec는 쓸 수 없습니다."
        if exe == "sed" and any(a.startswith("-i") or a == "--in-place" for a in w[1:]):
            return "sed -i로 파일을 고칠 수 없습니다. Edit 도구를 쓰세요."
        if exe == "tee":
            for a in w[1:]:
                if not a.startswith("-") and not self.can_write(a):
                    return "tee는 작업 폴더 안에만 쓸 수 있습니다: %s" % a
        if exe == "awk" and any(">" in a or "system" in a for a in w[1:]):
            return "awk로 파일 쓰기·명령 실행은 할 수 없습니다."
        return ""

    # ----------------------------------------------------------------- one decision
    def decide(self, tool, inp):
        inp = inp or {}
        if tool in ALWAYS:
            return True, ""
        if tool == "Skill":
            name = str(inp.get("skill") or inp.get("name") or inp.get("command") or "")
            return ("claudedrawing" in name.lower(), "" if "claudedrawing" in name.lower() else "이 실행에서는 claudedrawing 스킬만 씁니다.")
        if tool in ASK:
            return False, ("백그라운드 실행이라 사용자에게 지금 물을 수 없습니다. 묻지 말고 계속 그리고, 질문은 "
                           "CLAUDEDRAWING_RUN_DIR의 questions.json에 적으세요 (SKILL.md 6절).")
        if tool == "apply_patch":                                     # Codex: every file the patch touches
            text = str(inp.get("command") or inp.get("input") or inp.get("patch") or "")
            files = PATCH_FILE.findall(text)
            if not files:
                return False, "패치에서 고칠 파일을 찾지 못했습니다."
            bad = [f for f in files if not self.can_write(f)]
            return (not bad, "" if not bad else "파일은 작업 폴더(%s) 안에만 쓸 수 있습니다: %s" % (self.ws_raw, ", ".join(bad)))
        if tool == "view_image":
            p = inp.get("path") or inp.get("file_path")
            ok = bool(p) and self.can_read(p)
            return ok, "" if ok else "이 실행은 작업 폴더·스킬·설정·도면 폴더만 읽습니다: %s" % p
        if tool in FILE_WRITE:
            p = inp.get(FILE_WRITE[tool])
            ok = bool(p) and self.can_write(p)
            return ok, "" if ok else "파일은 작업 폴더(%s) 안에만 쓸 수 있습니다: %s" % (self.ws_raw, p)
        if tool in FILE_READ:
            p = inp.get(FILE_READ[tool])
            if tool == "Glob" and not p:
                pat = str(inp.get("pattern") or "")
                if os.path.isabs(pat) or re.match(r"^/[a-zA-Z]/", pat) or pat.startswith("~"):
                    p = re.split(r"[*?\[{]", pat)[0] or self.cwd
            ok = self.can_read(p or self.cwd)
            return ok, "" if ok else "이 실행은 작업 폴더·스킬·설정·도면 폴더만 읽습니다: %s" % p
        if tool in ("Bash", "PowerShell"):
            ps = tool == "PowerShell" or (self.agent == "gpt" and os.name == "nt")   # Codex runs "Bash" in PowerShell
            cmd = inp.get("command")
            if isinstance(cmd, list):                                 # an argv form, if a tool ever sends one
                cmd = " ".join('"%s"' % a if " " in str(a) else str(a) for a in cmd)
            return self.command(str(cmd or ""), "powershell" if ps else "bash")
        if tool in ("Agent", "Task"):
            return False, "하위 에이전트는 쓰지 않습니다. 직접 하세요."
        return False, "이 실행에서는 '%s' 도구를 쓰지 않습니다." % tool


def output_root():
    """the fixed part of the drawing output folder ({part_dir} = next to the part: not a fixed folder)"""
    v = os.environ.get("CLAUDEDRAWING_OUTPUT_ROOT")
    if v:
        return v
    try:
        sys.path.insert(0, HERE)
        import job as jobmod
        od = str(jobmod.load_prefs().get("output_dir") or "")
        base = od.split("{")[0].rstrip("\\/")
        return base if base and "{part_dir}" not in od else None
    except Exception:
        return None


def log_line(path, line):
    """append one line whole. Codex runs tools in parallel, so several hooks write at once; without the lock their
    lines interleave and runner.py (which counts the allowed lines) would miss one."""
    data = (line.replace("\n", " ") + "\n").encode("utf-8")
    lock = path + ".lock"
    fd = None
    for _ in range(300):                                     # up to ~3 s, then write anyway
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            break
        except FileExistsError:
            try:
                if time.time() - os.path.getmtime(lock) > 10:   # left by a killed hook
                    os.remove(lock)
                    continue
            except OSError:
                pass
            time.sleep(0.01)
        except OSError:
            break
    try:
        with open(path, "ab") as f:
            f.write(data)
    except OSError:
        pass
    finally:
        if fd is not None:
            os.close(fd)
            try:
                os.remove(lock)
            except OSError:
                pass


def main():
    if len(sys.argv) >= 4 and sys.argv[1] == "--check":
        ws = os.environ.get("CLAUDEDRAWING_WORKSPACE") or os.getcwd()
        ok, why = Policy(ws, output_root=output_root()).decide(sys.argv[2], json.loads(sys.argv[3]))
        print("allow" if ok else "deny", why)
        return 0
    raw = sys.stdin.buffer.read().decode("utf-8", "replace")
    try:
        h = json.loads(raw or "{}")
    except ValueError:
        h = {}
    ws = os.environ.get("CLAUDEDRAWING_WORKSPACE")
    tool, inp = h.get("tool_name") or "", h.get("tool_input") or {}
    if not ws:
        ok, why = False, "작업 폴더가 정해지지 않았습니다 (CLAUDEDRAWING_WORKSPACE)."
    else:
        try:
            ok, why = Policy(ws, cwd=h.get("cwd") or ws, output_root=output_root()).decide(tool, inp)
        except Exception as ex:                                  # never allow on a bug
            ok, why = False, "runguard 오류: %s" % ex
    run_dir = os.environ.get("CLAUDEDRAWING_RUN_DIR")
    if run_dir:
        log_line(os.path.join(run_dir, "guard.log"),
                 json.dumps({"t": time.time(), "tool": tool, "ok": ok, "why": why,
                             "what": str(inp.get("command") or inp.get("file_path") or inp.get("path") or inp.get("skill") or "")[:300]},
                            ensure_ascii=False))
    out = {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow" if ok else "deny",
                                  "permissionDecisionReason": why or "claudedrawing 작업 폴더 규칙"}}
    sys.stdout.write(json.dumps(out))                    # ASCII only: no code-page surprises
    return 0


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    sys.exit(main())
