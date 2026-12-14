"""runner.py pieces that need no Claude and no SolidWorks: step detection, questions.json reading, work-folder checks.

    python tests/runner_test.py
"""
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts"))
import runner  # noqa: E402

out = []


def ok(name, cond, info=""):
    out.append(("ok   " if cond else "FAIL ") + name + ("" if cond else "  " + str(info)))


STEP_CASES = [
    ('cd "C:/Users/x/.claude/skills/claudedrawing" && PYTHONUTF8=1 python scripts/survey.py "C:/a b/p.SLDPRT" --png', "조사"),
    ("wc -l coverage.py finalize.py check.py && sed -n 1,80p coverage.py", None),
    ("grep -n def build.py", None),
    ('python "C:/w/tmp/claudedrawing/job/build.py" "C:/w/tmp/claudedrawing/job"', "빌드"),
    ("PYTHONUTF8=1 python -u C:/s/scripts/finalize.py C:/w/job --keep-sw 2>&1 | tail -30", "검사"),
    ("python scripts/swconn.py finish", "정리"),
    ("python scripts/swconn.py", None),
    ("python scripts/revise.py finish C:/w --keep-sw", "수정"),
    ("& python C:\\s\\scripts\\finalize.py C:\\w", "검사"),
    ("python job/probe.py job", "빌드"),
    # Codex style: interpreter flags with values, quoted paths with spaces
    ("python -X utf8 'C:/Users/x/My Work/skill/scripts/survey.py' 'C:/CAD/a b/p.SLDPRT' --png", "조사"),
    ("python -B -X utf8 'tmp/claudedrawing/job_v3/build.py' 'tmp/claudedrawing/job_v3'", "빌드"),
    ("python -B -X utf8 'C:/a b/skill/scripts/finalize.py' 'tmp/x' --keep-sw", "검사"),
    ("python -B -X utf8 -m json.tool 'runs/x/questions.json'", None),
    ("python -B -X utf8 'C:/a b/skill/scripts/pdfout.py' render 'runs/x/build.pdf' out.png", None),
]


def main():
    for cmd, want in STEP_CASES:
        got = runner.step_of(cmd)
        ok("step %r" % cmd[:60], got == want, "want %s got %s" % (want, got))

    d = tempfile.mkdtemp(prefix="cd_runner_")
    try:
        ok("no questions file", runner.read_questions(d) == [])
        json.dump({"questions": [{"id": "Q1", "topic": "얇은 면", "text": "의도한 형상인가요?", "options": ["예", "", "아니오"]},
                                 {"text": ""}, "junk", {"topic": "도번", "options": []}]},
                  open(os.path.join(d, "questions.json"), "w", encoding="utf-8"), ensure_ascii=False)
        qs = runner.read_questions(d)
        ok("questions read and cleaned", len(qs) == 2 and qs[0]["options"] == ["예", "아니오"] and qs[1]["id"] == "Q4", qs)
        json.dump([{"text": "목록만 있는 형식"}], open(os.path.join(d, "questions.json"), "w", encoding="utf-8"), ensure_ascii=False)
        ok("bare list accepted", len(runner.read_questions(d)) == 1)

        ok("home refused", not runner.check_folder(runner.HOME)["ok"])
        ok("drive root refused", not runner.check_folder("C:\\")["ok"])
        ok("skill folder refused", not runner.check_folder(runner.SKILL)["ok"])
        ok("parent of skill refused", not runner.check_folder(os.path.dirname(runner.SKILL))["ok"])
        new = os.path.join(d, "ws_new")
        c = runner.check_folder(new)
        ok("new folder ok", c["ok"] and c["state"] == "new", c)
        os.makedirs(new)
        ok("empty folder ok", runner.check_folder(new)["state"] == "empty")
        open(os.path.join(new, "x.txt"), "w").write("x")
        c = runner.check_folder(new)
        ok("used folder refused with a suggestion", not c["ok"] and c["suggest"] and c["suggest"].startswith(new), c)
        open(os.path.join(new, runner.jobmod.WS_MARK), "w").write("{}")
        ok("our folder ok", runner.check_folder(new)["state"] == "ours")

        # Codex helpers
        w = '"C:\\\\WINDOWS\\\\System32\\\\WindowsPowerShell\\\\v1.0\\\\powershell.exe" -Command \'python -c "print(1)"; echo \'\'a\'\'\''
        ok("unwrap powershell", runner.unwrap_ps(w) == 'python -c "print(1)"; echo \'a\'', runner.unwrap_ps(w))
        ok("unwrap leaves plain commands", runner.unwrap_ps("python x.py") == "python x.py")
        ok("finalize step seen through the wrapper", runner.step_of(runner.unwrap_ps(
            '"powershell.exe" -Command "python C:/s/scripts/finalize.py C:/w --keep-sw"')) == "검사")
        g = os.path.join(d, "guard.log")
        open(g, "w", encoding="utf-8").write("\n".join([
            '{"t": 1, "tool": "Bash", "ok": true, "why": "", "what": "ls"}',
            '{"t": 2, "tool": "Bash", "ok": false, "why": "x", "what": "rm"}',
            '{"t": 3, "tool": "apply_patch", "ok": true, "why": "", "what": "*** Begin Patch"}',
            '{"t": 4, "tool": "update_plan", "ok": true, "why": "", "what": ""}']) + "\n")
        ok("guard count: allowed shell + patch only", runner.guard_allowed(d) == 2, runner.guard_allowed(d))
        gc = runner.guard_command(for_codex=True)
        ok("codex hook command has no quoted program", not gc.startswith('"') and "runguard" in gc, gc)
    finally:
        shutil.rmtree(d, ignore_errors=True)

    # each agent is pointed at its own guide only, and both guides exist
    for agent, mine, other in (("claude", "agent-claude.md", "agent-codex.md"), ("gpt", "agent-codex.md", "agent-claude.md")):
        pr = runner.prompt_draw({"part": "C:/x/p.SLDPRT", "dir": "C:/w/runs/r", "agent": agent}, "C:/w")
        ok("%s prompt names %s only" % (agent, mine), mine in pr and other not in pr, pr[:300])
        ok("%s exists" % mine, os.path.isfile(os.path.join(runner.SKILL, "references", mine)))

    print("\n".join(out))
    bad = sum(1 for l in out if l.startswith("FAIL"))
    print("\n%d ok, %d failed" % (len(out) - bad, bad))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
