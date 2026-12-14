"""Stand-in for the `claude` command in tests (runner.py uses it when CLAUDEDRAWING_AGENT_CMD points here).

    fake_claude.py auth status            -> logged in, pro plan
    fake_claude.py -p ... (prompt on stdin) -> a short stream-json run. A first drawing writes one question into
                                             $CLAUDEDRAWING_RUN_DIR/questions.json; a run that carries answers does not.
                                             FAKE_CLAUDE_SECONDS sets how long it pretends to work (default 2).
"""
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fake_job import make_job  # noqa: E402


def out(o):
    sys.stdout.write(json.dumps(o, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def main():
    a = sys.argv[1:]
    if a[:2] == ["auth", "status"]:
        print(json.dumps({"loggedIn": True, "authMethod": "claude.ai", "subscriptionType": "pro"}))
        return 0
    if a[:2] == ["auth", "login"]:
        return 0
    prompt = sys.stdin.read()
    sid = a[a.index("--session-id") + 1] if "--session-id" in a else a[a.index("--resume") + 1] if "--resume" in a else "x"
    run_dir = os.environ.get("CLAUDEDRAWING_RUN_DIR", ".")
    secs = float(os.environ.get("FAKE_CLAUDE_SECONDS", "2"))
    out({"type": "system", "subtype": "init", "session_id": sid, "model": a[a.index("--model") + 1] if "--model" in a else None})
    out({"type": "assistant", "message": {"content": [{"type": "text", "text": "파트를 조사합니다."},
                                                      {"type": "tool_use", "id": "t1", "name": "Bash",
                                                       "input": {"command": "python scripts/survey.py part.SLDPRT --png", "description": "조사"}}]}})
    out({"type": "rate_limit_event", "rate_limit_info": {"status": "allowed", "unifiedWindows": {"five_hour": {"utilization": 0.12, "resetsAt": 1900000000, "status": "allowed"}}}})
    time.sleep(secs / 2)
    out({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t1", "content": "survey ok"}]}})
    out({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "t2", "name": "Bash",
                                                       "input": {"command": "python scripts/finalize.py work --keep-sw"}}]}})
    time.sleep(secs / 2)
    out({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t2",
                                                  "content": "MISMATCH 0\nlayout issues 0\ncoverage missing 0"}]}})
    if "NODRAW" not in prompt:
        make_job(prompt, sid)
    if "답했다" not in prompt and "NODRAW" not in prompt and "NOCHECK" not in prompt:
        json.dump({"questions": [{"id": "Q1", "topic": "얇은 면 MDL-1", "text": "팔 끝 1 x 0.76 경사면이 의도한 형상인가요?",
                                  "options": ["의도한 형상 — 치수로 정의", "모델 수정 필요 — 도면은 그대로"], "where": "MDL-1"}]},
                  open(os.path.join(run_dir, "questions.json"), "w", encoding="utf-8"), ensure_ascii=False)
    out({"type": "assistant", "message": {"content": [{"type": "text", "text": "도면을 끝냈습니다. 0 / 0 / 0."}]}})
    out({"type": "result", "subtype": "success", "is_error": False, "duration_ms": int(secs * 1000), "num_turns": 3,
         "total_cost_usd": 0.01, "result": "도면 완료 (가짜 실행). 검사 0/0/0.",
         "usage": {"input_tokens": 10, "output_tokens": 500, "cache_read_input_tokens": 1000, "cache_creation_input_tokens": 200}})
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
