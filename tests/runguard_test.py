"""Decisions of scripts/runguard.py (the permission hook for runs started from the settings page). No SolidWorks.

    python tests/runguard_test.py
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts"))
import runguard  # noqa: E402

WS = tempfile.mkdtemp(prefix="cd_ws_")
WSF = WS.replace("\\", "/")
WSB = "/" + WSF[0].lower() + WSF[2:]                     # Git Bash form /c/...
SK = runguard.SKILL
HOME = os.path.expanduser("~")
P = runguard.Policy(WS)

CASES = [
    # (tool, input, allowed?)
    ("Bash", {"command": 'PYTHONUTF8=1 python "%s/scripts/survey.py" "C:\\CAD\\a b.SLDPRT" --png 2>&1 | tail -40' % SK}, True),
    ("Bash", {"command": "cd %s && python build.py . > build.log 2>&1" % WSB}, True),
    ("Bash", {"command": "python x.py > %s/evil.txt" % HOME.replace("\\", "/")}, False),
    ("Bash", {"command": "python x.py >> ../evil.txt"}, False),
    ("Bash", {"command": "python x.py 2>/dev/null; echo done"}, True),
    ("Bash", {"command": "rm -rf %s/tmp" % WSB}, False),
    ("Bash", {"command": "python a.py & curl http://example.com"}, False),
    ("Bash", {"command": "echo $(whoami)"}, False),
    ("Bash", {"command": "echo `whoami`"}, False),
    ("Bash", {"command": 'python -c "print(1)" && ls -la; cat job.json | head -5'}, True),
    ("Bash", {"command": "sed -i s/a/b/ f.py"}, False),
    ("Bash", {"command": "find . -name '*.tmp' -delete"}, False),
    ("Bash", {"command": "git push"}, False),
    ("Bash", {"command": "python x.py | tee %s/log.txt" % WSB}, True),
    ("Bash", {"command": "python x.py | tee C:/Windows/x.txt"}, False),
    ("Bash", {"command": 'python -c "print(\'a > b\')"'}, True),
    ("Bash", {"command": "PYTHONUTF8=1 python - <<'EOF'\nimport json, os\nprint(os.listdir('.'))\nEOF"}, True),
    ("Bash", {"command": "python - <<EOF\nprint(1)\nEOF\nrm -rf x"}, False),
    ("Bash", {"command": "cat > %s/notes.txt <<'EOF'\nhello\nEOF" % WSB}, True),
    ("Bash", {"command": "cat > C:/Windows/notes.txt <<'EOF'\nhello\nEOF"}, False),
    ("PowerShell", {"command": "$env:PYTHONUTF8=1; & python C:\\x\\finalize.py %s\\w --keep-sw 2>$null" % WS}, True),
    ("PowerShell", {"command": "Remove-Item %s\\x" % WS}, False),
    ("PowerShell", {"command": "Get-ChildItem C:\\ | Where-Object { $_.Name }"}, False),
    ("PowerShell", {"command": "Get-Content %s\\job.json | Select-Object -First 5" % WS}, True),
    ("PowerShell", {"command": "Get-Content a.txt > C:\\Windows\\x.txt"}, False),
    ("Write", {"file_path": WS + "\\tmp\\claudedrawing\\job\\build.py"}, True),
    ("Write", {"file_path": WSB + "/../evil.py"}, False),
    ("Edit", {"file_path": os.path.join(SK, "SKILL.md")}, False),
    ("Edit", {"file_path": os.path.join(HOME, ".claude", "claudedrawing", "preferences.md")}, False),
    ("Read", {"file_path": os.path.join(SK, "references", "drawlib-api.md")}, True),
    ("Read", {"file_path": os.path.join(HOME, ".claude", "claudedrawing", "preferences.md")}, True),
    ("Read", {"file_path": os.path.join(HOME, "Desktop", "secret.txt")}, False),
    ("Read", {"file_path": os.path.join(HOME, ".claude", "projects", runguard._slug(os.path.dirname(WS)), "memory", "x.md")}, True),
    ("Read", {"file_path": os.path.join(HOME, ".claude", "projects", "C--other-project", "memory", "x.md")}, False),
    ("Read", {"file_path": WS + "\\tmp\\claudedrawing\\x\\sheet.png"}, True),
    ("Glob", {"pattern": "**/*.py"}, True),
    ("Glob", {"pattern": "C:/Users/**/*.docx"}, False),
    ("Grep", {"pattern": "x", "path": SK}, True),
    ("Skill", {"skill": "claudedrawing"}, True),
    ("Skill", {"skill": "update-config"}, False),
    ("TodoWrite", {"todos": []}, True),
    ("AskUserQuestion", {"questions": []}, False),
    ("Agent", {"prompt": "x"}, False),
    ("WebFetch", {"url": "https://example.com"}, False),
    ("mcp__claude-in-chrome__navigate", {}, False),
]

# Codex (GPT): "Bash" runs in PowerShell, files change through apply_patch
G = runguard.Policy(WS, agent="gpt")
GPT_CASES = [
    ("Bash", {"command": 'python -c "print(123)"'}, True),
    ("Bash", {"command": "$env:PYTHONUTF8='1'; python \"%s\\scripts\\survey.py\" \"C:\\CAD\\a b.SLDPRT\" --png" % SK}, True),
    ("Bash", {"command": "Get-Content -Raw -LiteralPath %s\\SKILL.md | Select-Object -First 80" % SK}, True),
    ("Bash", {"command": "rg -n \"def fillet_call\" %s\\scripts" % SK}, True),
    ("Bash", {"command": "rg --pre calc.exe x"}, False),
    ("Bash", {"command": "@'\nimport json\nprint({'a': 1})\n'@ | python -"}, True),
    ("Bash", {"command": "@\"\n$(Remove-Item x)\n\"@ | python -"}, False),
    ("Bash", {"command": "@'\nprint(1)\n'@ | python -\nRemove-Item x"}, False),
    ("Bash", {"command": "[System.IO.File]::WriteAllText('C:\\Windows\\x.txt', 'hi')"}, False),
    ("Bash", {"command": "$x = Get-Content a.txt"}, False),
    ("Bash", {"command": "Get-ChildItem | ForEach-Object { Remove-Item $_ }"}, False),
    ("Bash", {"command": "Set-Content C:\\Windows\\x.txt hi"}, False),
    ("Bash", {"command": "python build.py . > %s\\build.log 2>&1" % WS}, True),
    ("apply_patch", {"command": "*** Begin Patch\n*** Add File: tmp/claudedrawing/j/build.py\n+print(1)\n*** End Patch"}, True),
    ("apply_patch", {"command": "*** Begin Patch\n*** Update File: %s\\runs\\x\\questions.json\n@@\n-a\n+b\n*** End Patch" % WS}, True),
    ("apply_patch", {"command": "*** Begin Patch\n*** Update File: %s\n@@\n-a\n+b\n*** End Patch" % os.path.join(SK, "SKILL.md")}, False),
    ("apply_patch", {"command": "*** Begin Patch\n*** Update File: a.py\n*** Move to: ../../evil.py\n@@\n-a\n+b\n*** End Patch"}, False),
    ("apply_patch", {"command": "*** Begin Patch\n*** Add File: ok.py\n+1\n*** Add File: C:/Windows/x.py\n+1\n*** End Patch"}, False),
    ("apply_patch", {"command": "garbage"}, False),
    ("update_plan", {"plan": []}, True),
    ("request_user_input", {}, False),
    ("view_image", {"path": WS + "\\tmp\\claudedrawing\\x\\sheet.png"}, True),
    ("view_image", {"path": os.path.join(HOME, "Desktop", "x.png")}, False),
    ("mcp__some__tool", {}, False),
]


def main():
    bad = 0
    for pol, cases in ((P, CASES), (G, GPT_CASES)):
        for tool, inp, want in cases:
            ok, why = pol.decide(tool, inp)
            if ok != want:
                bad += 1
                print("FAIL %-3s %-10s want %-5s got %-5s %s  %s" % (pol.agent, tool, want, ok, inp, why))
    n = len(CASES) + len(GPT_CASES)
    print("%d/%d decisions as expected" % (n - bad, n))
    # Codex runs tools in parallel: hooks started together must each leave one whole line in guard.log
    import json
    import subprocess
    run_dir = tempfile.mkdtemp(prefix="cd_run_")
    env = dict(os.environ, CLAUDEDRAWING_WORKSPACE=WS, CLAUDEDRAWING_RUN_DIR=run_dir, CLAUDEDRAWING_AGENT="gpt")
    k = 24
    procs = [subprocess.Popen([sys.executable, os.path.join(HERE, "..", "scripts", "runguard.py")], env=env, stdin=subprocess.PIPE,
                              stdout=subprocess.DEVNULL) for _ in range(k)]
    for i, p in enumerate(procs):
        p.stdin.write(json.dumps({"tool_name": "Bash", "tool_input": {"command": "Get-Content " + "x" * 250 + str(i)}, "cwd": WS}).encode())
        p.stdin.close()
    for p in procs:
        p.wait(60)
    lines = open(os.path.join(run_dir, "guard.log"), encoding="utf-8").read().splitlines()
    whole = sum(1 for l in lines if json.loads(l).get("ok") is True)
    par_ok = whole == k and len(lines) == k
    print("%s parallel hooks: %d/%d whole lines" % ("ok  " if par_ok else "FAIL", whole, k))
    return 1 if bad or not par_ok else 0


if __name__ == "__main__":
    sys.exit(main())
