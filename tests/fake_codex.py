"""Stand-in for the `codex` command in tests (runner.py uses it when CLAUDEDRAWING_CODEX_CMD points here).

    fake_codex.py login status      -> logged in using ChatGPT
    fake_codex.py debug models      -> one model, GPT-Test
    fake_codex.py exec --json ... - -> a short `codex exec --json` run (prompt on stdin). Like the real Codex it calls
                                       the PreToolUse hook given with -c hooks.PreToolUse=... before every tool, with
                                       the hook JSON on stdin, and skips a tool the hook denies (reported on stderr).
                                       A first drawing writes one question; a run that carries answers does not.
                                       A prompt containing NOHOOK skips the hook (the fail-open case runner must catch).
                                       Writes a session file with rate limits under $CODEX_HOME/sessions.
                                       FAKE_CLAUDE_SECONDS sets how long it pretends to work (default 2).
"""
import json
import os
import re
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fake_job import make_job  # noqa: E402
import uuid


def out(o):
    sys.stdout.write(json.dumps(o, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def hook_command(argv):
    for i, a in enumerate(argv):
        if a == "-c" and i + 1 < len(argv) and argv[i + 1].startswith("hooks.PreToolUse"):
            m = re.search(r"command='([^']*)'", argv[i + 1])
            return m.group(1) if m else None
    return None


def ask_hook(hook, tool, inp, sid, skip):
    """True if the tool may run"""
    if skip or not hook:
        return True
    h = {"session_id": sid, "cwd": os.getcwd(), "hook_event_name": "PreToolUse", "model": "gpt-test", "permission_mode": "bypassPermissions",
         "tool_name": tool, "tool_input": inp, "tool_use_id": "call_%s" % uuid.uuid4().hex[:8]}
    r = subprocess.run(hook, shell=True, input=json.dumps(h).encode("utf-8"), capture_output=True, timeout=60)
    try:
        d = json.loads(r.stdout.decode("utf-8", "replace") or "{}")
    except ValueError:
        return True                                            # like Codex: a broken hook does not block
    hs = d.get("hookSpecificOutput") or {}
    if hs.get("permissionDecision") == "deny":
        sys.stderr.write("2026-12-09T00:00:00Z ERROR codex_core::tools::router: error=Command blocked by PreToolUse hook: %s. Command: %s\n"
                         % (hs.get("permissionDecisionReason"), inp.get("command", "")[:80]))
        sys.stderr.flush()
        return False
    return True


def main():
    a = sys.argv[1:]
    if a[:2] == ["login", "status"]:
        print("Logged in using ChatGPT")
        return 0
    if a[:1] == ["login"]:
        return 0
    if a[:2] == ["debug", "models"]:
        lv = [{"effort": e} for e in ("low", "medium", "high", "xhigh", "max")]
        print(json.dumps({"models": [{"slug": "gpt-test", "display_name": "GPT-Test", "visibility": "list", "supported_reasoning_levels": lv},
                                     {"slug": "gpt-hidden", "display_name": "Hidden", "visibility": "hide", "supported_reasoning_levels": lv}]}))
        return 0
    if a[:1] != ["exec"]:
        print("fake_codex: unknown command %s" % a, file=sys.stderr)
        return 2
    prompt = sys.stdin.read()
    sid = a[a.index("resume") + 1] if "resume" in a else str(uuid.uuid4())
    hook = hook_command(a)
    skip = "NOHOOK" in prompt
    run_dir = os.environ.get("CLAUDEDRAWING_RUN_DIR", ".")
    secs = float(os.environ.get("FAKE_CLAUDE_SECONDS", "2"))
    out({"type": "thread.started", "thread_id": sid})
    out({"type": "turn.started"})
    out({"type": "item.completed", "item": {"id": "item_0", "type": "agent_message", "text": "파트를 조사합니다."}})
    n = [0]

    def command(cmd, output):
        if not ask_hook(hook, "Bash", {"command": cmd}, sid, skip):
            return
        n[0] += 1
        wrapped = '"C:\\\\WINDOWS\\\\System32\\\\WindowsPowerShell\\\\v1.0\\\\powershell.exe" -Command \'%s\'' % cmd.replace("'", "''")
        it = {"id": "item_%d" % n[0], "type": "command_execution", "command": wrapped, "aggregated_output": "", "exit_code": None, "status": "in_progress"}
        out({"type": "item.started", "item": it})
        time.sleep(secs / 3)
        out({"type": "item.completed", "item": dict(it, aggregated_output=output, exit_code=0, status="completed")})

    command("Get-Content -Raw C:/skill/SKILL.md", "# claudedrawing")
    command("python scripts/survey.py part.SLDPRT --png", "survey ok")
    command("Remove-Item C:\\Windows\\x.txt", "")                            # the guard refuses this one
    patch = "*** Begin Patch\n*** Add File: tmp/claudedrawing/job/build.py\n+print(1)\n*** End Patch"
    if ask_hook(hook, "apply_patch", {"command": patch}, sid, skip):
        n[0] += 1
        it = {"id": "item_%d" % n[0], "type": "file_change", "changes": [{"path": os.path.join(os.getcwd(), "tmp", "claudedrawing", "job", "build.py"), "kind": "add"}],
              "status": "in_progress"}
        out({"type": "item.started", "item": it})
        out({"type": "item.completed", "item": dict(it, status="completed")})
    command("python scripts/finalize.py work --keep-sw", "MISMATCH 0\nlayout issues 0\ncoverage missing 0")
    home = os.environ.get("CODEX_HOME")
    if home:
        d = os.path.join(home, "sessions", "2026", "12", "09")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "rollout-2026-12-09T00-00-00-%s.jsonl" % sid), "a", encoding="utf-8") as f:
            f.write(json.dumps({"type": "event_msg", "payload": {"type": "token_count", "rate_limits": {
                "primary": {"used_percent": 25.0, "window_minutes": 10080, "resets_at": 1900000000}, "secondary": None,
                "plan_type": "pro", "rate_limit_reached_type": None}}}) + "\n")
    if "NODRAW" not in prompt:
        make_job(prompt, sid)
    if "답했다" not in prompt and "NODRAW" not in prompt and "NOCHECK" not in prompt:
        json.dump({"questions": [{"id": "Q1", "topic": "도번", "text": "도번을 무엇으로 할까요?", "options": ["비워 둔다"]}]},
                  open(os.path.join(run_dir, "questions.json"), "w", encoding="utf-8"), ensure_ascii=False)
    out({"type": "item.completed", "item": {"id": "item_99", "type": "agent_message", "text": "도면 완료 (가짜 GPT 실행). 검사 0/0/0."}})
    out({"type": "turn.completed", "usage": {"input_tokens": 9000, "cached_input_tokens": 8000, "output_tokens": 700, "reasoning_output_tokens": 0}})
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
